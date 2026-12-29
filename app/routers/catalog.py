from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..database import get_session
from ..deps import require_user
from ..collectors.base import is_placeholder_title
from ..models import (
    Channel,
    ChannelGroupMembership,
    ChannelSource,
    LiveChannel,
    LiveGroup,
    LiveSource,
    Logo,
    Program,
    Setting,
    Source,
    Task,
    TaskLog,
)
from ..program_titles import prefer_simplified_programs, select_preferred_current
from ..serializers import iso, local_iso, task_dict, task_log_dict
from ..services.seed import source_is_listed


router = APIRouter(
    prefix="/api",
    tags=["catalog"],
    dependencies=[Depends(require_user)],
)

LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def _today() -> date:
    return datetime.now(LOCAL_TZ).date()


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=LOCAL_TZ)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


async def _setting(session: AsyncSession, key: str, default):
    row = await session.get(Setting, key)
    return default if row is None else row.value


@router.get("/dashboard")
async def dashboard(session: AsyncSession = Depends(get_session)) -> dict:
    now = datetime.now(timezone.utc)
    today = _today()
    source_total = int((await session.execute(select(func.count(Source.id)).where(source_is_listed()))).scalar_one())
    source_enabled = int(
        (
            await session.execute(
                select(func.count(Source.id)).where(Source.enabled.is_(True))
            )
        ).scalar_one()
    )
    official_total = int(
        (
            await session.execute(
                select(func.count(Source.id)).where(Source.kind == "official", source_is_listed())
            )
        ).scalar_one()
    )
    channel_total = int(await session.scalar(
        select(func.count(Channel.id)).where(Channel.mappings.any() | Channel.programs.any())
    ) or 0)
    program_total = int((await session.execute(select(func.count(Program.id)))).scalar_one())
    live_group_total = int((await session.execute(select(func.count(LiveGroup.id)))).scalar_one())
    live_channel_total = int((await session.execute(select(func.count(LiveChannel.id)))).scalar_one())
    live_source_total = int((await session.execute(select(func.count(LiveSource.id)))).scalar_one())
    live_source_alive = int(
        (
            await session.execute(
                select(func.count(LiveSource.id)).where(
                    LiveSource.enabled.is_(True), LiveSource.is_alive.is_(True)
                )
            )
        ).scalar_one()
    )
    live_source_dead = int(
        (
            await session.execute(
                select(func.count(LiveSource.id)).where(
                    LiveSource.enabled.is_(True), LiveSource.is_alive.is_(False)
                )
            )
        ).scalar_one()
    )
    live_channel_disabled = int(
        (
            await session.execute(
                select(func.count(LiveChannel.id)).where(
                    LiveChannel.enabled.is_(True),
                    LiveChannel.auto_disabled.is_(True),
                )
            )
        ).scalar_one()
    )
    live_group_disabled = int(
        (
            await session.execute(
                select(func.count(LiveGroup.id)).where(
                    LiveGroup.enabled.is_(True),
                    LiveGroup.auto_disabled.is_(True),
                )
            )
        ).scalar_one()
    )
    logo_total = int((await session.execute(select(func.count(Logo.id)))).scalar_one())

    begin = _day_bounds(today)[0]
    end = _day_bounds(today + timedelta(days=7))[0]
    start_times = (
        await session.execute(
            select(Program.start_time).where(
                Program.start_time >= begin, Program.start_time < end
            )
        )
    ).scalars().all()
    daily_counts = {today + timedelta(days=offset): 0 for offset in range(7)}
    for value in start_times:
        local_day = value.astimezone(LOCAL_TZ).date()
        if local_day in daily_counts:
            daily_counts[local_day] += 1
    daily = [
        {
            "date": day.isoformat(),
            "weekday": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][day.weekday()],
            "count": daily_counts[day],
        }
        for day in sorted(daily_counts)
    ]

    active_task = (
        await session.execute(
            select(Task)
            .where(Task.status.in_(["queued", "running"]))
            .order_by(Task.id.desc())
            .limit(1)
        )
    ).scalars().first()
    latest_tasks = (
        await session.execute(select(Task).order_by(Task.id.desc()).limit(6))
    ).scalars().all()
    latest_logs = (
        await session.execute(
            select(TaskLog, Task.source_name)
            .join(Task, Task.id == TaskLog.task_id)
            .order_by(TaskLog.id.desc())
            .limit(14)
        )
    ).all()
    scheduled_next = (
        await session.execute(
            select(func.min(Source.next_run_at)).where(
                Source.enabled.is_(True), Source.schedule_enabled.is_(True),
                Source.kind != "iptv"
            )
        )
    ).scalar_one_or_none()
    next_cleanup_raw = await _setting(session, "next_cleanup_at", None)
    last_cleanup_raw = await _setting(session, "last_cleanup_at", None)
    next_live_raw = await _setting(session, "next_live_check_at", None)
    last_live_raw = await _setting(session, "last_live_check_at", None)
    next_cleanup = None
    last_cleanup = None
    if next_cleanup_raw:
        try:
            next_cleanup = datetime.fromisoformat(str(next_cleanup_raw))
        except ValueError:
            pass
    if last_cleanup_raw:
        try:
            last_cleanup = datetime.fromisoformat(str(last_cleanup_raw))
        except ValueError:
            pass
    next_live = None
    last_live = None
    for raw, target in ((next_live_raw, "next"), (last_live_raw, "last")):
        if not raw:
            continue
        try:
            parsed = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        if target == "next":
            next_live = parsed
        else:
            last_live = parsed

    return {
        "now": now.isoformat(),
        "counts": {
            "sources": source_total,
            "enabled_sources": source_enabled,
            "official_sources": official_total,
            "channels": channel_total,
            "programs": program_total,
            "live_groups": live_group_total,
            "live_channels": live_channel_total,
            "live_sources": live_source_total,
            "live_sources_alive": live_source_alive,
            "live_sources_dead": live_source_dead,
            "live_channels_auto_disabled": live_channel_disabled,
            "live_groups_auto_disabled": live_group_disabled,
            "logos": logo_total,
        },
        "daily": daily,
        "active_task": task_dict(active_task) if active_task else None,
        "latest_tasks": [task_dict(task) for task in latest_tasks],
        "latest_logs": [
            {**task_log_dict(log), "source_name": source_name}
            for log, source_name in latest_logs
        ],
        "scheduler_enabled": bool(await _setting(session, "scheduler_enabled", True)),
        "next_scheduled_at": iso(scheduled_next),
        "next_cleanup_at": iso(next_cleanup),
        "last_cleanup_at": iso(last_cleanup),
        "live_check_enabled": bool(await _setting(session, "live_check_enabled", True)),
        "live_check_interval_hours": int(await _setting(session, "live_check_interval_hours", 6)),
        "next_live_check_at": iso(next_live),
        "last_live_check_at": iso(last_live),
        "last_live_check_stats": await _setting(session, "last_live_check_stats", {}),
    }


