from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..database import SessionLocal, get_session
from ..deps import require_user
from ..models import LiveChannel, LiveGroup, LiveSource, Logo, Task
from ..schemas import (
    LiveChannelCreate,
    LiveChannelPatch,
    LiveChannelReorder,
    LiveGroupCreate,
    LiveGroupPatch,
    LiveGroupReorder,
    LiveProbeRequest,
    LiveSourceCreate,
    LiveSourcePatch,
)
from ..serializers import iso, task_dict
from ..services.live_health import apply_probe_result, check_source
from ..services.live_import import (
    MAX_IMPORT_BYTES,
    decode_import_bytes,
    import_playlist,
    iter_import_events,
    prepare_import,
)
from ..services.live_import_jobs import (
    get_import_job,
    job_snapshot,
    start_import_job,
)
from ..services.live_playlist import build_m3u, build_txt, live_distribution_enabled
from ..services.live_probe import ProbeResult, probe_live_url
from ..services.live_status import channel_has_alive_source, recompute_live_status
from ..services.tasks import task_manager


router = APIRouter(
    prefix="/api/live",
    tags=["live"],
    dependencies=[Depends(require_user)],
)
public_router = APIRouter(tags=["live-public"])


def _clean_name(value: str, label: str, max_length: int) -> str:
    name = (value or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail=f"{label}不能为空")
    if len(name) > max_length:
        raise HTTPException(status_code=422, detail=f"{label}不能超过 {max_length} 个字符")
    return name


def _validate_url(value: str) -> str:
    url = (value or "").strip()
    if len(url) > 4000:
        raise HTTPException(status_code=422, detail="直播源地址过长")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=422, detail="直播源地址必须是有效的 http/https URL")
    return url


def _clean_import_group(value: str) -> str:
    clean = (value or "").strip()
    if len(clean) > 160:
        raise HTTPException(status_code=422, detail="默认分组名称不能超过 160 个字符")
    return clean


async def _read_import_content(file: UploadFile | None, text: str | None) -> str:
    if file is not None:
        data = await file.read(MAX_IMPORT_BYTES + 1)
        if not data:
            raise HTTPException(status_code=422, detail="导入文件为空")
        if len(data) > MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="导入文件不能超过 5 MB")
        try:
            return decode_import_bytes(data)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    content = (text or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail="请上传 TXT/M3U 文件或粘贴内容")
    if len(content.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="粘贴内容不能超过 5 MB")
    return content


def _probe_dict(result: ProbeResult) -> dict:
    return asdict(result)


def _logo_brief(logo: Logo | None) -> dict | None:
    if logo is None:
        return None
    return {
        "id": logo.id,
        "name": logo.name,
        "image_url": f"/api/logo/id/{logo.id}",
    }


def _source_dict(source: LiveSource) -> dict:
    return {
        "id": source.id,
        "channel_id": source.channel_id,
        "label": source.label,
        "url": source.url,
        "sort_order": source.sort_order,
        "enabled": source.enabled,
        "is_alive": source.is_alive,
        "last_checked_at": iso(source.last_checked_at),
        "last_check_ms": source.last_check_ms,
        "last_http_status": source.last_http_status,
        "last_error": source.last_error,
        "last_check_kind": source.last_check_kind,
        "created_at": iso(source.created_at),
        "updated_at": iso(source.updated_at),
    }


def _group_dict(group: LiveGroup, *, channel_count: int | None = None, enabled_channel_count: int | None = None, alive_channel_count: int | None = None) -> dict:
    payload = {
        "id": group.id,
        "name": group.name,
        "sort_order": group.sort_order,
        "enabled": group.enabled,
        "auto_disabled": group.auto_disabled,
        "created_at": iso(group.created_at),
        "updated_at": iso(group.updated_at),
    }
    if channel_count is not None:
        payload["channel_count"] = channel_count
    if enabled_channel_count is not None:
        payload["enabled_channel_count"] = enabled_channel_count
    if alive_channel_count is not None:
        payload["alive_channel_count"] = alive_channel_count
    return payload


