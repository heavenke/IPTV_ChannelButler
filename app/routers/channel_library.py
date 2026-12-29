from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, delete, func, literal, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..deps import require_user
from ..models import Channel, ChannelGroupMembership, ChannelLibraryOrder, IptvChannelBinding, LiveChannel, LiveChannelBinding, LiveGroup, Logo, Source
from ..services.channel_library import get_or_create_master, library_group_index, library_sort, local_logo_id, merge_masters, move_master, rename_master, save_library_order, set_master_logo
from ..services.live_status import recompute_live_status

router = APIRouter(prefix="/api/channel-library", tags=["频道库"], dependencies=[Depends(require_user)])


class ChannelFields(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    group_id: int | None = Field(default=None, gt=0)
    logo_id: int | None = Field(default=None, gt=0)


class ChannelUpdate(ChannelFields):
    merge_target_id: int | None = Field(default=None, gt=0)


class ChannelOrderUpdate(BaseModel):
    group_id: int | None = Field(default=None, gt=0)
    channel_id: int = Field(gt=0)
    anchor_id: int = Field(gt=0)
    placement: Literal["before", "after"]


async def _lookups(session: AsyncSession, payload: ChannelFields) -> tuple[LiveGroup | None, Logo | None]:
    group = await session.get(LiveGroup, payload.group_id) if payload.group_id is not None else None
    if payload.group_id is not None and group is None:
        raise HTTPException(404, "频道分组不存在")
    logo = await session.get(Logo, payload.logo_id) if payload.logo_id is not None else None
    if payload.logo_id is not None and logo is None:
        raise HTTPException(404, "台标不存在")
    return group, logo


def _library_rows():
    return (
        select(Channel, LiveGroup, Logo.updated_at).select_from(Channel).join(ChannelGroupMembership)
        .outerjoin(LiveGroup, LiveGroup.id == ChannelGroupMembership.group_id)
        .outerjoin(Logo, Channel.logo_url == literal("/api/logo/id/") + cast(Logo.id, String))
    )


def _library_item(channel: Channel, group: LiveGroup | None, logo_updated: datetime | None) -> dict:
    return {
        "id": channel.id, "name": channel.name, "logo_url": channel.logo_url,
        "logo_id": local_logo_id(channel.logo_url),
        "logo_image_url": f"{channel.logo_url}?v={int(logo_updated.timestamp() * 1000000)}" if logo_updated else None,
        "group_id": group.id if group else None, "group_name": group.name if group else None,
    }


async def _save_updated_channel(session: AsyncSession, channel_id: int) -> dict:
    await recompute_live_status(session)
    item = _library_item(*(await session.execute(_library_rows().where(Channel.id == channel_id))).one())
    await session.commit()
    return {"id": channel_id, "item": item}


@router.get("")
async def list_library(q: str = "", group_id: int | None = None, ungrouped: bool = False,
                       limit: int = Query(60, ge=1, le=5000), offset: int = Query(0, ge=0),
                       session: AsyncSession = Depends(get_session)) -> dict:
    conditions = []
    if group_id is not None:
        conditions.append(ChannelGroupMembership.group_id == group_id)
    if ungrouped:
        conditions.append(ChannelGroupMembership.group_id.is_(None))
    if q.strip():
        term = q.strip()
        conditions.append(or_(Channel.name.icontains(term, autoescape=True), Channel.xmltv_id.icontains(term, autoescape=True)))
    total = await session.scalar(select(func.count(Channel.id)).join(ChannelGroupMembership).where(*conditions))
    rows = (await session.execute(
        _library_rows().outerjoin(ChannelLibraryOrder)
        .where(*conditions).order_by(LiveGroup.sort_order.nulls_last(), LiveGroup.id.nulls_last(), *library_sort()).limit(limit).offset(offset)
    )).all()
    return {"total": total, "items": [_library_item(*row) for row in rows]}


@router.get("/groups")
async def list_groups(session: AsyncSession = Depends(get_session)) -> dict:
    rows = (await session.execute(
        select(LiveGroup.id, LiveGroup.name, LiveGroup.sort_order, func.count(ChannelGroupMembership.channel_id))
        .select_from(LiveGroup).outerjoin(ChannelGroupMembership, ChannelGroupMembership.group_id == LiveGroup.id).group_by(LiveGroup.id).order_by(LiveGroup.sort_order, LiveGroup.id)
    )).all()
    return {"items": [{"id": row[0], "name": row[1], "sort_order": row[2], "channel_count": row[3]} for row in rows]}


@router.delete("/groups/{group_id}")
async def delete_group(group_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    group = await session.get(LiveGroup, group_id)
    if group is None:
        raise HTTPException(404, "频道分组不存在")
    masters = select(ChannelGroupMembership.channel_id).where(ChannelGroupMembership.group_id == group_id)
    await session.execute(delete(ChannelLibraryOrder).where(ChannelLibraryOrder.channel_id.in_(masters)))
    await session.execute(update(Channel).where(Channel.id.in_(masters)).values(group_name="未分组"))
    await session.execute(update(ChannelGroupMembership).where(ChannelGroupMembership.group_id == group_id).values(group_id=None))
    await session.execute(update(LiveChannel).where(LiveChannel.group_id == group_id).values(group_id=None))
    await session.delete(group)
    await recompute_live_status(session)
    await session.commit()
    return {"ok": True}


@router.post("/reorder")
async def reorder_library(payload: ChannelOrderUpdate, session: AsyncSession = Depends(get_session)) -> dict:
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))
    if payload.group_id is not None and await session.get(LiveGroup, payload.group_id, with_for_update=True) is None:
        raise HTTPException(404, "频道分组不存在")
    ids = list((await session.scalars(
        select(Channel.id).join(ChannelGroupMembership).outerjoin(ChannelLibraryOrder)
        .where(ChannelGroupMembership.group_id == payload.group_id)
        .order_by(*library_sort())
    )).all())
    if payload.channel_id not in ids or payload.anchor_id not in ids:
        raise HTTPException(409, "频道分组已变更，请刷新后重试")
    if payload.channel_id != payload.anchor_id:
        ids.remove(payload.channel_id)
        index = ids.index(payload.anchor_id) + (payload.placement == "after")
        ids.insert(index, payload.channel_id)
        await save_library_order(session, ids)
    await session.commit()
    return {"ok": True}


