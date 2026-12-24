from __future__ import annotations

from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import LiveChannel, LiveGroup, LiveSource, Setting


async def live_distribution_enabled(session: AsyncSession) -> bool:
    setting = await session.get(Setting, "live_plain_enabled")
    return setting is None or bool(setting.value)


def _active_group(group: LiveGroup | None) -> bool:
    if group is None:
        return True
    return group.enabled and not group.auto_disabled


def _eligible_sources(channel: LiveChannel, only_alive: bool) -> list[LiveSource]:
    sources = [
        source
        for source in sorted(channel.sources, key=lambda item: (item.sort_order, item.id))
        if source.enabled and (not only_alive or source.is_alive is True)
    ]
    return sources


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


def _playlist_channels(
    channels: list[LiveChannel],
    *,
    only_alive: bool,
    group_id: int | None = None,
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

    def sort_key(item: tuple[LiveChannel, LiveGroup | None, list[LiveSource]]):
        channel, group, _ = item
        if group is None:
            return (1, 0, 0, channel.sort_order, channel.id)
        return (0, group.sort_order, group.id, channel.sort_order, channel.id)

    selected.sort(key=sort_key)
    return selected


async def _group_is_active(session: AsyncSession, group_id: int | None) -> bool:
    if group_id is None:
        return True
    group = await session.get(LiveGroup, group_id)
    return group is not None and group.enabled and not group.auto_disabled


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
        channels, only_alive=only_alive, group_id=group_id
    )
    lines: list[str] = []
    current_group: int | None | object = object()
    for channel, group, sources in selected:
        group_key = group.id if group is not None else None
        if grouped and group_key != current_group:
            current_group = group_key
            group_name = (group.name if group is not None else "未分组").replace(",", "，")
            lines.append(f"{group_name},#genre#")
        for source in sources:
            lines.append(f"{channel.name},{source.url}")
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
        channels, only_alive=only_alive, group_id=group_id
    )
    base = base_url.rstrip("/")
    uses_iptv_epg = any(source.iptv_line and source.iptv_line.epg_xmltv_id for _, _, sources in selected for source in sources)
    lines = [f'#EXTM3U x-tvg-url="{_attr(base)}/api/epg/xmltv.xml"' if uses_iptv_epg else "#EXTM3U"]
    for channel, group, sources in selected:
        group_title = group.name if group is not None else "未分组"
        logo_attr = ""
        if channel.logo is not None:
            logo_name = quote(channel.logo.name, safe="")
            logo_attr = f' tvg-logo="{_attr(base)}/logo/{logo_name}.png"'
        for source in sources:
            iptv = source.iptv_line
            tvg_id = iptv.epg_xmltv_id if iptv and iptv.epg_xmltv_id else f"live-{channel.id}"
            catchup = f' catchup="default" catchup-source="{_attr(iptv.catchup_url)}"' if iptv and iptv.catchup_url else ""
            lines.append(
                f'#EXTINF:-1 tvg-id="{_attr(tvg_id)}" '
                f'tvg-name="{_attr(channel.name)}"{logo_attr} '
                f'group-title="{_attr(group_title)}"{catchup},{channel.name}'
            )
            lines.append(source.url)
    return "\n".join(lines) + "\n"
