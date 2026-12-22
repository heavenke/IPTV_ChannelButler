from __future__ import annotations

import sqlite3
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import asyncpg
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from .. import database
from ..config import APP_VERSION, data_dir
from ..database import get_session
from ..deps import clear_session_cookie, require_user
from ..services.site_backup import (
    MAX_ARCHIVE_BYTES,
    BackupError,
    migrate_database,
    restore_backup,
    write_backup,
)
from ..services.site_maintenance import maintenance

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_user)])


class DatabaseChange(BaseModel):
    backend: Literal["sqlite", "postgresql"]
    url: SecretStr | None = None


def _status() -> dict:
    return {
        "backend": database.engine.dialect.name,
        "version": APP_VERSION,
        "max_backup_bytes": MAX_ARCHIVE_BYTES,
    }


@router.get("/storage")
async def get_storage() -> dict:
    return _status()


@router.post("/database")
async def change_database(
    payload: DatabaseChange, request: Request, session: AsyncSession = Depends(get_session),
) -> dict:
    if payload.backend == "postgresql":
        if not payload.url:
            raise HTTPException(422, "请输入 PostgreSQL 连接地址。")
        try:
            url = database.postgres_url(payload.url.get_secret_value())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        new_file = None
    else:
        if database.engine.dialect.name == "sqlite":
            return _status()
        new_file = data_dir() / f"channelbutler-{uuid.uuid4().hex}.db"
        url = database.sqlite_url(new_file)
    if url == database.engine.url:
        return _status()

    await session.close()
    async with maintenance.exclusive(request):
        target = database.open_engine(url)
        try:
            await migrate_database(database.engine, target)
            await database.activate_database(target)
            maintenance.revision += 1
        except BackupError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (SQLAlchemyError, asyncpg.PostgresError, sqlite3.Error, OSError, TimeoutError) as exc:
            raise HTTPException(422, "数据库切换失败，请检查连接、访问权限和目标库状态。") from exc
        finally:
            if database.engine is not target:
                await target.dispose()
                if new_file:
                    for suffix in ("", "-wal", "-shm"):
                        Path(str(new_file) + suffix).unlink(missing_ok=True)
    return _status()


@router.get("/backup")
async def download_backup(
    request: Request, session: AsyncSession = Depends(get_session),
) -> FileResponse:
    await session.close()
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as handle:
        path = Path(handle.name)
    try:
        async with maintenance.exclusive(request):
            await write_backup(database.engine, path)
    except BaseException as exc:
        path.unlink(missing_ok=True)
        if isinstance(exc, BackupError):
            raise HTTPException(422, str(exc)) from exc
        raise
    return FileResponse(
        path,
        filename=f"channelbutler-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}Z.zip",
        media_type="application/zip",
        headers={"Cache-Control": "private, no-store"},
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


@router.post("/backup/import")
async def upload_backup(
    request: Request,
    response: Response,
    backup: UploadFile = File(...),
    confirm_replace: bool = Form(False),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if not confirm_replace:
        raise HTTPException(422, "请确认使用备份替换站点数据。")
    if backup.size is not None and backup.size > MAX_ARCHIVE_BYTES:
        raise HTTPException(413, "备份文件最大为 512 MB。")
    await session.close()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "backup.zip"
        size = 0
        with path.open("wb") as output:
            while chunk := await backup.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise HTTPException(413, "备份文件最大为 512 MB。")
                output.write(chunk)
        try:
            async with maintenance.exclusive(request):
                await restore_backup(database.engine, path)
                maintenance.revision += 1
        except BackupError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (SQLAlchemyError, OSError, RuntimeError) as exc:
            raise HTTPException(422, "恢复失败，请检查备份内容、数据卷和剩余空间。") from exc
    clear_session_cookie(response)
    return {"ok": True, "login_required": True}
