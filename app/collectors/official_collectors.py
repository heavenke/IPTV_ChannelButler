from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from xml.etree import ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from ..official import CNTV_SEED
from .base import (
    CollectContext,
    CollectorResult,
    LOCAL_TZ,
    RawProgram,
    clean_title,
    epoch_to_utc,
    is_placeholder_title,
    local_day_bounds,
    local_midnight,
    parse_local_datetime,
    parse_local_hm,
)


def _extract_jsonp(text: str) -> Any:
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end < start:
        raise ValueError("JSONP payload not found")
    return json.loads(text[start : end + 1])


_FETCH_ATTEMPTS = 2
_FETCH_RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
_FETCH_RETRY_DELAY = 0.35


async def _get_with_retry(
    ctx: CollectContext, url: str, *, headers: dict[str, str] | None = None
):
    """Retry transient network/5xx errors once for official schedule fetches."""
    for attempt in range(_FETCH_ATTEMPTS):
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(url, headers=headers)
            if (
                response.status_code in _FETCH_RETRY_STATUSES
                and attempt + 1 < _FETCH_ATTEMPTS
            ):
                await asyncio.sleep(_FETCH_RETRY_DELAY)
                continue
            return response
        except httpx.HTTPError:
            if attempt + 1 >= _FETCH_ATTEMPTS:
                raise
            await asyncio.sleep(_FETCH_RETRY_DELAY)
    raise RuntimeError("unreachable")


def _parse_xmltv_or_xml(root: ET.Element) -> list[RawProgram]:
    raise NotImplementedError


class CNTVCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(channel: dict) -> None:
            cid = channel["source_channel_id"]
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                url = f"https://api.cntv.cn/epg/epginfo?serviceId=cbox&c={cid}&d={day:%Y%m%d}"
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(url)
                    if response.status_code != 200:
                        channel_errors += 1
                        continue
                    payload = response.json()
                except Exception:
                    channel_errors += 1
                    continue
                item = payload.get(cid)
                if not item:
                    item = next(iter(payload.values()), None) if isinstance(payload, dict) else None
                if not isinstance(item, dict):
                    continue
                for raw in item.get("program", []) or []:
                    title = clean_title(str(raw.get("t", "")))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(raw["st"])
                        end = epoch_to_utc(raw["et"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=channel["name"],
                            group_name=channel["group_name"],
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{channel['name']} · {len(rows)} 条", "info")
            elif channel_errors:
                await ctx.log(
                    "fetch",
                    f"{channel['name']} · 请求失败 {channel_errors} 次",
                    "warn",
                )
            result.programs.extend(rows)
            result.errors += channel_errors

        tasks = [one_channel(channel) for channel in CNTV_SEED]
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, Exception):
                result.errors += 1
        return result


class CGTNCollector:
    CHANNELS = [
        ("6", "CGTN English"),
        ("2", "CGTN Español"),
        ("3", "CGTN Français"),
        ("4", "CGTN العربية"),
        ("5", "CGTN Русский"),
        ("7", "CGTN Documentary"),
    ]

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                local_start = local_midnight(day)
                start_ms = int(local_start.astimezone(timezone.utc).timestamp() * 1000)
                end_ms = int((local_start + timedelta(days=1)).astimezone(timezone.utc).timestamp() * 1000)
                url = (
                    "https://api.cgtn.com/website/api/live/channel/epg/list"
                    f"?channelId={cid}&startTime={start_ms}&endTime={end_ms}"
                )
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            url, headers={"Referer": "https://www.cgtn.com/tv"}
                        )
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload = response.json()
                except Exception:
                    errors += 1
                    continue
                for raw in payload.get("data", []) or []:
                    title = clean_title(str(raw.get("name", "")))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(int(raw["startTime"]) / 1000)
                        end = epoch_to_utc(int(raw["endTime"]) / 1000)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if start.astimezone(LOCAL_TZ).date() != day or end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="CGTN",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class GDTVCollector:
    CHANNELS = (
        ("34", "广东卫视4K"),
        ("1", "广东卫视"),
        ("2", "广东珠江"),
        ("6", "广东新闻"),
        ("4", "广东民生"),
        ("3", "广东体育"),
        ("14", "大湾区卫视"),
        ("8", "大湾区卫视（海外版）"),
        ("17", "广东影视"),
        ("16", "4K超高清"),
        ("18", "广东少儿"),
        ("7", "嘉佳卡通"),
        ("33", "岭南戏曲"),
        ("32", "广东移动"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        # GDTV publishes only today and tomorrow in the official future window.
        days = ctx.dates[:2]

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in days:
                url = f"https://epg.gdtv.cn/f/{cid}/{day:%Y-%m-%d}.xml"
                try:
                    response = await _get_with_retry(ctx, url)
                    if response.status_code != 200:
                        channel_errors += 1
                        continue
                    root = ET.fromstring(response.content)
                except Exception:
                    channel_errors += 1
                    continue
                for node in root.findall(".//content"):
                    title = clean_title(node.text or "")
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(node.attrib["time1"])
                        end = epoch_to_utc(node.attrib["time2"])
                    except (KeyError, ValueError):
                        continue
                    if end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="广东台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows:
                # GDTV sometimes publishes tomorrow's XML late; a missing future
                # day should not flag the whole source as degraded when today's
                # schedule was collected successfully.
                suffix = (
                    f"（{channel_errors} 个日期暂未发布）" if channel_errors else ""
                )
                await ctx.log("fetch", f"{name} · {len(rows)} 条{suffix}", "info")
            elif channel_errors:
                await ctx.log(
                    "fetch", f"{name} · 节目文件不可用（{channel_errors} 次）", "warn"
                )
                result.errors += channel_errors
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class SXTVCollector:
    CHANNELS = (
        ("SXTV1", "山西卫视"),
        ("SXTV2", "黄河电视台"),
        ("SXTV3", "山西经济与科技"),
        ("SXTV4", "山西影视"),
        ("SXTV5", "山西社会与法治"),
        ("SXTV6", "山西文体生活"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        wanted = set(ctx.dates)

        async def one_channel(cid: str, name: str) -> None:
            url = f"https://apphhplushttps.sxrtv.com/epg/{cid}.json"
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(url)
                response.raise_for_status()
                items = _extract_jsonp(response.text)
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败", "warn")
                return
            rows: list[RawProgram] = []
            for raw in items:
                title = clean_title(str(raw.get("name", "")))
                if is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    start = parse_local_datetime(raw["start_time"])
                    end = parse_local_datetime(raw["end_time"])
                except (KeyError, ValueError):
                    continue
                if start.astimezone(LOCAL_TZ).date() not in wanted or end <= start:
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="山西台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class HEBTVCollector:
    CHANNELS = (
        ("462", "河北卫视"),
        ("114", "经济生活"),
        ("62", "河北都市"),
        ("334", "文旅体育"),
        ("70", "少儿科教"),
        ("118", "三农频道"),
        ("330", "三佳购物"),
    )
    TENANT = "0d91d6cfb98f5b206ac1e752757fc5a9"

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                value = day.isoformat()
                body = {
                    "sourceId": cid,
                    "tenantId": self.TENANT,
                    "day": value,
                    "dayEnd": value,
                }
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.post(
                            "https://api.cmc.hebrts.cn/spidercrms/api/live/liveShowSet/findNoPage",
                            json=body,
                            headers={
                                "tenantId": self.TENANT,
                                "Referer": "https://www.hebtv.com/",
                            },
                        )
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload = response.json()
                except Exception:
                    errors += 1
                    continue
                for raw in (payload.get("data") or {}).get(value, []) or []:
                    title = clean_title(str(raw.get("name", "")))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = parse_local_datetime(raw["startDateTime"])
                        end = parse_local_datetime(raw["endDateTime"])
                    except (KeyError, ValueError):
                        continue
                    if end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="河北台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            elif errors:
                await ctx.log("fetch", f"{name} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class HNNTVCollector:
    CHANNELS = (
        ("13", "海南卫视"),
        ("5", "三沙卫视"),
        ("1", "海南自贸"),
        ("3", "海南新闻"),
        ("4", "海南社会与法"),
        ("6", "海南文旅"),
        ("7", "海南少儿"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                url = (
                    "https://www.hnntv.cn/mi4-web/tv/get_menu_list_by_date"
                    f"?chanel_id={cid}&date={day.isoformat()}&days=1&wbId=1"
                )
                try:
                    response = await _get_with_retry(
                        ctx,
                        url,
                        headers={"Referer": "https://www.hnntv.cn/programme.html"},
                    )
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload = response.json()
                    if not isinstance(payload, dict) or payload.get("code") not in {0, "0", None}:
                        errors += 1
                        continue
                    day_items = (payload.get("data") or {}).get("list") or []
                except Exception:
                    errors += 1
                    continue
                for raw in day_items:
                    if not isinstance(raw, dict):
                        continue
                    title = clean_title(
                        str(raw.get("menu_name") or raw.get("main_name") or "")
                    )
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    start_value = raw.get("start_hhmi") or raw.get("start_hhmiss")
                    end_value = raw.get("end_hhmi") or raw.get("end_hhmiss")
                    if not start_value or not end_value:
                        continue
                    try:
                        start = parse_local_hm(day, str(start_value))
                        end = parse_local_hm(day, str(end_value))
                    except (TypeError, ValueError):
                        continue
                    if end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="海南台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            elif errors:
                await ctx.log("fetch", f"{name} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class CZTVCollector:
    CHANNELS = (
        ("101", "浙江卫视"),
        ("102", "钱江都市"),
        ("103", "经济生活"),
        ("104", "教科影视"),
        ("106", "民生休闲"),
        ("107", "新闻"),
        ("108", "少儿频道"),
        ("110", "浙江国际"),
        ("111", "好易购"),
        ("112", "之江纪录"),
    )
    AD_PATTERN = re.compile(r"^(?:TC|TD|TB|TA)[-－]?\d+|广告|宣传片|垫播|精彩节目")

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            filtered = 0
            for day in ctx.dates:
                url = f"https://p.cztv.com/api/paas/program/{cid}/{day:%Y%m%d}"
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            url, headers={"Referer": "https://www.cztv.com/"}
                        )
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload = response.json()
                except Exception:
                    errors += 1
                    continue
                content = payload.get("content") or {}
                stations = content.get("list") or []
                if not stations:
                    continue
                for raw in stations[0].get("list", []) or []:
                    title = clean_title(str(raw.get("program_title", "")))
                    if self.AD_PATTERN.search(title) or is_placeholder_title(title):
                        filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(int(raw["play_time"]) / 1000)
                        duration = int(raw["duration"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if duration <= 0:
                        continue
                    end = start + timedelta(milliseconds=duration)
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="浙江台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows or filtered:
                await ctx.log(
                    "fetch", f"{name} · {len(rows)} 条（过滤广告/占位 {filtered} 条）", "info"
                )
            elif errors:
                await ctx.log("fetch", f"{name} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.filtered += filtered
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class GXTVCollector:
    CHANNELS = (
        ("1", "广西卫视"),
        ("2", "综艺旅游频道"),
        ("3", "都市频道"),
        ("4", "新闻频道"),
        ("5", "影视频道"),
        ("6", "乐思购频道"),
        ("7", "国际频道"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                body = {
                    "channelName": name,
                    "dateStr": day.isoformat(),
                    "programName": "",
                    "deptId": "0a509685ba1a11e884e55cf3fc49331c",
                    "platformId": "bd7d620a502d43c09b35469b3cd8c211",
                }
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.post(
                            "https://api2019.gxtv.cn/memberApi/programList/selectListByChannelId",
                            data=body,
                            headers={
                                "Referer": "https://program.gxtv.cn/",
                                "Origin": "https://program.gxtv.cn",
                            },
                        )
                    if response.status_code != 200:
                        errors += 1
                        continue
                    payload = response.json()
                except Exception:
                    errors += 1
                    continue
                if payload.get("message") == "暂无数据":
                    continue
                for raw in payload.get("data", []) or []:
                    title = clean_title(str(raw.get("programName", "")))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = parse_local_datetime(raw["programTime"])
                        duration = int(raw.get("programmeLength") or 0)
                    except (KeyError, ValueError):
                        continue
                    if duration <= 0:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="广西台",
                            title=title,
                            start_time=start,
                            end_time=start + timedelta(seconds=duration),
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            elif errors:
                await ctx.log("fetch", f"{name} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class XiamenCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    "https://mapi1.kxm.xmtv.cn/api/v1/tvshow_share.php?channel_id=84"
                )
            response.raise_for_status()
            items = response.json()
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "厦门卫视 · 请求失败", "warn")
            return result
        rows: list[RawProgram] = []
        for raw in items:
            title = clean_title(str(raw.get("theme", "")))
            if is_placeholder_title(title) or raw.get("channel_name") != "厦门卫视":
                continue
            try:
                start = epoch_to_utc(raw["start_time"])
                end = epoch_to_utc(raw["end_time"])
            except (KeyError, TypeError, ValueError):
                continue
            if end <= start:
                continue
            rows.append(
                RawProgram(
                    source_channel_id="84",
                    channel_name="厦门卫视",
                    group_name="厦门台",
                    title=title,
                    start_time=start,
                    end_time=end,
                )
            )
        await ctx.log("fetch", f"厦门卫视 · {len(rows)} 条", "info")
        result.programs.extend(rows)
        return result


class M2OFragmentCollector:
    provider = ""
    base_url = ""
    group_name = ""
    channels: tuple[tuple[str, str], ...] = ()

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            errors = 0
            for day in ctx.dates:
                value = day.isoformat()
                url = (
                    f"{self.base_url}/m2o/program_switch.php"
                    f"?channel_id={cid}&play_time=0&dates={value}&shownums=7"
                )
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(url)
                    if response.status_code != 200:
                        errors += 1
                        continue
                    soup = BeautifulSoup(response.text, "html.parser")
                except Exception:
                    errors += 1
                    continue
                rows.extend(self._parse_channel(soup, cid, name, day, ctx, result))
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            elif errors:
                await ctx.log("fetch", f"{name} · 请求失败 {errors} 次", "warn")
            result.programs.extend(rows)
            result.errors += errors

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.channels))
        return result

    def _parse_channel(
        self,
        soup: BeautifulSoup,
        cid: str,
        name: str,
        day: date,
        ctx: CollectContext,
        result: CollectorResult,
    ) -> list[RawProgram]:
        hidden_name = soup.find("input", {"id": "now_ch_name"})
        channel_name = (hidden_name.get("value") if hidden_name else name) or name
        entries: dict[time, str] = {}
        for li in soup.select("#liveSchedule li"):
            time_span = li.find("span", class_="time")
            if not time_span:
                continue
            try:
                hour, minute = (int(part) for part in time_span.get_text(strip=True).split(":")[:2])
            except (TypeError, ValueError):
                continue
            title = clean_title(
                " ".join(
                    text
                    for text in li.stripped_strings
                    if text not in {"当前直播", time_span.get_text(strip=True)}
                )
            )
            if not title or is_placeholder_title(title):
                result.filtered += 1
                continue
            entries[time(hour, minute)] = title
        if not entries:
            return []
        ordered = sorted(entries.items())
        rows: list[RawProgram] = []
        next_midnight = local_midnight(day + timedelta(days=1))
        for index, (clock, title) in enumerate(ordered):
            start = datetime.combine(day, clock, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
            if index + 1 < len(ordered):
                end = datetime.combine(day, ordered[index + 1][0], tzinfo=LOCAL_TZ).astimezone(
                    timezone.utc
                )
            else:
                end = next_midnight.astimezone(timezone.utc)
            if end <= start:
                continue
            rows.append(
                RawProgram(
                    source_channel_id=cid,
                    channel_name=channel_name,
                    group_name=self.group_name,
                    title=title,
                    start_time=start,
                    end_time=end,
                )
            )
        return rows


class XianCollector(M2OFragmentCollector):
    provider = "xian_tv"
    base_url = "https://v.xiancity.cn"
    group_name = "西安台"
    channels = (
        ("10", "新闻综合频道"),
        ("4", "白鸽都市频道"),
        ("5", "商务资讯频道"),
        ("6", "文化影视频道"),
    )


class HarbinCollector(M2OFragmentCollector):
    provider = "harbin_tv"
    base_url = "https://www.hrbtv.net"
    group_name = "哈尔滨台"
    channels = (
        ("3", "新闻综合频道"),
        ("5", "影视频道"),
        ("7", "生活频道"),
    )


WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


class SuzhouCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        try:
            async with ctx.semaphore:
                response = await ctx.client.get("https://www.csztv.cn/dspd/jmsjb/index.shtml")
            response.raise_for_status()
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "苏州台节目表 · 请求失败", "warn")
            return result
        soup = BeautifulSoup(response.text, "html.parser")
        tablists = soup.select("#tablist1 .tablist")
        if not tablists:
            result.errors += 1
            await ctx.log("fetch", "苏州台节目表 · 页面结构未识别", "warn")
            return result
        for index, tab in enumerate(tablists[:5], start=1):
            name = f"苏州{index}套"
            weekly: dict[str, list[tuple[int, str]]] = {}
            for table in tab.find_all("table"):
                heading = table.find("th")
                if not heading:
                    continue
                weekday = clean_title(heading.get_text(" ", strip=True))
                entries: dict[int, str] = {}
                for tr in table.find_all("tr"):
                    cells = tr.find_all("td")
                    if len(cells) < 2:
                        continue
                    time_text = clean_title(cells[0].get_text(" ", strip=True))
                    title = clean_title(cells[1].get_text(" ", strip=True))
                    if not time_text or not title:
                        continue
                    try:
                        hour, minute = (int(part) for part in time_text.split(":")[:2])
                    except (TypeError, ValueError):
                        continue
                    if hour > 24 or (hour == 24 and minute > 0):
                        continue
                    if is_placeholder_title(title):
                        continue
                    entries[hour * 60 + minute] = title
                weekly[weekday] = sorted(entries.items())
            rows: list[RawProgram] = []
            for day in ctx.dates:
                entries = weekly.get(WEEKDAYS[day.weekday()], [])
                next_midnight = local_midnight(day + timedelta(days=1)).astimezone(timezone.utc)
                for i, (minutes, title) in enumerate(entries):
                    start = (
                        local_midnight(day) + timedelta(minutes=minutes)
                    ).astimezone(timezone.utc)
                    if i + 1 < len(entries):
                        end = (
                            local_midnight(day) + timedelta(minutes=entries[i + 1][0])
                        ).astimezone(timezone.utc)
                    else:
                        end = next_midnight
                    if end <= start:
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=str(index),
                            channel_name=name,
                            group_name="苏州台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            await ctx.log("fetch", f"{name} · {len(rows)} 条（周模板）", "info")
            result.programs.extend(rows)
        return result


class SNRTCollector:
    CHANNELS = (
        ("star", "陕西卫视"),
        ("1", "新闻资讯"),
        ("2", "都市青春"),
        ("3", "银龄频道"),
        ("5", "秦腔频道"),
        ("7", "体育休闲"),
        ("11", "移动电视"),
        ("nl", "农林卫视"),
    )

    @staticmethod
    def _hm(day: date, value: str) -> datetime:
        if value.strip() == "24:00":
            return local_midnight(day + timedelta(days=1))
        return parse_local_hm(day, value)

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        today = ctx.dates[0]

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        "https://qidian.sxtvs.com/api/v3/program/tv",
                        params={"channel": cid},
                        headers={"Referer": "http://live.snrtv.com/"},
                    )
                response.raise_for_status()
                match = re.search(
                    r"snr_Playlist\s*=\s*(\[.*\])\s*;?\s*$",
                    response.text,
                    re.S,
                )
                if not match:
                    raise ValueError("snr_Playlist not found")
                items = json.loads(match.group(1))
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求或解析失败", "warn")
                return

            filtered = 0
            for item in items:
                title = clean_title(str(item.get("name") or ""))
                if is_placeholder_title(title):
                    filtered += 1
                    continue
                start_value = str(item.get("start") or "")
                end_value = str(item.get("end") or "")
                if not start_value or not end_value:
                    filtered += 1
                    continue
                try:
                    start = self._hm(today, start_value)
                    end = self._hm(today, end_value)
                except ValueError:
                    filtered += 1
                    continue
                if end <= start:
                    end = end + timedelta(days=1)
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="陕西台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            result.filtered += filtered
            await ctx.log(
                "fetch",
                f"{name} · {len(rows)} 条（当日节目单）",
                "info",
            )
            result.programs.extend(rows)

        for cid, name in self.CHANNELS:
            await one_channel(cid, name)
        return result


TIANJIN_CHANNELS = (
    ("ws", "天津卫视", "http://tjtv.enorth.com.cn/jmsj/jmsj_ws.html"),
    ("xw", "新闻频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_xw.html"),
    ("wy", "文艺频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_wy.html"),
    ("ys", "影视频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_ys.html"),
    ("ds", "都市频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_ds.html"),
    ("ty", "体育频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_ty.html"),
    ("jy", "教育频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_jy.html"),
    ("gw", "购物频道", "http://tjtv.enorth.com.cn/jmsj/jmsj_gw.html"),
)
TIANJIN_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
TIANJIN_FILLERS = {"连接下一天"}


class TianjinCollector:
    @staticmethod
    def _parse_week(text: str) -> dict[str, tuple[list[tuple[int, str]], list[tuple[int, str]]]]:
        weekly: dict[str, tuple[list[tuple[int, str]], list[tuple[int, str]]]] = {}
        for match in re.finditer(
            r"<!--(周[一二三四五六日])-->(.*?)(?=<!--周[一二三四五六日]-->|</td>)",
            text,
            re.S,
        ):
            weekday = match.group(1)
            plain = (
                BeautifulSoup(match.group(2), "html.parser")
                .get_text("\n")
                .replace("\u3000", " ")
            )
            entries: list[tuple[int, str]] = []
            for line in plain.splitlines():
                line = re.sub(r"\s+", " ", line).strip()
                time_match = re.match(r"^(\d{1,2})\s*[:：]\s*(\d{2})\s*(.*)$", line)
                if not time_match:
                    continue
                hour = int(time_match.group(1))
                minute = int(time_match.group(2))
                title = time_match.group(3).strip()
                if hour > 23 or minute > 59 or not title:
                    continue
                title = re.sub(
                    r"\s*\d+\s*[’']\s*(?:\d+\s*[”\"])?\s*$",
                    "",
                    title,
                ).strip()
                if not title or title in TIANJIN_FILLERS:
                    continue
                if is_placeholder_title(title):
                    continue
                entries.append((hour * 60 + minute, title))
            split = len(entries)
            for index in range(1, len(entries)):
                if entries[index][0] < entries[index - 1][0]:
                    split = index
                    break
            weekly[weekday] = (entries[:split], entries[split:])
        return weekly

    @staticmethod
    def _sync_date(text: str) -> datetime | None:
        matches = re.findall(
            r'sync_date="(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"',
            text,
        )
        if not matches:
            return None
        try:
            return datetime.strptime(matches[-1], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=LOCAL_TZ
            )
        except ValueError:
            return None

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str, url: str) -> None:
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        url,
                        headers={"Referer": "http://tjtv.enorth.com.cn/"},
                    )
                response.raise_for_status()
                text = response.content.decode("gb18030", errors="replace")
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败", "warn")
                return
            weekly = self._parse_week(text)
            if not weekly:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 页面结构未识别", "warn")
                return
            sync = self._sync_date(text)
            if sync and datetime.now(LOCAL_TZ) - sync > timedelta(days=10):
                await ctx.log("fetch", f"{name} · 页面同步时间较旧：{sync:%Y-%m-%d}", "warn")

            rows: list[RawProgram] = []
            for day in ctx.dates:
                wd = TIANJIN_WEEKDAYS[day.weekday()]
                prev_wd = TIANJIN_WEEKDAYS[(day.weekday() - 1) % 7]
                head, tail = weekly.get(wd, ([], []))
                previous_tail = weekly.get(prev_wd, ([], []))[1]
                entries = previous_tail + head
                if not entries:
                    continue
                for index, (minutes, title) in enumerate(entries):
                    start = local_midnight(day) + timedelta(minutes=minutes)
                    if index + 1 < len(entries):
                        end = local_midnight(day) + timedelta(minutes=entries[index + 1][0])
                    elif tail:
                        end = local_midnight(day + timedelta(days=1)) + timedelta(
                            minutes=tail[0][0]
                        )
                    else:
                        end = local_midnight(day + timedelta(days=1))
                    if end <= start:
                        end = end + timedelta(days=1)
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="天津台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            await ctx.log("fetch", f"{name} · {len(rows)} 条（周模板）", "info")
            result.programs.extend(rows)

        await asyncio.gather(
            *(one_channel(cid, name, url) for cid, name, url in TIANJIN_CHANNELS)
        )
        return result


class JiangmenCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    "http://db.jmtv.cn/epg/4x3T0dO.json",
                    params={"callback": "liveList.jsonpCallback"},
                    headers={"Referer": "http://www.jmradio.com/"},
                )
            response.raise_for_status()
            items = _extract_jsonp(response.text)
            if not isinstance(items, list):
                raise ValueError("program list is not an array")
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "江门台节目单 · 请求失败", "warn")
            return result

        rows: list[RawProgram] = []
        for item in items:
            title = clean_title(str(item.get("name") or ""))
            if is_placeholder_title(title):
                result.filtered += 1
                continue
            try:
                start = parse_local_datetime(str(item.get("start_time") or ""))
                end = parse_local_datetime(str(item.get("end_time") or ""))
            except (TypeError, ValueError):
                result.filtered += 1
                continue
            if end <= start:
                continue
            rows.append(
                RawProgram(
                    source_channel_id="4x3T0dO",
                    channel_name="江门综合频道",
                    group_name="江门台",
                    title=title,
                    start_time=start,
                    end_time=end,
                )
            )
        await ctx.log("fetch", f"江门综合频道 · {len(rows)} 条", "info")
        result.programs.extend(rows)
        return result


BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class XJTVCollector:
    CHANNELS = (
        ("1", "新疆卫视"),
        ("3", "维吾尔语新闻综合频道"),
        ("4", "哈萨克语新闻综合频道"),
        ("16", "汉语综艺频道"),
        ("17", "维吾尔语影视频道"),
        ("21", "汉语体育健康频道"),
    )

    @staticmethod
    def _end(day: date, value: str) -> datetime:
        text = value.strip()
        if text in {"24:00", "24:00:00"}:
            return local_midnight(day + timedelta(days=1))
        return parse_local_hm(day, text) + timedelta(minutes=1)

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://slstapi.xjtvs.com.cn/api/TVLiveV100/TVGuideList",
                            params={
                                "tvChannelId": cid,
                                "date": day.isoformat(),
                                "json": "true",
                            },
                            headers={"Referer": "https://www.xjtvs.com.cn/"},
                        )
                    response.raise_for_status()
                    items = response.json().get("data") or []
                    if not isinstance(items, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in items:
                    title = clean_title(str(item.get("Name") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    start_value = str(item.get("StartTime") or "").strip()
                    end_value = str(item.get("EndTime") or "").strip()
                    if not start_value or not end_value:
                        result.filtered += 1
                        continue
                    try:
                        start = parse_local_hm(day, start_value)
                        end = self._end(day, end_value)
                    except ValueError:
                        result.filtered += 1
                        continue
                    if end <= start:
                        end = end + timedelta(days=1)
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="新疆台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class YNTVCollector:
    CHANNELS = (
        ("yunnanweishi", "云南卫视"),
        ("yunnandushi", "云南都市"),
        ("yunnangonggong", "康旅频道"),
        ("yunnanguoji", "澜湄国际"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(web_name: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://yntv-api.yntv.cn/index/jmd/getJmd",
                            params={"name": web_name, "da": day.isoformat()},
                            headers={
                                "Referer": "https://www.yntv.cn/live.html",
                                "User-Agent": BROWSER_UA,
                            },
                        )
                    response.raise_for_status()
                    items = response.json().get("lists") or []
                    if not isinstance(items, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in items:
                    title = clean_title(str(item.get("name") or ""))
                    title = re.sub(r"^\d{1,2}:\d{2}\s*", "", title)
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start_ts = int(item["start"])
                        duration = int(item.get("duration") or 0)
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if duration <= 0:
                        result.filtered += 1
                        continue
                    start = epoch_to_utc(start_ts)
                    end = epoch_to_utc(start_ts + duration)
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=web_name,
                            channel_name=name,
                            group_name="云南台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(web_name, name) for web_name, name in self.CHANNELS))
        return result


class NXTVCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    "https://api.ningxiahuangheyun.com/",
                    params={"mod": "get_appdata", "appid": "nxtv"},
                )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errcode") != 200:
                raise ValueError(payload.get("errmsg") or "unexpected errcode")
            menu = (payload.get("data") or {}).get("menu") or []
            if not isinstance(menu, list):
                raise ValueError("menu is not an array")
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "宁夏黄河云节目单 · 请求失败", "warn")
            return result

        for channel in menu:
            if channel.get("types") != "tvpro":
                continue
            cid = str(channel.get("ename") or "").strip()
            name = clean_title(str(channel.get("name") or ""))
            if not cid or not name:
                continue
            rows: list[RawProgram] = []
            for item in channel.get("playbill") or []:
                title = clean_title(str(item.get("name") or ""))
                if is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    start = epoch_to_utc(item["stimestamp"])
                    end = epoch_to_utc(item["otimestamp"])
                except (KeyError, TypeError, ValueError):
                    result.filtered += 1
                    continue
                if end <= start:
                    result.filtered += 1
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="宁夏台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
                result.programs.extend(rows)
        return result


class ShandongCollector:
    CHANNELS = (
        ("24", "山东卫视"),
        ("25", "齐鲁频道"),
        ("31", "山东新闻"),
        ("26", "山东体育休闲"),
        ("29", "山东生活"),
        ("28", "山东综艺"),
        ("30", "山东农科"),
        ("27", "山东文旅"),
        ("32", "山东少儿"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://sdxw.iqilu.com/v1/app/play/program/qilu",
                            params={"channelID": cid, "date": day.isoformat()},
                            headers={"Referer": "https://v.iqilu.com/"},
                        )
                    response.raise_for_status()
                    infos = ((response.json().get("data") or {}).get("infos")) or []
                    if not isinstance(infos, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in infos:
                    title = clean_title(str(item.get("name") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(item["begintime"])
                        end = epoch_to_utc(item["endtime"])
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="山东台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class NanjingCollector:
    CHANNELS = (
        ("109152", "39", "南京新闻综合"),
        ("109153", "40", "南京教育科技"),
        ("110094", "42", "南京十八·生活"),
        ("110093", "43", "南京文旅纪录"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(content_id: str, task_id: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                gettime = int(
                    (local_midnight(day) + timedelta(hours=12)).timestamp()
                )
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://apigateway.nbs.cn/Liveprogram/getEPGByTaskId",
                            params={
                                "taskId": task_id,
                                "contentid": content_id,
                                "gettime": gettime,
                            },
                            headers={"Referer": "https://m2.nbs.cn/"},
                        )
                    response.raise_for_status()
                    data = response.json().get("data") or []
                    if not isinstance(data, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in data:
                    title = clean_title(str(item.get("name") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(item["start_time"])
                        end = epoch_to_utc(item["end_time"])
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=content_id,
                            channel_name=name,
                            group_name="南京台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(
            *(one_channel(content_id, task_id, name) for content_id, task_id, name in self.CHANNELS)
        )
        return result


class QingdaoCollector:
    CHANNELS = (
        ("1", "青岛新闻综合"),
        ("2", "青岛生活服务"),
        ("3", "青岛影视"),
        ("4", "青岛都市"),
        ("6", "青岛教育"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        for cid, name in self.CHANNELS:
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        "https://video10.qtv.com.cn/api/v1/bls_adapters",
                        params={
                            "channel": cid,
                            "days": 1,
                            "callback": "success_jsonp_callback",
                        },
                        headers={
                            "Referer": "https://www.qtv.com.cn/live/tv/",
                            "Origin": "https://www.qtv.com.cn",
                        },
                    )
                response.raise_for_status()
                text = response.text.strip()
                start = text.find("(")
                end = text.rfind(")")
                if start < 0 or end <= start:
                    raise ValueError("JSONP payload not found")
                payload = json.loads(text[start + 1 : end])
                items = payload.get("epg_data") or []
                if not isinstance(items, list):
                    raise ValueError("program list is not an array")
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败", "warn")
                continue

            rows: list[RawProgram] = []
            for item in items:
                if item.get("visible") is False:
                    result.filtered += 1
                    continue
                title = clean_title(str(item.get("name") or ""))
                if is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    start = epoch_to_utc(item["start_time"])
                    end = epoch_to_utc(item["end_time"])
                except (KeyError, TypeError, ValueError):
                    result.filtered += 1
                    continue
                if end <= start:
                    result.filtered += 1
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="青岛台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)
        return result


class YangzhouCollector:
    CHANNELS = (
        ("235", "扬州新闻"),
        ("291", "扬州民生"),
        ("290", "江都频道"),
        ("292", "邗江频道"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                params = {
                    "channelId": cid,
                    "idx": 0,
                    "size": 200,
                    "startTime": f"{day:%Y%m%d}000000",
                    "endTime": f"{day:%Y%m%d}235959",
                }
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://vapp.96189.com/setsail/external/externalService",
                            params={
                                "service": "getProgramList",
                                "params": json.dumps(params, separators=(",", ":")),
                                "apiVersion": "2.9",
                            },
                            headers={"Referer": "https://share.96189.com/"},
                        )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("state") != 1000:
                        raise ValueError("unexpected state")
                    data = (payload.get("data") or {}).get("rows") or []
                    if not isinstance(data, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in data:
                    title = clean_title(str(item.get("programName") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = datetime.strptime(
                            str(item["startTime"]), "%Y%m%d%H%M%S"
                        ).replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc)
                        end = datetime.strptime(
                            str(item["endTime"]), "%Y%m%d%H%M%S"
                        ).replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc)
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if start.astimezone(LOCAL_TZ).date() != day:
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="扬州台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class ShaoxingCollector:
    CHANNELS = (
        ("78", "绍兴新闻综合"),
        ("75", "绍兴公共"),
        ("74", "绍兴文化影视"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                start_ts = int(local_midnight(day).timestamp())
                end_ts = int(local_midnight(day + timedelta(days=1)).timestamp())
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            "https://app.shaoxing.com.cn/video/player/playbill",
                            params={
                                "stream_id": cid,
                                "site_id": 10001,
                                "start_time": start_ts,
                                "end_time": end_ts,
                            },
                            headers={"Referer": "https://www.shaoxing.com.cn/"},
                        )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("state") is not True:
                        raise ValueError("unexpected state")
                    data = payload.get("data") or []
                    if not isinstance(data, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in data:
                    title = clean_title(str(item.get("name") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(item["starttime"])
                        end = epoch_to_utc(item["endtime"])
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="绍兴台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class ShanghaiEduCollector:
    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    "https://api.setv.sh.cn/getLatestEPG",
                    headers={"Referer": "https://www.setv.sh.cn/"},
                )
            response.raise_for_status()
            items = response.json().get("data") or []
            if not isinstance(items, list):
                raise ValueError("program list is not an array")
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "上海教育电视台 · 请求失败", "warn")
            return result

        by_day: dict[date, list[tuple[datetime, str]]] = {}
        for item in items:
            title = clean_title(str(item.get("title") or ""))
            if is_placeholder_title(title):
                result.filtered += 1
                continue
            try:
                start = epoch_to_utc(item["time"])
            except (KeyError, TypeError, ValueError):
                result.filtered += 1
                continue
            by_day.setdefault(start.astimezone(LOCAL_TZ).date(), []).append((start, title))

        rows: list[RawProgram] = []
        for day in sorted(by_day):
            entries = sorted(by_day[day], key=lambda item: item[0])
            for index, (start, title) in enumerate(entries):
                if index + 1 < len(entries):
                    end = entries[index + 1][0]
                else:
                    end = local_midnight(day + timedelta(days=1)).astimezone(timezone.utc)
                if end <= start:
                    result.filtered += 1
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id="setv",
                        channel_name="上海教育电视台",
                        group_name="上海台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
        if rows:
            await ctx.log("fetch", f"上海教育电视台 · {len(rows)} 条", "info")
        result.programs.extend(rows)
        return result


class YicaiCollector:
    CHANNELS = (
        ("105", "第一财经"),
        ("104", "东方财经"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        for cid, name in self.CHANNELS:
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        "https://vmsapi.yicai.com/epg/api/tv_program",
                        params={"channel": cid, "days": 7},
                        headers={"Referer": "https://www.yicai.com/tv/"},
                    )
                response.raise_for_status()
                items = response.json().get("epg_data") or []
                if not isinstance(items, list):
                    raise ValueError("program list is not an array")
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败", "warn")
                continue
            rows: list[RawProgram] = []
            for item in items:
                title = clean_title(str(item.get("name") or ""))
                if is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    start = epoch_to_utc(item["start_time"])
                    end = epoch_to_utc(item["end_time"])
                except (KeyError, TypeError, ValueError):
                    result.filtered += 1
                    continue
                if end <= start:
                    result.filtered += 1
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="上海台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)
        return result


class CloudLiveCollector:
    BASE_URL = ""
    COMPANY_ID: int | None = None
    TENANT_ID: str | None = None
    APP_SECRET: str | None = None
    SECRET_TOPIC_ID: str | None = None
    REFERER = ""
    ORIGIN: str | None = None
    GROUP_NAME = ""
    CHANNELS: tuple[tuple[str, str], ...] = ()

    def _headers(self) -> dict[str, str]:
        headers = {"Referer": self.REFERER}
        if self.ORIGIN:
            headers["Origin"] = self.ORIGIN
        return headers

    async def _secret(self, ctx: CollectContext) -> str | None:
        if self.APP_SECRET:
            return self.APP_SECRET
        if not self.SECRET_TOPIC_ID:
            return None
        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    f"{self.BASE_URL}/api/topic/business",
                    params={
                        "topic_id": self.SECRET_TOPIC_ID,
                        "preview": "",
                        "company_id": self.COMPANY_ID,
                    },
                    headers=self._headers(),
                )
            response.raise_for_status()
            payload = response.json()
            if payload.get("error_code") != 200:
                raise ValueError(payload.get("error_message") or "unexpected error_code")
            secret = (payload.get("result") or {}).get("app_secret")
            return str(secret) if secret else None
        except Exception:
            return None

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        secret = await self._secret(ctx)
        if not secret:
            result.errors += 1
            await ctx.log("fetch", "官方客户端凭据获取失败", "warn")
            return result

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                params: dict[str, Any] = {
                    "topic_id": cid,
                    "date": day.isoformat(),
                    "app_secret": secret,
                }
                if self.COMPANY_ID is not None:
                    params["company_id"] = self.COMPANY_ID
                if self.TENANT_ID is not None:
                    params["tenant_id"] = self.TENANT_ID
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            f"{self.BASE_URL}/api/topic/program/list",
                            params=params,
                            headers=self._headers(),
                        )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("error_code") != 200:
                        raise ValueError(
                            payload.get("error_message") or "unexpected error_code"
                        )
                    items = payload.get("result") or []
                    if not isinstance(items, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in items:
                    title = clean_title(str(item.get("title") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(item["star_time_timestamp"])
                        end = epoch_to_utc(item["end_time_timestamp"])
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name=self.GROUP_NAME,
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class FujianCollector(CloudLiveCollector):
    BASE_URL = "https://mapi-plus.fjtv.net/cloudlive-manage-mapi"
    COMPANY_ID = 468
    TENANT_ID = "0"
    SECRET_TOPIC_ID = "665248990102917120"
    REFERER = "https://live.fjtv.net/"
    GROUP_NAME = "福建台"
    CHANNELS = (
        ("665248990102917120", "福建综合"),
        ("665248966136664064", "东南卫视"),
        ("665248914378952704", "福建新闻"),
        ("665248752898248704", "福建文旅体育"),
        ("665248553475870720", "福建少儿"),
        ("665248523855695872", "海峡卫视"),
    )


class YanchengCollector(CloudLiveCollector):
    BASE_URL = "https://frontendyc.0515yc.cn/cloudlive-manage-mapi"
    APP_SECRET = "f3dc7c3fd7023212d427a2dab65b6931"
    REFERER = "https://www.0515yc.cn/"
    ORIGIN = "https://www.0515yc.cn"
    GROUP_NAME = "盐城台"
    CHANNELS = (
        ("593799805264744448", "盐城电视一套"),
        ("593800300318445568", "盐城电视二套"),
    )


class ShishiCollector(CloudLiveCollector):
    BASE_URL = "https://mapi-new.chinashishi.net/cloudlive-manage-mapi"
    COMPANY_ID = 492
    APP_SECRET = "5c03f9843fa239c14b52222e83098919"
    REFERER = "https://www.chinashishi.net/"
    GROUP_NAME = "石狮台"
    CHANNELS = (("662611405685436416", "石狮新闻综合频道"),)


class QuanzhouCollector:
    CHANNELS = (
        (
            "news",
            "泉州新闻综合",
            "/index/Medias/index/media_id/wq95wqbDnMKyd8KiwqzChnt0w5nChcKowoHCoQ/stream_name/news.html",
        ),
        (
            "mny",
            "泉州闽南语",
            "/index/Medias/index/media_id/wq95wqbDnMKyd8KiwqzChnt0w5nChcKofcKh/stream_name/mny.html",
        ),
    )
    DOMAINS = (
        "https://wxqz2.qztv.cn",
        "https://www.qztv.cn",
        "https://control-center.qztv.cn",
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str, path: str) -> None:
            text: str | None = None
            for domain in self.DOMAINS:
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            f"{domain}{path}",
                            headers={"Referer": "https://www.qztv.cn/"},
                        )
                    body = response.text
                    if (
                        response.status_code == 200
                        and "aliyun_waf" not in body.lower()
                        and "人机验证" not in body
                    ):
                        text = body
                        break
                except Exception:
                    continue
            if text is None:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败或被防护拦截", "warn")
                return

            soup = BeautifulSoup(text, "html.parser")
            dates = [
                node.get_text(strip=True)
                for node in soup.select(".z-tabs-tab #day")
            ]
            panes = soup.select(".z-tabs-content .z-tabs-pane")[: len(dates)]
            rows: list[RawProgram] = []
            for date_text, pane in zip(dates, panes):
                try:
                    day = date.fromisoformat(date_text)
                except ValueError:
                    continue
                for li in pane.select("ul.play-list2 li"):
                    time_node = li.select_one(".time")
                    program_node = li.select_one(".program")
                    if not time_node or not program_node:
                        continue
                    title = clean_title(program_node.get_text(" ", strip=True))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    time_text = time_node.get_text(strip=True)
                    match = re.match(
                        r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$",
                        time_text,
                    )
                    if not match:
                        result.filtered += 1
                        continue
                    try:
                        start = parse_local_hm(day, f"{match.group(1)}:{match.group(2)}")
                        end = parse_local_hm(day, f"{match.group(3)}:{match.group(4)}")
                    except ValueError:
                        result.filtered += 1
                        continue
                    if end <= start:
                        end = end + timedelta(days=1)
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="泉州台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(
            *(one_channel(cid, name, path) for cid, name, path in self.CHANNELS)
        )
        return result


class LiangshanCollector:
    CHANNELS = (
        ("114103", "凉山新闻综合"),
        ("115044", "凉山彝语综合"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            f"https://m.i0834.cn/v2/cms/public/lives/{cid}/playlists",
                            params={"start": day.isoformat(), "limit": 1},
                            headers={"Referer": "https://m.i0834.cn/"},
                        )
                    response.raise_for_status()
                    payload = response.json()
                    items = payload.get(day.isoformat())
                    if items is None and payload:
                        items = next(iter(payload.values()))
                    if not isinstance(items, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in items:
                    title = clean_title(str(item.get("name") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    try:
                        start = epoch_to_utc(item["start_time"])
                        end = epoch_to_utc(item["stop_time"])
                    except (KeyError, TypeError, ValueError):
                        result.filtered += 1
                        continue
                    if end <= start:
                        result.filtered += 1
                        continue
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name="凉山台",
                            title=title,
                            start_time=start,
                            end_time=end,
                        )
                    )
            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in self.CHANNELS))
        return result


class WuxiCollector:
    CHANNELS = (
        ("2", "无锡新闻综合频道"),
        ("3", "无锡电视娱乐频道"),
        ("4", "无锡都市资讯频道"),
        ("5", "无锡电视生活频道"),
        ("6", "无锡电视5频道"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        day = ctx.dates[0]
        for cid, name in self.CHANNELS:
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        "https://v2.thmz.com/m2o/program_switch.php",
                        params={
                            "channel_id": cid,
                            "play_time": 0,
                            "dates": day.isoformat(),
                            "shownums": 7,
                        },
                        headers={"Referer": "https://v2.thmz.com/"},
                    )
                response.raise_for_status()
                text = response.text
                if "云防护" in text or "ChallengeForm" in text:
                    raise ValueError("WAF challenge")
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败或被防护拦截", "warn")
                continue

            soup = BeautifulSoup(text, "html.parser")
            entries: list[tuple[int, str]] = []
            for li in soup.select("#liveSchedule li"):
                time_node = li.select_one(".time")
                if not time_node:
                    continue
                time_text = time_node.get_text(strip=True)
                strings = [item.strip() for item in li.stripped_strings if item.strip()]
                try:
                    time_index = strings.index(time_text)
                except ValueError:
                    continue
                title = clean_title(" ".join(strings[time_index + 1 :]))
                if not title or is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    hour, minute = (int(part) for part in time_text.split(":")[:2])
                except (TypeError, ValueError):
                    result.filtered += 1
                    continue
                if hour > 23 or minute > 59:
                    result.filtered += 1
                    continue
                minutes = hour * 60 + minute
                if entries and entries[-1][0] == minutes:
                    entries[-1] = (minutes, title)
                else:
                    entries.append((minutes, title))

            rows: list[RawProgram] = []
            for index, (minutes, title) in enumerate(entries):
                start = local_midnight(day) + timedelta(minutes=minutes)
                if index + 1 < len(entries):
                    end = local_midnight(day) + timedelta(minutes=entries[index + 1][0])
                else:
                    end = local_midnight(day + timedelta(days=1))
                if end <= start:
                    end = end + timedelta(days=1)
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="无锡台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条（当日）", "info")
            result.programs.extend(rows)
        return result


class FuzhouCollector:
    CHANNELS = (
        ("804", "福州综合"),
        ("801", "福州生活"),
    )

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        for cid, name in self.CHANNELS:
            try:
                async with ctx.semaphore:
                    response = await ctx.client.get(
                        "https://app.zohi.tv/video/player/playbill",
                        params={"stream_id": cid, "site_id": 10001},
                        headers={"Referer": "https://www.zohi.tv/"},
                    )
                response.raise_for_status()
                payload = response.json()
                if payload.get("state") is not True:
                    raise ValueError("unexpected state")
                items = payload.get("data") or []
                if not isinstance(items, list):
                    raise ValueError("program list is not an array")
            except Exception:
                result.errors += 1
                await ctx.log("fetch", f"{name} · 请求失败", "warn")
                continue

            rows: list[RawProgram] = []
            for item in items:
                title = clean_title(str(item.get("name") or ""))
                if is_placeholder_title(title):
                    result.filtered += 1
                    continue
                try:
                    start = epoch_to_utc(item["starttime"])
                    end = epoch_to_utc(item["endtime"])
                except (KeyError, TypeError, ValueError):
                    result.filtered += 1
                    continue
                if end <= start:
                    result.filtered += 1
                    continue
                rows.append(
                    RawProgram(
                        source_channel_id=cid,
                        channel_name=name,
                        group_name="福州台",
                        title=title,
                        start_time=start,
                        end_time=end,
                    )
                )
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)
        return result


@dataclass(frozen=True)
class M2OPlusSite:
    base_url: str
    group_name: str
    include_ids: frozenset[str]


M2O_PLUS_SITES: dict[str, M2OPlusSite] = {
    "jlntv": M2OPlusSite(
        base_url="https://mapi.plus.jlntv.cn",
        group_name="吉林台",
        include_ids=frozenset({"24", "76", "32", "163", "168"}),
    ),
    "yqrtv": M2OPlusSite(
        base_url="https://mapi.yqrtv.com",
        group_name="阳泉台",
        include_ids=frozenset({"10"}),
    ),
    "jmtv": M2OPlusSite(
        base_url="https://mapi.jmtv.com.cn",
        group_name="荆门台",
        include_ids=frozenset({"4"}),
    ),
    "datong_tv": M2OPlusSite(
        base_url="https://mapi.dtradio.com.cn",
        group_name="大同台",
        include_ids=frozenset({"16", "8", "9"}),
    ),
    "xiamen_m2o": M2OPlusSite(
        base_url="https://mapi1.kxm.xmtv.cn",
        group_name="厦门台",
        include_ids=frozenset({"84", "16", "17"}),
    ),
    "xuzhou_tv": M2OPlusSite(
        base_url="https://mapi.huaihai.tv",
        group_name="徐州台",
        include_ids=frozenset({"46", "47", "48"}),
    ),
    "rizhao_tv": M2OPlusSite(
        base_url="https://mapi.rzw.com.cn",
        group_name="日照台",
        include_ids=frozenset({"6", "12"}),
    ),
    "lianyungang_tv": M2OPlusSite(
        base_url="https://mapi.lyg1.com",
        group_name="连云港台",
        include_ids=frozenset({"54", "55"}),
    ),
}


class M2OPlusCollector:
    @staticmethod
    def _hm(day: date, value: str) -> datetime:
        text = value.strip()
        if text.startswith("24:00"):
            return local_midnight(day + timedelta(days=1))
        return parse_local_hm(day, text)

    async def collect(self, ctx: CollectContext) -> CollectorResult:
        result = CollectorResult()
        site = M2O_PLUS_SITES.get(ctx.source.key)
        if site is None:
            result.errors += 1
            await ctx.log("fetch", f"未配置 M2OPlus 站点：{ctx.source.key}", "error")
            return result

        try:
            async with ctx.semaphore:
                response = await ctx.client.get(
                    f"{site.base_url}/api/v1/channel.php",
                    params={"is_audio": 0},
                )
            response.raise_for_status()
            items = response.json()
            if not isinstance(items, list):
                raise ValueError("channel list is not an array")
        except Exception:
            result.errors += 1
            await ctx.log("fetch", "频道列表请求失败", "warn")
            return result

        channels: list[tuple[str, str]] = []
        for item in items:
            cid = str(item.get("id") or "").strip()
            name = clean_title(str(item.get("name") or ""))
            if not cid or not name:
                continue
            if cid not in site.include_ids:
                continue
            channels.append((cid, name))

        if not channels:
            await ctx.log("fetch", "没有匹配的电视频道", "warn")
            return result

        base_day = ctx.dates[0]

        async def one_channel(cid: str, name: str) -> None:
            rows: list[RawProgram] = []
            channel_errors = 0
            for day in ctx.dates:
                zone = (day - base_day).days
                try:
                    async with ctx.semaphore:
                        response = await ctx.client.get(
                            f"{site.base_url}/api/v1/program.php",
                            params={"zone": zone, "channel_id": cid},
                        )
                    response.raise_for_status()
                    items = response.json()
                    if not isinstance(items, list):
                        raise ValueError("program list is not an array")
                except Exception:
                    channel_errors += 1
                    continue

                for item in items:
                    title = clean_title(str(item.get("theme") or ""))
                    if is_placeholder_title(title):
                        result.filtered += 1
                        continue
                    start_value = str(item.get("start") or "").strip()
                    end_value = str(item.get("end") or "").strip()
                    if not start_value or not end_value:
                        result.filtered += 1
                        continue
                    try:
                        start = self._hm(day, start_value)
                        end = self._hm(day, end_value)
                    except ValueError:
                        result.filtered += 1
                        continue
                    if end <= start:
                        end = end + timedelta(days=1)
                    rows.append(
                        RawProgram(
                            source_channel_id=cid,
                            channel_name=name,
                            group_name=site.group_name,
                            title=title,
                            start_time=start,
                            end_time=end,
                            description=str(item.get("subtopic") or "").strip() or None,
                        )
                    )

            if channel_errors:
                result.errors += channel_errors
                await ctx.log("fetch", f"{name} · {channel_errors} 天请求失败", "warn")
            if rows:
                await ctx.log("fetch", f"{name} · {len(rows)} 条", "info")
            result.programs.extend(rows)

        await asyncio.gather(*(one_channel(cid, name) for cid, name in channels))
        return result


OFFICIAL_COLLECTORS = {
    "cntv_cbox": CNTVCollector,
    "cgtn": CGTNCollector,
    "gdtv_epg": GDTVCollector,
    "sxtv": SXTVCollector,
    "hebtv": HEBTVCollector,
    "hnntv": HNNTVCollector,
    "cztv": CZTVCollector,
    "gxtv": GXTVCollector,
    "xiamen_tv": XiamenCollector,
    "xian_tv": XianCollector,
    "harbin_tv": HarbinCollector,
    "suzhou_tv": SuzhouCollector,
    "snrtv": SNRTCollector,
    "m2o_plus": M2OPlusCollector,
    "tianjin_tv": TianjinCollector,
    "jiangmen_tv": JiangmenCollector,
    "xjtv": XJTVCollector,
    "yntv": YNTVCollector,
    "nxtv": NXTVCollector,
    "iqilu": ShandongCollector,
    "njtv": NanjingCollector,
    "qtv": QingdaoCollector,
    "yangzhou_tv": YangzhouCollector,
    "shaoxing_tv": ShaoxingCollector,
    "setv": ShanghaiEduCollector,
    "yicai": YicaiCollector,
    "fjtv": FujianCollector,
    "yancheng_tv": YanchengCollector,
    "shishi_tv": ShishiCollector,
    "quanzhou_tv": QuanzhouCollector,
    "liangshan_tv": LiangshanCollector,
    "wuxi_tv": WuxiCollector,
    "fuzhou_tv": FuzhouCollector,
}