def _channel_dict(channel: LiveChannel) -> dict:
    sources = sorted(channel.sources, key=lambda item: (item.sort_order, item.id))
    return {
        "id": channel.id,
        "name": channel.name,
        "group_id": channel.group_id,
        "group": _group_dict(channel.group) if channel.group is not None else None,
        "logo_id": channel.logo_id,
        "logo": _logo_brief(channel.logo),
        "sort_order": channel.sort_order,
        "enabled": channel.enabled,
        "auto_disabled": channel.auto_disabled,
        "source_count": len(sources),
        "alive_source_count": sum(1 for source in sources if source.enabled and source.is_alive),
        "sources": [_source_dict(source) for source in sources],
        "created_at": iso(channel.created_at),
        "updated_at": iso(channel.updated_at),
    }


async def _load_channel(session: AsyncSession, channel_id: int) -> LiveChannel | None:
    return (
        await session.execute(
            select(LiveChannel)
            .options(
                selectinload(LiveChannel.sources),
                selectinload(LiveChannel.logo),
                selectinload(LiveChannel.group),
            )
            .where(LiveChannel.id == channel_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _load_group(session: AsyncSession, group_id: int) -> LiveGroup | None:
    return (
        await session.execute(
            select(LiveGroup)
            .options(selectinload(LiveGroup.channels).selectinload(LiveChannel.sources))
            .where(LiveGroup.id == group_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _ensure_group_name(session: AsyncSession, name: str, exclude_id: int | None = None) -> None:
    conditions = [func.lower(LiveGroup.name) == name.casefold()]
    if exclude_id is not None:
        conditions.append(LiveGroup.id != exclude_id)
    exists = (
        await session.execute(select(LiveGroup.id).where(*conditions))
    ).first()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"频道分组「{name}」已存在")


async def _ensure_channel_name(
    session: AsyncSession,
    name: str,
    group_id: int | None,
    exclude_id: int | None = None,
) -> None:
    conditions = [func.lower(LiveChannel.name) == name.casefold()]
    if group_id is None:
        conditions.append(LiveChannel.group_id.is_(None))
    else:
        conditions.append(LiveChannel.group_id == group_id)
    if exclude_id is not None:
        conditions.append(LiveChannel.id != exclude_id)
    exists = (
        await session.execute(select(LiveChannel.id).where(*conditions))
    ).first()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"同一分组下已存在频道「{name}」")


async def _next_group_sort_order(session: AsyncSession) -> int:
    value = (await session.execute(select(func.max(LiveGroup.sort_order)))).scalar_one_or_none()
    return int(value or 0) + 1


async def _next_channel_sort_order(session: AsyncSession, group_id: int | None) -> int:
    statement = select(func.max(LiveChannel.sort_order))
    if group_id is None:
        statement = statement.where(LiveChannel.group_id.is_(None))
    else:
        statement = statement.where(LiveChannel.group_id == group_id)
    value = (await session.execute(statement)).scalar_one_or_none()
    return int(value or 0) + 1


async def _next_source_sort_order(session: AsyncSession, channel_id: int) -> int:
    value = (
        await session.execute(
            select(func.max(LiveSource.sort_order)).where(LiveSource.channel_id == channel_id)
        )
    ).scalar_one_or_none()
    return int(value or 0) + 1


@router.get("/groups")
async def list_groups(session: AsyncSession = Depends(get_session)) -> dict:
    groups = (
        await session.execute(
            select(LiveGroup)
            .options(
                selectinload(LiveGroup.channels).selectinload(LiveChannel.sources)
            )
            .order_by(LiveGroup.sort_order, LiveGroup.id)
        )
    ).scalars().all()
    return {
        "items": [
            _group_dict(
                group,
                channel_count=len(group.channels),
                enabled_channel_count=sum(1 for channel in group.channels if channel.enabled),
                alive_channel_count=sum(
                    1
                    for channel in group.channels
                    if channel.enabled and channel_has_alive_source(channel)
                ),
            )
            for group in groups
        ]
    }


@router.post("/groups")
async def create_group(
    payload: LiveGroupCreate,
    session: AsyncSession = Depends(get_session),
) -> dict:
    name = _clean_name(payload.name, "频道分组名称", 160)
    await _ensure_group_name(session, name)
    group = LiveGroup(
        name=name,
        sort_order=payload.sort_order if payload.sort_order is not None else await _next_group_sort_order(session),
        enabled=payload.enabled,
    )
    session.add(group)
    await session.commit()
    await session.refresh(group)
    return {"item": _group_dict(group)}


@router.patch("/groups/{group_id}")
async def patch_group(
    group_id: int,
    payload: LiveGroupPatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    group = await _load_group(session, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="频道分组不存在")
    if payload.name is not None:
        name = _clean_name(payload.name, "频道分组名称", 160)
        await _ensure_group_name(session, name, exclude_id=group.id)
        group.name = name
    if payload.sort_order is not None:
        group.sort_order = payload.sort_order
    if payload.enabled is not None:
        group.enabled = payload.enabled
    await recompute_live_status(session)
    await session.commit()
    group = await _load_group(session, group.id)
    assert group is not None
    return {
        "item": _group_dict(
            group,
            channel_count=len(group.channels),
            enabled_channel_count=sum(1 for channel in group.channels if channel.enabled),
            alive_channel_count=sum(
                1
                for channel in group.channels
                if channel.enabled and channel_has_alive_source(channel)
            ),
        )
    }


@router.delete("/groups/{group_id}")
async def delete_group(
    group_id: int,
    force: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
) -> dict:
    group = await session.get(LiveGroup, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="频道分组不存在")
    count = int(
        (
            await session.execute(
                select(func.count(LiveChannel.id)).where(LiveChannel.group_id == group.id)
            )
        ).scalar_one()
    )
    if count and not force:
        raise HTTPException(
            status_code=409,
            detail="该分组下仍有频道，请先移动或删除频道后再删除分组",
        )
    if count:
        channel_ids = select(LiveChannel.id).where(LiveChannel.group_id == group.id)
        await session.execute(
            delete(LiveSource).where(LiveSource.channel_id.in_(channel_ids))
        )
        await session.execute(
            delete(LiveChannel).where(LiveChannel.group_id == group.id)
        )
    await session.delete(group)
    await session.commit()
    return {"ok": True, "deleted_channels": count}


@router.post("/groups/reorder")
async def reorder_groups(
    payload: LiveGroupReorder,
    session: AsyncSession = Depends(get_session),
) -> dict:
    groups = (
        await session.execute(
            select(LiveGroup).order_by(LiveGroup.sort_order, LiveGroup.id)
        )
    ).scalars().all()
    by_id = {group.id: group for group in groups}
    if any(group_id not in by_id for group_id in payload.ids):
        raise HTTPException(status_code=400, detail="排序列表包含不存在的分组")
    ordered: list[LiveGroup] = []
    seen: set[int] = set()
    for group_id in payload.ids:
        if group_id in seen:
            continue
        ordered.append(by_id[group_id])
        seen.add(group_id)
    ordered.extend(group for group in groups if group.id not in seen)
    for index, group in enumerate(ordered):
        group.sort_order = index
    await session.commit()
    return {"ok": True, "ids": [group.id for group in ordered]}


@router.get("/channels")
async def list_channels(
    q: str | None = None,
    group_id: int | None = None,
    ungrouped: bool = False,
    limit: int = Query(default=2000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict:
    channels = (
        await session.execute(
            select(LiveChannel)
            .options(
                selectinload(LiveChannel.sources),
                selectinload(LiveChannel.logo),
                selectinload(LiveChannel.group),
            )
            .order_by(LiveChannel.id)
        )
    ).scalars().all()
    needle = q.strip().casefold() if q and q.strip() else None

    def matches(channel: LiveChannel) -> bool:
        if ungrouped and channel.group_id is not None:
            return False
        if group_id is not None and channel.group_id != group_id:
            return False
        if needle and needle not in channel.name.casefold():
            return False
        return True

    filtered = [channel for channel in channels if matches(channel)]

    def sort_key(channel: LiveChannel):
        group = channel.group
        if group is None:
            return (1, 0, 0, channel.sort_order, channel.id)
        return (0, group.sort_order, group.id, channel.sort_order, channel.id)

    filtered.sort(key=sort_key)
    total = len(filtered)
    page = filtered[offset : offset + limit]
    return {
        "total": total,
        "items": [_channel_dict(channel) for channel in page],
    }


@router.post("/channels")
async def create_channel(
    payload: LiveChannelCreate,
    session: AsyncSession = Depends(get_session),
) -> dict:
    name = _clean_name(payload.name, "频道名称", 200)
    if payload.group_id is not None and await session.get(LiveGroup, payload.group_id) is None:
        raise HTTPException(status_code=404, detail="频道分组不存在")
    logo_selected = "logo_id" in payload.model_fields_set
    if logo_selected and payload.logo_id is not None and await session.get(Logo, payload.logo_id) is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    await _ensure_channel_name(session, name, payload.group_id)
    channel = LiveChannel(
        name=name,
        group_id=payload.group_id,
        logo_id=payload.logo_id,
        sort_order=(
            payload.sort_order
            if payload.sort_order is not None
            else await _next_channel_sort_order(session, payload.group_id)
        ),
        enabled=payload.enabled,
    )
    session.add(channel)
    await session.flush()
    await recompute_live_status(session)
    await session.commit()
    channel = await _load_channel(session, channel.id)
    assert channel is not None
    return {"item": _channel_dict(channel)}


@router.patch("/channels/{channel_id}")
async def patch_channel(
    channel_id: int,
    payload: LiveChannelPatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    channel = await _load_channel(session, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="频道不存在")

    target_group_id = channel.group_id
    if "group_id" in payload.model_fields_set:
        target_group_id = payload.group_id
        if target_group_id is not None and await session.get(LiveGroup, target_group_id) is None:
            raise HTTPException(status_code=404, detail="频道分组不存在")
    target_name = _clean_name(payload.name, "频道名称", 200) if payload.name is not None else channel.name
    if target_name != channel.name or target_group_id != channel.group_id:
        await _ensure_channel_name(session, target_name, target_group_id, exclude_id=channel.id)

    if payload.name is not None:
        channel.name = target_name
    if "group_id" in payload.model_fields_set:
        group_changed = target_group_id != channel.group_id
        channel.group_id = target_group_id
        if group_changed and payload.sort_order is None:
            channel.sort_order = await _next_channel_sort_order(session, target_group_id)
    if "logo_id" in payload.model_fields_set:
        if payload.logo_id is not None and await session.get(Logo, payload.logo_id) is None:
            raise HTTPException(status_code=404, detail="台标不存在")
        channel.logo_id = payload.logo_id
    if payload.sort_order is not None:
        channel.sort_order = payload.sort_order
    if payload.enabled is not None:
        channel.enabled = payload.enabled
    await recompute_live_status(session)
    await session.commit()
    channel = await _load_channel(session, channel.id)
    assert channel is not None
    return {"item": _channel_dict(channel)}


@router.delete("/channels")
async def delete_all_channels(
    include_groups: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
) -> dict:
    channel_count = int(
        (await session.execute(select(func.count(LiveChannel.id)))).scalar_one()
    )
    source_count = int(
        (await session.execute(select(func.count(LiveSource.id)))).scalar_one()
    )
    group_count = int(
        (await session.execute(select(func.count(LiveGroup.id)))).scalar_one()
    )
    if source_count:
        await session.execute(delete(LiveSource))
    if channel_count:
        await session.execute(delete(LiveChannel))
    if include_groups and group_count:
        await session.execute(delete(LiveGroup))
    await session.flush()
    await recompute_live_status(session)
    await session.commit()
    return {
        "ok": True,
        "deleted_channels": channel_count,
        "deleted_sources": source_count,
        "deleted_groups": group_count if include_groups else 0,
    }


@router.delete("/channels/{channel_id}")
async def delete_channel(
    channel_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    channel = await _load_channel(session, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="频道不存在")
    await session.delete(channel)
    await session.flush()
    await recompute_live_status(session)
    await session.commit()
    return {"ok": True}


@router.post("/channels/reorder")
async def reorder_channels(
    payload: LiveChannelReorder,
    session: AsyncSession = Depends(get_session),
) -> dict:
    if payload.group_id is not None and await session.get(LiveGroup, payload.group_id) is None:
        raise HTTPException(status_code=404, detail="频道分组不存在")
    statement = select(LiveChannel).options(selectinload(LiveChannel.group)).where(
        LiveChannel.group_id.is_(None)
        if payload.group_id is None
        else LiveChannel.group_id == payload.group_id
    )
    channels = (
        await session.execute(statement.order_by(LiveChannel.sort_order, LiveChannel.id))
    ).scalars().all()
    by_id = {channel.id: channel for channel in channels}
    if any(channel_id not in by_id for channel_id in payload.ids):
        raise HTTPException(status_code=400, detail="排序列表包含不属于该分组的频道")
    ordered: list[LiveChannel] = []
    seen: set[int] = set()
    for channel_id in payload.ids:
        if channel_id in seen:
            continue
        ordered.append(by_id[channel_id])
        seen.add(channel_id)
    ordered.extend(channel for channel in channels if channel.id not in seen)
    for index, channel in enumerate(ordered):
        channel.sort_order = index
    await session.commit()
    return {"ok": True, "ids": [channel.id for channel in ordered]}


@router.post("/probe")
async def probe_url(
    payload: LiveProbeRequest,
    session: AsyncSession = Depends(get_session),
) -> dict:
    url = _validate_url(payload.url)
    try:
        result = await probe_live_url(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"检测失败：{exc}") from exc
    return {"probe": _probe_dict(result)}


@router.post("/import")
async def import_live_sources(
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    default_group: str = Form(default=""),
    session: AsyncSession = Depends(get_session),
) -> dict:
    clean_group = _clean_import_group(default_group)
    content = await _read_import_content(file, text)
    try:
        return await import_playlist(
            session, content, default_group=clean_group
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/import/stream")
async def import_live_sources_stream(
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    default_group: str = Form(default=""),
) -> StreamingResponse:
    clean_group = _clean_import_group(default_group)
    content = await _read_import_content(file, text)
    try:
        plan = prepare_import(content, default_group=clean_group)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def event_stream():
        async with SessionLocal() as stream_session:
            try:
                async for event in iter_import_events(stream_session, plan):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            except Exception as exc:  # noqa: BLE001 - surface stream failures in-band
                await stream_session.rollback()
                yield json.dumps(
                    {"type": "error", "message": f"导入失败：{exc}"},
                    ensure_ascii=False,
                ) + "\n"

    return StreamingResponse(
        event_stream(),
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/import/jobs", status_code=202)
async def create_import_job(
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    default_group: str = Form(default=""),
) -> dict:
    clean_group = _clean_import_group(default_group)
    content = await _read_import_content(file, text)
    try:
        plan = prepare_import(content, default_group=clean_group)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        job = await start_import_job(plan)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"id": job.id, "status": job.status}


@router.get("/import/jobs/{job_id}")
async def read_import_job(
    job_id: str,
    after: int = Query(default=0, ge=0),
) -> dict:
    job = get_import_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="导入任务不存在或已过期")
    return job_snapshot(job, after=after)


@router.post("/sources")
async def create_source(
    payload: LiveSourceCreate,
    session: AsyncSession = Depends(get_session),
) -> dict:
    url = _validate_url(payload.url)
    channel = await _load_channel(session, payload.channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="频道不存在")
    logo_selected = "logo_id" in payload.model_fields_set
    if logo_selected and payload.logo_id is not None and await session.get(Logo, payload.logo_id) is None:
        raise HTTPException(status_code=404, detail="台标不存在")
    duplicate = (
        await session.execute(
            select(LiveSource.id).where(
                LiveSource.channel_id == channel.id, LiveSource.url == url
            )
        )
    ).first()
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="该频道已存在相同的直播源地址")

    try:
        result = await probe_live_url(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"直播源检测失败：{exc}") from exc
    if not result.ok:
        message = result.error or "直播源不可用"
        raise HTTPException(status_code=422, detail=f"直播源不可用：{message}")

    source = LiveSource(
        channel_id=channel.id,
        label=(payload.label or "").strip(),
        url=url,
        sort_order=(
            payload.sort_order
            if payload.sort_order is not None
            else await _next_source_sort_order(session, channel.id)
        ),
        enabled=payload.enabled,
    )
    apply_probe_result(source, result)
    session.add(source)
    if logo_selected:
        channel.logo_id = payload.logo_id
    await session.flush()
    await recompute_live_status(session)
    await session.commit()
    await session.refresh(source)
    return {"item": _source_dict(source), "probe": _probe_dict(result)}


@router.patch("/sources/{source_id}")
async def patch_source(
    source_id: int,
    payload: LiveSourcePatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    source = await session.get(LiveSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="直播源不存在")
    if payload.label is not None:
        source.label = payload.label.strip()
    if payload.enabled is not None:
        source.enabled = payload.enabled
    if payload.sort_order is not None:
        source.sort_order = payload.sort_order
    if payload.url is not None:
        url = _validate_url(payload.url)
        if url != source.url:
            duplicate = (
                await session.execute(
                    select(LiveSource.id).where(
                        LiveSource.channel_id == source.channel_id,
                        LiveSource.url == url,
                        LiveSource.id != source.id,
                    )
                )
            ).first()
            if duplicate is not None:
                raise HTTPException(status_code=409, detail="该频道已存在相同的直播源地址")
            try:
                result = await probe_live_url(url)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(status_code=502, detail=f"直播源检测失败：{exc}") from exc
            if not result.ok:
                message = result.error or "直播源不可用"
                raise HTTPException(status_code=422, detail=f"直播源不可用：{message}")
            source.url = url
            apply_probe_result(source, result)
    await recompute_live_status(session)
    await session.commit()
    await session.refresh(source)
    return {"item": _source_dict(source)}


@router.delete("/sources/{source_id}")
async def delete_source(
    source_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    source = await session.get(LiveSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="直播源不存在")
    await session.delete(source)
    await session.flush()
    await recompute_live_status(session)
    await session.commit()
    return {"ok": True}


@router.post("/sources/{source_id}/check")
async def check_one_source(
    source_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    source = await session.get(LiveSource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="直播源不存在")
    try:
        result = await check_source(session, source)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"直播源检测失败：{exc}") from exc
    await session.refresh(source)
    return {"item": _source_dict(source), "probe": _probe_dict(result)}


@router.post("/check")
async def check_all_live_sources(session: AsyncSession = Depends(get_session)) -> dict:
    task_id, reused = await task_manager.enqueue_live_check("manual")
    task = await session.get(Task, task_id)
    return {"item": task_dict(task), "reused": reused}


def _public_headers(max_age: int = 30) -> dict[str, str]:
    return {
        "Cache-Control": f"public, max-age={max_age}",
        "Access-Control-Allow-Origin": "*",
    }


@public_router.get("/api/live/txt")
@public_router.get("/api/live/playlist.txt")
async def public_live_txt(
    only_alive: bool = True,
    grouped: bool = True,
    group_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> PlainTextResponse:
    if not await live_distribution_enabled(session):
        raise HTTPException(status_code=404, detail="直播分发未启用")
    text = await build_txt(
        session, only_alive=only_alive, grouped=grouped, group_id=group_id
    )
    return PlainTextResponse(
        text,
        media_type="text/plain; charset=utf-8",
        headers=_public_headers(),
    )


@public_router.get("/api/live/m3u")
@public_router.get("/api/live/playlist.m3u")
async def public_live_m3u(
    request: Request,
    only_alive: bool = True,
    group_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> Response:
    if not await live_distribution_enabled(session):
        raise HTTPException(status_code=404, detail="直播分发未启用")
    text = await build_m3u(
        session,
        base_url=str(request.base_url),
        only_alive=only_alive,
        group_id=group_id,
    )
    return Response(
        content=text,
        media_type="audio/x-mpegurl; charset=utf-8",
        headers=_public_headers(),
    )
