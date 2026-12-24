from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..deps import require_user
from ..models import IptvLiveGroup, LiveGroup, Setting, Source, Task
from ..serializers import iso, task_dict
from ..services.iptv_collection import (
    IPTV_PROVIDER, IPTV_SOURCE_KEY, SNAPSHOT_KEY, IptvOptions, IptvSettingsWrite,
    configured, credentials, is_legacy_supplement, seal, sync_live,
)
from ..services.tasks import task_manager


router = APIRouter(prefix="/api/iptv", tags=["IPTV 采集"], dependencies=[Depends(require_user)])


async def _source(session: AsyncSession, lock: bool = False) -> Source | None:
    query = select(Source).where(Source.key == IPTV_SOURCE_KEY)
    return await session.scalar(query.with_for_update() if lock else query)


@router.get("")
async def read_configuration(session: AsyncSession = Depends(get_session)) -> dict:
    source = await _source(session)
    config = source.config if source else {}
    unreadable = False
    try:
        values = credentials(config)
    except ValueError:
        values = {}
        unreadable = True
    task = await session.scalar(select(Task).where(Task.source_id == source.id).order_by(Task.id.desc()).limit(1)) if source else None
    snapshot = await session.get(Setting, SNAPSHOT_KEY)
    status = snapshot.value if snapshot else {}
    return {
        "options": IptvOptions.model_validate(config.get("options", {})).model_dump(),
        "account": values.get("account", ""), "mac": values.get("mac", ""),
        "password_configured": bool(values.get("password")), "proxy_token_configured": bool(values.get("proxy_token")),
        "configured": configured(values), "credentials_unreadable": unreadable,
        "next_run_at": iso(source.next_run_at) if source else None,
        "last_run_at": iso(source.last_run_at) if source else None,
        "catalogue": {"channels": status.get("channels", 0), **status.get("counts", {})},
        "task": task_dict(task) if task else None,
    }


@router.put("")
async def save_configuration(body: dict, session: AsyncSession = Depends(get_session)) -> dict:
    try:
        payload = IptvSettingsWrite.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False)[0]["msg"]) from None
    source = await _source(session, lock=True)
    options = IptvOptions.model_validate(payload.model_dump())
    old_config = source.config if source else {}
    previous_next = source.next_run_at if source else None
    previous_interval = source.interval_minutes if source else None
    try:
        previous = credentials(old_config)
    except ValueError:
        previous = {}
    values = {
        "account": payload.account, "mac": payload.mac,
        "password": payload.password if payload.password is not None else previous.get("password", ""),
        "proxy_token": payload.proxy_token if payload.proxy_token is not None else previous.get("proxy_token", ""),
    }
    ready = configured(values)
    if options.schedule_enabled and not ready:
        raise HTTPException(status_code=422, detail="开启定时采集前请填写业务账号、密码和机顶盒 MAC")
    for enabled, merge, name in ((options.multicast_enabled, options.multicast_merge, options.multicast_group),
                                 (options.rtsp_enabled, options.rtsp_merge, options.rtsp_group)):
        if enabled and not merge:
            group_id = await session.scalar(select(LiveGroup.id).where(LiveGroup.name == name))
            if group_id and await session.get(IptvLiveGroup, group_id) is None:
                raise HTTPException(status_code=409, detail=f"分组「{name}」已被使用，请选择新的独立组名")
    if source is None:
        source = Source(key=IPTV_SOURCE_KEY, name="广东电信 IPTV 采集", kind="iptv", provider=IPTV_PROVIDER,
                        description="广东电信 IPTV 专网频道及节目单", is_builtin=True, merge_priority=200)
        session.add(source)
    source.config = {"options": options.model_dump(), "sealed": seal(values), "revision": uuid4().hex}
    source.enabled = ready
    source.schedule_enabled = options.schedule_enabled
    source.interval_minutes = options.interval_hours * 60
    if ready and options.schedule_enabled:
        source.next_run_at = previous_next if previous_next and previous_interval == source.interval_minutes else (
            datetime.now(timezone.utc) + timedelta(hours=options.interval_hours)
        )
    else:
        source.next_run_at = None
    await session.flush()
    snapshot = await session.get(Setting, SNAPSHOT_KEY)
    if snapshot:
        lines = [line for line in snapshot.value.get("lines", []) if not is_legacy_supplement(line)]
        await sync_live(session, options, values.get("proxy_token", ""), lines, source.id)
    await session.commit()
    return await read_configuration(session)


class EpgSwitch(BaseModel):
    enabled: bool


@router.patch("/epg")
async def update_epg_switch(payload: EpgSwitch, session: AsyncSession = Depends(get_session)) -> dict:
    source = await _source(session, lock=True)
    if source is None:
        raise HTTPException(status_code=422, detail="请先保存 IPTV 采集配置")
    config = dict(source.config)
    config["options"] = {**config.get("options", {}), "include_epg": payload.enabled}
    config["revision"] = uuid4().hex
    source.config = config
    await session.commit()
    return await read_configuration(session)


@router.post("/run", status_code=202)
async def run_now(session: AsyncSession = Depends(get_session)) -> dict:
    source = await _source(session)
    if source is None or not source.enabled:
        raise HTTPException(status_code=422, detail="请先保存完整的 IPTV 鉴权配置")
    try:
        task_id, reused = await task_manager.enqueue_source(source.id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    task = await session.get(Task, task_id)
    return {"item": task_dict(task), "reused": reused}
