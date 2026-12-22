from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

from opencc import OpenCC


_opencc = OpenCC("t2s")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


@lru_cache(maxsize=50000)
def to_simplified_title(title: str) -> str:
    return _opencc.convert((title or "").strip())


@lru_cache(maxsize=50000)
def is_traditional_title(title: str) -> bool:
    value = (title or "").strip()
    return bool(_CJK_RE.search(value)) and to_simplified_title(value) != value


@lru_cache(maxsize=50000)
def is_simplified_chinese_title(title: str) -> bool:
    value = (title or "").strip()
    return bool(_CJK_RE.search(value)) and to_simplified_title(value) == value


@dataclass(frozen=True)
class _Interval:
    start: Any
    end: Any


def _merge_intervals(intervals: list[Any]) -> tuple[list[_Interval], list[Any]]:
    merged: list[_Interval] = []
    for start, end in sorted(intervals, key=lambda item: item[0]):
        if merged and start <= merged[-1].end:
            if end > merged[-1].end:
                merged[-1] = _Interval(merged[-1].start, end)
        else:
            merged.append(_Interval(start, end))
    starts = [interval.start for interval in merged]
    return merged, starts


def _overlaps(
    intervals: list[_Interval],
    starts: list[Any],
    start: Any,
    end: Any,
) -> bool:
    if not intervals:
        return False
    index = bisect_right(starts, start) - 1
    if index >= 0 and intervals[index].end > start:
        return True
    return index + 1 < len(intervals) and intervals[index + 1].start < end


def prefer_simplified_programs(programs: Iterable[Any]) -> list[Any]:
    """Keep simplified programmes and only the traditional rows they do not cover.

    A traditional row is hidden when another programme for the same channel
    covers any part of its interval and has a simplified-Chinese title.
    English-only rows are neither traditional nor simplified and never
    suppress another row.
    """
    items = list(programs)
    intervals: dict[int, list[Any]] = defaultdict(list)
    for program in items:
        if is_simplified_chinese_title(program.title):
            intervals[program.channel_id].append(
                (program.start_time, program.end_time)
            )

    merged: dict[int, tuple[list[_Interval], list[Any]]] = {}
    for channel_id, values in intervals.items():
        merged[channel_id] = _merge_intervals(values)

    result: list[Any] = []
    for program in items:
        if not is_traditional_title(program.title):
            result.append(program)
            continue
        channel_intervals = merged.get(program.channel_id)
        if channel_intervals and _overlaps(
            channel_intervals[0],
            channel_intervals[1],
            program.start_time,
            program.end_time,
        ):
            continue
        result.append(program)
    return result


def select_preferred_current(programs: Iterable[Any]) -> dict[int, Any]:
    """Pick one current programme per channel, preferring simplified Chinese."""
    by_channel: dict[int, list[Any]] = defaultdict(list)
    for program in programs:
        by_channel[program.channel_id].append(program)

    selected: dict[int, Any] = {}
    for channel_id, candidates in by_channel.items():
        simplified = [
            program
            for program in candidates
            if is_simplified_chinese_title(program.title)
        ]
        pool = simplified or candidates
        if pool:
            selected[channel_id] = pool[0]
    return selected
