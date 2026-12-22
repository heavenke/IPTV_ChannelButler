from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import LiveChannel, LiveGroup


def channel_has_alive_source(channel: LiveChannel) -> bool:
    return any(
        source.enabled and source.is_alive is True for source in channel.sources
    )


async def recompute_live_status(session: AsyncSession) -> dict:
    """Derive temporary disable flags for channels and groups.

    A channel is auto-disabled when none of its enabled sources is alive.
    A group is auto-disabled when it has enabled channels but none of them has
    an alive source.  Manual ``enabled`` flags stay untouched so a channel or
    group can recover automatically on the next successful check.
    """
    channels = (
        await session.execute(
            select(LiveChannel)
            .options(selectinload(LiveChannel.sources))
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    for channel in channels:
        channel.auto_disabled = not channel_has_alive_source(channel)
    await session.flush()

    groups = (
        await session.execute(
            select(LiveGroup)
            .options(
                selectinload(LiveGroup.channels).selectinload(LiveChannel.sources)
            )
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    for group in groups:
        active_channels = [channel for channel in group.channels if channel.enabled]
        group.auto_disabled = bool(active_channels) and not any(
            channel_has_alive_source(channel) for channel in active_channels
        )
    await session.flush()
    return {
        "channels": len(channels),
        "channels_auto_disabled": sum(1 for channel in channels if channel.auto_disabled),
        "groups": len(groups),
        "groups_auto_disabled": sum(1 for group in groups if group.auto_disabled),
    }
