from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import LiveChannel, LiveGroup, LiveSource
from app.routers.live import delete_all_channels, delete_group


class LiveDeleteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'delete.db'}"
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()
        self.tmp.cleanup()

    async def _seed(self, session) -> dict[str, int]:
        group_a = LiveGroup(name="分组A", sort_order=1)
        group_b = LiveGroup(name="分组B", sort_order=2)
        channel_a = LiveChannel(
            name="频道A",
            group=group_a,
            sources=[LiveSource(url="https://example.test/a.ts", is_alive=True)],
        )
        channel_b = LiveChannel(
            name="频道B",
            group=group_b,
            sources=[LiveSource(url="https://example.test/b.ts", is_alive=True)],
        )
        channel_ungrouped = LiveChannel(
            name="未分组频道",
            sources=[LiveSource(url="https://example.test/u.ts", is_alive=True)],
        )
        session.add_all([group_a, group_b, channel_a, channel_b, channel_ungrouped])
        await session.commit()
        return {
            "group_a": group_a.id,
            "group_b": group_b.id,
            "channel_a": channel_a.id,
            "channel_b": channel_b.id,
            "channel_ungrouped": channel_ungrouped.id,
        }

    async def test_group_with_channels_requires_force(self) -> None:
        async with self.Session() as session:
            ids = await self._seed(session)
            with self.assertRaises(HTTPException) as context:
                await delete_group(ids["group_a"], force=False, session=session)
            self.assertEqual(context.exception.status_code, 409)
            self.assertEqual(
                (await session.execute(select(func.count(LiveChannel.id)))).scalar_one(),
                3,
            )

    async def test_force_delete_group_removes_only_its_channels(self) -> None:
        async with self.Session() as session:
            ids = await self._seed(session)
            result = await delete_group(ids["group_a"], force=True, session=session)
            self.assertEqual(result, {"ok": True, "deleted_channels": 1})
            self.assertIsNone(await session.get(LiveGroup, ids["group_a"]))
            self.assertIsNotNone(await session.get(LiveGroup, ids["group_b"]))
            self.assertIsNone(await session.get(LiveChannel, ids["channel_a"]))
            self.assertIsNotNone(await session.get(LiveChannel, ids["channel_b"]))
            self.assertIsNotNone(
                await session.get(LiveChannel, ids["channel_ungrouped"])
            )
            self.assertEqual(
                (
                    await session.execute(
                        select(func.count(LiveSource.id)).where(
                            LiveSource.channel_id == ids["channel_a"]
                        )
                    )
                ).scalar_one(),
                0,
            )
            self.assertEqual(
                (await session.execute(select(func.count(LiveSource.id)))).scalar_one(),
                2,
            )

    async def test_delete_all_channels_keeps_groups(self) -> None:
        async with self.Session() as session:
            await self._seed(session)
            result = await delete_all_channels(
                include_groups=False, session=session
            )
            self.assertEqual(
                result,
                {
                    "ok": True,
                    "deleted_channels": 3,
                    "deleted_sources": 3,
                    "deleted_groups": 0,
                },
            )
            self.assertEqual(
                (await session.execute(select(func.count(LiveGroup.id)))).scalar_one(),
                2,
            )
            self.assertEqual(
                (await session.execute(select(func.count(LiveChannel.id)))).scalar_one(),
                0,
            )
            self.assertEqual(
                (await session.execute(select(func.count(LiveSource.id)))).scalar_one(),
                0,
            )

    async def test_delete_all_channels_can_remove_groups(self) -> None:
        async with self.Session() as session:
            await self._seed(session)
            result = await delete_all_channels(
                include_groups=True, session=session
            )
            self.assertEqual(result["deleted_channels"], 3)
            self.assertEqual(result["deleted_sources"], 3)
            self.assertEqual(result["deleted_groups"], 2)
            self.assertEqual(
                (await session.execute(select(func.count(LiveGroup.id)))).scalar_one(),
                0,
            )


if __name__ == "__main__":
    unittest.main()
