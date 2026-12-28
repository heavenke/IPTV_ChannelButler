from __future__ import annotations

import asyncio
import html
import re
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..channel_names import channel_identity
from ..models import LiveChannel, LiveGroup, LiveSource, Logo
from .live_concurrency import HostConcurrencyLimiter
from .live_probe import ProbeResult, probe_live_url
from .live_rtsp import is_live_url
from .live_status import recompute_live_status


MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ENTRIES = 5000
MAX_WARNINGS = 100
MAX_FAILURES = 100
IMPORT_PROBE_CONCURRENCY = 24
IMPORT_PROBE_PER_HOST = 3
IMPORT_PROBE_TIMEOUT = 8.0

_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"', re.IGNORECASE)


@dataclass(slots=True)
class ImportEntry:
    name: str
    group: str | None
    url: str


@dataclass(slots=True)
class ParsedPlaylist:
    format: str
    entries: list[ImportEntry]
    warnings: list[str]


def _warn(warnings: list[str], message: str) -> None:
    if len(warnings) < MAX_WARNINGS:
        warnings.append(message)


def decode_import_bytes(data: bytes) -> str:
    """Decode a TXT/M3U upload, accepting the encodings common in IPTV lists."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return data.decode(encoding).lstrip("\ufeff")
            except UnicodeDecodeError:
                continue
    for encoding in ("utf-8-sig", "gb18030", "big5"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别导入文件编码，请使用 UTF-8 或 GBK 编码的 TXT/M3U 文件")


def _clean_url(value: str) -> str:
    url = html.unescape((value or "").strip().strip("\"'"))
    if url.startswith("//"):
        url = f"http:{url}"
    return url


def _split_txt_urls(value: str) -> list[str]:
    url = value.strip()
    if "#" not in url:
        return [url] if url else []
    parts = [part.strip() for part in url.split("#") if part.strip()]
    if len(parts) > 1 and all(
        is_live_url(_clean_url(part)) for part in parts
    ):
        return parts
    return [url] if url else []


def _split_extinf(value: str) -> tuple[str, str]:
    """Split ``-1 tvg-name="A",Channel`` at the first comma outside quotes."""
    in_quotes = False
    for index, char in enumerate(value):
        if char == '"':
            in_quotes = not in_quotes
        elif char == "," and not in_quotes:
            return value[:index], value[index + 1 :]
    return value, ""


def _parse_m3u(text: str) -> ParsedPlaylist:
    entries: list[ImportEntry] = []
    warnings: list[str] = []
    pending: dict | None = None
    current_group: str | None = None

    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("#EXTINF"):
            _, _, rest = line.partition(":")
            head, display_name = _split_extinf(rest)
            attrs = {
                key.casefold(): html.unescape(value)
                for key, value in _ATTR_RE.findall(head)
            }
            name = (
                html.unescape(display_name.strip())
                or attrs.get("tvg-name", "").strip()
                or attrs.get("tvg-id", "").strip()
            )
            group = (attrs.get("group-title") or current_group or "").strip() or None
            pending = {"name": name, "group": group, "line": line_number}
            continue
        if upper.startswith("#EXTGRP:"):
            group = html.unescape(line.split(":", 1)[1]).strip() or None
            current_group = group
            if pending is not None:
                pending["group"] = group
            continue
        if line.startswith("#"):
            continue
        if pending is None:
            _warn(warnings, f"第 {line_number} 行：地址缺少 #EXTINF 频道信息，已跳过")
            continue
        url = _clean_url(line)
        name = str(pending.get("name") or "").strip()
        group = pending.get("group")
        pending = None
        if not name:
            _warn(warnings, f"第 {line_number} 行：缺少频道名称，已跳过")
            continue
        if not is_live_url(url):
            _warn(warnings, f"第 {line_number} 行：不支持的直播地址（支持 HTTP、HTTPS、RTSP 和 UDP/RTP 组播），已跳过")
            continue
        entries.append(ImportEntry(name=name, group=group, url=url))

    if pending is not None:
        _warn(warnings, f"第 {pending.get('line')} 行：#EXTINF 缺少播放地址，已跳过")
    return ParsedPlaylist(format="m3u", entries=entries, warnings=warnings)


def _parse_txt(text: str) -> ParsedPlaylist:
    entries: list[ImportEntry] = []
    warnings: list[str] = []
    current_group: str | None = None

    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        lower = line.casefold()
        if lower.endswith("#genre#"):
            head = line[: -len("#genre#")].rstrip()
            if head.endswith(","):
                head = head[:-1]
            group = head.strip()
            current_group = group or None
            continue
        if line.startswith("#"):
            continue
        if "," not in line:
            _warn(warnings, f"第 {line_number} 行：缺少分隔逗号，已跳过")
            continue
        name, raw_urls = line.split(",", 1)
        name = name.strip()
        if not name:
            _warn(warnings, f"第 {line_number} 行：缺少频道名称，已跳过")
            continue
        urls = _split_txt_urls(raw_urls)
        if not urls:
            _warn(warnings, f"第 {line_number} 行：缺少直播地址，已跳过")
            continue
        for raw_url in urls:
            url = _clean_url(raw_url)
            if not is_live_url(url):
                _warn(warnings, f"第 {line_number} 行：不支持的直播地址（支持 HTTP、HTTPS、RTSP 和 UDP/RTP 组播），已跳过")
                continue
            entries.append(ImportEntry(name=name, group=current_group, url=url))
    return ParsedPlaylist(format="txt", entries=entries, warnings=warnings)


def parse_playlist(text: str) -> ParsedPlaylist:
    value = (text or "").lstrip("\ufeff")
    lines = value.splitlines()
    is_m3u = any(
        line.strip().upper().startswith(("#EXTM3U", "#EXTINF")) for line in lines
    )
    return _parse_m3u(value) if is_m3u else _parse_txt(value)


def _channel_key(name: str) -> str:
    return channel_identity(name).key

@dataclass(slots=True)
class ImportPlan:
    format: str
    entries: int
    warnings: list[str]
    unique_entries: list[ImportEntry]
    duplicate_entries: int
    unique_urls: list[str]


def prepare_import(text: str, default_group: str = "") -> ImportPlan:
    parsed = parse_playlist(text)
    warnings = list(parsed.warnings)
    if len(parsed.entries) > MAX_IMPORT_ENTRIES:
        raise ValueError(f"导入条目超过 {MAX_IMPORT_ENTRIES} 条，请拆分文件后重试")

    fallback_group = (default_group or "").strip() or None
    effective_entries: list[ImportEntry] = []
    for entry in parsed.entries:
        name = entry.name.strip()
        if not name or len(name) > 200:
            _warn(warnings, f"频道名称「{entry.name[:40]}」为空或超过 200 个字符，已跳过")
            continue
        group = (entry.group or "").strip() or fallback_group
        if group and len(group) > 160:
            _warn(warnings, f"分组名称「{group[:40]}」超过 160 个字符，已跳过该条目")
            continue
        effective_entries.append(
            ImportEntry(name=name, group=group, url=entry.url.strip())
        )

    unique_entries: list[ImportEntry] = []
    seen_entries: set[tuple[str, str, str]] = set()
    for entry in effective_entries:
        key = (
            entry.group.casefold() if entry.group else "",
            entry.name.casefold(),
            entry.url,
        )
        if key in seen_entries:
            continue
        seen_entries.add(key)
        unique_entries.append(entry)

    duplicate_entries = len(effective_entries) - len(unique_entries)
    unique_urls = list(dict.fromkeys(entry.url for entry in unique_entries))
    return ImportPlan(
        format=parsed.format,
        entries=len(parsed.entries),
        warnings=warnings,
        unique_entries=unique_entries,
        duplicate_entries=duplicate_entries,
        unique_urls=unique_urls,
    )


def _empty_result(plan: ImportPlan, started: float) -> dict:
    return {
        "format": plan.format,
        "entries": plan.entries,
        "unique_entries": len(plan.unique_entries),
        "duplicate_entries": plan.duplicate_entries,
        "probed_urls": len(plan.unique_urls),
        "groups_created": 0,
        "channels_created": 0,
        "channels_merged": 0,
        "sources_added": 0,
        "sources_duplicate": 0,
        "sources_failed": 0,
        "failed": [],
        "warnings": plan.warnings,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


async def iter_import_events(
    session: AsyncSession, plan: ImportPlan
) -> AsyncIterator[dict]:
    """Yield start / per-entry line / done events while importing.

    Probes run concurrently, but each completed URL is merged into the
    database and reported immediately, so the UI log tracks each line live.
    """
    started = time.monotonic()
    yield {
        "type": "start",
        "format": plan.format,
        "entries": plan.entries,
        "unique_entries": len(plan.unique_entries),
        "duplicate_entries": plan.duplicate_entries,
        "unique_urls": len(plan.unique_urls),
        "warnings": plan.warnings,
    }
    if not plan.unique_entries:
        yield {"type": "done", "result": _empty_result(plan, started)}
        return

    groups = (
        await session.execute(
            select(LiveGroup).order_by(LiveGroup.sort_order, LiveGroup.id)
        )
    ).scalars().all()
    channels = (
        await session.execute(
            select(LiveChannel)
            .options(selectinload(LiveChannel.sources))
            .order_by(LiveChannel.id)
        )
    ).scalars().all()
    logos = (await session.execute(select(Logo))).scalars().all()

    groups_by_name = {group.name.casefold(): group for group in groups}
    group_name_by_id = {group.id: group.name for group in groups}
    next_group_order = max((group.sort_order for group in groups), default=0) + 1
    channels_by_group_name: dict[tuple[int | None, str], LiveChannel] = {}
    channels_by_group_key: dict[tuple[int | None, str], list[LiveChannel]] = defaultdict(list)
    channels_by_name_global: dict[str, list[LiveChannel]] = defaultdict(list)
    channels_by_key_global: dict[str, list[LiveChannel]] = defaultdict(list)
    source_urls_by_channel: dict[int, set[str]] = {}
    next_source_order: dict[int, int] = {}
    next_channel_order: dict[int | None, int] = {}

    for channel in channels:
        lower_name = channel.name.casefold()
        key = _channel_key(channel.name)
        channels_by_group_name[(channel.group_id, lower_name)] = channel
        channels_by_group_key[(channel.group_id, key)].append(channel)
        channels_by_name_global[lower_name].append(channel)
        if key:
            channels_by_key_global[key].append(channel)
        source_urls_by_channel[channel.id] = {
            source.url for source in channel.sources
        }
        next_source_order[channel.id] = (
            max((source.sort_order for source in channel.sources), default=0) + 1
        )
    from ..models import ChannelAlias, LiveChannelBinding

    by_id = {channel.id: channel for channel in channels}
    aliases = (await session.execute(
        select(ChannelAlias.key, LiveChannelBinding.live_channel_id)
        .join(LiveChannelBinding, LiveChannelBinding.channel_id == ChannelAlias.channel_id)
    )).all()
    for key, live_id in aliases:
        channel = by_id.get(live_id)
        if channel is not None and channel not in channels_by_key_global[key]:
            channels_by_key_global[key].append(channel)
            channels_by_group_key[(channel.group_id, key)].append(channel)
    for group in groups:
        next_channel_order[group.id] = (
            max(
                (
                    channel.sort_order
                    for channel in channels
                    if channel.group_id == group.id
                ),
                default=0,
            )
            + 1
        )
    next_channel_order[None] = (
        max(
            (
                channel.sort_order
                for channel in channels
                if channel.group_id is None
            ),
            default=0,
        )
        + 1
    )

    logo_by_name = {logo.name.casefold(): logo for logo in logos}
    logo_by_key: dict[str, Logo] = {}
    for logo in logos:
        key = logo.lookup_key or _channel_key(logo.name)
        if key and key != "g:" and key not in logo_by_key:
            logo_by_key[key] = logo

    entries_by_url: dict[str, list[ImportEntry]] = defaultdict(list)
    for entry in plan.unique_entries:
        entries_by_url[entry.url].append(entry)

    groups_created = 0
    channels_created = 0
    sources_added = 0
    sources_duplicate = 0
    sources_failed = 0
    processed_entries = 0
    total_entries = len(plan.unique_entries)
    created_channel_ids: set[int] = set()
    merged_channel_ids: set[int] = set()
    failures: list[dict] = []
    now = datetime.now(timezone.utc)

    async def ensure_group(name: str | None) -> LiveGroup | None:
        nonlocal groups_created, next_group_order
        if not name:
            return None
        group = groups_by_name.get(name.casefold())
        if group is not None:
            return group
        group = LiveGroup(name=name, sort_order=next_group_order, enabled=True)
        session.add(group)
        await session.flush()
        next_group_order += 1
        groups_created += 1
        groups_by_name[name.casefold()] = group
        group_name_by_id[group.id] = name
        next_channel_order[group.id] = 1
        return group

    def find_channel(name: str, group: LiveGroup | None) -> LiveChannel | None:
        lower_name = name.casefold()
        key = _channel_key(name)
        group_id = group.id if group is not None else None
        channel = channels_by_group_name.get((group_id, lower_name))
        if channel is not None:
            return channel
        if key and key != "g:":
            matches = channels_by_group_key.get((group_id, key))
            if matches:
                return matches[0]
        matches = channels_by_name_global.get(lower_name)
        if matches:
            return matches[0]
        if key and key != "g:":
            matches = channels_by_key_global.get(key)
            if matches:
                return matches[0]
        return None

    limiter = HostConcurrencyLimiter(
        per_host=IMPORT_PROBE_PER_HOST,
        global_limit=IMPORT_PROBE_CONCURRENCY,
    )
    limits = httpx.Limits(max_connections=48, max_keepalive_connections=24)
    async with httpx.AsyncClient(limits=limits) as client:

        async def run_probe(url: str) -> tuple[str, ProbeResult]:
            async with limiter.slot(url):
                try:
                    result = await probe_live_url(
                        url, timeout=IMPORT_PROBE_TIMEOUT, client=client
                    )
                except Exception as exc:  # noqa: BLE001 - one bad URL must not stop import
                    result = ProbeResult(
                        ok=False,
                        kind="error",
                        status_code=None,
                        latency_ms=0,
                        error=f"检测异常：{exc}",
                        content_type=None,
                        final_url=url,
                        bytes_read=0,
                    )
                return url, result

        tasks = [
            asyncio.create_task(run_probe(url)) for url in plan.unique_urls
        ]
        try:
            for future in asyncio.as_completed(tasks):
                url, result = await future
                for entry in entries_by_url.get(url, []):
                    processed_entries += 1
                    if not result.ok:
                        sources_failed += 1
                        error = result.error or "直播源不可用"
                        failures.append(
                            {
                                "group": entry.group,
                                "name": entry.name,
                                "url": entry.url,
                                "error": error,
                            }
                        )
                        yield {
                            "type": "line",
                            "ok": False,
                            "action": "failed",
                            "name": entry.name,
                            "group": entry.group,
                            "url": entry.url,
                            "kind": result.kind,
                            "status_code": result.status_code,
                            "latency_ms": result.latency_ms,
                            "error": error,
                            "progress": processed_entries,
                            "total": total_entries,
                        }
                        continue

                    target_group = (
                        groups_by_name.get(entry.group.casefold())
                        if entry.group
                        else None
                    )
                    channel = find_channel(entry.name, target_group)
                    action = "merged"
                    if channel is None:
                        group = target_group
                        if group is None and entry.group:
                            group = await ensure_group(entry.group)
                        group_id = group.id if group is not None else None
                        key = _channel_key(entry.name)
                        logo = logo_by_name.get(entry.name.casefold()) or logo_by_key.get(key)
                        channel = LiveChannel(
                            name=entry.name,
                            group_id=group_id,
                            logo_id=logo.id if logo is not None else None,
                            sort_order=next_channel_order.get(group_id, 1),
                            enabled=True,
                        )
                        session.add(channel)
                        await session.flush()
                        next_channel_order[group_id] = channel.sort_order + 1
                        channels_created += 1
                        created_channel_ids.add(channel.id)
                        channels_by_group_name[(group_id, entry.name.casefold())] = channel
                        channels_by_group_key[(group_id, key)].append(channel)
                        channels_by_name_global[entry.name.casefold()].append(channel)
                        if key:
                            channels_by_key_global[key].append(channel)
                        source_urls_by_channel[channel.id] = set()
                        next_source_order[channel.id] = 1
                        action = "created"

                    if entry.url in source_urls_by_channel[channel.id]:
                        sources_duplicate += 1
                        action = "duplicate"
                    else:
                        session.add(
                            LiveSource(
                                channel_id=channel.id,
                                label="",
                                url=entry.url,
                                sort_order=next_source_order[channel.id],
                                enabled=True,
                                is_alive=True,
                                last_checked_at=now,
                                last_check_ms=result.latency_ms,
                                last_http_status=result.status_code,
                                last_error=None,
                                last_check_kind=result.kind,
                            )
                        )
                        source_urls_by_channel[channel.id].add(entry.url)
                        next_source_order[channel.id] += 1
                        sources_added += 1
                        if channel.id not in created_channel_ids:
                            merged_channel_ids.add(channel.id)

                    actual_group = (
                        group_name_by_id.get(channel.group_id)
                        if channel.group_id is not None
                        else None
                    )
                    yield {
                        "type": "line",
                        "ok": True,
                        "action": action,
                        "name": entry.name,
                        "group": actual_group,
                        "url": entry.url,
                        "kind": result.kind,
                        "status_code": result.status_code,
                        "latency_ms": result.latency_ms,
                        "error": None,
                        "progress": processed_entries,
                        "total": total_entries,
                    }
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()

    if sources_added:
        from .channel_library import bind_catalogue, refresh_live_channels, sync_channel_groups

        await bind_catalogue(session, live_ids=created_channel_ids, iptv_rows=[])
        await sync_channel_groups(session)
        await refresh_live_channels(session)
        await recompute_live_status(session)
        await session.commit()

    result = {
        "format": plan.format,
        "entries": plan.entries,
        "unique_entries": len(plan.unique_entries),
        "duplicate_entries": plan.duplicate_entries,
        "probed_urls": len(plan.unique_urls),
        "groups_created": groups_created,
        "channels_created": channels_created,
        "channels_merged": len(merged_channel_ids),
        "sources_added": sources_added,
        "sources_duplicate": sources_duplicate,
        "sources_failed": sources_failed,
        "failed": failures[:MAX_FAILURES],
        "warnings": plan.warnings,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
    yield {"type": "done", "result": result}


async def import_playlist(
    session: AsyncSession,
    text: str,
    *,
    default_group: str = "",
) -> dict:
    """Parse TXT/M3U, probe each unique URL, then create or merge channels."""
    plan = prepare_import(text, default_group=default_group)
    result: dict | None = None
    async for event in iter_import_events(session, plan):
        if event.get("type") == "done":
            result = event["result"]
    if result is None:
        raise RuntimeError("导入结束但未返回结果")
    return result
