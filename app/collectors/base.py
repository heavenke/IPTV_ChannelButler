from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from ..models import Source
from ..program_titles import to_simplified_title


LOCAL_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(slots=True)
class RawProgram:
    source_channel_id: str
    channel_name: str
    group_name: str
    title: str
    start_time: datetime
    end_time: datetime
    description: str | None = None


@dataclass
class CollectContext:
    source: Source
    dates: list[date]
    client: httpx.AsyncClient
    log: Callable[[str, str, str], Awaitable[None]]
    semaphore: asyncio.Semaphore
    window_start: datetime
    window_end: datetime


LogFn = Callable[[str, str, str], Awaitable[None]]


PLACEHOLDER_PATTERNS = [
    "精彩节目",
    "暂未提供节目预告信息",
    "暂未提供",
    "尚未提供",
    "暂无数据",
    "暂无资料",
    "暂无节目",
    "未知节目",
    "节目预告",
    "未能提供节目表",
    "无节目表",
    "无节目单",
    "no epg",
    "no program",
]


@lru_cache(maxsize=20000)
def _placeholder_value(title: str) -> str:
    return to_simplified_title(title).casefold()


def is_placeholder_title(title: str) -> bool:
    value = _placeholder_value(title)
    if not value:
        return True
    return any(pattern.casefold() in value for pattern in PLACEHOLDER_PATTERNS)


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=LOCAL_TZ)


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    start = local_midnight(day)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def parse_local_datetime(value: str) -> datetime:
    parsed = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
    return parsed.replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def parse_local_hm(day: date, value: str) -> datetime:
    hour, minute = (int(part) for part in value.strip().split(":")[:2])
    return datetime.combine(day, time(hour, minute), tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def epoch_to_utc(value: int | float | str) -> datetime:
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


def clean_title(value: str) -> str:
    text = re.sub(r"\s+", " ", (value or "").replace("\u00a0", " ")).strip()
    return text


def parse_xmltv_time(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    parts = raw.split()
    stamp = parts[0]
    offset = parts[1] if len(parts) > 1 else "+0000"
    digits = re.sub(r"\D", "", stamp)
    if len(digits) < 8:
        return None
    year, month, day = int(digits[0:4]), int(digits[4:6]), int(digits[6:8])
    hour = int(digits[8:10]) if len(digits) >= 10 else 0
    minute = int(digits[10:12]) if len(digits) >= 12 else 0
    second = int(digits[12:14]) if len(digits) >= 14 else 0
    sign = -1 if offset.startswith("-") else 1
    off_digits = re.sub(r"\D", "", offset) or "0000"
    off_hours = int(off_digits[0:2])
    off_minutes = int(off_digits[2:4]) if len(off_digits) >= 4 else 0
    tz = timezone(sign * timedelta(hours=off_hours, minutes=off_minutes))
    return datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(timezone.utc)


def within_window(program: RawProgram, window_start: datetime, window_end: datetime) -> bool:
    return program.end_time >= window_start and program.start_time <= window_end


@dataclass
class CollectorResult:
    programs: list[RawProgram] = field(default_factory=list)
    errors: int = 0
    filtered: int = 0