@router.get("/channels")
async def list_channels(
    q: str | None = None,
    source_id: int | None = None,
    with_programmes: bool = False,
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict:
    live = select(ChannelGroupMembership.channel_id).where(ChannelGroupMembership.channel_id == Channel.id).exists()
    conditions = [~live]
    if with_programmes:
        conditions.append(Channel.programs.any())
    if q and q.strip():
        term = q.strip()
        conditions.append(or_(Channel.name.icontains(term, autoescape=True), Channel.xmltv_id.icontains(term, autoescape=True)))
    if source_id:
        conditions.append(Channel.mappings.any(ChannelSource.source_id == source_id))
    total = await session.scalar(select(func.count(Channel.id)).where(*conditions))
    channels = (await session.scalars(
        select(Channel).options(selectinload(Channel.mappings).selectinload(ChannelSource.source))
        .where(*conditions).order_by(Channel.name, Channel.id).limit(limit).offset(offset)
    )).all()
    ids = [channel.id for channel in channels]
    program_counts: dict[int, int] = {}
    if ids:
        program_counts = {
            channel_id: int(count)
            for channel_id, count in (
                await session.execute(
                    select(Program.channel_id, func.count(Program.id))
                    .where(Program.channel_id.in_(ids))
                    .group_by(Program.channel_id)
                )
            ).all()
        }
    now = datetime.now(timezone.utc)
    current_programs: dict[int, Program] = {}
    if ids:
        candidates = (
            await session.execute(
                select(Program)
                .where(
                    Program.channel_id.in_(ids),
                    Program.start_time <= now,
                    Program.end_time > now,
                )
                .order_by(
                    Program.priority.asc(),
                    Program.start_time.desc(),
                    Program.id.desc(),
                )
            )
        ).scalars().all()
        # Several sources may overlap around "now".  Prefer simplified Chinese
        # when available; if only traditional is available, keep it.  Within
        # the chosen language, higher-priority / most recently started wins.
        usable = [
            program for program in candidates if not is_placeholder_title(program.title)
        ]
        current_programs = select_preferred_current(usable)
    return {
        "total": total,
        "total_all": total,
        "groups": [],
        "smart_group_tree": [],
        "items": [
            {
                "id": channel.id,
                "key": channel.key,
                "xmltv_id": channel.xmltv_id,
                "name": channel.name,
                "group_name": "",
                "smart_groups": [],
                "logo_url": channel.logo_url,
                "is_shared": channel.is_shared,
                "program_count": program_counts.get(channel.id, 0),
                "sources": [
                    {
                        "code": f"source:{mapping.source.key}",
                        "source_id": mapping.source.id,
                        "name": mapping.source.name,
                        "channel_name": mapping.source_channel_name,
                    }
                    for mapping in channel.mappings
                ],
                "current_program": (
                    {
                        "title": current_programs[channel.id].title,
                        "start_time": iso(current_programs[channel.id].start_time),
                        "end_time": iso(current_programs[channel.id].end_time),
                    }
                    if channel.id in current_programs
                    else None
                ),
            }
            for channel in channels
        ],
    }


@router.get("/programs")
async def list_programs(
    date_value: str | None = Query(default=None, alias="date"),
    channel_id: int | None = None,
    q: str | None = None,
    limit: int = Query(default=80, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        day = date.fromisoformat(date_value) if date_value else _today()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from exc
    start, end = _day_bounds(day)
    # Fetch everything overlapping the selected day so that traditional rows
    # can be hidden when a simplified row covers the same channel/time.
    conditions = [Program.start_time < end, Program.end_time > start]
    if channel_id:
        conditions.append(Program.channel_id == channel_id)
    all_rows = (
        await session.execute(
            select(Program, Channel, Source.name)
            .join(Channel, Channel.id == Program.channel_id)
            .join(Source, Source.id == Program.source_id)
            .where(*conditions)
            .order_by(Program.start_time, Channel.name, Channel.id)
        )
    ).all()
    programs = [program for program, _, _ in all_rows]
    kept_ids = {id(program) for program in prefer_simplified_programs(programs)}
    needle = q.strip().casefold() if q else None
    rows = [
        row
        for row in all_rows
        if start <= row[0].start_time < end
        and id(row[0]) in kept_ids
        and (not needle or needle in (row[0].title or "").casefold())
    ]
    total = len(rows)
    page = rows[offset : offset + limit]
    return {
        "total": total,
        "date": day.isoformat(),
        "items": [
            {
                "id": program.id,
                "channel_id": channel.id,
                "channel_name": channel.name,
                    "xmltv_id": channel.xmltv_id,
                "title": program.title,
                "description": program.description,
                "start_time": iso(program.start_time),
                "end_time": iso(program.end_time),
                "source_id": program.source_id,
                "source_name": source_name,
                "local_start": local_iso(program.start_time),
                "local_end": local_iso(program.end_time),
            }
            for program, channel, source_name in page
        ],
    }
