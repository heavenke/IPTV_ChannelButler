from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..deps import require_user
from ..models import Setting
from ..schemas import SettingsPatch
from ..serializers import iso
from ..services.iptv_collection import IPTV_ENABLED_SETTING, iptv_collection_enabled
from ..services.tasks import task_manager


router = APIRouter(
    prefix="/api",
    tags=["settings"],
    dependencies=[Depends(require_user)],
)


async def _values(session: AsyncSession) -> dict:
    keys = [
        "scheduler_enabled",
        "retention_days",
        "collect_days",
        "last_cleanup_at",
        "next_cleanup_at",
        "live_check_enabled",
        "live_check_interval_hours",
        "next_live_check_at",
        "last_live_check_at",
        "last_live_check_stats",
        "live_plain_enabled",
    ]
    result: dict = {}
    for key in keys:
        row = await session.get(Setting, key)
        result[key] = row.value if row else None
    result[IPTV_ENABLED_SETTING] = await iptv_collection_enabled(session)
    return result


def _setting_dict(values: dict) -> dict:
    def parse_dt(value):
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return iso(parsed)
        except ValueError:
            return None

    return {
        IPTV_ENABLED_SETTING: bool(values.get(IPTV_ENABLED_SETTING)),
        "scheduler_enabled": bool(values.get("scheduler_enabled", True)),
        "retention_days": int(values.get("retention_days") or 7),
        "collect_days": int(values.get("collect_days") or 7),
        "last_cleanup_at": parse_dt(values.get("last_cleanup_at")),
        "next_cleanup_at": parse_dt(values.get("next_cleanup_at")),
        "live_check_enabled": bool(values.get("live_check_enabled", True)),
        "live_check_interval_hours": max(1, int(values.get("live_check_interval_hours") or 6)),
        "next_live_check_at": parse_dt(values.get("next_live_check_at")),
        "last_live_check_at": parse_dt(values.get("last_live_check_at")),
        "last_live_check_stats": values.get("last_live_check_stats") or {},
        "live_plain_enabled": values["live_plain_enabled"] is None or bool(values["live_plain_enabled"]),
    }


@router.get("/settings")
async def get_settings(session: AsyncSession = Depends(get_session)) -> dict:
    return _setting_dict(await _values(session))


@router.patch("/settings")
async def update_settings(
    payload: SettingsPatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    values = await _values(session)
    old_live_enabled = bool(values.get("live_check_enabled", True))
    old_live_interval = max(1, int(values.get("live_check_interval_hours") or 6))
    new_live_enabled = (
        payload.live_check_enabled
        if payload.live_check_enabled is not None
        else old_live_enabled
    )
    new_live_interval = (
        payload.live_check_interval_hours
        if payload.live_check_interval_hours is not None
        else old_live_interval
    )
    if payload.scheduler_enabled is not None:
        values["scheduler_enabled"] = payload.scheduler_enabled
    if payload.retention_days is not None:
        values["retention_days"] = payload.retention_days
        values["next_cleanup_at"] = (
            datetime.now(timezone.utc) + timedelta(minutes=1)
        ).isoformat()
    if payload.collect_days is not None:
        values["collect_days"] = payload.collect_days
    if payload.live_check_enabled is not None or payload.live_check_interval_hours is not None:
        values["live_check_enabled"] = new_live_enabled
        values["live_check_interval_hours"] = new_live_interval
        if not new_live_enabled:
            values["next_live_check_at"] = None
        elif (
            not old_live_enabled
            or payload.live_check_interval_hours is not None
            or not values.get("next_live_check_at")
        ):
            values["next_live_check_at"] = (
                datetime.now(timezone.utc) + timedelta(hours=new_live_interval)
            ).isoformat()
    if payload.live_plain_enabled is not None:
        values["live_plain_enabled"] = payload.live_plain_enabled
    if payload.iptv_collection_enabled is not None:
        values[IPTV_ENABLED_SETTING] = payload.iptv_collection_enabled
    else:
        values.pop(IPTV_ENABLED_SETTING, None)
    for key, value in values.items():
        row = await session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=value))
        else:
            row.value = value
    await session.commit()
    # Reload so dates/booleans are normalized consistently.
    return _setting_dict(await _values(session))


@router.post("/maintenance/cleanup")
async def run_cleanup(session: AsyncSession = Depends(get_session)) -> dict:
    from ..models import Task
    from ..serializers import task_dict

    task_id, reused = await task_manager.enqueue_cleanup("manual")
    task = await session.get(Task, task_id)
    return {"item": task_dict(task), "reused": reused}
