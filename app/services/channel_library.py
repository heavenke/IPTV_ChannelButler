from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from urllib.parse import urljoin

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..channel_names import channel_identity
from ..models import (
    Channel, ChannelAlias, ChannelGroupMembership, ChannelSource, IptvChannelBinding, IptvLiveGroup, IptvLiveLine, IptvLiveMerge,
    LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Logo, Setting, Source,
)
from .channel_index import ChannelMatchIndex
from .channel_merge import merge_channel_programs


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
    channels = (await session.scalars(select(Channel).order_by(Channel.id))).all()
    aliases = (await session.execute(select(ChannelAlias.key, ChannelAlias.channel_id))).all()
    return ChannelMatchIndex(channels, aliases)


async def get_or_create_master(
    session: AsyncSession, index: ChannelMatchIndex, name: str, group_name: str | None = None,
) -> Channel:
    channel = index.match(name, group_name, allow_base_fallback=True)
    if channel is not None:
        return channel
    identity = channel_identity(name, group_name)
    digest = hashlib.sha256(identity.key.encode()).hexdigest()
    key = "canon:" + identity.key if len(identity.key) <= 214 else f"catalog:{digest}"
    statement = _insert(session, Channel).values(
        key=key, xmltv_id=f"channel-{digest[:32]}", name=name, group_name=group_name or "其他",
    )
    await session.execute(statement.on_conflict_do_nothing(index_elements=[Channel.key]))
    channel = await session.scalar(select(Channel).where(Channel.key == key))
    assert channel is not None
    index.add(channel)
    return channel


async def _operator_epg(session: AsyncSession) -> dict[str, int]:
    return dict((await session.execute(
        select(ChannelSource.source_channel_id, ChannelSource.channel_id)
        .join(Source, Source.id == ChannelSource.source_id).where(Source.kind == "iptv")
    )).all())


async def _operator_live(session: AsyncSession) -> dict[str, set[int]]:
    targets: dict[str, set[int]] = defaultdict(set)
    rows = (await session.execute(
        select(IptvLiveLine.key, LiveChannelBinding.channel_id)
        .join(LiveSource, LiveSource.id == IptvLiveLine.live_source_id)
        .join(LiveChannelBinding, LiveChannelBinding.live_channel_id == LiveSource.channel_id)
    )).all()
    for key, channel_id in rows:
        parts = key.split(":")
        if len(parts) == 2 and parts[0] == "rtsp":
            targets[parts[1]].add(channel_id)
        if len(parts) == 4 and parts[:2] == ["mc", "op"]:
            targets[parts[2]].add(channel_id)
    return targets