@router.post("")
async def create_master(payload: ChannelFields, session: AsyncSession = Depends(get_session)) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(422, "请输入频道名称")
    group, logo = await _lookups(session, payload)
    index = await library_group_index(session, payload.group_id)
    if any(row.name.casefold() == name.casefold() for row in index.channels):
        raise HTTPException(409, "当前分组已有此频道")
    channel = await get_or_create_master(session, index, name, group, normalize=False)
    if logo:
        await set_master_logo(session, channel, logo)
    await session.commit()
    return {"id": channel.id}


@router.patch("/{channel_id}")
async def update_master(channel_id: int, payload: ChannelUpdate, session: AsyncSession = Depends(get_session)) -> dict:
    merge_target_id = payload.merge_target_id
    if merge_target_id is not None:
        if merge_target_id == channel_id or not payload.name:
            raise HTTPException(422, "请选择另一个频道作为合并目标")
        if session.get_bind().dialect.name == "sqlite":
            await session.execute(text("BEGIN IMMEDIATE"))
        # Programme collectors lock their source before resolving or writing channel mappings.
        await session.execute(select(Source.id).order_by(Source.id).with_for_update())
        locked = {row.id: row for row in (await session.scalars(
            select(Channel).where(Channel.id.in_((channel_id, merge_target_id))).order_by(Channel.id).with_for_update()
        )).all()}
        channel = locked.get(channel_id)
        if merge_target_id not in locked:
            raise HTTPException(409, "合并目标已不存在，请重新保存")
    else:
        await session.execute(select(Source.id).where(Source.kind == "iptv").with_for_update())
        channel = await session.get(Channel, channel_id, with_for_update=True)
    if channel is None or await session.get(ChannelGroupMembership, channel.id) is None:
        raise HTTPException(404, "频道不存在")
    group, logo = await _lookups(session, payload)
    edits_name = "name" in payload.model_fields_set
    edits_group = "group_id" in payload.model_fields_set
    name = (payload.name or "").strip() if edits_name else channel.name
    if not name:
        raise HTTPException(422, "请输入频道名称")
    membership = await session.get(ChannelGroupMembership, channel.id)
    original_group_id = membership.group_id if membership else None
    current_group_id = payload.group_id if edits_group else original_group_id
    group_changed = current_group_id != original_group_id
    collision = None
    if name != channel.name or group_changed:
        peers = (await session.scalars(
            select(Channel).join(ChannelGroupMembership)
            .where(Channel.id != channel.id, ChannelGroupMembership.group_id == current_group_id)
            .order_by(Channel.is_shared.desc(), Channel.id)
        )).all()
        exact = [row for row in peers if row.name.casefold() == name.casefold()]
        if len(exact) > 1:
            raise HTTPException(409, "该分组有多个同名频道，请先区分这些频道的名称")
        if exact:
            collision = exact[0]
    if collision is not None:
        if group_changed:
            raise HTTPException(409, "目标分组已有同名频道，请修改名称后再调整分组")
        if merge_target_id != collision.id:
            target_group = await session.get(LiveGroup, original_group_id) if original_group_id else None
            raise HTTPException(409, {
                "code": "catalog_channel_name_conflict",
                "message": "当前分组已有此频道名称",
                "target": {"id": collision.id, "name": collision.name, "group_name": target_group.name if target_group else None},
            })
        await merge_masters(session, channel, collision)
        saved = await _save_updated_channel(session, collision.id)
        return {**saved, "merged": True}
    if merge_target_id is not None:
        raise HTTPException(409, "合并目标与原频道已不在同一分组，请重新保存")
    if edits_name:
        await rename_master(session, channel, name)
    if group_changed:
        await move_master(session, channel, group)
    if "logo_id" in payload.model_fields_set:
        await set_master_logo(session, channel, logo)
    return await _save_updated_channel(session, channel.id)


@router.delete("/{channel_id}")
async def delete_master(channel_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    channel = await session.get(Channel, channel_id)
    if channel is None or await session.get(ChannelGroupMembership, channel.id) is None:
        raise HTTPException(404, "频道不存在")
    epg = await session.scalar(select(Channel.id).where(
        Channel.id == channel_id, or_(Channel.mappings.any(), Channel.programs.any()),
    ))
    iptv = await session.scalar(select(IptvChannelBinding.provider_id).where(IptvChannelBinding.channel_id == channel_id).limit(1))
    live = await session.scalar(select(LiveChannelBinding.live_channel_id).where(LiveChannelBinding.channel_id == channel_id).limit(1))
    if epg is not None or iptv is not None or live is not None:
        raise HTTPException(409, "该频道仍在被业务引用，无法删除")
    await session.execute(delete(Channel).where(Channel.id == channel_id))
    await session.commit()
    return {"ok": True}
