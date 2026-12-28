from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..deps import require_user
from ..models import Channel, ChannelSource, Program, Source, Task
from ..official import OFFICIAL_SOURCES
from ..schemas import CustomSourceCreate, SourcePatch
from ..serializers import source_dict
from ..services.seed import OFFICIAL_REMOVED, add_official_sources, source_is_listed
from ..services.channel_library import reconcile_source_group_name, sync_channel_groups


router = APIRouter(
    prefix="/api/sources",
    tags=["sources"],
    dependencies=[Depends(require_user)],
)


def _validate_url(value: str) -> str:
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=422, detail="URL 必须是有效的 http/https 地址")
    return url


def _validate_custom_config(provider: str, config: dict) -> dict:
    if provider == "xmltv":
        return {"url": _validate_url(str(config.get("url", "")))}
    if provider == "diyp":
        template = _validate_url(str(config.get("url_template", "")))
        if "{ch}" not in template or "{date}" not in template:
            raise HTTPException(
                status_code=422,
                detail="DIYP 地址模板必须包含 {ch} 和 {date}",
            )
        channels = []
        for value in config.get("channels") or []:
            name = str(value).strip()
            if name and name not in channels:
                channels.append(name)
        if not channels:
            raise HTTPException(status_code=422, detail="DIYP 源至少需要一个频道名")
        return {"url_template": template, "channels": channels}
    raise HTTPException(status_code=422, detail="不支持的第三方源类型")


async def _source_counts(session: AsyncSession) -> tuple[dict[int, int], dict[int, int]]:
    channel_counts = {
        source_id: int(count)
        for source_id, count in (
            await session.execute(
                select(ChannelSource.source_id, func.count(ChannelSource.id)).group_by(
                    ChannelSource.source_id
                )
            )
        ).all()
    }
    program_counts = {
        source_id: int(count)
        for source_id, count in (
            await session.execute(
                select(Program.source_id, func.count(Program.id)).group_by(Program.source_id)
            )
        ).all()
    }
    return channel_counts, program_counts


@router.get("")
async def list_sources(session: AsyncSession = Depends(get_session)) -> dict:
    order = case((Source.kind == "official", 0), else_=1)
    sources = (
        await session.execute(select(Source).where(source_is_listed()).order_by(order, Source.id))
    ).scalars().all()
    channel_counts, program_counts = await _source_counts(session)
    return {
        "items": [
            source_dict(
                source,
                channel_counts.get(source.id, 0),
                program_counts.get(source.id, 0),
            )
            for source in sources
        ]
    }


class OfficialSourcesSelection(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)


@router.get("/official")
async def official_catalogue(session: AsyncSession = Depends(get_session)) -> dict:
    installed = set((await session.scalars(select(Source.key).where(Source.kind == "official", source_is_listed()))).all())
    return {"items": [
        {"key": definition["key"], "name": definition["name"], "description": definition["description"],
         "added": definition["key"] in installed}
        for definition in OFFICIAL_SOURCES
    ]}


@router.post("/official")
async def add_official_catalogue(payload: OfficialSourcesSelection, session: AsyncSession = Depends(get_session)) -> dict:
    keys = set(payload.keys)
    if keys - {definition["key"] for definition in OFFICIAL_SOURCES}:
        raise HTTPException(422, "所选节目源不在官方目录中")
    added = await add_official_sources(session, keys)
    if "cntv_cbox" in added:
        await sync_channel_groups(session)
    await session.commit()
    return {"added": added}


