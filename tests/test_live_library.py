from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import LiveChannel, LiveGroup, LiveSource, Logo
from app.services import logo_service
from app.services.live_playlist import build_m3u, build_txt
from app.services.live_status import recompute_live_status


class LiveLibraryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "live.db"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_auto_disable_and_recovery(self) -> None:
        async with self.Session() as session:
            group = LiveGroup(name="央视频道", sort_order=1)
            channel = LiveChannel(name="CCTV1", group=group)
            live = LiveSource(channel=channel, url="https://example.test/live.ts", is_alive=True)
            dead = LiveSource(channel=channel, url="https://example.test/dead.ts", is_alive=False)
            session.add_all([group, channel, live, dead])
            await session.commit()

            await recompute_live_status(session)
            await session.commit()
            self.assertFalse(channel.auto_disabled)
            self.assertFalse(group.auto_disabled)

            live.is_alive = False
            await recompute_live_status(session)
            await session.commit()
            self.assertTrue(channel.auto_disabled)
            self.assertTrue(group.auto_disabled)

            live.is_alive = True
            dead.is_alive = True
            await recompute_live_status(session)
            await session.commit()
            self.assertFalse(channel.auto_disabled)
            self.assertFalse(group.auto_disabled)

    async def test_playlist_order_grouping_and_logo(self) -> None:
        async with self.Session() as session:
            logo = Logo(
                name="CCTV1",
                filename="CCTV1.png",
                lookup_key="g:cctv1",
                is_preset=True,
                mime="image/png",
            )
            group_a = LiveGroup(name="A组", sort_order=2)
            group_b = LiveGroup(name="B组", sort_order=1)
            channel_b = LiveChannel(
                name="B频道",
                group=group_b,
                sort_order=2,
                sources=[LiveSource(url="https://example.test/b.ts", is_alive=True, sort_order=1)],
            )
            channel_a = LiveChannel(
                name="CCTV1",
                group=group_a,
                sort_order=1,
                logo=logo,
                sources=[
                    LiveSource(url="https://example.test/a.ts", is_alive=True, sort_order=1),
                    LiveSource(url="https://example.test/a-dead.ts", is_alive=False, sort_order=2),
                ],
            )
            channel_ungrouped = LiveChannel(
                name="未分组频道",
                sort_order=1,
                sources=[LiveSource(url="https://example.test/c.ts", is_alive=True)],
            )
            session.add_all([logo, group_a, group_b, channel_b, channel_a, channel_ungrouped])
            await session.commit()
            await recompute_live_status(session)
            await session.commit()

            txt = await build_txt(session, only_alive=True, grouped=True)
            self.assertEqual(
                txt,
                "B组,#genre#\n"
                "B频道,https://example.test/b.ts\n"
                "A组,#genre#\n"
                "CCTV1,https://example.test/a.ts\n"
                "未分组,#genre#\n"
                "未分组频道,https://example.test/c.ts\n",
            )

            flat = await build_txt(session, only_alive=True, grouped=False)
            self.assertNotIn("#genre#", flat)
            self.assertNotIn("a-dead.ts", flat)

            m3u = await build_m3u(
                session, base_url="https://example.test/", only_alive=True
            )
            self.assertIn(
                'tvg-logo="https://example.test/logo/CCTV1.png"', m3u
            )
            self.assertIn('group-title="B组",B频道', m3u)
            self.assertIn('group-title="未分组",未分组频道', m3u)
            self.assertNotIn("a-dead.ts", m3u)

            include_dead = await build_txt(session, only_alive=False, grouped=False)
            self.assertIn("a-dead.ts", include_dead)

    async def test_preset_logo_sync_and_name_lookup(self) -> None:
        icon_dir = Path(self.tmp.name) / "icons"
        icon_dir.mkdir()
        (icon_dir / "CCTV1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        (icon_dir / "湖南卫视.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        (icon_dir / "ignore.txt").write_text("not an image")

        async with self.Session() as session:
            with patch.object(logo_service, "channel_icon_dir", return_value=icon_dir):
                result = await logo_service.sync_preset_logos(session)
                self.assertEqual(result["added"], 2)
                self.assertEqual(result["skipped"], 0)

                by_alias = await logo_service.find_logo_by_name(session, "CCTV-1.png")
                self.assertIsNotNone(by_alias)
                self.assertEqual(by_alias.name, "CCTV1")
                by_chinese = await logo_service.find_logo_by_name(session, "湖南卫视")
                self.assertIsNotNone(by_chinese)
                self.assertEqual(by_chinese.name, "湖南卫视")

                again = await logo_service.sync_preset_logos(session)
                self.assertEqual(again["added"], 0)
                self.assertEqual(again["skipped"], 2)

    async def test_invalid_preset_files_are_skipped_and_removed(self) -> None:
        icon_dir = Path(self.tmp.name) / "icons2"
        icon_dir.mkdir()
        (icon_dir / "CCTV1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        (icon_dir / "broken.png").write_text("<html>404 Not Found</html>")

        async with self.Session() as session:
            with patch.object(logo_service, "channel_icon_dir", return_value=icon_dir):
                first = await logo_service.sync_preset_logos(session)
                self.assertEqual(first["added"], 1)
                self.assertEqual(first["skipped"], 1)
                invalid = (
                    await session.execute(
                        select(Logo).where(Logo.filename == "broken.png")
                    )
                ).scalar_one_or_none()
                self.assertIsNone(invalid)

                session.add(
                    Logo(
                        name="broken",
                        filename="broken.png",
                        lookup_key="g:broken",
                        is_preset=True,
                        mime="image/png",
                    )
                )
                await session.commit()
                second = await logo_service.sync_preset_logos(session)
                self.assertEqual(second["added"], 0)
                self.assertEqual(second["removed"], 1)
                invalid = (
                    await session.execute(
                        select(Logo).where(Logo.filename == "broken.png")
                    )
                ).scalar_one_or_none()
                self.assertIsNone(invalid)


if __name__ == "__main__":
    unittest.main()
