from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.collectors.base import CollectorResult, RawProgram
from app.database import Base
from app.models import Channel, ChannelGroupMembership, ChannelSource, IptvChannelBinding, IptvLiveGroup, IptvLiveLine, LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Logo, Program, Source
from app.routers.channel_library import ChannelUpdate, list_library, update_master
from app.routers.epg import _build_xml
from app.routers.live import create_source
from app.schemas import LiveSourceCreate
from app.services.channel_library import bind_catalogue, refresh_live_channels, sync_channel_groups
from app.services.collection import CollectionService
from app.services.iptv_collection import IptvOptions, sync_live
from app.services.live_playlist import build_m3u, build_txt
from app.services.live_probe import ProbeResult
from app.services.live_status import recompute_live_status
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

            await update_master(combined.id, ChannelUpdate(name="统一综合频道"), session=session)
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

    async def test_rename_keeps_original_group_when_another_group_has_the_same_name(self):
        line = {"key": "rtsp:514", "epg_id": "514", "kind": "rtsp", "name": "湖南金鹰纪实",
                "address": "rtsp://fixture.test/live"}
        options = IptvOptions(rtsp_enabled=True, rtsp_merge=False, rtsp_group="电信单播")
        async with self.sessions() as session:
            original_group = LiveGroup(name="电信单播")
            other_group = LiveGroup(name="湖南频道")
            operator = Source(key="private_gdct_iptv", kind="iptv", name="IPTV", provider="gdct_iptv")
            guide = Source(key="guide", name="节目源", provider="xmltv")
            original = Channel(key="operator", xmltv_id="operator-514", name=line["name"], group_name=original_group.name)
            other = Channel(key="official", xmltv_id="golden", name="金鹰纪实", group_name=other_group.name, is_shared=True)
            session.add_all([original_group, other_group, operator, guide, original, other])
            await session.flush()
            start = datetime.now(timezone.utc)
            session.add_all([
                ChannelGroupMembership(channel_id=original.id, group_id=original_group.id),
                ChannelGroupMembership(channel_id=other.id, group_id=other_group.id),
                IptvChannelBinding(provider_id="514", channel_id=original.id),
                IptvLiveGroup(group_id=original_group.id),
                Program(channel_id=original.id, source_id=guide.id, priority=20, title="原有节目",
                        start_time=start, end_time=start + timedelta(hours=1)),
            ])
            await sync_live(session, options, "", [line], operator.id)
            await session.commit()
            original_id, other_id, group_id, other_group_id = original.id, other.id, original_group.id, other_group.id
            operator_id = operator.id

        async with self.sessions() as session:
            saved = await update_master(original_id, ChannelUpdate(name="金鹰纪实", group_id=group_id), session)
            self.assertEqual(saved, {"id": original_id})
        async with self.sessions() as session:
            with self.assertRaises(HTTPException) as stale:
                await update_master(original_id, ChannelUpdate(name="金鹰纪实", merge_target_id=other_id), session)
            self.assertEqual(stale.exception.status_code, 409)
        async with self.sessions() as session:
            with self.assertRaises(HTTPException) as move:
                await update_master(original_id, ChannelUpdate(group_id=other_group_id), session)
            self.assertEqual(move.exception.status_code, 409)
            self.assertIsInstance(move.exception.detail, str)
        async with self.sessions() as session:
            await sync_live(session, IptvOptions(), "", [line], operator_id)
            await sync_live(session, options, "", [line], operator_id)
            listed = await list_library(q="金鹰纪实", limit=10, offset=0, session=session)
            self.assertEqual({(row["id"], row["name"], row["group_name"]) for row in listed["items"]}, {
                (original_id, "金鹰纪实", "电信单播"), (other_id, "金鹰纪实", "湖南频道"),
            })
            channel_id = await session.scalar(select(LiveSource.channel_id).join(IptvLiveLine))
            live = await session.get(LiveChannel, channel_id)
            self.assertEqual((live.name, live.group_id), ("金鹰纪实", group_id))
            self.assertEqual((await session.get(LiveChannelBinding, live.id)).channel_id, original_id)
            self.assertEqual((await session.get(IptvChannelBinding, "514")).channel_id, original_id)
            self.assertEqual(await session.scalar(select(Program.channel_id).where(Program.title == "原有节目")), original_id)

    async def test_rename_offers_same_group_merge_and_preserves_iptv_and_epg(self):
        start = datetime.now(timezone.utc).replace(microsecond=0)
        hour = timedelta(hours=1)
        line = {"key": "rtsp:514", "epg_id": "514", "kind": "rtsp", "name": "湖南金鹰纪实",
                "address": "rtsp://fixture.test/live", "catchup": "rtsp://fixture.test/replay"}
        options = IptvOptions(rtsp_enabled=True, rtsp_merge=False, rtsp_group="电信单播")
        async with self.sessions() as session:
            old_group = LiveGroup(name="电信单播")
            logo = Logo(name="金鹰纪实", filename="golden.png")
            operator = Source(key="private_gdct_iptv", kind="iptv", name="IPTV", provider="gdct_iptv")
            official = Source(key="official_fixture", name="湖南电视台", provider="xmltv")
            original = Channel(key="operator", xmltv_id="iptv-514", name="湖南金鹰纪实", group_name=old_group.name)
            target = Channel(key="official", xmltv_id="golden", name="金鹰纪实", group_name=old_group.name)
            other = Channel(key="other", xmltv_id="cartoon", name="金鹰卡通")
            session.add_all([old_group, logo, operator, official, original, target, other])
            await session.flush()
            target.logo_url = f"/api/logo/id/{logo.id}"
            session.add_all([
                ChannelGroupMembership(channel_id=original.id, group_id=old_group.id),
                ChannelGroupMembership(channel_id=target.id, group_id=old_group.id),
                IptvChannelBinding(provider_id="514", channel_id=original.id),
                ChannelSource(channel_id=original.id, source_id=operator.id, source_channel_id="514", source_channel_name=line["name"]),
                ChannelSource(channel_id=target.id, source_id=official.id, source_channel_id="golden", source_channel_name=target.name),
                Program(channel_id=original.id, source_id=operator.id, priority=200, title="重叠节目", start_time=start, end_time=start + hour),
                Program(channel_id=target.id, source_id=official.id, priority=20, title="官方节目", start_time=start, end_time=start + hour),
                Program(channel_id=original.id, source_id=operator.id, priority=200, title="单播节目", start_time=start + hour, end_time=start + 2 * hour),
            ])
            await session.flush()
            await sync_live(session, options, "", [line], operator.id)
            await session.commit()
            original_id, target_id, other_id, old_group_id = original.id, target.id, other.id, old_group.id
            operator_id, logo_id = operator.id, logo.id

        async with self.sessions() as session:
            with self.assertRaises(HTTPException) as conflict:
                await update_master(original_id, ChannelUpdate(name="金鹰纪实", group_id=old_group_id), session)
            self.assertEqual(conflict.exception.status_code, 409)
            self.assertEqual(conflict.exception.detail["target"], {"id": target_id, "name": "金鹰纪实", "group_name": "电信单播"})
        async with self.sessions() as session:
            with self.assertRaises(HTTPException) as unrelated:
                await update_master(original_id, ChannelUpdate(name="金鹰纪实", merge_target_id=other_id), session)
            self.assertEqual(unrelated.exception.status_code, 409)

        # A collection whose mapping stage already finished must use the merged channel when it writes programmes.
        async def log(stage, *_args):
            if stage != "aggregate":
                return
            async with self.sessions() as session:
                result = await update_master(original_id, ChannelUpdate(
                    name="金鹰纪实", group_id=old_group_id, merge_target_id=target_id,
                ), session)
                self.assertEqual(result["id"], target_id)

        programme = RawProgram("514", line["name"], old_group.name, "重新采集的节目", start + 2 * hour, start + 3 * hour)
        with patch("app.services.collection.SessionLocal", self.sessions):
            await CollectionService().store_programmes(operator, CollectorResult([programme]), start, start + 4 * hour, AsyncMock(log=log))
        async with self.sessions() as session:
            self.assertIsNone(await session.get(Channel, original_id))
            self.assertIsNotNone(await session.get(Channel, other_id))
            self.assertEqual((await session.get(IptvChannelBinding, "514")).channel_id, target_id)
            self.assertEqual((await session.get(ChannelGroupMembership, target_id)).group_id, old_group_id)
            self.assertEqual((await session.get(Channel, target_id)).logo_url, f"/api/logo/id/{logo_id}")
            self.assertEqual((await session.get(IptvLiveLine, line["key"])).epg_xmltv_id, "golden")
            programmes = (await session.scalars(select(Program).where(Program.channel_id == target_id).order_by(Program.start_time))).all()
            self.assertEqual([item.title for item in programmes], ["官方节目", "单播节目", "重新采集的节目"])

            await sync_live(session, IptvOptions(), "", [line], operator_id)
            await sync_live(session, options, "", [line], operator_id)
            source = await session.scalar(select(LiveSource).join(IptvLiveLine).where(IptvLiveLine.key == line["key"]))
            live = await session.get(LiveChannel, source.channel_id)
            self.assertEqual((live.name, live.group_id, live.logo_id), ("金鹰纪实", old_group_id, logo_id))
            self.assertEqual((await session.get(LiveChannelBinding, live.id)).channel_id, target_id)
            self.assertEqual(await session.scalar(select(func.count(Channel.id))), 2)
            source.is_alive = True
            await session.flush()
            await recompute_live_status(session)
            self.assertIn('tvg-id="golden" tvg-name="金鹰纪实"', await build_m3u(session, base_url="http://fixture.test"))