@router.patch("/{source_id}")
async def update_source(
    source_id: int,
    payload: SourcePatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    source = await session.get(Source, source_id, with_for_update=True)
    if source is None or OFFICIAL_REMOVED in (source.config or {}):
        raise HTTPException(status_code=404, detail="节目源不存在")
    if source.provider == "gdct_iptv":
        raise HTTPException(status_code=400, detail="请在 IPTV 采集页面修改此来源")
    old_schedule = source.schedule_enabled
    old_interval = source.interval_minutes
    old_enabled = source.enabled
    old_name = source.name
    if payload.name is not None:
        source.name = payload.name.strip() or source.name
    if payload.description is not None:
        source.description = payload.description.strip()
    if payload.enabled is not None:
        source.enabled = payload.enabled
    if payload.schedule_enabled is not None:
        source.schedule_enabled = payload.schedule_enabled
    if payload.interval_minutes is not None:
        source.interval_minutes = payload.interval_minutes
    if payload.merge_priority is not None:
        source.merge_priority = payload.merge_priority
    if payload.config is not None:
        if source.kind != "custom":
            raise HTTPException(status_code=400, detail="官方源不支持修改采集配置")
        source.config = _validate_custom_config(source.provider, payload.config)
    source.updated_at = datetime.now(timezone.utc)

    if not source.enabled:
        source.next_run_at = None
    elif source.schedule_enabled:
        if (
            not old_schedule
            or not old_enabled
            or old_interval != source.interval_minutes
            or source.next_run_at is None
        ):
            source.next_run_at = datetime.now(timezone.utc) + timedelta(
                minutes=max(1, source.interval_minutes)
            )
    else:
        source.next_run_at = None

    await reconcile_source_group_name(session, source, old_name)
    await session.commit()
    channel_counts, program_counts = await _source_counts(session)
    return {
        "item": source_dict(
            source,
            channel_counts.get(source.id, 0),
            program_counts.get(source.id, 0),
        )
    }


@router.post("")
async def create_source(
    payload: CustomSourceCreate,
    session: AsyncSession = Depends(get_session),
) -> dict:
    config = (
        {"url": payload.url}
        if payload.source_type == "xmltv"
        else {"url_template": payload.url, "channels": payload.channels}
    )
    config = _validate_custom_config(payload.source_type, config)
    now = datetime.now(timezone.utc)
    source = Source(
        key=f"custom_{uuid.uuid4().hex[:10]}",
        name=payload.name.strip(),
        kind="custom",
        provider=payload.source_type,
        description=(
            "第三方 XMLTV 节目源"
            if payload.source_type == "xmltv"
            else "第三方 DIYP / TVBox JSON 节目源"
        ),
        enabled=payload.enabled,
        schedule_enabled=payload.schedule_enabled,
        interval_minutes=payload.interval_minutes,
        merge_priority=payload.merge_priority,
        config=config,
        is_builtin=False,
        next_run_at=(
            now + timedelta(minutes=payload.interval_minutes)
            if payload.enabled and payload.schedule_enabled
            else None
        ),
    )
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return {"item": source_dict(source, 0, 0)}


@router.delete("/{source_id}")
async def delete_source(
    source_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    source = await session.get(Source, source_id, with_for_update=True)
    if source is None:
        raise HTTPException(status_code=404, detail="节目源不存在")
    if source.kind not in {"official", "custom"}:
        raise HTTPException(status_code=400, detail="请在系统设置中管理 IPTV 采集")
    config = dict(source.config or {})
    if OFFICIAL_REMOVED in config:
        return {"ok": True}
    active = (
        await session.execute(
            select(Task.id).where(
                Task.source_id == source_id,
                Task.status.in_(["queued", "running"]),
            )
        )
    ).scalars().first()
    if active:
        raise HTTPException(status_code=409, detail="该节目源正在采集，请等待任务结束后再删除")
    if source.kind == "official":
        source.config = {**config, OFFICIAL_REMOVED: source.enabled}
        source.enabled = False
        source.next_run_at = None
        await session.commit()
        return {"ok": True}
    channel_ids = [
        row[0]
        for row in (
            await session.execute(
                select(ChannelSource.channel_id).where(ChannelSource.source_id == source_id)
            )
        ).all()
    ]
    await session.delete(source)
    await session.commit()
    for channel_id in set(channel_ids):
        remaining = (
            await session.execute(
                select(func.count(ChannelSource.id)).where(ChannelSource.channel_id == channel_id)
            )
        ).scalar_one()
        if int(remaining) == 0:
            channel = await session.get(Channel, channel_id)
            if channel is not None and not channel.is_shared:
                await session.delete(channel)
    await session.commit()
    return {"ok": True}
