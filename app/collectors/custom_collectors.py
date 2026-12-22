from __future__ import annotations

import gzip
import json
from datetime import datetime, time, timedelta, timezone
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET

from .base import (
    CollectContext,
    CollectorResult,
    LOCAL_TZ,
    RawProgram,
    clean_title,
    is_placeholder_title,
    parse_xmltv_time,
)


def _decode_feed(content: bytes) -> bytes:
    if content[:2] == b"\x1f\x8b":
        return gzip.decompress(content)
    return content


class XMLTVCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        url = str(ctx.source.config.get("url", "")).strip()
        if not url:
            result.errors += 1
            await ctx.log("fetch", "第三方 XMLTV 源未配置 URL", "error")
            return result
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(url)
            response.raise_for_status()
            data = _decode_feed(response.content)
            root = ET.fromstring(data)
        except Exception as exc:
            result.errors += 1
            await ctx.log("fetch", f"XMLTV 下载/解析失败：{type(exc).__name__}", "error")
            return result

        channel_names: dict[str, str] = {}
        for node in root.findall("channel"):
            cid = (node.attrib.get("id") or "").strip()
            if not cid:
                continue
            names = [clean_title(item.text or "") for item in node.findall("display-name")]
            channel_names[cid] = next((name for name in names if name), cid)

        raw_programs = root.findall("programme")
        for node in raw_programs:
            cid = (node.attrib.get("channel") or "").strip()
            if not cid:
                continue
            title = clean_title(node.findtext("title") or "")
            if is_placeholder_title(title):
                result.filtered += 1
                continue
            start = parse_xmltv_time(node.attrib.get("start"))
            end = parse_xmltv_time(node.attrib.get("stop"))
            if not start or not end or end <= start:
                continue
            if end < ctx.window_start or start > ctx.window_end:
                continue
            description = clean_title(node.findtext("desc") or "") or None
            result.programs.append(
                RawProgram(
                    source_channel_id=cid,
                    channel_name=channel_names.get(cid, cid),
                    group_name=ctx.source.name,
                    title=title,
                    start_time=start,
                    end_time=end,
                    description=description,
                )
            )
        if not channel_names:
            channel_names = {
                item.source_channel_id: item.channel_name for item in result.programs
            }
        await ctx.log(
            "fetch",
            f"XMLTV · {len(channel_names)} 个频道 / {len(raw_programs)} 条原始节目",
            "info",
        )
        return result


def _local_at(day, value: str) -> datetime:
    parts = value.strip().split(":")
    hour = int(parts[0]) if parts else 0
    minute = int(parts[1]) if len(parts) > 1 else 0
    base = datetime.combine(day, time.min, tzinfo=LOCAL_TZ)
    return (base + timedelta(hours=hour, minutes=minute)).astimezone(timezone.utc)


class DIYPCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        template = str(ctx.source.config.get("url_template", "")).strip()
        channels = [
            str(value).strip()
            for value in (ctx.source.config.get("channels") or [])
            if str(value).strip()
        ]
        if not template or "{ch}" not in template or "{date}" not in template:
            result.errors += 1
            await ctx.log("fetch", "第三方 DIYP 源需要 url_template（含 {ch} 与 {date}）", "error")
            return result
        if not channels:
            result.errors += 1
            await ctx.log("fetch", "第三方 DIYP 源未配置频道列表", "error")
            return result

        for channel in channels:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                url = (
                    template.replace("{ch}", quote(channel))
                    .replace("{name}", quote(channel))
                    .replace("{date}", day.isoformat())
                )
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(url)
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload: Any = response.json()
                except Exception:
                    errors += 1
                    continue
                channel_name = clean_title(
                    str(payload.get("channel_name") or payload.get("channel") or channel)
                )
                for raw in payload.get("epg_data", []) or []:
                    title = clean_title(str(raw.get("title", "")))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    start_text = str(raw.get("start", "")).strip()
                    end_text = str(raw.get("end", "")).strip()
                    if not start_text or not end_text:
                        continue
                    try:
                        start = _local_at(day, start_text)
                        end = _local_at(day, end_text)
                    except (TypeError, ValueError):
                        continue
                    if end <= start:
                        end += timedelta(days=1)
                    rows.append(
                        RawProgram(
                            source_channel_id=channel,
                            channel_name=channel_name or channel,
                            group_name=ctx.source.name,
                            title=title,
                            start_time=start,
                            end_time=end,
                            description=clean_title(str(raw.get("desc", ""))) or None,
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{channel_name or channel} · {len(rows)} 条", "info")
            elif errors:
                await ctx.log("fetch", f"{channel} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.errors += errors
        return result


CUSTOM_COLLECTORS = {
    "xmltv": XMLTVCollector,
    "diyp": DIYPCollector,
}
