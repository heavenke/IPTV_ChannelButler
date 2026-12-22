from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from ..database import SessionLocal
from ..models import Setting, Source, User
from .collection import utcnow
from .tasks import TaskManager


class Scheduler:
    def __init__(self, tasks: TaskManager) -> None:
        self.tasks = tasks
        self._loop_task: asyncio.Task | None = None
        self._stop_requested = asyncio.Event()

    async def start(self) -> None:
        if self._loop_task is None or self._loop_task.done():
            self._stop_requested.clear()
            self._loop_task = asyncio.create_task(self._loop(), name="epgtool-scheduler")

    async def stop(self) -> None:
        self._stop_requested.set()
        if self._loop_task is not None:
            await self._loop_task
            self._loop_task = None

    async def _wait(self, seconds: int) -> bool:
        try:
            await asyncio.wait_for(self._stop_requested.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def _loop(self) -> None:
        if await self._wait(5):
            return
        while not self._stop_requested.is_set():
            try:
                await self.tick()
            except Exception:
                # Scheduling must remain resilient even if a transient DB error occurs.
                pass
            if await self._wait(20):
                return

    async def tick(self) -> None:
        now = utcnow()
        due_source_ids: list[int] = []
        cleanup_due = False
        scheduler_enabled = True
        live_check_due = False

        async with SessionLocal() as session:
            user_count = int((await session.execute(select(func.count(User.id)))).scalar_one())
            if user_count == 0:
                return

            scheduler_row = await session.get(Setting, "scheduler_enabled")
            scheduler_enabled = bool(scheduler_row.value) if scheduler_row else True

            cleanup_row = await session.get(Setting, "next_cleanup_at")
            next_cleanup: datetime | None = None
            if cleanup_row and cleanup_row.value:
                try:
                    next_cleanup = datetime.fromisoformat(str(cleanup_row.value))
                    if next_cleanup.tzinfo is None:
                        next_cleanup = next_cleanup.replace(tzinfo=timezone.utc)
                except ValueError:
                    next_cleanup = None
            if next_cleanup is None or next_cleanup <= now:
                cleanup_due = True
                value = (now + timedelta(hours=6)).isoformat()
                if cleanup_row is None:
                    session.add(Setting(key="next_cleanup_at", value=value))
                else:
                    cleanup_row.value = value
                await session.commit()

            if scheduler_enabled:
                sources = (
                    await session.execute(
                        select(Source).where(
                            Source.enabled.is_(True),
                            Source.schedule_enabled.is_(True),
                        )
                    )
                ).scalars().all()
                for source in sources:
                    if source.next_run_at is None:
                        source.next_run_at = now + timedelta(
                            minutes=max(1, source.interval_minutes)
                        )
                        await session.commit()
                        continue
                    if source.next_run_at <= now:
                        due_source_ids.append(source.id)

            live_enabled_row = await session.get(Setting, "live_check_enabled")
            live_enabled = bool(live_enabled_row.value) if live_enabled_row else True
            if live_enabled:
                interval_row = await session.get(Setting, "live_check_interval_hours")
                interval_hours = max(1, int(interval_row.value)) if interval_row else 6
                next_row = await session.get(Setting, "next_live_check_at")
                next_check: datetime | None = None
                if next_row and next_row.value:
                    try:
                        next_check = datetime.fromisoformat(str(next_row.value))
                        if next_check.tzinfo is None:
                            next_check = next_check.replace(tzinfo=timezone.utc)
                    except ValueError:
                        next_check = None
                if next_check is None:
                    value = (now + timedelta(hours=interval_hours)).isoformat()
                    if next_row is None:
                        session.add(Setting(key="next_live_check_at", value=value))
                    else:
                        next_row.value = value
                    await session.commit()
                elif next_check <= now:
                    live_check_due = True
                    value = (now + timedelta(hours=interval_hours)).isoformat()
                    if next_row is None:
                        session.add(Setting(key="next_live_check_at", value=value))
                    else:
                        next_row.value = value
                    await session.commit()

        if cleanup_due:
            await self.tasks.enqueue_cleanup("schedule")
        if live_check_due:
            try:
                await self.tasks.enqueue_live_check("schedule")
            except Exception:
                pass
        if scheduler_enabled:
            for source_id in due_source_ids:
                try:
                    await self.tasks.enqueue_source(source_id, "schedule")
                except ValueError:
                    continue


scheduler: Scheduler | None = None
