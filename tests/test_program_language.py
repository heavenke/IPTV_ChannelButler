from __future__ import annotations

import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.program_titles import (
    is_simplified_chinese_title,
    is_traditional_title,
    prefer_simplified_programs,
    select_preferred_current,
)


@dataclass
class FakeProgram:
    channel_id: int
    title: str
    start_time: datetime
    end_time: datetime


def program(
    channel_id: int,
    title: str,
    hour: int,
    minute: int,
    duration_minutes: int,
) -> FakeProgram:
    start = datetime(2026, 12, 17, hour, minute, tzinfo=timezone.utc)
    return FakeProgram(channel_id, title, start, start + timedelta(minutes=duration_minutes))


class ProgramLanguageTests(unittest.TestCase):
    def test_traditional_detection(self) -> None:
        self.assertTrue(is_traditional_title("成語探華夏"))
        self.assertFalse(is_traditional_title("成语探华夏"))
        self.assertFalse(is_traditional_title("The Hateful Eight"))
        self.assertTrue(is_simplified_chinese_title("生活早参考-特别节目"))
        self.assertFalse(is_simplified_chinese_title("生活早參考-特別節目"))

    def test_overlapping_traditional_is_hidden(self) -> None:
        simplified = program(1, "生活早参考", 10, 0, 60)
        traditional = program(1, "成語探華夏", 10, 30, 90)
        result = prefer_simplified_programs([traditional, simplified])
        self.assertEqual(result, [simplified])

    def test_non_overlapping_traditional_is_kept(self) -> None:
        simplified = program(1, "生活早参考", 10, 0, 60)
        traditional = program(1, "成語探華夏", 12, 0, 60)
        result = prefer_simplified_programs([traditional, simplified])
        self.assertEqual(result, [traditional, simplified])

    def test_english_does_not_suppress_traditional(self) -> None:
        traditional = program(1, "成語探華夏", 10, 0, 60)
        english = program(1, "The Hateful Eight", 10, 0, 60)
        result = prefer_simplified_programs([traditional, english])
        self.assertEqual(result, [traditional, english])

    def test_current_prefers_simplified(self) -> None:
        traditional = program(1, "成語探華夏", 10, 0, 60)
        simplified = program(1, "生活早参考", 10, 0, 60)
        selected = select_preferred_current([traditional, simplified])
        self.assertIs(selected[1], simplified)

    def test_current_falls_back_to_traditional(self) -> None:
        traditional = program(1, "成語探華夏", 10, 0, 60)
        selected = select_preferred_current([traditional])
        self.assertIs(selected[1], traditional)

    def test_channels_are_independent(self) -> None:
        simplified = program(1, "生活早参考", 10, 0, 60)
        traditional = program(2, "成語探華夏", 10, 0, 60)
        result = prefer_simplified_programs([traditional, simplified])
        self.assertEqual(result, [traditional, simplified])


if __name__ == "__main__":
    unittest.main()
