from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from sqlalchemy import Integer, String, Table, func, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from ..config import channel_icon_dir, logo_upload_dir, rotate_session_secret
from ..database import Base
from ..models import Logo, Setting, Source, Task, User, UTCDateTime
from .channel_library import bind_catalogue, migrate_epg_group_memberships, refresh_live_channels, sync_channel_groups
from .iptv_collection import IPTV_PROVIDER, credentials, seal
from .logo_service import MAX_LOGO_BYTES, sniff_image

BACKUP_FORMAT = "iptv-channelbutler"
BACKUP_VERSION = 4
CHANNEL_LIBRARY_TABLES = frozenset({'live_channel_bindings', 'iptv_channel_bindings', 'channel_aliases', 'channel_group_memberships'})
IPTV_TABLES = frozenset({"iptv_live_channels", "iptv_live_groups", "iptv_live_lines", "iptv_live_merges"})
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 4 * MAX_ARCHIVE_BYTES
MAX_ROW_BYTES = 2 * 1024 * 1024
BATCH_SIZE = 500


class BackupError(ValueError):
    pass


def _tables() -> tuple[Table, ...]:
    return tuple(Base.metadata.sorted_tables)


def _entry(table: Table) -> str:
    return f"database/{table.name}.jsonl"


def _include(table: Table, row: dict) -> bool:
    # Old installations may still contain keys for the removed distribution protocol.
    return table is not Setting.__table__ or not row["key"].startswith("live_encrypted_")


def _filename(value: str) -> str:
    if not value or value in {".", ".."} or any(char in value for char in "/\\:\x00"):
        raise BackupError("备份包含无效的台标文件名。")
    return value


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Unsupported backup field type: {type(value).__name__}")


async def _rows(conn: AsyncConnection, table: Table) -> AsyncIterator[list[dict]]:
    query = select(table).order_by(*table.primary_key.columns)
    async with conn.stream(query) as records:
        async for batch in records.mappings().partitions(BATCH_SIZE):
            yield [dict(row) for row in batch if _include(table, row)]


