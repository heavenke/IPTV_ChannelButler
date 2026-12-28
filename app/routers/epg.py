from __future__ import annotations

import gzip
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi import Depends

from ..database import get_session
from ..models import Channel, ChannelSource, Program
from ..program_titles import prefer_simplified_programs
from ..services.channel_library import absolute_logo


router = APIRouter(prefix="/api/epg", tags=["epg"])
LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def _normalize(value: str) -> str:
    return re.sub(r"[\s\-_—–·•（）()\[\]【】]", "", (value or "").lower())


def _local_timestamp(value: datetime) -> str:
    return value.astimezone(LOCAL_TZ).strftime("%Y%m%d%H%M%S %z")


def _parse_requested_date(value: str | None) -> date:
    if not value:
        return datetime.now(LOCAL_TZ).date()
    raw = value.strip()
    if re.fullmatch(r"\d{8}", raw):
        return datetime.strptime(raw, "%Y%m%d").date()
    return date.fromisoformat(raw)


async def _build_xml(session: AsyncSession, request: Request) -> bytes:
    tv = ET.Element(
        "tv",
        {
            "generator-info-name": "ChannelButler",
            "generator-info-url": str(request.base_url).rstrip("/"),
            "date": datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S +0000"),
        },
    )
    channels = (
        await session.execute(
            select(Channel)
            .where(Channel.programs.any())
            .order_by(Channel.group_name, Channel.name)
        )
    ).scalars().all()
    for channel in channels:
        node = ET.SubElement(tv, "channel", {"id": channel.xmltv_id})
        ET.SubElement(node, "display-name", {"lang": "zh"}).text = channel.name
        if channel.logo_url:
            ET.SubElement(node, "icon", {"src": absolute_logo(channel.logo_url, str(request.base_url))})

    rows = (
        await session.execute(
            select(Program, Channel)
            .join(Channel, Channel.id == Program.channel_id)
            .order_by(Channel.group_name, Channel.name, Program.start_time)
        )
    ).all()
    kept_ids = {
        id(program)
        for program in prefer_simplified_programs([program for program, _ in rows])
    }
    for program, channel in rows:
        if id(program) not in kept_ids:
            continue
        node = ET.SubElement(
            tv,
            "programme",
            {
                "start": _local_timestamp(program.start_time),
                "stop": _local_timestamp(program.end_time),
                "channel": channel.xmltv_id,
            },
        )
        title = ET.SubElement(node, "title", {"lang": "zh"})
        title.text = program.title
        if program.description:
            desc = ET.SubElement(node, "desc", {"lang": "zh"})
            desc.text = program.description
    body = ET.tostring(tv, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE tv SYSTEM "xmltv.dtd">\n' + body


@router.get("/xmltv.xml")
async def xmltv_xml(request: Request, session: AsyncSession = Depends(get_session)):
    data = await _build_xml(session, request)
    return Response(
        content=data,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=30"},
    )


@router.get("/xmltv.xml.gz")
async def xmltv_xml_gz(request: Request, session: AsyncSession = Depends(get_session)):
    data = await _build_xml(session, request)
    compressed = gzip.compress(data, mtime=0)
    return Response(
        content=compressed,
        media_type="application/gzip",
        headers={
            "Cache-Control": "public, max-age=30",
            "Content-Disposition": 'inline; filename="channelbutler.xml.gz"',
        },
    )


async def _find_channel(session: AsyncSession, query: str) -> Channel | None:
    raw = (query or "").strip()
    if not raw:
        return None
    channels = (
        await session.execute(
            select(Channel).where(Channel.programs.any()).options(
                selectinload(Channel.mappings).selectinload(ChannelSource.source)
            )
        )
    ).scalars().all()
    lowered = raw.lower()
    normalized = _normalize(raw)

    for channel in channels:
        if channel.name.lower() == lowered or channel.xmltv_id.lower() == lowered:
            return channel
        if _normalize(channel.name) == normalized or _normalize(channel.xmltv_id) == normalized:
            return channel
        for mapping in channel.mappings:
            if (
                mapping.source_channel_id.lower() == lowered
                or _normalize(mapping.source_channel_id) == normalized
                or _normalize(mapping.source_channel_name) == normalized
            ):
                return channel

    partial = [
        channel
        for channel in channels
        if normalized
        and (
            normalized in _normalize(channel.name)
            or _normalize(channel.name) in normalized
        )
    ]
    if len(partial) == 1:
        return partial[0]
    return None


async def _channel_programs(
    session: AsyncSession,
    channel: Channel,
    day: date,
) -> list[dict]:
    local_start = datetime.combine(day, time.min, tzinfo=LOCAL_TZ)
    start = local_start.astimezone(timezone.utc)
    end = (local_start + timedelta(days=1)).astimezone(timezone.utc)
    programs = (
        await session.execute(
            select(Program)
            .where(
                Program.channel_id == channel.id,
                Program.start_time < end,
                Program.end_time > start,
            )
            .order_by(Program.start_time)
        )
    ).scalars().all()
    programs = [
        program
        for program in prefer_simplified_programs(programs)
        if start <= program.start_time < end
    ]
    return [
        {
            "start": program.start_time.astimezone(LOCAL_TZ).strftime("%H:%M"),
            "end": program.end_time.astimezone(LOCAL_TZ).strftime("%H:%M"),
            "title": program.title,
            "desc": program.description or "",
        }
        for program in programs
    ]


async def _diyp_payload(
    session: AsyncSession,
    ch: str | None,
    date_value: str | None,
) -> dict:
    try:
        day = _parse_requested_date(date_value)
    except ValueError:
        day = datetime.now(LOCAL_TZ).date()
    channel = await _find_channel(session, ch or "")
    if channel is None:
        return {
            "channel_name": (ch or "未提供"),
            "date": day.isoformat(),
            "epg_data": [],
        }
    return {
        "channel_name": channel.name,
        "date": day.isoformat(),
        "epg_data": await _channel_programs(session, channel, day),
    }


@router.get("/diyp")
async def diyp(
    ch: str | None = None,
    date: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    payload = await _diyp_payload(session, ch, date)
    return JSONResponse(payload, headers={"Cache-Control": "public, max-age=30"})


@router.get("/tvbox")
async def tvbox(
    ch: str | None = None,
    date: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    payload = await _diyp_payload(session, ch, date)
    # TVBox builds in the FongMi/CatVod family consume DIYP-compatible
    # `epg_data`; duplicating the envelope under `data` keeps older bridges happy
    # without breaking the top-level fields.
    response = {
        "code": 200,
        "msg": "ok",
        "channel": payload["channel_name"],
        **payload,
        "data": payload,
    }
    return JSONResponse(response, headers={"Cache-Control": "public, max-age=30"})
