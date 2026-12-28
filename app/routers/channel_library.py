from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, delete, func, literal, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..channel_names import channel_identity
from ..database import get_session
from ..deps import require_user
from ..models import Channel, ChannelGroupMembership, IptvChannelBinding, LiveChannel, LiveChannelBinding, LiveGroup, Logo, Source
from ..services.channel_library import catalog_index, get_or_create_master, local_logo_id, merge_masters, move_master, rename_master, set_master_logo
from ..services.live_status import recompute_live_status

router = APIRouter(prefix="/api/channel-library", tags=["频道库"], dependencies=[Depends(require_user)])


class ChannelFields(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    group_id: int | None = Field(default=None, gt=0)
    logo_id: int | None = Field(default=None, gt=0)


class ChannelUpdate(ChannelFields):
    merge_target_id: int | None = Field(default=None, gt=0)


async def _lookups(session: AsyncSession, payload: ChannelFields) -> tuple[LiveGroup | None, Logo | None]:
    group = await session.get(LiveGroup, payload.group_id) if payload.group_id is not None else None
    if payload.group_id is not None and group is None:
        raise HTTPException(404, "频道分组不存在")
    logo = await session.get(Logo, payload.logo_id) if payload.logo_id is not None else None
    if payload.logo_id is not None and logo is None:
        raise HTTPException(404, "台标不存在")
    return group, logo


@router.get("")
async def list_library(q: str = "", group_id: int | None = None, ungrouped: bool = False,
                       limit: int = Query(60, ge=1, le=5000), offset: int = Query(0, ge=0),
                       session: AsyncSession = Depends(get_session)) -> dict:
    joins = (ChannelGroupMembership, ChannelGroupMembership.channel_id == Channel.id)
    conditions = []
    if group_id is not None:
        conditions.append(ChannelGroupMembership.group_id == group_id)
    if ungrouped:
        conditions.append(ChannelGroupMembership.group_id.is_(None))
    if q.strip():
        term = q.strip()
        conditions.append(or_(Channel.name.icontains(term, autoescape=True), Channel.xmltv_id.icontains(term, autoescape=True)))
    total = await session.scalar(select(func.count(Channel.id)).outerjoin(*joins).where(*conditions))
    rows = (await session.execute(
        select(Channel, LiveGroup, Logo.updated_at).select_from(Channel).outerjoin(*joins)
        .outerjoin(LiveGroup, LiveGroup.id == ChannelGroupMembership.group_id)
        .outerjoin(Logo, Channel.logo_url == literal("/api/logo/id/") + cast(Logo.id, String))
        .where(*conditions).order_by(LiveGroup.sort_order.nulls_last(), Channel.name, Channel.id).limit(limit).offset(offset)
    )).all()
    return {"total": total, "items": [
        {"id": channel.id, "name": channel.name, "logo_url": channel.logo_url,
         "logo_id": local_logo_id(channel.logo_url),
         "logo_image_url": f"{channel.logo_url}?v={int(logo_updated.timestamp() * 1000000)}" if logo_updated else None,
         "group_id": group.id if group else None, "group_name": group.name if group else None}
        for channel, group, logo_updated in rows
    ]}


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
    await session.execute(update(Channel).where(Channel.id.in_(masters)).values(group_name="未分组"))
    await session.execute(update(ChannelGroupMembership).where(ChannelGroupMembership.group_id == group_id).values(group_id=None))
    await session.execute(update(LiveChannel).where(LiveChannel.group_id == group_id).values(group_id=None))
    await session.delete(group)
    await recompute_live_status(session)
    await session.commit()
    return {"ok": True}


@router.post("")
async def create_master(payload: ChannelFields, session: AsyncSession = Depends(get_session)) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(422, "请输入频道名称")
    group, logo = await _lookups(session, payload)
    index = await catalog_index(session)
    if index.match(name, group.name if group else None, allow_base_fallback=True):
        raise HTTPException(409, "频道库中已有此频道")
    channel = await get_or_create_master(session, index, name, group.name if group else None)
    await move_master(session, channel, group)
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
    if channel is None:
        raise HTTPException(404, "频道不存在")
    group, logo = await _lookups(session, payload)
    if "name" in payload.model_fields_set:
        name = (payload.name or "").strip()
        if not name:
            raise HTTPException(422, "请输入频道名称")
        group_name = (group.name if group else None) if "group_id" in payload.model_fields_set else channel.group_name
        group_changed_identity = channel_identity(name, group_name).key != channel_identity(channel.name, channel.group_name).key
        collision = None
        if name != channel.name or group_changed_identity:
            index = await catalog_index(session)
            exact = [row for row in index.channels if row.id != channel.id and row.name.casefold() == name.casefold()]
            if len(exact) > 1:
                membership = await session.get(ChannelGroupMembership, channel.id)
                group_id = payload.group_id if "group_id" in payload.model_fields_set else (membership.group_id if membership else None)
                ids = select(ChannelGroupMembership.channel_id).where(ChannelGroupMembership.group_id == group_id)
                selected = set((await session.scalars(ids)).all())
                exact = [row for row in exact if row.id in selected]
                if len(exact) != 1:
                    raise HTTPException(409, "多个分组有同名频道，请在所属分组选择合并目标所在分组")
            if exact:
                collision = exact[0]
            elif group_changed_identity:
                match = index.match(name, group_name, allow_base_fallback=False)
                if match is not None and match.id != channel.id:
                    collision = match
        if collision is not None:
            if merge_target_id != collision.id:
                membership = await session.get(ChannelGroupMembership, collision.id)
                target_group = await session.get(LiveGroup, membership.group_id) if membership and membership.group_id else None
                raise HTTPException(409, {
                    "code": "catalog_channel_name_conflict",
                    "message": "频道库中已有此频道名称",
                    "target": {"id": collision.id, "name": collision.name, "group_name": target_group.name if target_group else None},
                })
            await merge_masters(session, channel, collision)
            await recompute_live_status(session)
            await session.commit()
            return {"id": collision.id, "merged": True}
        if merge_target_id is not None:
            raise HTTPException(409, "合并目标已变更，请重新保存")
        await rename_master(session, channel, name)
    if "group_id" in payload.model_fields_set:
        await move_master(session, channel, group)
    if "logo_id" in payload.model_fields_set:
        await set_master_logo(session, channel, logo)
    await recompute_live_status(session)
    await session.commit()
    return {"id": channel.id}


@router.delete("/{channel_id}")
async def delete_master(channel_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    channel = await session.get(Channel, channel_id)
    if channel is None:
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
