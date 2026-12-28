from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.datastructures import UploadFile

from app.config import settings
from app.database import Base
from app.models import Channel, ChannelGroupMembership, IptvLiveLine, LiveChannel, LiveGroup, LiveSource, Logo, Setting, Source
from app.routers.iptv import IptvScheduleWrite, save_configuration, update_iptv_schedule
from app.routers.sources import OfficialSourcesSelection, add_official_catalogue, delete_source, list_sources, official_catalogue, update_source
from app.schemas import SourcePatch
from app.services import logo_service
from app.services.iptv_collection import SNAPSHOT_KEY
from app.services.seed import setup_defaults


class CatalogueAdministrationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def test_fresh_install_and_explicit_official_sources(self):
        async with self.sessions() as session:
            with patch.object(settings, "enable_official_sources", False):
                await setup_defaults(session)
                self.assertEqual(await session.scalar(select(func.count(Source.id))), 0)
                listing = await official_catalogue(session)
                example = next(item for item in listing["items"] if item["key"] == "cntv_cbox")
                self.assertFalse(example["added"])
                selection = OfficialSourcesSelection(keys=[example["key"]])
                self.assertEqual(await add_official_catalogue(selection, session), {"added": ["cntv_cbox"]})
                self.assertEqual(await add_official_catalogue(selection, session), {"added": []})
                await setup_defaults(session)
                self.assertEqual(await session.scalar(select(func.count(Source.id))), 1)
                source = await session.scalar(select(Source))
                self.assertTrue(source.is_builtin)
                source_id = source.id
                self.assertTrue(source.enabled)
                await delete_source(source_id, session)
                self.assertFalse(source.enabled)
                self.assertIsNone(source.next_run_at)
                self.assertEqual(await list_sources(session), {"items": []})
                listing = await official_catalogue(session)
                self.assertFalse(next(item for item in listing["items"] if item["key"] == "cntv_cbox")["added"])
                await setup_defaults(session)
                self.assertEqual(await list_sources(session), {"items": []})
                self.assertEqual(await add_official_catalogue(selection, session), {"added": ["cntv_cbox"]})
                visible, = (await list_sources(session))["items"]
                self.assertEqual(visible["id"], source_id)
                self.assertTrue(visible["enabled"])
                self.assertEqual(await session.scalar(select(func.count(Source.id))), 1)
                self.assertGreater(await session.scalar(select(func.count(Channel.id))), 0)

    async def test_replacing_a_preset_keeps_id_associations_and_survives_sync(self):
        with TemporaryDirectory() as folder:
            preset = Path(folder) / "preset"
            uploads = Path(folder) / "uploads"
            preset.mkdir()
            uploads.mkdir()
            original = b"\x89PNG\r\n\x1a\noriginal"
            updated = b"\xff\xd8\xffreplacement"
            (preset / "样例.png").write_bytes(original)

            with patch.object(logo_service, "channel_icon_dir", return_value=preset), patch.object(logo_service, "logo_upload_dir", return_value=uploads):
                async with self.sessions() as session:
                    await logo_service.sync_preset_logos(session)
                    logo = await session.scalar(select(Logo))
                    logo_id = logo.id
                    session.add(LiveChannel(name="样例频道", logo_id=logo_id))
                    await session.commit()
                    upload = UploadFile(BytesIO(updated), filename="replacement.jpg")
                    result = await logo_service.replace_logo_image(session, logo, "重命名样例", upload)
                    self.assertEqual(result.id, logo_id)
                    self.assertEqual(result.mime, "image/jpeg")
                    self.assertTrue(result.is_preset)
                    self.assertEqual(logo_service.logo_file_path(result).read_bytes(), updated)
                    self.assertEqual((preset / "样例.png").read_bytes(), original)
                    self.assertEqual(await session.scalar(select(LiveChannel.logo_id)), logo_id)
                    await logo_service.sync_preset_logos(session)
                    self.assertEqual(await session.scalar(select(func.count(Logo.id))), 1)
                    with self.assertRaisesRegex(ValueError, "仅支持"):
                        await logo_service.replace_logo_image(session, result, result.name, UploadFile(BytesIO(b"invalid")))
                    self.assertEqual(logo_service.logo_file_path(result).read_bytes(), updated)

    async def test_schedule_update_is_preserved_by_connection_edits(self):
        connection = {
            "account": "fixture-user", "password": "fixture-password", "mac": "00:11:22:33:44:55",
            "domain": "https://fixture.test",
        }
        async with self.sessions() as session:
            initial = await save_configuration({**connection, "rtsp_forward": True}, session)
            self.assertEqual(initial["options"]["domain"], "https://fixture.test")
            self.assertTrue(initial["options"]["address_transform"])
            current = await update_iptv_schedule(IptvScheduleWrite(schedule_enabled=True, interval_hours=11), session)
            self.assertTrue(current["options"]["schedule_enabled"])
            self.assertEqual(current["options"]["interval_hours"], 11)
            self.assertIsNotNone(current["next_run_at"])
            saved = await save_configuration({**connection, "domain": "192.0.2.10", "password": None}, session)
            self.assertEqual(saved["options"]["domain"], "http://192.0.2.10")
            self.assertTrue(saved["options"]["rtsp_forward"])
            self.assertEqual(saved["next_run_at"], current["next_run_at"])
            self.assertEqual(saved["options"]["interval_hours"], 11)
            self.assertTrue(saved["password_configured"])
            ipv6 = await save_configuration({**connection, "domain": "2001:db8::1", "password": None}, session)
            self.assertEqual(ipv6["options"]["domain"], "http://[2001:db8::1]")
            hostname = await save_configuration({**connection, "domain": "relay.example.test", "password": None}, session)
            self.assertEqual(hostname["options"]["domain"], "http://relay.example.test")
            direct = await save_configuration({**connection, "address_transform": False, "password": None}, session)
            self.assertFalse(direct["options"]["address_transform"])
            self.assertEqual(direct["next_run_at"], current["next_run_at"])
            paused = await update_iptv_schedule(IptvScheduleWrite(schedule_enabled=False, interval_hours=11), session)
            self.assertIsNone(paused["next_run_at"])


    async def test_address_conversion_switch_rewrites_both_streams_and_catchup(self):
        connection = {"domain": "https://gateway.example.test", "port": 32123}
        lines = [
            {"key": "mc:op:71:0", "epg_id": "71", "kind": "multicast", "name": "演示频道",
             "address": "192.0.2.25@239.7.7.7:5000", "protocol": "rtp"},
            {"key": "rtsp:71", "epg_id": "71", "kind": "rtsp", "name": "演示频道",
             "address": "rtsp://media.example.test/live", "catchup": "rtsp://media.example.test/replay"},
        ]
        async with self.sessions() as session:
            await save_configuration({**connection, "multicast_enabled": True, "rtsp_enabled": True}, session)
            session.add(Setting(key=SNAPSHOT_KEY, value={"lines": lines, "channels": 1}))
            await session.commit()
            forwarded = await save_configuration({**connection, "address_transform": True}, session)
            self.assertTrue(forwarded["options"]["address_transform"])
            sources = dict((await session.execute(
                select(IptvLiveLine.key, LiveSource.url).join(IptvLiveLine.source)
            )).all())
            self.assertEqual(sources, {
                "mc:op:71:0": "https://gateway.example.test:32123/udp/192.0.2.25@239.7.7.7:5000",
                "rtsp:71": "https://gateway.example.test:32123/rtsp/media.example.test:554/live",
            })
            self.assertEqual((await session.get(IptvLiveLine, "rtsp:71")).catchup_url,
                             "https://gateway.example.test:32123/rtsp/media.example.test:554/replay")
            direct = await save_configuration({"address_transform": False, "domain": ""}, session)
            self.assertFalse(direct["options"]["address_transform"])
            self.assertTrue(direct["options"]["multicast_enabled"])
            self.assertTrue(direct["options"]["rtsp_enabled"])
            sources = dict((await session.execute(
                select(IptvLiveLine.key, LiveSource.url).join(IptvLiveLine.source)
            )).all())
            self.assertEqual(sources, {"mc:op:71:0": "rtp://192.0.2.25@239.7.7.7:5000",
                                       "rtsp:71": "rtsp://media.example.test/live"})
            self.assertEqual((await session.get(IptvLiveLine, "rtsp:71")).catchup_url, "rtsp://media.example.test/replay")

    async def test_rename_custom_source_moves_only_its_derived_group_to_existing_name(self):
        async with self.sessions() as session:
            source = Source(key="custom_admin_fixture", kind="custom", provider="xmltv", name="旧源名")
            old_group = LiveGroup(name="旧源名")
            new_group = LiveGroup(name="新源名")
            manual_group = LiveGroup(name="手工分组")
            session.add_all([source, old_group, new_group, manual_group])
            await session.flush()
            auto = Channel(key="source-linked-fixture", xmltv_id=f"custom_{source.id}_linked", name="节目频道", group_name="旧源名")
            manual = Channel(key="source-manual-fixture", xmltv_id=f"custom_{source.id}_manual", name="手工频道", group_name="手工分组")
            session.add_all([auto, manual])
            await session.flush()
            session.add_all([
                ChannelGroupMembership(channel_id=auto.id, group_id=old_group.id),
                ChannelGroupMembership(channel_id=manual.id, group_id=manual_group.id),
            ])
            await session.commit()
            removed_id = old_group.id

            await update_source(source.id, SourcePatch(name="新源名"), session)
            self.assertIsNone(await session.get(LiveGroup, removed_id))
            self.assertEqual(auto.group_name, "新源名")
            moved = await session.get(ChannelGroupMembership, auto.id)
            self.assertEqual(moved.group_id, new_group.id)
            unchanged = await session.get(ChannelGroupMembership, manual.id)
            self.assertEqual(unchanged.group_id, manual_group.id)
            self.assertEqual(manual.group_name, "手工分组")
