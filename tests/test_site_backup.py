from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from sqlalchemy import select

from app.config import get_session_secret, settings
from app.database import Base, open_engine, sqlite_url
from app.models import Channel, LiveChannel, LiveSource, Logo, Program, Setting, Source, User
from app.services import logo_service, site_backup
from app.services.iptv_collection import IPTV_PROVIDER, IPTV_SOURCE_KEY, credentials, seal


PNG = b"\x89PNG\r\n\x1a\n" + b"fixture"


class SiteBackupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.origin = open_engine(sqlite_url(self.root / "origin.db"))
        self.target = open_engine(sqlite_url(self.root / "target.db"))
        self.addAsyncCleanup(self.origin.dispose)
        self.addAsyncCleanup(self.target.dispose)
        for engine in (self.origin, self.target):
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        patcher = patch.object(settings, "data_dir", str(self.root / "data"))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def seed(self) -> None:
        icons = self.root / "icons"
        icons.mkdir()
        (icons / "preset.png").write_bytes(PNG)
        logo_service.logo_upload_dir().joinpath("upload.png").write_bytes(PNG)
        now = datetime.now(timezone.utc)
        async with self.origin.begin() as conn:
            await conn.execute(User.__table__.insert().values(id=7, username="backup_admin", password_hash="fixture"))
            await conn.execute(Setting.__table__.insert().values(key="live_plain_enabled", value=False))
            await conn.execute(Logo.__table__.insert(), [
                {"id": 1, "name": "预置", "filename": "preset.png", "is_preset": True, "size_bytes": len(PNG)},
                {"id": 2, "name": "上传", "filename": "upload.png", "is_preset": False, "size_bytes": len(PNG)},
            ])
            await conn.execute(Source.__table__.insert().values(
                id=3, key="fixture", kind="custom", provider="xmltv", name="节目源",
            ))
            await conn.execute(Channel.__table__.insert().values(id=5, key="test", xmltv_id="test", name="节目频道"))
            await conn.execute(Program.__table__.insert().values(
                id=9, channel_id=5, source_id=3, priority=10, title="节目", start_time=now, end_time=now,
            ))
            await conn.execute(LiveChannel.__table__.insert().values(id=4, name="直播频道", logo_id=2))
            await conn.execute(LiveSource.__table__.insert().values(
                id=11, channel_id=4, label="线路", url="http://example.test/stream",
            ))

    async def export(self) -> Path:
        path = self.root / "site.zip"
        with patch.object(site_backup, "channel_icon_dir", return_value=self.root / "icons"):
            await site_backup.write_backup(self.origin, path)
        return path

    async def test_restore_keeps_records_and_images_without_a_preset_bundle(self) -> None:
        await self.seed()
        previous_secret = get_session_secret()
        archive = await self.export()
        with patch.object(site_backup, "channel_icon_dir", return_value=None):
            await site_backup.restore_backup(self.target, archive)
        self.assertNotEqual(get_session_secret(), previous_secret)
        async with self.target.connect() as conn:
            self.assertEqual(await conn.scalar(select(User.username)), "backup_admin")
            self.assertEqual(await conn.scalar(select(Program.title)), "节目")
            self.assertEqual(await conn.scalar(select(LiveChannel.logo_id)), 2)
            self.assertIs(await conn.scalar(select(Setting.value)), False)
            filenames = (await conn.execute(select(Logo.filename, Logo.is_preset))).all()
        self.assertEqual({preset for _, preset in filenames}, {True, False})
        for filename, _ in filenames:
            self.assertEqual(logo_service.logo_upload_dir().joinpath(filename).read_bytes(), PNG)

    async def test_invalid_archive_rolls_back_existing_data(self) -> None:
        await self.seed()
        good = await self.export()
        corrupt = self.root / "invalid.zip"
        async with self.target.begin() as conn:
            await conn.execute(User.__table__.insert().values(username="keep", password_hash="fixture"))
        with ZipFile(good) as valid, ZipFile(corrupt, "w") as invalid:
            for entry in valid.namelist():
                data = b'{"unexpected":1}\n' if entry == "database/users.jsonl" else valid.read(entry)
                invalid.writestr(entry, data)
        previous_secret = get_session_secret()
        with self.assertRaises(site_backup.BackupError):
            await site_backup.restore_backup(self.target, corrupt)
        self.assertEqual(get_session_secret(), previous_secret)
        async with self.target.connect() as conn:
            self.assertEqual(await conn.scalar(select(User.username)), "keep")

    async def test_migration_preserves_ids_and_refuses_a_populated_target(self) -> None:
        await self.seed()
        await site_backup.migrate_database(self.origin, self.target)
        with self.assertRaisesRegex(site_backup.BackupError, "已有数据"):
            await site_backup.migrate_database(self.origin, self.target)
        async with self.target.connect() as conn:
            self.assertEqual(await conn.scalar(select(LiveSource.id)), 11)
        async with self.origin.connect() as conn:
            self.assertEqual(await conn.scalar(select(Program.id)), 9)

    async def test_iptv_credentials_restore_across_installations(self) -> None:
        await self.seed()
        values = {"account": "fixture", "password": "example-only", "mac": "00:11:22:33:44:55"}
        encrypted = seal(values)
        async with self.origin.begin() as conn:
            await conn.execute(Source.__table__.insert().values(
                key=IPTV_SOURCE_KEY, kind="iptv", provider=IPTV_PROVIDER, name="IPTV",
                config={"options": {"port": 32051}, "sealed": encrypted},
            ))
        archive = await self.export()
        with patch.object(settings, "data_dir", str(self.root / "fresh")):
            await site_backup.restore_backup(self.target, archive)
            async with self.target.connect() as conn:
                config = await conn.scalar(select(Source.config).where(Source.provider == IPTV_PROVIDER))
            self.assertNotEqual(config["sealed"], encrypted)
            self.assertNotIn("backup_credentials", config)
            self.assertEqual(credentials(config), values)
            self.assertEqual(config["options"]["port"], 32051)

    async def test_restores_2_1_0_archives(self) -> None:
        await self.seed()
        current = await self.export()
        legacy = self.root / "legacy.zip"
        with ZipFile(current) as origin, ZipFile(legacy, "w") as output:
            manifest = json.loads(origin.read("manifest.json"))
            manifest["version"] = 1
            excluded = site_backup.IPTV_TABLES | site_backup.CHANNEL_LIBRARY_TABLES | {"channel_library_orders"}
            manifest["tables"] = [name for name in manifest["tables"] if name not in excluded]
            output.writestr("manifest.json", json.dumps(manifest))
            for entry in origin.namelist():
                if entry != "manifest.json" and entry not in {f"database/{name}.jsonl" for name in excluded}:
                    output.writestr(entry, origin.read(entry))
        await site_backup.restore_backup(self.target, legacy)
        async with self.target.connect() as conn:
            self.assertEqual(await conn.scalar(select(User.username)), "backup_admin")
