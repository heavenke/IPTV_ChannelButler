from __future__ import annotations

import asyncio
import unittest
from collections import Counter
from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx

from app.collectors.official_collectors import GDTVCollector, HNNTVCollector


def make_context(client: httpx.AsyncClient, dates: list[date]):
    async def log(stage: str, message: str, level: str) -> None:
        return None

    return SimpleNamespace(
        dates=dates,
        client=client,
        log=log,
        semaphore=asyncio.Semaphore(8),
    )


class HNNTVCollectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_updated_channel_schedule_api(self) -> None:
        dates = [date(2026, 12, 22), date(2026, 12, 23)]
        requested: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requested.append(request)
            day = request.url.params["date"]
            cid = request.url.params["chanel_id"]
            if cid == "13" and day == "2026-12-22":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "date": day,
                            "list": [
                                {
                                    "menu_name": "海南新闻联播",
                                    "start_hhmi": "18:00",
                                    "end_hhmi": "18:30",
                                },
                                {
                                    "main_name": "晚间剧场",
                                    "start_hhmiss": "20:00:00",
                                    "end_hhmiss": "21:00:00",
                                },
                            ],
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "date": day,
                        "list": [
                            {
                                "menu_name": "测试节目",
                                "start_hhmi": "00:00",
                                "end_hhmi": "00:30",
                            }
                        ],
                    },
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await HNNTVCollector().collect(make_context(client, dates))

        self.assertEqual(result.errors, 0)
        self.assertEqual(len(requested), 14)
        first = next(
            program
            for program in result.programs
            if program.channel_name == "海南卫视" and program.title == "海南新闻联播"
        )
        self.assertEqual(first.title, "海南新闻联播")
        self.assertEqual(
            first.start_time,
            datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            first.end_time,
            datetime(2026, 12, 22, 10, 30, tzinfo=timezone.utc),
        )
        counts = Counter(program.channel_name for program in result.programs)
        self.assertEqual(counts["海南卫视"], 3)
        self.assertEqual(sum(counts.values()), 15)


class GDTVCollectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_transient_error_and_ignores_unpublished_future_day(self) -> None:
        dates = [date(2026, 12, 22), date(2026, 12, 23)]
        attempts: Counter[tuple[str, str]] = Counter()

        def handler(request: httpx.Request) -> httpx.Response:
            parts = request.url.path.strip("/").split("/")
            cid, filename = parts[1], parts[2]
            day = filename.removesuffix(".xml")
            key = (cid, day)
            attempts[key] += 1
            if cid == "7" and day == "2026-12-23":
                return httpx.Response(502, text="upstream unavailable")
            if cid == "33" and day == "2026-12-23" and attempts[key] == 1:
                raise httpx.RemoteProtocolError(
                    "Server disconnected without sending a response."
                )
            start = int(datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc).timestamp())
            if day == "2026-12-23":
                start += 86400
            xml = (
                "<program>"
                f'<content time1="{start}" time2="{start + 3600}">测试节目</content>'
                "</program>"
            )
            return httpx.Response(200, content=xml.encode())

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await GDTVCollector().collect(make_context(client, dates))

        self.assertEqual(result.errors, 0)
        self.assertEqual(len(result.programs), 27)
        self.assertEqual(attempts[("33", "2026-12-23")], 2)
        self.assertEqual(attempts[("7", "2026-12-23")], 2)
        self.assertTrue(any(p.channel_name == "嘉佳卡通" for p in result.programs))


if __name__ == "__main__":
    unittest.main()
