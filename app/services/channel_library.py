from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import urljoin
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..channel_names import channel_identity
from ..models import (
    Channel, ChannelAlias, ChannelGroupMembership, ChannelLibraryOrder, IptvChannelBinding, IptvLiveGroup, IptvLiveLine, IptvLiveMerge,
    LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Logo, Setting, Source,
)
from .channel_index import ChannelMatchIndex


def logo_url(logo_id: int) -> str:
    return f"/api/logo/id/{logo_id}"


def local_logo_id(value: str | None) -> int | None:
    match = re.fullmatch(r"/api/logo/id/(\d+)", value or "")
    return int(match.group(1)) if match else None


def absolute_logo(value: str, base: str) -> str:
    return urljoin(base.rstrip("/") + "/", value)


def _insert(session: AsyncSession, table):
    factory = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    return factory(table)


async def catalog_index(session: AsyncSession) -> ChannelMatchIndex:
    membership = select(ChannelGroupMembership.channel_id).where(ChannelGroupMembership.channel_id == Channel.id).exists()
    channels = (await session.scalars(
        select(Channel).where(~membership).order_by(Channel.id)
    )).all()
    return ChannelMatchIndex(channels)


async def library_group_index(session: AsyncSession, group_id: int | None) -> ChannelMatchIndex:
    channels = (await session.scalars(
        select(Channel).join(ChannelGroupMembership).where(ChannelGroupMembership.group_id == group_id)
        .order_by(Channel.id)
    )).all()
    return ChannelMatchIndex(channels)


async def next_live_source_orders(session: AsyncSession, channels: list[LiveChannel]):
    bindings = dict((await session.execute(
        select(LiveChannelBinding.live_channel_id, LiveChannelBinding.channel_id)
    )).all())
    scopes = {channel.id: (channel.group_id, bindings.get(channel.id, -channel.id)) for channel in channels}
    next_order: dict[tuple[int | None, int], int] = defaultdict(lambda: 1)
    for channel in channels:
        scope = scopes[channel.id]
        last = max((source.sort_order for source in channel.sources), default=0)
        next_order[scope] = max(next_order[scope], last + 1)
    return scopes, next_order


async def get_or_create_master(
    session: AsyncSession, index: ChannelMatchIndex, name: str, group: LiveGroup | None, *, normalize: bool = True,
) -> Channel:
    group_name = group.name if group else None
    channel = next((row for row in index.channels if row.name.casefold() == name.casefold()), None)
    if channel is None and normalize:
        channel = index.match(name, group_name, allow_base_fallback=False)
    if channel is None:
        identifier = uuid4().hex
        channel = Channel(key=f"live:{identifier}", xmltv_id=f"channel-{identifier}", name=name, group_name=group_name or "未分组")
        session.add(channel)
        await session.flush()
        session.add(ChannelGroupMembership(channel_id=channel.id, group_id=group.id if group else None))
        index.add(channel)
    return channel


def library_sort():
    legacy_order = (
        select(func.min(LiveChannel.sort_order)).join(LiveChannelBinding)
        .where(LiveChannelBinding.channel_id == Channel.id).correlate(Channel).scalar_subquery()
    )
    return (ChannelLibraryOrder.position.nulls_last(), legacy_order.nulls_last(), Channel.name, Channel.id)


async def save_library_order(session: AsyncSession, channel_ids: list[int]) -> None:
    statement = _insert(session, ChannelLibraryOrder)
    await session.execute(statement.on_conflict_do_update(
        index_elements=[ChannelLibraryOrder.channel_id], set_={"position": statement.excluded.position},
    ), [{"channel_id": channel_id, "position": index} for index, channel_id in enumerate(channel_ids)])