@asynccontextmanager
async def _snapshot(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            await conn.execution_options(isolation_level="REPEATABLE READ")
        async with conn.begin():
            if conn.dialect.name == "sqlite":
                await conn.exec_driver_sql("BEGIN")
            yield conn


async def write_backup(engine: AsyncEngine, path: Path) -> None:
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
        archive.writestr("manifest.json", json.dumps({
            "format": BACKUP_FORMAT,
            "version": BACKUP_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "tables": [table.name for table in _tables()],
        }))
        async with _snapshot(engine) as conn:
            for table in _tables():
                logo_files = []
                with archive.open(_entry(table), "w") as output:
                    async for batch in _rows(conn, table):
                        for row in batch:
                            if table is Logo.__table__:
                                filename = _filename(row["filename"])
                                directory = channel_icon_dir() if row["is_preset"] else None
                                bundled = directory / filename if directory else None
                                file = bundled if bundled and bundled.is_file() else logo_upload_dir() / filename
                                logo_files.append((file, filename))
                            if table is Source.__table__ and row["provider"] == IPTV_PROVIDER:
                                config = dict(row["config"])
                                if "sealed" in config:
                                    try:
                                        config["backup_credentials"] = credentials(config)
                                    except (OSError, ValueError) as exc:
                                        raise BackupError("无法读取 IPTV 鉴权配置，请重新保存后再备份。") from exc
                                    del config["sealed"]
                                    row["config"] = config
                            line = json.dumps(row, ensure_ascii=False, default=_json_default, allow_nan=False)
                            output.write(line.encode("utf-8") + b"\n")
                for file, filename in logo_files:
                    if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_LOGO_BYTES:
                        raise BackupError("站点有台标文件缺失或超过大小上限，无法生成完整备份。")
                    archive.write(file, f"logos/{filename}")
        if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
            raise BackupError("站点数据超过单个备份的大小上限。")
    if path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise BackupError("站点数据超过单个备份的大小上限。")


def _read_manifest(archive: ZipFile) -> tuple[tuple[Table, ...], set[str]]:
    entries = archive.infolist()
    names = {entry.filename for entry in entries}
    if (
        len(entries) != len(names) or len(entries) > 20_000
        or "manifest.json" not in names
        or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES
        or archive.getinfo("manifest.json").file_size > 16_384
    ):
        raise BackupError("备份结构无效或体积超过上限。")
    manifest = json.loads(archive.read("manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
        raise BackupError("备份版本与当前系统不兼容。")
    version = manifest.get("version")
    tables = _tables()
    if version in {1, 2, 3}:
        tables = tuple(table for table in tables if table.name != "channel_library_orders")
    if version in {1, 2}:
        tables = tuple(table for table in tables if table.name not in CHANNEL_LIBRARY_TABLES)
    if version == 1:
        tables = tuple(table for table in tables if table.name not in IPTV_TABLES)
    if version not in {1, 2, 3, BACKUP_VERSION} or manifest.get("tables") != [table.name for table in tables]:
        raise BackupError("备份版本与当前系统不兼容。")
    required = {"manifest.json", *(_entry(table) for table in tables)}
    if not required.issubset(names):
        raise BackupError("备份缺少数据库表。")
    images = names - required
    for name in images:
        if not name.startswith("logos/") or archive.getinfo(name).file_size > MAX_LOGO_BYTES:
            raise BackupError("备份包含未知或超限的附件。")
        _filename(name.removeprefix("logos/"))
    return tables, images


def _decode(table: Table, line: bytes) -> dict:
    row = json.loads(line)
    if not isinstance(row, dict) or set(row) != set(table.columns.keys()):
        raise BackupError(f"备份表 {table.name} 的字段无效。")
    for column in table.columns:
        value = row[column.name]
        if value is None:
            continue
        if isinstance(column.type, UTCDateTime):
            row[column.name] = datetime.fromisoformat(value)
        elif isinstance(column.type, String):
            if not isinstance(value, str) or (column.type.length and len(value) > column.type.length):
                raise BackupError(f"备份表 {table.name} 包含无效文本。")
        elif isinstance(column.type, Integer):
            if type(value) is not int or not -(2**31) <= value < 2**31:
                raise BackupError(f"备份表 {table.name} 包含无效整数。")
    return row


def _restore_logo(archive: ZipFile, images: set[str], row: dict) -> None:
    filename = _filename(row["filename"])
    entry = f"logos/{filename}"
    if entry not in images:
        raise BackupError("备份缺少台标文件。")
    data = archive.read(entry)
    detected = sniff_image(data)
    if detected is None or detected[0] != row["mime"]:
        raise BackupError("备份包含无法识别的台标文件。")
    images.remove(entry)
    directory = channel_icon_dir() if row["is_preset"] else None
    bundled = directory / filename if directory else None
    if bundled and bundled.is_file() and bundled.read_bytes() == data:
        return
    digest = hashlib.sha256(data).hexdigest()
    restored = f"restore-{row['id']}-{digest}{detected[1]}"
    path = logo_upload_dir() / restored
    if path.is_symlink():
        raise BackupError("台标目录包含冲突文件。")
    if not path.exists() or path.read_bytes() != data:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            temporary.write(data)
            written = Path(temporary.name)
        try:
            written.replace(path)
        finally:
            written.unlink(missing_ok=True)
    # Publish the new file before the database points at it; readers can keep using the old file.
    row["filename"] = restored
    row["size_bytes"] = len(data)


async def _lock_tables(conn: AsyncConnection) -> None:
    if conn.dialect.name == "postgresql":
        quote = conn.dialect.identifier_preparer.quote
        names = ", ".join(quote(table.name) for table in _tables())
        await conn.exec_driver_sql(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE")


async def _restart_sequences(conn: AsyncConnection) -> None:
    if conn.dialect.name != "postgresql":
        return
    for table in _tables():
        if "id" not in table.columns:
            continue
        sequence = await conn.scalar(
            text("SELECT pg_catalog.pg_get_serial_sequence(:table, 'id')"), {"table": table.name},
        )
        if sequence:
            last_id = await conn.scalar(select(func.max(table.c.id)))
            await conn.exec_driver_sql(f"ALTER SEQUENCE {sequence} RESTART WITH {max(1, (last_id or 0) + 1)}")


async def _import_table(conn: AsyncConnection, table: Table, archive: ZipFile, images: set[str]) -> None:
    batch = []
    with archive.open(_entry(table)) as source:
        while line := source.readline(MAX_ROW_BYTES + 1):
            if len(line) > MAX_ROW_BYTES:
                raise BackupError(f"备份表 {table.name} 中的记录过长。")
            row = _decode(table, line)
            if not _include(table, row):
                continue
            if table is Logo.__table__:
                _restore_logo(archive, images, row)
            elif table is Source.__table__ and row["provider"] == IPTV_PROVIDER:
                config = row["config"]
                if not isinstance(config, dict) or "sealed" in config:
                    raise BackupError("备份包含无效的 IPTV 鉴权配置。")
                values = config.pop("backup_credentials", None)
                if values is not None:
                    fields = {"account", "password", "mac", "proxy_token"}
                    if not isinstance(values, dict) or values.keys() - fields or not all(
                        isinstance(value, str) for value in values.values()
                    ):
                        raise BackupError("备份包含无效的 IPTV 鉴权配置。")
                    config["sealed"] = seal(values)
            elif table is Task.__table__ and row["status"] in {"queued", "running"}:
                row.update(
                    status="skipped", error="备份恢复，原任务未继续执行",
                    finished_at=datetime.now(timezone.utc),
                )
            batch.append(row)
            if len(batch) == BATCH_SIZE:
                await conn.execute(table.insert(), batch)
                batch = []
        if batch:
            await conn.execute(table.insert(), batch)


async def restore_backup(engine: AsyncEngine, path: Path) -> None:
    try:
        with ZipFile(path) as archive:
            tables, images = _read_manifest(archive)
            async with engine.begin() as conn:
                await _lock_tables(conn)
                for table in reversed(_tables()):
                    await conn.execute(table.delete())
                for table in tables:
                    await _import_table(conn, table, archive, images)
                if images or not await conn.scalar(select(User.id).limit(1)):
                    raise BackupError("备份包含未关联的台标或缺少管理员账号。")
                await _restart_sequences(conn)
                async with AsyncSession(bind=conn, join_transaction_mode="rollback_only") as session:
                    await bind_catalogue(session)
                    await sync_channel_groups(session)
                    await migrate_epg_group_memberships(session)
                    await refresh_live_channels(session)
                    await session.flush()
                rotate_session_secret()
    except (BadZipFile, ValueError, TypeError, RuntimeError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("备份文件损坏或记录格式无效。") from exc


async def migrate_database(source: AsyncEngine, target: AsyncEngine) -> None:
    async with _snapshot(source) as old, target.begin() as new:
        tables = await new.run_sync(lambda conn: inspect(conn).get_table_names())
        if set(tables) - {table.name for table in _tables()}:
            raise BackupError("目标数据库包含其他表，请使用专用空数据库。")
        await new.run_sync(Base.metadata.create_all)
        await _lock_tables(new)
        for table in _tables():
            if (await new.execute(select(table).limit(1))).first() is not None:
                raise BackupError("目标数据库已有数据，请使用专用空数据库。")
        for table in _tables():
            async for batch in _rows(old, table):
                if batch:
                    await new.execute(table.insert(), batch)
        await _restart_sequences(new)
