from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..database import SessionLocal
from ..models import Source, Task, TaskLog
from .collection import CollectionService, TaskLogger, collection_service, utcnow
from .iptv_collection import IPTV_PROVIDER, IPTV_TASK_TITLE, IPTV_TASK_TYPE, iptv_collection_enabled


class TaskManager:
    def __init__(self, collection: CollectionService) -> None:
        self.collection = collection
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._stopping = False
        self._enqueue_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._stopping = False
            self._worker = asyncio.create_task(self._worker_loop(), name="epgtool-worker")

    async def stop(self) -> None:
        self._stopping = True
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None

    async def reset_stale_tasks(self) -> None:
        async with SessionLocal() as session:
            tasks = (
                await session.execute(
                    select(Task).where(Task.status.in_(["queued", "running"]))
                )
            ).scalars().all()
            now = utcnow()
            for task in tasks:
                was_running = task.status == "running"
                task.status = "failed" if was_running else "skipped"
                task.error = "服务重启，任务中断" if was_running else "服务重启，任务未执行"
                task.finished_at = now
                session.add(
                    TaskLog(
                        task_id=task.id,
                        ts=now,
                        level="error" if was_running else "warn",
                        stage="system",
                        message=task.error,
                    )
                )
            if tasks:
                await session.commit()

    async def enqueue_source(self, source_id: int, trigger: str = "manual") -> tuple[int, bool]:
        async with self._enqueue_lock:
            async with SessionLocal() as session:
                source = await session.get(Source, source_id, with_for_update=True)
                if source is None:
                    raise ValueError("节目源不存在")
                is_iptv = source.provider == IPTV_PROVIDER
                if is_iptv and not await iptv_collection_enabled(session):
                    raise ValueError("IPTV 采集已在系统设置中关闭")
                if not source.enabled:
                    raise ValueError("该节目源已关闭采集")
                collect_type = IPTV_TASK_TYPE if is_iptv else "collect"
                active_types = (IPTV_TASK_TYPE, "collect") if is_iptv else ("collect",)
                active = (
                    await session.execute(
                        select(Task).where(
                            Task.type.in_(active_types),
                            Task.source_id == source_id,
                            Task.status.in_(["queued", "running"]),
                        )
                    )
                ).scalars().first()
                now = utcnow()
                if active is not None:
                    if trigger == "schedule":
                        source.next_run_at = now + timedelta(minutes=max(1, source.interval_minutes))
                        await session.commit()
                    return active.id, True
                task = Task(
                    type=collect_type,
                    source_id=source.id,
                    source_name=IPTV_TASK_TITLE if is_iptv else source.name,
                    trigger=trigger,
                    status="queued",
                )
                if trigger == "schedule":
                    source.next_run_at = now + timedelta(minutes=max(1, source.interval_minutes))
                session.add(task)
                await session.commit()
                task_id = task.id
            await self.queue.put(task_id)
            return task_id, False

    async def enqueue_all(self, trigger: str = "manual") -> tuple[int, bool]:
        async with self._enqueue_lock:
            async with SessionLocal() as session:
                active = (
                    await session.execute(
                        select(Task).where(
                            Task.type == "all",
                            Task.status.in_(["queued", "running"]),
                        )
                    )
                ).scalars().first()
                if active is not None:
                    return active.id, True
                task = Task(
                    type="all",
                    source_id=None,
                    source_name="全部启用节目源",
                    trigger=trigger,
                    status="queued",
                )
                session.add(task)
                await session.commit()
                task_id = task.id
            await self.queue.put(task_id)
            return task_id, False

    async def enqueue_cleanup(self, trigger: str = "manual") -> tuple[int, bool]:
        async with self._enqueue_lock:
            async with SessionLocal() as session:
                active = (
                    await session.execute(
                        select(Task).where(
                            Task.type == "cleanup",
                            Task.status.in_(["queued", "running"]),
                        )
                    )
                ).scalars().first()
                if active is not None:
                    return active.id, True
                task = Task(
                    type="cleanup",
                    source_id=None,
                    source_name="系统清理",
                    trigger=trigger,
                    status="queued",
                )
                session.add(task)
                await session.commit()
                task_id = task.id
            await self.queue.put(task_id)
            return task_id, False

    async def enqueue_live_check(self, trigger: str = "manual") -> tuple[int, bool]:
        async with self._enqueue_lock:
            async with SessionLocal() as session:
                active = (
                    await session.execute(
                        select(Task).where(
                            Task.type == "live_check",
                            Task.status.in_(["queued", "running"]),
                        )
                    )
                ).scalars().first()
                if active is not None:
                    return active.id, True
                task = Task(
                    type="live_check",
                    source_id=None,
                    source_name="直播源存活检测",
                    trigger=trigger,
                    status="queued",
                )
                session.add(task)
                await session.commit()
                task_id = task.id
            await self.queue.put(task_id)
            return task_id, False

    async def _worker_loop(self) -> None:
        while not self._stopping:
            try:
                task_id = await self.queue.get()
            except asyncio.CancelledError:
                raise
            try:
                await self._process(task_id)
            except Exception:
                # A task-level failure must never poison the worker loop.
                pass
            finally:
                self.queue.task_done()

    async def _process(self, task_id: int) -> None:
        async with SessionLocal() as session:
            task = await session.get(Task, task_id)
            if task is None or task.status != "queued":
                return
            is_iptv = task.type == IPTV_TASK_TYPE or (task.type == "collect" and task.source_name == IPTV_TASK_TITLE)
            if is_iptv and not await iptv_collection_enabled(session):
                task.status = "skipped"
                task.error = "IPTV 采集已关闭，任务未执行"
                task.finished_at = utcnow()
                session.add(TaskLog(task_id=task.id, ts=task.finished_at, level="warn", stage="system", message=task.error))
                await session.commit()
                return
            task.status = "running"
            task.started_at = utcnow()
            task.finished_at = None
            task.error = None
            await session.commit()
            task_type = task.type
            source_id = task.source_id
            source_name = task.source_name

        logger = TaskLogger(task_id)
        status = "success"
        error: str | None = None
        stats: dict = {}

        try:
            if task_type in ("collect", IPTV_TASK_TYPE):
                if source_id is None:
                    raise ValueError("采集任务缺少节目源")
                await logger.log("system", f"执行任务 #{task_id} · {source_name}", "info")
                stats = await self.collection.run_source(task_id, source_id, logger)
                if not stats.get("iptv_catalogue") and stats.get("programs", 0) == 0:
                    if stats.get("errors", 0) > 0:
                        status = "failed"
                        error = "上游请求异常且没有可用节目"
                    else:
                        await logger.log("task", "本次采集没有产生可写入的节目", "warn")
            elif task_type == "all":
                async with SessionLocal() as session:
                    sources = (
                        await session.execute(
                            select(Source).where(Source.enabled.is_(True), Source.provider != IPTV_PROVIDER).order_by(Source.id)
                        )
                    ).scalars().all()
                    source_ids = [(source.id, source.name) for source in sources]
                if not source_ids:
                    raise ValueError("没有启用的节目源")
                await logger.log(
                    "system",
                    f"批量采集 · {len(source_ids)} 个启用节目源",
                    "info",
                )
                aggregate = {
                    "raw": 0,
                    "channels": 0,
                    "inserted": 0,
                    "updated": 0,
                    "duplicates": 0,
                    "filtered": 0,
                    "errors": 0,
                    "programs": 0,
                    "sources": len(source_ids),
                }
                successes = 0
                failures = 0
                for current_source_id, current_name in source_ids:
                    try:
                        source_stats = await self.collection.run_source(
                            task_id, current_source_id, logger
                        )
                        for key in (
                            "raw",
                            "channels",
                            "inserted",
                            "updated",
                            "duplicates",
                            "filtered",
                            "errors",
                            "programs",
                        ):
                            aggregate[key] = int(aggregate.get(key, 0)) + int(
                                source_stats.get(key, 0)
                            )
                        if source_stats.get("programs", 0) > 0 or source_stats.get("iptv_catalogue", 0) > 0:
                            successes += 1
                        else:
                            failures += 1
                    except Exception as exc:
                        failures += 1
                        aggregate["errors"] = int(aggregate.get("errors", 0)) + 1
                        await self._mark_source_failed(current_source_id, str(exc))
                        await logger.log(
                            "task", f"「{current_name}」采集失败：{exc}", "error"
                        )
                stats = aggregate
                stats["source_successes"] = successes
                stats["source_failures"] = failures
                if successes == 0:
                    status = "failed"
                    error = "所有节目源均未采集到有效节目"
                await logger.log(
                    "task",
                    f"批量采集结束 · 成功节目源 {successes} · 失败节目源 {failures} · "
                    f"新增 {aggregate['inserted']} · 更新 {aggregate['updated']}",
                    "success" if successes else "error",
                )
            elif task_type == "cleanup":
                await logger.log("system", "开始清理超过保留窗口的节目", "info")
                deleted = await self.collection.cleanup()
                stats = {"deleted": deleted}
                await logger.log(
                    "cleanup",
                    f"清理完成 · 删除 {deleted} 条过期/超窗节目",
                    "success",
                )
            elif task_type == "live_check":
                await logger.log("system", "开始检测所有启用的直播线路", "info")
                from .live_health import check_all_sources

                stats = await check_all_sources(logger)
            else:
                raise ValueError(f"未知任务类型：{task_type}")
        except Exception as exc:
            status = "failed"
            error = str(exc)
            await logger.log("system", f"任务失败：{error}", "error")
            if source_id is not None:
                await self._mark_source_failed(source_id, error)

        async with SessionLocal() as session:
            task = await session.get(Task, task_id)
            if task is not None:
                task.status = status
                task.stats = stats
                task.error = error
                task.finished_at = utcnow()
                await session.commit()

    async def _mark_source_failed(self, source_id: int, error: str) -> None:
        async with SessionLocal() as session:
            source = await session.get(Source, source_id)
            if source is not None:
                source.last_run_at = utcnow()
                source.last_status = "failed"
                source.last_error = error[:2000]
                await session.commit()


task_manager = TaskManager(collection_service)
