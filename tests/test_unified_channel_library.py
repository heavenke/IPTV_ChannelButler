from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.database import Base
from app.models import Channel, ChannelGroupMembership, IptvChannelBinding, LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Program, Source
from app.routers.channel_library import ChannelFields, list_library, update_master
from app.routers.epg import _build_xml
from app.routers.live import create_source
from app.schemas import LiveSourceCreate
from app.services.channel_library import bind_catalogue, refresh_live_channels, sync_channel_groups
from app.services.live_playlist import build_m3u, build_txt
from app.services.live_probe import ProbeResult
from xml.etree import ElementTree


class UnifiedChannelLibraryTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(self.engine.dispose)

        @event.listens_for(self.engine.sync_engine, "connect")
        def enable_foreign_keys(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def test_legacy_services_share_a_master_and_feeds_only_include_eligible_channels(self):
        async with self.sessions() as session:
            group = LiveGroup(name="首选分组")
            combined = Channel(key="shared:cctv1", xmltv_id="cctv1", name="CCTV-1 综合", is_shared=True)
            guide_only = Channel(key="guide", xmltv_id="guide-only", name="节目频道")
            no_programs = Channel(key="empty", xmltv_id="empty", name="未绑定频道")
            live = LiveChannel(name="CCTV1", group=group, sources=[LiveSource(url="http://fixture.test/common", is_alive=True)])
            duplicate = LiveChannel(name="CCTV-1", group=group, sources=[LiveSource(url="http://fixture.test/common", is_alive=True)])
            live_only = LiveChannel(name="直播频道", group=group, sources=[LiveSource(url="http://fixture.test/live", is_alive=True)])
            empty_live = LiveChannel(name="无线路频道", group=group)
            provider = Source(key="guide_fixture", name="电视指南", provider="xmltv")
            session.add_all([combined, guide_only, no_programs, live, duplicate, live_only, empty_live, provider])
            await session.flush()
            now = datetime.now(timezone.utc)
            for channel in (combined, guide_only):
                session.add(Program(channel_id=channel.id, source_id=provider.id, priority=100,
                                    title="示例节目", start_time=now, end_time=now + timedelta(hours=1)))

            operator = [{"epg_id": "514", "name": "CCTV1", "kind": "rtsp", "key": "rtsp:514"}]
            for _ in range(2):
                await bind_catalogue(session, iptv_rows=operator)
                await sync_channel_groups(session)
                await refresh_live_channels(session)
                await session.flush()

            bindings = dict((await session.execute(select(LiveChannelBinding.live_channel_id, LiveChannelBinding.channel_id))).all())
            self.assertEqual(bindings[live.id], combined.id)
            self.assertEqual(bindings[duplicate.id], combined.id)
            self.assertEqual((await session.get(IptvChannelBinding, "514")).channel_id, combined.id)
            self.assertEqual((await session.get(ChannelGroupMembership, combined.id)).group_id, group.id)
            self.assertEqual(await session.scalar(select(func.count(Channel.id))), 5)
            listed = await list_library(limit=20, offset=0, session=session)
            self.assertEqual([row["name"] for row in listed["items"]].count("CCTV-1 综合"), 1)
            self.assertTrue(all("sources" not in row and "programs" not in row for row in listed["items"]))

            await update_master(combined.id, ChannelFields(name="统一综合频道"), session=session)
            self.assertEqual({live.name, duplicate.name}, {"统一综合频道"})
            m3u = await build_m3u(session, base_url="http://fixture.test")
            txt = await build_txt(session, only_alive=False)
            self.assertEqual(m3u.count("http://fixture.test/common"), 1)
            self.assertEqual(txt.count("http://fixture.test/common"), 1)
            self.assertIn('tvg-id="cctv1" tvg-name="统一综合频道"', m3u)
            self.assertIn("直播频道,http://fixture.test/live", txt)
            self.assertNotIn("无线路频道", txt)
            self.assertNotIn("节目频道", m3u)

            request = Request({"type": "http", "scheme": "http", "path": "/", "headers": [], "server": ("fixture.test", 80)})
            guide = ElementTree.fromstring(await _build_xml(session, request))
            self.assertEqual({item.attrib["id"] for item in guide.findall("channel")}, {"cctv1", "guide-only"})
            self.assertEqual(guide.find('channel[@id="cctv1"]/display-name').text, "统一综合频道")
            self.assertEqual({item.attrib["channel"] for item in guide.findall("programme")}, {"cctv1", "guide-only"})

            probe = ProbeResult(True, "direct", 200, 1, None, "video/mp2t", "http://fixture.test/new", 564)
            with patch("app.routers.live.probe_live_url", new=AsyncMock(return_value=probe)):
                added = await create_source(LiveSourceCreate(catalog_channel_id=guide_only.id, url="http://fixture.test/new"), session=session)
            attached = await session.get(LiveChannelBinding, added["item"]["channel_id"])
            self.assertEqual(attached.channel_id, guide_only.id)
            self.assertEqual(await session.scalar(select(func.count(Channel.id))), 5)
            next_m3u = await build_m3u(session, base_url="http://fixture.test")
            self.assertIn('tvg-id="guide-only" tvg-name="节目频道"', next_m3u)
