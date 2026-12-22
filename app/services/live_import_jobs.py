from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field

from ..database import SessionLocal
from .live_import import ImportPlan, iter_import_events


JOB_TTL_SECONDS = 3600
MAX_FINISHED_JOBS = 20


@dataclass
class LiveImportJob:
    id: str
    plan: ImportPlan
    status: str = "running"
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    format: str = ""
    progress: int = 0
    total: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    task: asyncio.Task[None] | None = None


_jobs: dict[str, LiveImportJob] = {}


def _prune_jobs() -> None:
    now = time.time()
    for job_id, job in list(_jobs.items()):
        if job.status != "running" and now - job.updated_at > JOB_TTL_SECONDS:
            _jobs.pop(job_id, None)
    finished = sorted(
        (job for job in _jobs.values() if job.status != "running"),
        key=lambda job: job.created_at,
    )
    while len(_jobs) > MAX_FINISHED_JOBS and finished:
        old = finished.pop(0)
        _jobs.pop(old.id, None)


def active_job() -> LiveImportJob | None:
    _prune_jobs()
    return next((job for job in _jobs.values() if job.status == "running"), None)


def get_import_job(job_id: str) -> LiveImportJob | None:
    _prune_jobs()
    return _jobs.get(job_id)


async def start_import_job(plan: ImportPlan) -> LiveImportJob:
    running = active_job()
    if running is not None:
        raise RuntimeError("已有导入任务正在运行，请等待完成后再试")
    job = LiveImportJob(id=uuid.uuid4().hex, plan=plan)
    _jobs[job.id] = job
    job.task = asyncio.create_task(_run_import_job(job))
    return job


async def _run_import_job(job: LiveImportJob) -> None:
    try:
        async with SessionLocal() as session:
            try:
                async for event in iter_import_events(session, job.plan):
                    job.updated_at = time.time()
                    event_type = event.get("type")
                    if event_type == "start":
                        job.format = str(event.get("format") or "")
                        job.total = int(event.get("unique_entries") or 0)
                        job.events.append(event)
                    elif event_type == "line":
                        job.progress = int(event.get("progress") or 0)
                        job.total = int(event.get("total") or job.total)
                        job.events.append(event)
                    elif event_type == "done":
                        job.result = event.get("result")
                        job.status = "done"
                    elif event_type == "error":
                        job.error = str(event.get("message") or "导入失败")
                        job.status = "error"
                        job.events.append(event)
                    else:
                        job.events.append(event)
            except Exception as exc:  # noqa: BLE001 - surface the failure to the UI
                await session.rollback()
                job.error = f"导入失败：{exc}"
                job.status = "error"
                job.events.append({"type": "error", "message": job.error})
    except Exception as exc:  # noqa: BLE001 - keep the job inspectable
        job.error = f"导入失败：{exc}"
        job.status = "error"
        job.events.append({"type": "error", "message": job.error})
    finally:
        job.updated_at = time.time()
        job.task = None


def job_snapshot(job: LiveImportJob, *, after: int = 0) -> dict:
    total_events = len(job.events)
    start = max(0, min(after, total_events))
    return {
        "id": job.id,
        "status": job.status,
        "format": job.format,
        "progress": job.progress,
        "total": job.total,
        "events": job.events[start:],
        "next": total_events,
        "result": job.result if job.status == "done" else None,
        "error": job.error if job.status == "error" else None,
    }