async def bind_catalogue(
    session: AsyncSession, *, live_ids: set[int] | None = None,
    iptv_rows: list[dict] | None = None,
) -> None:
    """Bind configured live channels inside their own groups."""
    await session.flush()
    query = (
        select(LiveChannel, LiveGroup)
        .outerjoin(LiveGroup, LiveGroup.id == LiveChannel.group_id)
        .outerjoin(LiveChannelBinding, LiveChannelBinding.live_channel_id == LiveChannel.id)
        .where(LiveChannelBinding.live_channel_id.is_(None))
        .order_by(LiveChannel.id)
    )
    if live_ids is not None:
        query = query.where(LiveChannel.id.in_(live_ids))

    indices: dict[int | None, ChannelMatchIndex] = {}
    for live, group in (await session.execute(query)).all():
        if live.group_id not in indices:
            indices[live.group_id] = await library_group_index(session, live.group_id)
        master = await get_or_create_master(session, indices[live.group_id], live.name, group)
        await session.execute(_insert(session, LiveChannelBinding).values(
            live_channel_id=live.id, channel_id=master.id,
        ).on_conflict_do_nothing(index_elements=[LiveChannelBinding.live_channel_id]))
        if live.logo_id is not None and not master.logo_url:
            master.logo_url = logo_url(live.logo_id)
        live.name = master.name
        live.logo_id = local_logo_id(master.logo_url)

    if iptv_rows is None:
        snapshot = await session.get(Setting, "iptv_last_catalogue")
        iptv_rows = (snapshot.value or {}).get("lines", []) if snapshot else []
    provider_by_key = {
        row["key"]: row["epg_id"] for row in iptv_rows
        if row.get("key") and row.get("epg_id") and "guide_name" not in row and not row["epg_id"].startswith("public-")
    }
    if provider_by_key:
        linked = (await session.execute(
            select(IptvLiveLine.key, LiveChannelBinding.channel_id)
            .join(LiveSource, LiveSource.id == IptvLiveLine.live_source_id)
            .join(LiveChannelBinding, LiveChannelBinding.live_channel_id == LiveSource.channel_id)
            .where(IptvLiveLine.key.in_(provider_by_key.keys())).order_by(IptvLiveLine.key)
        )).all()
        targets: dict[str, int] = {}
        for key, channel_id in linked:
            targets.setdefault(provider_by_key[key], channel_id)
        if targets:
            await session.execute(
                _insert(session, IptvChannelBinding).on_conflict_do_nothing(index_elements=[IptvChannelBinding.provider_id]),
                [{"provider_id": provider_id, "channel_id": channel_id} for provider_id, channel_id in targets.items()],
            )


async def master_for_live(session: AsyncSession, live_channel_id: int) -> Channel:
    await bind_catalogue(session, live_ids={live_channel_id}, iptv_rows=[])
    item = await session.scalar(
        select(Channel).join(LiveChannelBinding).where(LiveChannelBinding.live_channel_id == live_channel_id)
    )
    assert item is not None
    return item


async def rename_master(session: AsyncSession, master: Channel, name: str) -> None:
    if master.name == name:
        return
    membership = await session.get(ChannelGroupMembership, master.id)
    group_id = membership.group_id if membership else None
    alias = f"live:{group_id or 0}:{channel_identity(master.name).key}"
    await session.execute(_insert(session, ChannelAlias).values(
        key=alias, channel_id=master.id,
    ).on_conflict_do_nothing(index_elements=[ChannelAlias.key]))
    master.name = name
    live = (await session.scalars(
        select(LiveChannel).join(LiveChannelBinding).where(LiveChannelBinding.channel_id == master.id)
    )).all()
    from .iptv_collection import remember_channel_names

    for item in live:
        item.name = name
    await remember_channel_names(session, [item.id for item in live], name)


async def merge_masters(session: AsyncSession, original: Channel, target: Channel) -> None:
    """Move business references while retaining the destination's catalogue identity."""
    if await session.get(ChannelGroupMembership, target.id) is None:
        await sync_channel_groups(session)
    membership = await session.get(ChannelGroupMembership, target.id)
    moved_live_ids = select(LiveChannelBinding.live_channel_id).where(LiveChannelBinding.channel_id == original.id)
    managed_lines = (await session.execute(
        select(IptvLiveLine.key, LiveSource.channel_id).join(IptvLiveLine.source)
        .where(LiveSource.channel_id.in_(moved_live_ids))
    )).all()
    for link in (IptvChannelBinding, LiveChannelBinding, ChannelAlias):
        await session.execute(update(link).where(link.channel_id == original.id).values(channel_id=target.id))
    group_id = membership.group_id if membership else None
    old_key = f"live:{group_id or 0}:{channel_identity(original.name).key}"
    await session.execute(_insert(session, ChannelAlias).values(key=old_key, channel_id=target.id)
                          .on_conflict_do_nothing(index_elements=[ChannelAlias.key]))

    target.is_shared = target.is_shared or original.is_shared
    target.logo_url = target.logo_url or original.logo_url
    linked = (await session.scalars(
        select(LiveChannel).join(LiveChannelBinding).where(LiveChannelBinding.channel_id == target.id)
    )).all()
    for channel in linked:
        channel.name = target.name
        channel.group_id = membership.group_id if membership else None
        channel.logo_id = local_logo_id(target.logo_url)

    # A configured line keeps its destination even if it disappears from a later snapshot.
    if managed_lines:
        placement = _insert(session, IptvLiveMerge)
        await session.execute(placement.on_conflict_do_update(
            index_elements=[IptvLiveMerge.line_key], set_={"channel_id": placement.excluded.channel_id},
        ), [
            {"line_key": line_key, "channel_id": live_id} for line_key, live_id in managed_lines
        ])
    await session.execute(delete(Channel).where(Channel.id == original.id))


async def set_master_logo(session: AsyncSession, master: Channel, logo: Logo | None) -> None:
    master.logo_url = logo_url(logo.id) if logo else None
    live = (await session.scalars(
        select(LiveChannel).join(LiveChannelBinding).where(LiveChannelBinding.channel_id == master.id)
    )).all()
    for item in live:
        item.logo_id = logo.id if logo else None


