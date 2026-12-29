from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import SessionLocal
from ..models import LiveSource, Setting
from .live_concurrency import HostConcurrencyLimiter
from .live_probe import ProbeResult, probe_live_url
from .live_rtsp import is_rtsp_relay
from .live_status import recompute_live_status


MAX_CONCURRENT_PROBES = 8
MAX_CONCURRENT_PROBES_PER_HOST = 3


class LiveSourceChanged(Exception):
    pass


async def _probe_source(url: str, client: httpx.AsyncClient | None = None) -> ProbeResult:
    if is_rtsp_relay(url):
        return await probe_live_url(url, timeout=18, client=client)
    return await probe_live_url(url, client=client)


def apply_probe_result(
    source: LiveSource,
    result: ProbeResult,
    checked_at: datetime | None = None,
) -> None:
    source.is_alive = bool(result.ok)
    source.last_checked_at = checked_at or datetime.now(timezone.utc)
    source.last_check_ms = result.latency_ms
    source.last_http_status = result.status_code
    source.last_error = None if result.ok else result.error
    source.last_check_kind = result.kind


async def check_source(
    session: AsyncSession,
    source: LiveSource,
    client: httpx.AsyncClient | None = None,
) -> ProbeResult:
    """Probe one source, persist the result and refresh channel/group flags."""
    source_id, url = source.id, source.url
    result = await _probe_source(url, client)
    current = await session.get(LiveSource, source_id, populate_existing=True, with_for_update=True)
    if current is None or current.url != url:
        raise LiveSourceChanged
    apply_probe_result(current, result)
    await recompute_live_status(session)
    await session.commit()
    await session.refresh(current)
    return result


async def check_all_sources(logger=None) -> dict:
    """Probe every enabled source with bounded concurrency and small reads."""
    started = time.monotonic()
    async with SessionLocal() as session:
        sources = (
            await session.execute(
                select(LiveSource)
                .where(LiveSource.enabled.is_(True))
                .order_by(LiveSource.id)
            )
        ).scalars().all()
        snapshots = [(source.id, source.url) for source in sources]

    if logger is not None:
        await logger.log("live", f"开始检测 {len(snapshots)} 条启用直播线路", "info")

    limiter = HostConcurrencyLimiter(
        per_host=MAX_CONCURRENT_PROBES_PER_HOST,
        global_limit=MAX_CONCURRENT_PROBES,
    )

    async def run(item: tuple[int, str]) -> tuple[int, str, ProbeResult]:
        source_id, url = item
        async with limiter.slot(url):
            try:
                result = await _probe_source(url, client)
            except Exception as exc:  # noqa: BLE001 - one bad source must not stop the run
                result = ProbeResult(
                    ok=False,
                    kind="error",
                    status_code=None,
                    latency_ms=0,
                    error=f"检测异常：{exc}",
                    content_type=None,
                    final_url=url,
                    bytes_read=0,
                )
            return source_id, url, result

    limits = httpx.Limits(max_connections=16, max_keepalive_connections=8)
    async with httpx.AsyncClient(limits=limits) as client:
        results = await asyncio.gather(*(run(item) for item in snapshots))

    now = datetime.now(timezone.utc)
    checked = 0
    alive = 0
    async with SessionLocal() as session:
        current = {
            source.id: source
            for source in (
                await session.execute(
                    select(LiveSource).where(
                        LiveSource.id.in_([item[0] for item in results])
                    )
                )
            ).scalars().all()
        } if results else {}
        for source_id, url, result in results:
            source = current.get(source_id)
            if source is None or source.url != url:
                # Deleted or edited while the check was running.
                continue
            apply_probe_result(source, result, checked_at=now)
            checked += 1
            if result.ok:
                alive += 1
        status_counts = await recompute_live_status(session)

        last_at = await session.get(Setting, "last_live_check_at")
        if last_at is None:
            session.add(Setting(key="last_live_check_at", value=now.isoformat()))
        else:
            last_at.value = now.isoformat()
        await session.commit()
        duration_ms = int((time.monotonic() - started) * 1000)
        stats = {
            "sources": checked,
            "alive": alive,
            "dead": checked - alive,
            "errors": checked - alive,
            "channels": status_counts["channels"],
            "channels_auto_disabled": status_counts["channels_auto_disabled"],
            "groups": status_counts["groups"],
            "groups_auto_disabled": status_counts["groups_auto_disabled"],
            "duration_ms": duration_ms,
        }
        last_summary = await session.get(Setting, "last_live_check_stats")
        if last_summary is None:
            session.add(Setting(key="last_live_check_stats", value=stats))
        else:
            last_summary.value = stats
        await session.commit()

    if logger is not None:
        level = "success" if checked > 0 and stats["dead"] == 0 else "warn"
        await logger.log(
            "live",
            f"直播源检测完成 · 存活 {stats['alive']} / {stats['sources']} · "
            f"自动禁用频道 {stats['channels_auto_disabled']} 个 · "
            f"自动禁用分组 {stats['groups_auto_disabled']} 个",
            level,
        )
    return stats
