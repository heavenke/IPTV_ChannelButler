from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import URL, event, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import data_dir, settings, write_private_text


class Base(DeclarativeBase):
    pass


def sqlite_url(path: Path) -> URL:
    return URL.create("sqlite+aiosqlite", database=str(path.resolve()))


def postgres_url(value: str) -> URL:
    try:
        url = make_url(value.strip())
    except (ArgumentError, ValueError) as exc:
        raise ValueError("请输入有效的 PostgreSQL 连接地址。") from exc
    if (
        url.drivername not in {"postgres", "postgresql", "postgresql+asyncpg"}
        or not url.database or not url.host or not url.username
    ):
        raise ValueError("连接地址需包含 PostgreSQL 主机、用户名和数据库名。")
    query = dict(url.query)
    if "sslmode" in query:
        if "ssl" in query:
            raise ValueError("连接地址请只指定一个 TLS 模式。")
        query["ssl"] = query.pop("sslmode")
    if set(query) - {"ssl"} or query.get("ssl", "prefer") not in {
        "disable", "allow", "prefer", "require", "verify-ca", "verify-full",
    }:
        raise ValueError("连接地址仅支持标准的 sslmode 参数。")
    return url.set(drivername="postgresql+asyncpg", query=query)


def _initial_database_url() -> URL:
    selection = Path(settings.data_dir) / "database.json"
    if selection.is_file():
        url = make_url(json.loads(selection.read_text(encoding="utf-8"))["url"])
    elif settings.database_url:
        url = make_url(settings.database_url)
        kind = "sqlite" if url.get_backend_name() == "sqlite" else "postgresql"
        if settings.database_backend and settings.database_backend != kind:
            raise ValueError("DATABASE_BACKEND 与 DATABASE_URL 的类型不一致。")
    else:
        if settings.database_backend == "postgresql":
            raise ValueError("选择 PostgreSQL 时需要配置 DATABASE_URL。")
        return sqlite_url(Path(settings.data_dir) / "channelbutler.db")
    if url.get_backend_name() == "sqlite":
        return url.set(drivername="sqlite+aiosqlite")
    return postgres_url(url.render_as_string(hide_password=False))


def open_engine(url: URL) -> AsyncEngine:
    if url.get_backend_name() == "postgresql":
        return create_async_engine(
            url, pool_pre_ping=True, pool_size=10, max_overflow=20, connect_args={"timeout": 8},
        )

    if url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    handle = create_async_engine(url, pool_pre_ping=True)

    @event.listens_for(handle.sync_engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()

    return handle


engine = open_engine(_initial_database_url())
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def activate_database(target: AsyncEngine) -> None:
    global engine
    old = engine
    write_private_text(data_dir() / "database.json", json.dumps({
        "url": target.url.render_as_string(hide_password=False),
    }))
    engine = target
    SessionLocal.configure(bind=target)
    await old.dispose()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


@contextlib.asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
        await session.commit()
