from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .models import Source, Task, TaskLog
from .services.iptv_collection import IPTV_TASK_TITLE, IPTV_TASK_TYPE


LOCAL_TZ = ZoneInfo("Asia/Shanghai")

def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    value = as_utc(value)
    return value.isoformat() if value else None


def local_iso(value: datetime | None) -> str | None:
    value = as_utc(value)
    return value.astimezone(LOCAL_TZ).isoformat() if value else None


def source_dict(source: Source, channel_count: int = 0, program_count: int = 0) -> dict:
    return {
        "id": source.id,
        "key": source.key,
        "name": source.name,
        "kind": source.kind,
        "provider": source.provider,
        "description": source.description,
        "enabled": source.enabled,
        "schedule_enabled": source.schedule_enabled,
        "interval_minutes": source.interval_minutes,
        "merge_priority": source.merge_priority,
        "config": {} if source.provider == "gdct_iptv" else (source.config or {}),
        "is_builtin": source.is_builtin,
        "last_run_at": iso(source.last_run_at),
        "last_status": source.last_status,
        "last_error": source.last_error,
        "next_run_at": iso(source.next_run_at),
        "created_at": iso(source.created_at),
        "updated_at": iso(source.updated_at),
        "channel_count": channel_count,
        "program_count": program_count,
    }


def task_dict(task: Task) -> dict:
    is_iptv = task.type == IPTV_TASK_TYPE or (task.type == "collect" and task.source_name == IPTV_TASK_TITLE)
    return {
        "id": task.id,
        "type": IPTV_TASK_TYPE if is_iptv else task.type,
        "source_id": task.source_id,
        "source_name": task.source_name,
        "trigger": task.trigger,
        "status": task.status,
        "stats": task.stats or {},
        "error": task.error,
        "created_at": iso(task.created_at),
        "started_at": iso(task.started_at),
        "finished_at": iso(task.finished_at),
    }


def task_log_dict(log: TaskLog) -> dict:
    return {
        "id": log.id,
        "task_id": log.task_id,
        "ts": iso(log.ts),
        "level": log.level,
        "stage": log.stage,
        "message": log.message,
    }
