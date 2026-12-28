from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import SessionLocal, get_session
from ..deps import require_user
from ..models import Task, TaskLog
from ..schemas import RunRequest
from ..serializers import task_dict, task_log_dict
from ..services.iptv_collection import IPTV_TASK_TITLE, IPTV_TASK_TYPE
from ..services.tasks import task_manager


router = APIRouter(
    prefix="/api/tasks",
    tags=["tasks"],
    dependencies=[Depends(require_user)],
)


@router.get("")
async def list_tasks(
    status: str | None = None,
    type: str | None = None,
    limit: int = 60,
    session: AsyncSession = Depends(get_session),
) -> dict:
    query = select(Task).order_by(Task.id.desc()).limit(max(1, min(limit, 200)))
    if status:
        query = query.where(Task.status == status)
    if type == IPTV_TASK_TYPE:
        query = query.where(or_(Task.type == IPTV_TASK_TYPE, and_(Task.type == "collect", Task.source_name == IPTV_TASK_TITLE)))
    elif type == "collect":
        query = query.where(Task.type == "collect", Task.source_name != IPTV_TASK_TITLE)
    elif type:
        query = query.where(Task.type == type)
    tasks = (await session.execute(query)).scalars().all()
    return {"items": [task_dict(task) for task in tasks]}


@router.get("/{task_id}")
async def get_task(task_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"item": task_dict(task)}


@router.get("/{task_id}/logs")
async def get_task_logs(
    task_id: int,
    after_id: int = 0,
    limit: int = 5000,
    session: AsyncSession = Depends(get_session),
) -> dict:
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    logs = (
        await session.execute(
            select(TaskLog)
            .where(TaskLog.task_id == task_id, TaskLog.id > after_id)
            .order_by(TaskLog.id)
            .limit(max(1, min(limit, 20000)))
        )
    ).scalars().all()
    return {"items": [task_log_dict(log) for log in logs]}


@router.get("/{task_id}/stream")
async def stream_task_logs(task_id: int, request: Request):
    async def event_stream():
        last_id = 0
        heartbeat = 0
        while True:
            if await request.is_disconnected():
                return
            async with SessionLocal() as session:
                task = await session.get(Task, task_id)
                if task is None:
                    yield "event: error\ndata: 任务不存在\n\n"
                    return
                logs = (
                    await session.execute(
                        select(TaskLog)
                        .where(TaskLog.task_id == task_id, TaskLog.id > last_id)
                        .order_by(TaskLog.id)
                        .limit(500)
                    )
                ).scalars().all()
                for log in logs:
                    last_id = log.id
                    payload = json.dumps(task_log_dict(log), ensure_ascii=False)
                    yield f"id: {log.id}\nevent: log\ndata: {payload}\n\n"
                    heartbeat = 0
                status = task.status
            if status in {"success", "failed", "skipped"} and not logs:
                yield "event: end\ndata: done\n\n"
                return
            heartbeat += 1
            if heartbeat >= 20:
                yield ": keep-alive\n\n"
                heartbeat = 0
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/run")
async def run_task(
    payload: RunRequest,
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        if payload.source_id is None:
            task_id, reused = await task_manager.enqueue_all("manual")
        else:
            task_id, reused = await task_manager.enqueue_source(payload.source_id, "manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=500, detail="任务创建失败")
    return {"item": task_dict(task), "reused": reused}