async def refresh_live_channels(session: AsyncSession) -> None:
    pairs = (await session.execute(
        select(LiveChannel, Channel.name, ChannelGroupMembership.group_id)
        .select_from(LiveChannel)
        .join(LiveChannelBinding, LiveChannelBinding.live_channel_id == LiveChannel.id)
        .join(Channel, Channel.id == LiveChannelBinding.channel_id)
        .join(ChannelGroupMembership, ChannelGroupMembership.channel_id == Channel.id)
        .where(
            (LiveChannel.name != Channel.name)
            | LiveChannel.group_id.is_distinct_from(ChannelGroupMembership.group_id)
        )
    )).all()
    for live, name, group_id in pairs:
        live.name = name
        live.group_id = group_id
    if pairs:
        from .live_status import recompute_live_status
        await recompute_live_status(session)



async def sync_channel_groups(session: AsyncSession) -> None:
    """Restore catalogue membership for old live bindings without creating groups from EPG."""
    await session.flush()
    live_groups = (await session.execute(
        select(LiveChannelBinding.channel_id, LiveChannel.group_id)
        .join(LiveChannel).outerjoin(ChannelGroupMembership,
                                    ChannelGroupMembership.channel_id == LiveChannelBinding.channel_id)
        .where(ChannelGroupMembership.channel_id.is_(None)).order_by(LiveChannel.sort_order, LiveChannel.id)
    )).all()
    for channel_id, group_id in dict(reversed(live_groups)).items():
        await session.execute(_insert(session, ChannelGroupMembership).values(
            channel_id=channel_id, group_id=group_id,
        ).on_conflict_do_nothing(index_elements=[ChannelGroupMembership.channel_id]))


async def migrate_epg_group_memberships(session: AsyncSession) -> None:
    key = "separate_epg_from_channel_library"
    if await session.get(Setting, key) is not None:
        return
    live = select(LiveChannelBinding.live_channel_id).where(LiveChannelBinding.channel_id == Channel.id).exists()
    obsolete = (await session.execute(
        select(ChannelGroupMembership.channel_id, ChannelGroupMembership.group_id)
        .join(Channel).where(~live, ~Channel.xmltv_id.startswith("channel-", autoescape=True))
    )).all()
    if obsolete:
        channel_ids = [channel_id for channel_id, _ in obsolete]
        await session.execute(delete(IptvChannelBinding).where(IptvChannelBinding.channel_id.in_(channel_ids)))
        await session.execute(delete(ChannelGroupMembership).where(
            ChannelGroupMembership.channel_id.in_(channel_ids)
        ))
        affected = {group_id for _, group_id in obsolete if group_id is not None}
        await session.execute(delete(LiveGroup).where(
            LiveGroup.id.in_(affected), ~LiveGroup.channels.any(),
            LiveGroup.id.not_in(select(IptvLiveGroup.group_id)),
            ~select(ChannelGroupMembership.channel_id).where(ChannelGroupMembership.group_id == LiveGroup.id).exists(),
        ))
    await session.execute(delete(IptvChannelBinding).where(
        IptvChannelBinding.channel_id.not_in(select(ChannelGroupMembership.channel_id))
    ))
    # Keep the original EPG identifiers and programme records. Give legacy shared
    # channels an independent live entry and move only their live references.
    mixed = (await session.execute(
        select(Channel, ChannelGroupMembership.group_id)
        .join(ChannelGroupMembership)
        .where(Channel.mappings.any() | Channel.programs.any())
        .order_by(Channel.id)
    )).all()
    for guide, group_id in mixed:
        identifier = uuid4().hex
        channel = Channel(key=f"live:{identifier}", xmltv_id=f"channel-{identifier}", name=guide.name,
                          group_name=guide.group_name, logo_url=guide.logo_url)
        session.add(channel)
        await session.flush()
        session.add(ChannelGroupMembership(channel_id=channel.id, group_id=group_id))
        await session.flush()
        for table in (LiveChannelBinding, IptvChannelBinding, ChannelAlias, ChannelLibraryOrder):
            await session.execute(update(table).where(table.channel_id == guide.id).values(channel_id=channel.id))
        await session.execute(delete(ChannelGroupMembership).where(ChannelGroupMembership.channel_id == guide.id))
    session.add(Setting(key=key, value=True))


async def move_master(session: AsyncSession, channel: Channel, group: LiveGroup | None) -> None:
    group_id = group.id if group is not None else None
    member = await session.get(ChannelGroupMembership, channel.id)
    if member is None:
        session.add(ChannelGroupMembership(channel_id=channel.id, group_id=group_id))
    elif member.group_id != group_id:
        member.group_id = group_id
        await session.execute(delete(ChannelLibraryOrder).where(ChannelLibraryOrder.channel_id == channel.id))
    channel.group_name = group.name if group else "未分组"
    live = (await session.scalars(
        select(LiveChannel).join(LiveChannelBinding).where(LiveChannelBinding.channel_id == channel.id)
    )).all()
    for item in live:
        item.group_id = group_id
