from __future__ import annotations

from urllib.parse import quote
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import Channel, ChannelLibraryOrder, LiveChannel, LiveChannelBinding, LiveGroup, LiveSource
from .channel_library import absolute_logo, Setting


async def live_distribution_enabled(session: AsyncSession) -> bool:
    setting = await session.get(Setting, "live_plain_enabled")
    return setting is None or bool(setting.value)


def _active_group(group: LiveGroup | None) -> bool:
    if group is None:
        return True
    return group.enabled and not group.auto_disabled


def _eligible_sources(channel: LiveChannel, only_alive: bool) -> list[LiveSource]:
    return [
        source for source in channel.sources
        if source.enabled and (not only_alive or source.is_alive is True)
    ]


async def _load_channels(session: AsyncSession) -> list[LiveChannel]:
    return (
        await session.execute(
            select(LiveChannel)
            .options(
                selectinload(LiveChannel.group),
                selectinload(LiveChannel.logo),
                selectinload(LiveChannel.sources).selectinload(LiveSource.iptv_line),
            )
            .order_by(LiveChannel.id)
        )
    ).scalars().all()


def live_channel_sort_key(channel: LiveChannel, order: dict[int, int]):
    group = channel.group
    rank = (channel.id not in order, order.get(channel.id, channel.sort_order), channel.sort_order, channel.id)
    return (0, group.sort_order, group.id, *rank) if group else (1, 0, 0, *rank)


def _playlist_channels(
    channels: list[LiveChannel],
    *,
    only_alive: bool,
    group_id: int | None = None,
    order: dict[int, int],
) -> list[tuple[LiveChannel, LiveGroup | None, list[LiveSource]]]:
    selected: list[tuple[LiveChannel, LiveGroup | None, list[LiveSource]]] = []
    for channel in channels:
        if not channel.enabled or channel.auto_disabled:
            continue
        group = channel.group
        if group_id is not None and channel.group_id != group_id:
            continue
        if not _active_group(group):
            continue
        sources = _eligible_sources(channel, only_alive)
        if not sources:
            continue
        selected.append((channel, group, sources))

    selected.sort(key=lambda item: live_channel_sort_key(item[0], order))
    return selected


async def _group_is_active(session: AsyncSession, group_id: int | None) -> bool:
    if group_id is None:
        return True
    group = await session.get(LiveGroup, group_id)
    return group is not None and group.enabled and not group.auto_disabled


class CatalogEntry(NamedTuple):
    id: int
    name: str
    xmltv_id: str
    logo_url: str | None


async def _catalog_entries(session: AsyncSession, selected) -> dict[int, CatalogEntry]:
    if not selected:
        return {}
    return {
        live_id: CatalogEntry(channel_id, name, xmltv_id, logo)
        for live_id, channel_id, name, xmltv_id, logo in (await session.execute(
            select(LiveChannelBinding.live_channel_id, Channel.id, Channel.name, Channel.xmltv_id,
                   Channel.logo_url)
            .join(Channel, Channel.id == LiveChannelBinding.channel_id)
            .where(LiveChannelBinding.live_channel_id.in_([channel.id for channel, _, _ in selected]))
        )).all()
    }


async def live_channel_order(session: AsyncSession) -> dict[int, int]:
    return dict((await session.execute(
        select(LiveChannelBinding.live_channel_id, ChannelLibraryOrder.position)
        .join(ChannelLibraryOrder, ChannelLibraryOrder.channel_id == LiveChannelBinding.channel_id)
    )).all())


def _ordered_sources(selected, catalogue: dict[int, CatalogEntry]):
    grouped: dict[tuple[int | None, int], tuple[LiveChannel, LiveGroup | None, list[LiveSource]]] = {}
    for channel, group, sources in selected:
        master = catalogue.get(channel.id)
        key = (channel.group_id, master.id if master else -channel.id)
        if key not in grouped:
            grouped[key] = channel, group, []
        grouped[key][2].extend(sources)
    for channel, group, sources in grouped.values():
        sources.sort(key=lambda source: (source.sort_order, source.id))
        yield channel, group, sources


async def build_txt(
    session: AsyncSession,
    *,
    only_alive: bool = True,
    grouped: bool = False,
    group_id: int | None = None,
) -> str:
    if not await _group_is_active(session, group_id):
        return ""
    channels = await _load_channels(session)
    selected = _playlist_channels(
        channels, only_alive=only_alive, group_id=group_id, order=await live_channel_order(session)
    )
    catalogue = await _catalog_entries(session, selected)
    seen: set[tuple[int, int | None, str]] = set()
    lines: list[str] = []
    current_group: int | None | object = object()
    for channel, group, sources in _ordered_sources(selected, catalogue):
        group_key = group.id if group is not None else None
        master = catalogue.get(channel.id)
        for source in sources:
            key = (master.id if master else -channel.id, group_key, source.url)
            if key in seen:
                continue
            seen.add(key)
            if grouped and group_key != current_group:
                current_group = group_key
                group_name = (group.name if group is not None else "未分组").replace(",", "，")
                lines.append(f"{group_name},#genre#")
            name = master.name if master else channel.name
            lines.append(f"{name.replace(',', '，')},{source.url}")
    return "\n".join(lines) + ("\n" if lines else "")


def _attr(value: object) -> str:
    return str(value).replace('"', "'").replace("\r", " ").replace("\n", " ")


async def build_m3u(
    session: AsyncSession,
    *,
    base_url: str,
    only_alive: bool = True,
    group_id: int | None = None,
) -> str:
    if not await _group_is_active(session, group_id):
        return "#EXTM3U\n"
    channels = await _load_channels(session)
    selected = _playlist_channels(
        channels, only_alive=only_alive, group_id=group_id, order=await live_channel_order(session)
    )
    base = base_url.rstrip("/")
    catalogue = await _catalog_entries(session, selected)
    lines = ["#EXTM3U"]
    seen: set[tuple[int, int | None, str, str | None]] = set()
    for channel, group, sources in _ordered_sources(selected, catalogue):
        group_title = group.name if group is not None else "未分组"
        master = catalogue.get(channel.id)
        name = master.name if master else channel.name
        logo_attr = ""
        if master and master.logo_url:
            logo_attr = f' tvg-logo="{_attr(absolute_logo(master.logo_url, base))}"'
        elif channel.logo is not None:
            logo_name = quote(channel.logo.name, safe="")
            logo_attr = f' tvg-logo="{_attr(base)}/logo/{logo_name}.png"'
        for source in sources:
            iptv = source.iptv_line
            catchup_url = iptv.catchup_url if iptv else None
            key = (master.id if master else -channel.id, channel.group_id, source.url, catchup_url)
            if key in seen:
                continue
            seen.add(key)
            tvg_id = master.xmltv_id if master else f"live-{channel.id}"
            catchup = f' catchup="default" catchup-source="{_attr(catchup_url)}"' if catchup_url else ""
            lines.append(
                f'#EXTINF:-1 tvg-id="{_attr(tvg_id)}" '
                f'tvg-name="{_attr(name)}"{logo_attr} '
                f'group-title="{_attr(group_title)}"{catchup},{name}'
            )
            lines.append(source.url)
    return "\n".join(lines) + "\n"