async def bind_catalogue(
    session: AsyncSession, *, live_ids: set[int] | None = None,
    iptv_rows: list[dict] | None = None,
) -> None:
    """Link source records to the same channel master without replacing their existing IDs."""
    await session.flush()
    query = (
        select(LiveChannel, LiveGroup.name)
        .outerjoin(LiveGroup, LiveGroup.id == LiveChannel.group_id)
        .outerjoin(LiveChannelBinding, LiveChannelBinding.live_channel_id == LiveChannel.id)
        .where(LiveChannelBinding.live_channel_id.is_(None))
        .order_by(LiveChannel.id)
    )
    if live_ids is not None:
        query = query.where(LiveChannel.id.in_(live_ids))
    live = (await session.execute(query)).all()
    if iptv_rows is None:
        snapshot = await session.get(Setting, "iptv_last_catalogue")
        iptv_rows = (snapshot.value or {}).get("lines", []) if snapshot else []
    names = {
        row["epg_id"]: row["name"] for row in iptv_rows
        if row.get("epg_id") and row.get("name") and "guide_name" not in row
        and not row["epg_id"].startswith("public-")
    }
    existing = dict((await session.execute(
        select(IptvChannelBinding.provider_id, IptvChannelBinding.channel_id).where(IptvChannelBinding.provider_id.in_(names))
    )).all()) if names else {}
    missing = names.keys() - existing.keys()
    if not live and not missing:
        return

    index = await catalog_index(session)
    if live:
        operator_targets = {
            row["key"]: existing[row["epg_id"]] for row in iptv_rows
            if row.get("key") and row.get("epg_id") in existing and "guide_name" not in row
        }
        preferred: dict[int, set[int]] = defaultdict(set)
        for live_id, line_key, epg_channel_id in (await session.execute(
            select(LiveSource.channel_id, IptvLiveLine.key, Channel.id)
            .join(IptvLiveLine, IptvLiveLine.live_source_id == LiveSource.id)
            .outerjoin(Channel, Channel.xmltv_id == IptvLiveLine.epg_xmltv_id)
            .where(LiveSource.channel_id.in_([item.id for item, _ in live]))
        )).all():
            channel_id = operator_targets.get(line_key, epg_channel_id)
            if channel_id is not None:
                preferred[live_id].add(channel_id)
        ids = {record.id: record for record in index.channels}
        for item, group_name in live:
            matches = preferred[item.id]
            master = ids[next(iter(matches))] if len(matches) == 1 else await get_or_create_master(session, index, item.name, group_name)
            await session.execute(_insert(session, LiveChannelBinding).values(
                live_channel_id=item.id, channel_id=master.id,
            ).on_conflict_do_nothing(index_elements=[LiveChannelBinding.live_channel_id]))
            if item.logo_id is not None and not master.logo_url:
                master.logo_url = logo_url(item.logo_id)
            member = await session.get(ChannelGroupMembership, master.id)
            if member is not None:
                item.group_id = member.group_id
            alias = channel_identity(item.name, group_name).key
            if alias != channel_identity(master.name, master.group_name).key:
                await session.execute(_insert(session, ChannelAlias).values(
                    key=alias, channel_id=master.id,
                ).on_conflict_do_nothing(index_elements=[ChannelAlias.key]))
            item.name = master.name
            if local_logo_id(master.logo_url) is not None:
                item.logo_id = local_logo_id(master.logo_url)

    if missing:
        by_epg = await _operator_epg(session)
        by_live = await _operator_live(session)
        for provider_id in sorted(missing):
            matches = by_live.get(provider_id, set())
            channel_id = by_epg.get(provider_id)
            if channel_id is None and len(matches) == 1:
                channel_id = next(iter(matches))
            if channel_id is None:
                channel_id = (await get_or_create_master(session, index, names[provider_id])).id
            await session.execute(_insert(session, IptvChannelBinding).values(
                provider_id=provider_id, channel_id=channel_id,
            ).on_conflict_do_nothing(index_elements=[IptvChannelBinding.provider_id]))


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
    alias = channel_identity(master.name, master.group_name).key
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
    await merge_channel_programs(session, target.id, original.id)
    for link in (ChannelSource, IptvChannelBinding, LiveChannelBinding, ChannelAlias):
        await session.execute(update(link).where(link.channel_id == original.id).values(channel_id=target.id))
    await session.execute(
        update(IptvLiveLine).where(IptvLiveLine.epg_xmltv_id == original.xmltv_id).values(epg_xmltv_id=target.xmltv_id)
    )
    old_key = channel_identity(original.name, original.group_name).key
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
    """Seed the shared group for existing channels. A stored null means explicitly ungrouped."""
    await session.flush()
    channels = (await session.scalars(
        select(Channel).outerjoin(ChannelGroupMembership)
        .where(ChannelGroupMembership.channel_id.is_(None)).order_by(Channel.id)
    )).all()
    if not channels:
        return
    groups = {group.name.casefold(): group for group in (await session.scalars(select(LiveGroup))).all()}
    preferred = {}
    for master_id, group_id in (await session.execute(
        select(LiveChannelBinding.channel_id, LiveChannel.group_id).join(LiveChannel)
        .where(LiveChannel.group_id.is_not(None)).order_by(LiveChannel.sort_order, LiveChannel.id)
    )).all():
        preferred.setdefault(master_id, group_id)
    next_order = max((group.sort_order for group in groups.values()), default=0) + 1
    for channel in channels:
        group_id = preferred.get(channel.id)
        name = (channel.group_name or "").strip()[:160]
        if group_id is None and name not in {"", "其他", "其它", "未分组"}:
            group = groups.get(name.casefold())
            if group is None:
                insert = _insert(session, LiveGroup).values(name=name, sort_order=next_order)
                await session.execute(insert.on_conflict_do_nothing(index_elements=[LiveGroup.name]))
                group = await session.scalar(select(LiveGroup).where(LiveGroup.name == name))
                assert group is not None
                groups[name.casefold()] = group
                next_order += 1
            group_id = group.id
        await session.execute(_insert(session, ChannelGroupMembership).values(
            channel_id=channel.id, group_id=group_id,
        ).on_conflict_do_nothing(index_elements=[ChannelGroupMembership.channel_id]))


async def reconcile_source_group_name(session: AsyncSession, source: Source, old_name: str) -> bool:
    """Rename an EPG-only group when all its channels prove the same custom origin."""
    if source.kind != "custom" or not old_name or source.name == old_name:
        return False
    groups = (await session.scalars(
        select(LiveGroup)
        .where(func.lower(LiveGroup.name).in_([old_name.lower(), source.name.lower()]))
        .order_by(LiveGroup.id).with_for_update()
    )).all()
    previous = next((group for group in groups if group.name == old_name), None)
    if previous is None or await session.get(IptvLiveGroup, previous.id) is not None:
        return False

    channels = (await session.execute(
        select(Channel.id, Channel.xmltv_id, Channel.group_name)
        .join(ChannelGroupMembership, ChannelGroupMembership.channel_id == Channel.id)
        .where(ChannelGroupMembership.group_id == previous.id)
    )).all()
    origin_prefix = f"custom_{source.id}_"
    if not channels or any(
        group_name != old_name[:80] or not xmltv_id.startswith(origin_prefix)
        for _, xmltv_id, group_name in channels
    ):
        return False

    ids = [channel_id for channel_id, _, _ in channels]
    if await session.scalar(select(LiveChannelBinding.live_channel_id).where(
        LiveChannelBinding.channel_id.in_(ids)
    ).limit(1)) is not None:
        return False
    if await session.scalar(select(LiveChannel.id).where(LiveChannel.group_id == previous.id).limit(1)) is not None:
        return False

    target = next((
        group for group in groups
        if group.id != previous.id and group.name.casefold() == source.name.casefold()
    ), None)
    await session.execute(update(Channel).where(Channel.id.in_(ids)).values(group_name=source.name[:80]))
    if target is None:
        previous.name = source.name
    else:
        await session.execute(update(ChannelGroupMembership).where(
            ChannelGroupMembership.group_id == previous.id
        ).values(group_id=target.id))
        await session.delete(previous)
    return True


async def move_master(session: AsyncSession, channel: Channel, group: LiveGroup | None) -> None:
    group_id = group.id if group is not None else None
    member = await session.get(ChannelGroupMembership, channel.id)
    if member is None:
        session.add(ChannelGroupMembership(channel_id=channel.id, group_id=group_id))
    else:
        member.group_id = group_id
    channel.group_name = group.name if group else "未分组"
    live = (await session.scalars(
        select(LiveChannel).join(LiveChannelBinding).where(LiveChannelBinding.channel_id == channel.id)
    )).all()
    for item in live:
        item.group_id = group_id
