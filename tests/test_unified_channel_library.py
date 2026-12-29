from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree

from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from app.collectors.base import CollectorResult, RawProgram
from app.database import Base
from app.models import (
    Channel, ChannelGroupMembership, ChannelSource, IptvChannelBinding, IptvLiveLine,
    LiveChannel, LiveChannelBinding, LiveGroup, LiveSource, Program, Source,
)
from app.routers.channel_library import (
    ChannelFields, ChannelOrderUpdate, ChannelUpdate, create_master, list_library, reorder_library, update_master,
)
from app.routers.epg import _build_xml
from app.routers.live import create_source, patch_source
from app.schemas import LiveSourceCreate, LiveSourcePatch
from app.services.channel_library import bind_catalogue, migrate_epg_group_memberships, sync_channel_groups
from app.services.channel_merge import plan_merge
from app.services.collection import CollectionService
from app.services.iptv_collection import IptvOptions, sync_live
from app.services.live_playlist import build_m3u, build_txt
from app.services.live_probe import ProbeResult


EPG_REQUEST = Request({"type": "http", "scheme": "http", "path": "/", "headers": [], "server": ("fixture.test", 80)})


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

    async def test_legacy_upgrade_keeps_unlinked_epg_and_splits_shared_records(self):
        async with self.sessions() as session:
            live_group = LiveGroup(name="直播分组")
            epg_group = LiveGroup(name="旧节目源")
            source = Source(key="fixture_guide", name="节目源", provider="xmltv")
            mixed = Channel(key="shared:legacy", xmltv_id="legacy-xmltv", name="金鹰纪实")
            epg_only = Channel(key="guide:legacy", xmltv_id="guide-only", name="节目频道")
            live = LiveChannel(name=mixed.name, group=live_group, sources=[LiveSource(url="https://fixture.test/live", is_alive=True)])
            session.add_all([live_group, epg_group, source, mixed, epg_only, live])
            await session.flush()
            start = datetime.now(timezone.utc)
            for channel in (mixed, epg_only):
                session.add(Program(channel_id=channel.id, source_id=source.id, priority=20,
                                    title=channel.name, start_time=start, end_time=start + timedelta(hours=1)))
            session.add_all([
                ChannelGroupMembership(channel_id=mixed.id, group_id=live_group.id),
                ChannelGroupMembership(channel_id=epg_only.id, group_id=epg_group.id),
                LiveChannelBinding(live_channel_id=live.id, channel_id=mixed.id),
                ChannelSource(channel_id=mixed.id, source_id=source.id, source_channel_id="guide", source_channel_name=mixed.name),
            ])
            await session.flush()
            await migrate_epg_group_memberships(session)
            await migrate_epg_group_memberships(session)
            await session.commit()
            library = await list_library(limit=10, offset=0, session=session)
            [item] = library["items"]
            self.assertNotEqual(item["id"], mixed.id)
            self.assertEqual(item["group_name"], "直播分组")
            self.assertIsNone(await session.get(LiveGroup, epg_group.id))
            self.assertIsNone(await session.get(ChannelGroupMembership, mixed.id))
            self.assertIsNone(await session.get(ChannelGroupMembership, epg_only.id))
            self.assertEqual((await plan_merge(session)).channels_before, 2)
            self.assertEqual((await session.get(LiveChannelBinding, live.id)).channel_id, item["id"])
            await update_master(item["id"], ChannelUpdate(name="直播名称"), session)
            self.assertEqual(mixed.name, "金鹰纪实")
            guide = ElementTree.fromstring(await _build_xml(session, EPG_REQUEST))
            self.assertEqual({item.attrib["id"] for item in guide.findall("channel")}, {"legacy-xmltv", "guide-only"})
            self.assertEqual({item.attrib["channel"] for item in guide.findall("programme")}, {"legacy-xmltv", "guide-only"})
            self.assertEqual(guide.find('channel[@id="legacy-xmltv"]/display-name').text, "金鹰纪实")
            m3u = await build_m3u(session, base_url="https://fixture.test")
            self.assertIn("直播名称", m3u)
            self.assertNotIn("x-tvg-url", m3u)
            self.assertNotIn("guide-only", m3u)

    async def test_programme_collection_can_neither_create_nor_reuse_live_entries(self):
        async with self.sessions() as session:
            group = LiveGroup(name="直播分组")
            source = Source(key="fixture_epg", name="节目源", provider="xmltv")
            session.add_all([group, source])
            await session.commit()
            live = await create_master(ChannelFields(name="CCTV-1", group_id=group.id), session)
        start = datetime.now(timezone.utc)
        raw = RawProgram("epg-cctv", "CCTV-1", "节目源分组", "测试节目", start, start + timedelta(hours=1))
        with patch("app.services.collection.SessionLocal", self.sessions):
            await CollectionService().store_programmes(
                source, CollectorResult([raw]), start, start + timedelta(hours=2), AsyncMock(),
            )
        async with self.sessions() as session:
            epg_id = await session.scalar(select(Program.channel_id))
            self.assertNotEqual(epg_id, live["id"])
            self.assertIsNone(await session.get(ChannelGroupMembership, epg_id))
            self.assertEqual(list((await session.scalars(select(LiveGroup.name))).all()), ["直播分组"])
            with self.assertRaises(HTTPException) as not_in_library:
                await create_source(LiveSourceCreate(catalog_channel_id=epg_id, url="https://fixture.test/unregistered"), session)
            self.assertEqual(not_in_library.exception.status_code, 404)
            guide = ElementTree.fromstring(await _build_xml(session, EPG_REQUEST))
            self.assertEqual(guide.find("programme/title").text, "测试节目")
            self.assertEqual(await build_m3u(session, base_url="https://fixture.test"), "#EXTM3U\n")

    async def test_rename_keeps_original_group_when_another_group_has_the_same_name(self):
        async with self.sessions() as session:
            first, second = LiveGroup(name="A组"), LiveGroup(name="B组")
            session.add_all([first, second])
            await session.commit()
            original = await create_master(ChannelFields(name="湖南金鹰纪实", group_id=first.id), session)
            other = await create_master(ChannelFields(name="金鹰纪实", group_id=second.id), session)
            for group in (first, second):
                await create_master(ChannelFields(name="CCTV-1", group_id=group.id), session)
            saved = await update_master(original["id"], ChannelUpdate(name="金鹰纪实"), session)
            self.assertEqual(saved, original)
            listed = await list_library(q="金鹰纪实", limit=10, offset=0, session=session)
            self.assertEqual({(row["id"], row["group_id"]) for row in listed["items"]},
                             {(original["id"], first.id), (other["id"], second.id)})
            with self.assertRaises(HTTPException) as conflict:
                await update_master(original["id"], ChannelUpdate(name="CCTV-1"), session)
            self.assertEqual(conflict.exception.detail["target"]["group_name"], "A组")

    async def test_moving_one_managed_line_preserves_other_lines_and_survives_refresh(self):
        line = {"key": "rtsp:514", "epg_id": "514", "kind": "rtsp", "name": "金鹰纪实",
                "address": "rtsp://fixture.test/managed", "catchup": "rtsp://fixture.test/replay"}
        options = IptvOptions(rtsp_enabled=True, rtsp_merge=False, rtsp_group="A组")
        async with self.sessions() as session:
            first, second = LiveGroup(name="A组"), LiveGroup(name="B组")
            operator = Source(key="private_gdct_iptv", kind="iptv", name="IPTV", provider="gdct_iptv")
            origin = LiveChannel(name="金鹰纪实", group=first, sources=[LiveSource(url="https://fixture.test/manual", is_alive=True)])
            session.add_all([first, second, operator, origin])
            await session.flush()
            await bind_catalogue(session, iptv_rows=[])
            await sync_channel_groups(session)
            await sync_live(session, options, "", [line], operator.id)
            await session.commit()
            source_id = (await session.get(IptvLiveLine, line["key"])).live_source_id
            edited = await patch_source(source_id, LiveSourcePatch(group_id=second.id), session)
            new_live_id = edited["item"]["channel_id"]
            self.assertNotEqual(new_live_id, origin.id)
            await sync_live(session, options, "", [line], operator.id)
            await session.commit()
            self.assertEqual((await session.get(LiveSource, source_id)).channel_id, new_live_id)
            self.assertEqual((await session.get(LiveChannel, new_live_id)).group_id, second.id)
            manual = await session.scalar(select(LiveSource).where(LiveSource.url == "https://fixture.test/manual"))
            self.assertEqual(manual.channel_id, origin.id)
            self.assertEqual((await session.get(IptvLiveLine, line["key"])).catchup_url, line["catchup"])
            self.assertEqual((await session.get(IptvChannelBinding, "514")).provider_id, "514")

    async def test_group_order_drives_both_live_exports(self):
        async with self.sessions() as session:
            first = LiveGroup(name="直播分组")
            session.add(first)
            await session.commit()
            channels = {}
            for name in ("首个频道", "次个频道"):
                entry = await create_master(ChannelFields(name=name, group_id=first.id), session)
                channels[name] = entry["id"]
                url = "https://fixture.test/" + str(entry["id"])
                probe = ProbeResult(True, "direct", 200, 1, None, "video/mp2t", url, 564)
                with patch("app.routers.live.probe_live_url", new=AsyncMock(return_value=probe)):
                    await create_source(LiveSourceCreate(catalog_channel_id=entry["id"], url=url), session)
            await reorder_library(ChannelOrderUpdate(group_id=first.id, channel_id=channels["次个频道"],
                                                     anchor_id=channels["首个频道"], placement="before"), session)
            listed = await list_library(group_id=first.id, limit=10, offset=0, session=session)
            self.assertEqual([row["name"] for row in listed["items"]], ["次个频道", "首个频道"])
            for content in (await build_txt(session), await build_m3u(session, base_url="https://fixture.test")):
                self.assertLess(content.index("次个频道"), content.index("首个频道"))
