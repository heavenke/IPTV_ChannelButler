from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from sqlalchemy import select
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..database import SessionLocal
from ..models import Task
from .live_import_jobs import active_job
from .tasks import task_manager


OPERATIONS = {
    ("POST", "/api/system/database"),
    ("POST", "/api/system/backup/import"),
}


class MaintenanceGate:
    def __init__(self) -> None:
        self.active = False
        self.writers = 0
        self.revision = 0

    @asynccontextmanager
    async def exclusive(self, request: Request) -> AsyncIterator[None]:
        if self.active or self.writers or request.state.site_revision != self.revision:
            raise HTTPException(409, "站点正在处理写入，请稍后重试。")
        self.active = True
        scheduler = request.app.state.scheduler
        worker_paused = False
        try:
            await scheduler.stop()
            async with SessionLocal() as session:
                busy = await session.scalar(
                    select(Task.id).where(Task.status.in_(["queued", "running"])).limit(1)
                )
            if busy is not None or active_job() is not None:
                raise HTTPException(409, "请等待采集、检测或导入任务完成后重试。")
            await task_manager.stop()
            worker_paused = True
            yield
        finally:
            try:
                if worker_paused:
                    await task_manager.start()
                await scheduler.start()
            finally:
                self.active = False


maintenance = MaintenanceGate()


class MaintenanceMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], scope["path"]
        if maintenance.active and path.startswith("/api/") and path != "/api/health":
            response = JSONResponse(
                {"detail": "系统正在处理数据库或备份，请稍后重试。"},
                status_code=503, headers={"Retry-After": "5"},
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})["site_revision"] = maintenance.revision
        writing = method in {"POST", "PUT", "PATCH", "DELETE"} and (method, path) not in OPERATIONS
        if writing:
            maintenance.writers += 1
        try:
            await self.app(scope, receive, send)
        finally:
            if writing:
                maintenance.writers -= 1
