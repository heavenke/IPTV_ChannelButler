from __future__ import annotations

import unittest

from app.collectors.base import is_placeholder_title


class PlaceholderTitleTests(unittest.TestCase):
    def test_traditional_and_english_placeholders(self) -> None:
        for title in (
            "頻道尚未提供當日節目表",
            "精彩節目推薦",
            "精彩節目即將送上",
            "中國中央電視台娛樂頻道全日24小時為你送上精彩節目",
            "此頻道未能提供節目表敬請原諒!",
            "No programmes streaming LIVE at this moment",
            "No Programme available now. Next Broadcast on 16th December",
        ):
            with self.subTest(title=title):
                self.assertTrue(is_placeholder_title(title))

    def test_real_programmes_are_not_filtered(self) -> None:
        for title in (
            "成語探華夏",
            "精彩一刻",
            "生活早参考-特别节目（生活圈）2026-345",
            "新聞聯播",
            "今日說法",
        ):
            with self.subTest(title=title):
                self.assertFalse(is_placeholder_title(title))

    def test_empty_titles_are_filtered(self) -> None:
        self.assertTrue(is_placeholder_title(""))
        self.assertTrue(is_placeholder_title("   "))


if __name__ == "__main__":
    unittest.main()
