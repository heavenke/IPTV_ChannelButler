from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select, text

from ..collectors.base import (
    CollectContext,
    LOCAL_TZ,
    RawProgram,
    is_placeholder_title,
)
from ..collectors.registry import get_collector
from ..channel_names import channel_identity
from ..database import SessionLocal
from ..models import Channel, ChannelSource, Program, Setting, Source, TaskLog
from .channel_index import ChannelMatchIndex


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 ChannelButler/2.0"
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskLogger:
    def __init__(self, task_id: int) -> None:
        self.task_id = task_id

    async def log(self, stage: str, message: str, level: str = "info") -> None:
        async with SessionLocal() as session:
            session.add(
                TaskLog(
                    task_id=self.task_id,
                    ts=utcnow(),
                    level=level,
                    stage=stage,
                    message=message,
                )
            )
            await session.commit()


def _slug_for_xmltv(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", value).strip("_").lower()
    if slug:
        return slug[:96]
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]


async def _get_setting(session, key: str, default: Any) -> Any:
    row = await session.get(Setting, key)
    return default if row is None else row.value


class CollectionService:
    async def run_source(self, task_id: int, source_id: int, logger: TaskLogger) -> dict:
        async with SessionLocal() as session:
            source = await session.get(Source, source_id)
            if source is None:
                raise ValueError("节目源不存在")
            collect_days = int(await _get_setting(session, "collect_days", 7))
            retention_days = int(await _get_setting(session, "retention_days", 7))
            source_snapshot = Source(
                id=source.id,
                key=source.key,
                name=source.name,
                kind=source.kind,
                provider=source.provider,
                description=source.description,
                enabled=source.enabled,
                schedule_enabled=source.schedule_enabled,
                interval_minutes=source.interval_minutes,
                merge_priority=source.merge_priority,
                config=dict(source.config or {}),
                is_builtin=source.is_builtin,
            )

        now = utcnow()
        today = now.astimezone(LOCAL_TZ).date()
        dates = [today + timedelta(days=offset) for offset in range(max(1, min(collect_days, 7)))]
        window_start = now - timedelta(days=max(1, min(retention_days, 7)))
        window_end = now + timedelta(days=max(1, min(retention_days, 7)))

        from .iptv_collection import IPTV_PROVIDER, run_collection

        if source_snapshot.provider == IPTV_PROVIDER:
            return await run_collection(self, source_snapshot, window_start, window_end, logger)

        await logger.log(
            "task",
            f"开始采集「{source_snapshot.name}」 · {len(dates)} 天采集窗口",
            "info",
        )
        await logger.log(
            "task",
            f"保留策略：历史滚动 {retention_days} 天，节目表覆盖未来 {collect_days} 天",
            "info",
        )
        semaphore = asyncio.Semaphore(8)
        timeout = httpx.Timeout(30.0, connect=15.0, write=30.0, pool=30.0)
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=timeout,
        ) as client:
            context = CollectContext(
                source=source_snapshot,
                dates=dates,
                client=client,
                log=logger.log,
                semaphore=semaphore,
                window_start=window_start,
                window_end=window_end,
            )
            collector = get_collector(source_snapshot.provider)
            result = await collector.collect(context)

        return await self.store_programmes(source_snapshot, result, window_start, window_end, logger)

    async def store_programmes(self, source_snapshot, result, window_start, window_end, logger) -> dict:
        source_id = source_snapshot.id
        iptv_revision = (source_snapshot.config or {}).get("revision") if source_snapshot.provider == "gdct_iptv" else None

        async def current_source(session):
            row = await session.get(Source, source_id, with_for_update=True)
            if iptv_revision and (row is None or row.config.get("revision") != iptv_revision):
                raise ValueError("采集期间 IPTV 配置已变更")
            return row

        raw_count = len(result.programs)
        await logger.log(
            "fetch",
            f"采集阶段完成 · 原始节目 {raw_count} 条 · 过滤 {result.filtered} 条 · 请求异常 {result.errors} 次",
            "success" if raw_count else "warn",
        )

        valid: list[RawProgram] = []
        filtered = result.filtered
        for raw in result.programs:
            if is_placeholder_title(raw.title):
                filtered += 1
                continue
            if raw.end_time <= raw.start_time:
                filtered += 1
                continue
            if raw.end_time < window_start or raw.start_time > window_end:
                filtered += 1
                continue
            valid.append(raw)

        if not valid:
            async with SessionLocal() as session:
                source_row = await current_source(session)
                if source_row is not None:
                    source_row.last_run_at = utcnow()
                    source_row.last_status = "empty"
                    source_row.last_error = (
                        f"{result.errors} 次请求异常" if result.errors else "未返回有效节目"
                    )
                await session.commit()
            await logger.log("aggregate", "聚合阶段 · 没有有效节目可以入库", "warn")
            return {
                "raw": raw_count,
                "channels": 0,
                "inserted": 0,
                "updated": 0,
                "duplicates": 0,
                "filtered": filtered,
                "errors": result.errors,
                "programs": 0,
            }

        unique_channels: dict[str, tuple[str, str]] = {}
        for raw in valid:
            if raw.source_channel_id not in unique_channels:
                unique_channels[raw.source_channel_id] = (raw.channel_name, raw.group_name)

        # Phase 1: resolve channel mappings.  Commit before writing task logs so
        # a log writer can never deadlock against an open SQLite/PostgreSQL write
        # transaction.
        async with SessionLocal() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            source_row = await current_source(session)
            if source_row is None:
                raise ValueError("节目源已被删除")
            from .channel_library import catalog_index, sync_channel_groups

            channel_index = await catalog_index(session)
            mappings = {
                item.source_channel_id: item.channel_id
                for item in (
                    await session.execute(
                        select(ChannelSource).where(
                            ChannelSource.source_id == source_id,
                            ChannelSource.source_channel_id.in_(unique_channels.keys()),
                        )
                    )
                )
                .scalars()
                .all()
            }
            for external_id, (channel_name, group_name) in unique_channels.items():
                if external_id in mappings:
                    continue
                if source_row.kind == "custom" and group_name == source_snapshot.name:
                    group_name = source_row.name
                channel = await self._resolve_channel(
                    session,
                    channel_index,
                    source_row,
                    external_id,
                    channel_name,
                    group_name,
                )
                mappings[external_id] = channel.id
            await sync_channel_groups(session)
            await session.commit()

        await logger.log(
            "aggregate",
            f"聚合阶段 · {len(unique_channels)} 个频道 · {len(valid)} 条有效节目",
            "info",
        )

        # Phase 2: write canonical programmes and update source health.
        async with SessionLocal() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            source_row = await current_source(session)
            if source_row is None:
                raise ValueError("节目源已被删除")

            # A user may merge channels after the mapping transaction commits.
            mappings = dict((await session.execute(
                select(ChannelSource.source_channel_id, ChannelSource.channel_id)
                .where(ChannelSource.source_id == source_id, ChannelSource.source_channel_id.in_(unique_channels.keys()))
            )).all())
            batch: dict[tuple[int, datetime], RawProgram] = {}
            batch_duplicates = 0
            for raw in valid:
                key = (mappings[raw.source_channel_id], raw.start_time.astimezone(timezone.utc))
                existing_raw = batch.get(key)
                if existing_raw is not None:
                    batch_duplicates += 1
                    if (len(raw.title), raw.end_time) <= (len(existing_raw.title), existing_raw.end_time):
                        continue
                batch[key] = raw

            channel_ids = {channel_id for channel_id, _ in batch}
            starts = [start for _, start in batch]
            existing_rows = (
                await session.execute(
                    select(Program).where(
                        Program.channel_id.in_(channel_ids),
                        Program.start_time >= min(starts),
                        Program.start_time <= max(starts),
                    )
                )
            ).scalars().all()
            existing = {
                (program.channel_id, program.start_time.astimezone(timezone.utc)): program
                for program in existing_rows
            }

            inserted = 0
            updated = 0
            skipped = 0
            inserts: list[Program] = []
            priority = source_row.merge_priority
            now = utcnow()
            for key, raw in batch.items():
                channel_id, _ = key
                current = existing.get(key)
                if current is None:
                    inserts.append(
                        Program(
                            channel_id=channel_id,
                            source_id=source_id,
                            priority=priority,
                            title=raw.title,
                            description=raw.description,
                            start_time=raw.start_time.astimezone(timezone.utc),
                            end_time=raw.end_time.astimezone(timezone.utc),
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    continue
                if current.source_id == source_id or priority < current.priority:
                    current.source_id = source_id
                    current.priority = priority
                    current.title = raw.title
                    current.description = raw.description
                    current.end_time = raw.end_time.astimezone(timezone.utc)
                    current.updated_at = now
                    updated += 1
                else:
                    skipped += 1

            if inserts:
                session.add_all(inserts)
                inserted = len(inserts)
            source_row.last_run_at = now
            source_row.last_status = "success"
            source_row.last_error = f"{result.errors} 次请求异常" if result.errors else None
            await session.commit()

        await logger.log(
            "dedup",
            f"去重阶段 · 批内重复 {batch_duplicates} 条 · 入库候选 {len(batch)} 条",
            "info",
        )
        await logger.log(
            "write",
            f"写入数据库 · 新增 {inserted} 条 · 更新 {updated} 条 · 被已有高优先级数据去重 {skipped} 条",
            "success",
        )
        if result.errors:
            await logger.log(
                "fetch",
                f"采集完成但有 {result.errors} 次请求异常，详细信息见源日志与上游可用性",
                "warn",
            )
        await logger.log(
            "task",
            f"「{source_snapshot.name}」采集完成 · 最终 {inserted + updated} 条",
            "success",
        )
        return {
            "raw": raw_count,
            "channels": len(unique_channels),
            "inserted": inserted,
            "updated": updated,
            "duplicates": batch_duplicates + skipped,
            "filtered": filtered,
            "errors": result.errors,
            "programs": inserted + updated,
        }

    async def _resolve_channel(
        self,
        session,
        channel_index: ChannelMatchIndex,
        source: Source,
        external_id: str,
        channel_name: str,
        group_name: str,
    ) -> Channel:
        from ..models import IptvChannelBinding

        known = await session.get(IptvChannelBinding, external_id) if source.kind == "iptv" else None
        channel = await session.get(Channel, known.channel_id) if known else None
        channel = channel or channel_index.match(
            channel_name,
            group_name,
            allow_base_fallback=source.kind == "custom",
        )
        if channel is None:
            identity = channel_identity(channel_name, group_name)
            key = f"canon:{identity.key}"
            if len(key) > 220:
                key = "canon:" + hashlib.sha1(identity.key.encode("utf-8")).hexdigest()
            if key in channel_index.keys:
                key = (f"{key}:{source.id}:{external_id}")[:240]
            prefix = (
                source.key
                if source.kind == "official"
                else f"custom_{source.id}"
            )
            base_xmltv_id = f"{prefix}_{_slug_for_xmltv(external_id)}"
            xmltv_id = base_xmltv_id
            suffix = 2
            # Upstream XMLTV feeds often contain several IDs that collapse
            # to the same ASCII slug (e.g. "CCTV-4 中文国际" /
            # "CCTV-4 中文国际欧洲" / "CCTV-4 中文国际美洲").  Keep probing
            # until the generated XMLTV ID is unique, not just once.
            while True:
                collision = (
                    await session.execute(
                        select(Channel.id).where(Channel.xmltv_id == xmltv_id)
                    )
                ).scalars().first()
                if collision is None:
                    break
                xmltv_id = f"{base_xmltv_id}_{suffix}"
                suffix += 1
            channel = Channel(
                key=key,
                xmltv_id=xmltv_id,
                name=channel_name,
                group_name=group_name,
                is_shared=False,
            )
            session.add(channel)
            await session.flush()
            channel_index.add(channel)

        mapping = ChannelSource(
            channel_id=channel.id,
            source_id=source.id,
            source_channel_id=external_id,
            source_channel_name=channel_name,
        )
        session.add(mapping)
        await session.flush()
        return channel

    async def cleanup(self) -> int:
        async with SessionLocal() as session:
            retention_days = int(await _get_setting(session, "retention_days", 7))
            cutoff_past = utcnow() - timedelta(days=max(1, min(retention_days, 7)))
            cutoff_future = utcnow() + timedelta(days=max(1, min(retention_days, 7)))
            result = await session.execute(
                Program.__table__.delete().where(
                    (Program.end_time < cutoff_past) | (Program.start_time > cutoff_future)
                )
            )
            setting = await session.get(Setting, "last_cleanup_at")
            if setting is None:
                session.add(Setting(key="last_cleanup_at", value=utcnow().isoformat()))
            else:
                setting.value = utcnow().isoformat()
            await session.commit()
            return int(result.rowcount or 0)


collection_service = CollectionService()
