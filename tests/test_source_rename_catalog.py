from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Channel, ChannelSource, Program, Source
from app.routers.catalog import list_channels, list_programs
from app.routers.sources import update_source
from app.schemas import SourcePatch


class SourceRenameCatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_rename_updates_existing_channel_labels_without_changing_program_source(self):
        engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            session.add_all([
                Source(id=4, key="custom_first", name="新名称", kind="custom", provider="xmltv"),
                Source(id=40, key="custom_second", name="A", kind="custom", provider="xmltv"),
                Source(id=41, key="official", name="官方源", kind="official", provider="official"),
            ])
            await session.flush()
            first = Channel(key="first", xmltv_id="custom_4_first", name="频道一", group_name="A")
            second = Channel(key="second", xmltv_id="custom_40_second", name="频道二", group_name="A")
            official = Channel(key="official", xmltv_id="official_station", name="频道三", group_name="官方分组")
            session.add_all([first, second, official])
            await session.flush()
            start = datetime(2026, 12, 23, 2, tzinfo=timezone.utc)
            session.add_all([
                ChannelSource(channel_id=first.id, source_id=4, source_channel_id="first", source_channel_name=first.name),
                ChannelSource(channel_id=first.id, source_id=40, source_channel_id="first", source_channel_name=first.name),
                Program(channel_id=first.id, source_id=40, priority=10, title="测试节目",
                        start_time=start, end_time=start + timedelta(hours=1)),
            ])
            await session.commit()

            programs = await list_programs(
                date_value="2026-12-23", channel_id=first.id, limit=80, offset=0, session=session,
            )
            self.assertEqual(programs["items"][0]["channel_group_name"], "新名称")
            self.assertEqual(programs["items"][0]["source_name"], "A")

            await update_source(4, SourcePatch(name="更新后的分组"), session=session)
            catalog = await list_channels(limit=500, offset=0, session=session)
            self.assertEqual(
                {item["xmltv_id"]: item["group_name"] for item in catalog["items"]},
                {"custom_4_first": "更新后的分组", "custom_40_second": "A", "official_station": "官方分组"},
            )
            self.assertIn("更新后的分组", catalog["groups"])
            filtered = await list_channels(group="更新后的分组", limit=500, offset=0, session=session)
            self.assertEqual([item["id"] for item in filtered["items"]], [first.id])

            programs = await list_programs(
                date_value="2026-12-23", channel_id=first.id, limit=80, offset=0, session=session,
            )
            item = programs["items"][0]
            self.assertEqual(item["channel_group_name"], "更新后的分组")
            self.assertEqual(item["source_name"], "A")
            self.assertEqual(item["xmltv_id"], "custom_4_first")
            self.assertEqual(first.group_name, "A")
