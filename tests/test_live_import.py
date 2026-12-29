from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.database import Base
from app.models import LiveChannel, LiveGroup, LiveSource, Logo
from app.services import live_import
from app.services.live_import import (
    decode_import_bytes,
    import_playlist,
    iter_import_events,
    parse_playlist,
    prepare_import,
)
from app.services.live_probe import ProbeResult


class LiveImportParserTests(unittest.TestCase):
    def test_m3u_groups_attributes_and_commas(self) -> None:
        parsed = parse_playlist(
            """#EXTM3U
#EXTINF:-1 tvg-id="CCTV1" tvg-name="CCTV-1" tvg-logo="http://x/logo.png" group-title="央视,高清",CCTV-1 综合
https://example.test/cctv1.m3u8
#EXTGRP:卫视
#EXTINF:-1 tvg-name="湖南卫视",湖南卫视
https://example.test/hunan.m3u8
#EXTINF:-1,Name, With Comma
https://example.test/name.m3u8
"""
        )
        self.assertEqual(parsed.format, "m3u")
        self.assertEqual(len(parsed.entries), 3)
        self.assertEqual(
            (parsed.entries[0].name, parsed.entries[0].group),
            ("CCTV-1 综合", "央视,高清"),
        )
        self.assertEqual(
            (parsed.entries[1].name, parsed.entries[1].group),
            ("湖南卫视", "卫视"),
        )
        self.assertEqual(parsed.entries[2].name, "Name, With Comma")
        self.assertEqual(parsed.warnings, [])

    def test_txt_groups_comments_and_multi_source(self) -> None:
        parsed = parse_playlist(
            """央视频道,#genre#
# comment
CCTV1,https://example.test/cctv1.m3u8
CCTV2,https://example.test/cctv2.ts#https://example.test/cctv2b.ts
卫视频道,#genre#
湖南卫视,https://example.test/hunan.m3u8
bad line
"""
        )
        self.assertEqual(parsed.format, "txt")
        self.assertEqual(len(parsed.entries), 4)
        self.assertEqual(parsed.entries[0].group, "央视频道")
        self.assertEqual(
            [entry.url for entry in parsed.entries if entry.name == "CCTV2"],
            [
                "https://example.test/cctv2.ts",
                "https://example.test/cctv2b.ts",
            ],
        )
        self.assertEqual(parsed.entries[-1].group, "卫视频道")
        self.assertEqual(len(parsed.warnings), 1)

    def test_rtsp_and_forwarded_http_urls(self) -> None:
        direct = "rtsp://iptv.example.test:554/live?profile=hd"
        forwarded = "http://relay.example.test:32051/rtsp/iptv.example.test:554/live?profile=hd"
        txt = parse_playlist(f"直播,{direct}#{forwarded}")
        m3u = parse_playlist(f"#EXTM3U\n#EXTINF:-1,直播\n{direct}\n#EXTINF:-1,直播\n{forwarded}")
        for result in (txt, m3u):
            self.assertEqual([item.url for item in result.entries], [direct, forwarded])
            self.assertEqual(result.warnings, [])

    def test_decode_gbk_and_utf8_bom(self) -> None:
        text = "央视频道,#genre#\nCCTV1,http://example.test/a\n"
        self.assertEqual(decode_import_bytes(text.encode("gb18030")), text)
        self.assertEqual(
            decode_import_bytes(b"\xef\xbb\xbf" + text.encode("utf-8")), text
        )


class LiveImportMergeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'import.db'}"
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()
        self.tmp.cleanup()

    @staticmethod
    async def _fake_probe(url: str, timeout: float = 10.0, client=None) -> ProbeResult:
        if "fail" in url:
            return ProbeResult(
                ok=False,
                kind="http_error",
                status_code=404,
                latency_ms=5,
                error="HTTP 404（地址不存在或已失效）",
                content_type=None,
                final_url=url,
                bytes_read=0,
            )
        return ProbeResult(
            ok=True,
            kind="direct",
            status_code=200,
            latency_ms=5,
            error=None,
            content_type="video/mp2t",
            final_url=url,
            bytes_read=32,
        )

    async def test_import_creates_and_merges_without_duplicates(self) -> None:
        async with self.Session() as session:
            group_cctv = LiveGroup(name="央视频道", sort_order=1)
            group_sat = LiveGroup(name="卫视频道", sort_order=2)
            cctv1 = LiveChannel(
                name="CCTV1",
                group=group_cctv,
                sources=[
                    LiveSource(
                        url="https://example.test/old.ts",
                        is_alive=True,
                        sort_order=1,
                    )
                ],
            )
            hunan = LiveChannel(
                name="湖南卫视",
                group=group_sat,
                sources=[
                    LiveSource(
                        url="https://example.test/hunan-old.ts",
                        is_alive=True,
                        sort_order=1,
                    )
                ],
            )
            logo = Logo(
                name="CCTV2",
                filename="CCTV2.png",
                lookup_key="g:cctv2",
                is_preset=True,
                mime="image/png",
            )
            session.add_all([group_cctv, group_sat, cctv1, hunan, logo])
            await session.commit()

            with patch.object(live_import, "probe_live_url", self._fake_probe):
                result = await import_playlist(
                    session,
                    """#EXTM3U
#EXTINF:-1 group-title="央视频道",CCTV-1 综合
https://example.test/cctv1-new.m3u8
#EXTINF:-1 group-title="央视频道",CCTV1
https://example.test/cctv1-new.m3u8
#EXTINF:-1 group-title="央视频道",CCTV2
https://example.test/cctv2.ts
#EXTINF:-1 group-title="新分组",新频道
https://example.test/new.ts
#EXTINF:-1 group-title="新分组",坏频道
https://example.test/fail.ts
#EXTINF:-1 group-title="卫视备用",湖南卫视
https://example.test/hunan-new.ts
#EXTINF:-1 group-title="央视频道",CCTV1
https://example.test/old.ts
""",
                )

            self.assertEqual(result["groups_created"], 2)
            self.assertEqual(result["channels_created"], 3)
            self.assertEqual(result["channels_merged"], 1)
            self.assertEqual(result["sources_added"], 4)
            self.assertEqual(result["sources_duplicate"], 2)
            self.assertEqual(result["sources_failed"], 1)
            self.assertEqual(result["failed"][0]["name"], "坏频道")

            groups = (
                await session.execute(select(LiveGroup).order_by(LiveGroup.sort_order))
            ).scalars().all()
            self.assertEqual([group.name for group in groups], ["央视频道", "卫视频道", "新分组", "卫视备用"])

            channels = (
                await session.execute(
                    select(LiveChannel).options(selectinload(LiveChannel.sources))
                )
            ).scalars().all()
            by_name = {channel.name: channel for channel in channels}
            self.assertEqual(len(by_name["CCTV1"].sources), 2)
            hunan_by_group = {channel.group_id: channel for channel in channels if channel.name == "湖南卫视"}
            self.assertEqual(set(hunan_by_group), {group_sat.id, groups[-1].id})
            self.assertEqual({line.url for line in hunan_by_group[groups[-1].id].sources}, {"https://example.test/hunan-new.ts"})
            self.assertEqual(len(by_name["CCTV2"].sources), 1)
            self.assertEqual(len(by_name["新频道"].sources), 1)
            self.assertNotIn("坏频道", by_name)
            self.assertEqual(by_name["CCTV2"].logo_id, logo.id)
            self.assertFalse(by_name["CCTV2"].auto_disabled)
            self.assertFalse(by_name["新频道"].auto_disabled)

    async def test_all_failed_entries_create_nothing(self) -> None:
        async with self.Session() as session:
            with patch.object(live_import, "probe_live_url", self._fake_probe):
                result = await import_playlist(
                    session,
                    "失败频道,https://example.test/fail.ts\n",
                )
            self.assertEqual(result["channels_created"], 0)
            self.assertEqual(result["groups_created"], 0)
            self.assertEqual(result["sources_added"], 0)
            self.assertEqual(result["sources_failed"], 1)
            self.assertIsNone(
                (await session.execute(select(LiveGroup))).scalars().first()
            )

    async def test_entry_limit_is_5000(self) -> None:
        text = "\n".join(
            f"频道{i},https://example.test/{i}" for i in range(5001)
        )
        with self.assertRaises(ValueError) as context:
            await import_playlist(None, text)  # type: ignore[arg-type]
        self.assertIn("5000", str(context.exception))

    async def test_stream_events_report_each_line(self) -> None:
        async with self.Session() as session:
            with patch.object(live_import, "probe_live_url", self._fake_probe):
                events = [
                    event
                    async for event in iter_import_events(
                        session,
                        prepare_import(
                            """流式测试组,#genre#
流式新频道,https://example.test/new.ts
流式坏频道,https://example.test/fail.ts
"""
                        ),
                    )
                ]
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual(events[-1]["type"], "done")
        lines = [event for event in events if event["type"] == "line"]
        self.assertEqual(len(lines), 2)
        self.assertEqual({event["action"] for event in lines}, {"created", "failed"})
        self.assertEqual({event["group"] for event in lines}, {"流式测试组"})
        self.assertEqual({event["progress"] for event in lines}, {1, 2})
        result = events[-1]["result"]
        self.assertEqual(result["channels_created"], 1)
        self.assertEqual(result["sources_failed"], 1)


if __name__ == "__main__":
    unittest.main()
