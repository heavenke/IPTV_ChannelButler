from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import Channel, ChannelSource, Setting, Source, User
from ..official import CNTV_SEED, OFFICIAL_SOURCES, normalize_name
from ..security import hash_password


OFFICIAL_REMOVED = "enabled_before_official_removal"


def source_is_listed():
    return Source.config[OFFICIAL_REMOVED].as_boolean().is_(None)


async def setup_initial_admin(session: AsyncSession) -> None:
    if await session.scalar(select(User.id).limit(1)) is not None:
        return
    username = (settings.initial_admin_username or "").strip()
    password = settings.initial_admin_password.get_secret_value() if settings.initial_admin_password else ""
    if settings.initial_admin_password_file:
        if password:
            raise ValueError("初始密码请选择环境变量或文件中的一种。")
        password = Path(settings.initial_admin_password_file).read_text(encoding="utf-8").rstrip("\r\n")
    if not username and not password:
        return
    if not 3 <= len(username) <= 64 or not 8 <= len(password) <= 256:
        raise ValueError("初始账号需同时配置 3–64 字符的用户名和 8–256 字符的密码。")
    session.add(User(username=username, password_hash=hash_password(password)))
    await session.commit()


async def setup_defaults(session: AsyncSession) -> None:
    """Create default settings and honor the optional official-source preset.

    Idempotent: user edits are never overwritten on restart.
    """
    now = datetime.now(timezone.utc)
    defaults = {
        "scheduler_enabled": True,
        "retention_days": 7,
        "collect_days": 7,
        "next_cleanup_at": (now + timedelta(minutes=10)).isoformat(),
        "live_check_enabled": True,
        "live_check_interval_hours": 6,
        "next_live_check_at": (now + timedelta(hours=6)).isoformat(),
        "live_plain_enabled": True,
        "logo_presets_imported": False,
        "preset_logo_replacements": {},
    }
    for key, value in defaults.items():
        if await session.get(Setting, key) is None:
            session.add(Setting(key=key, value=value))

    if settings.enable_official_sources:
        await add_official_sources(session, {item["key"] for item in OFFICIAL_SOURCES}, restore_removed=False)
    await session.commit()


async def add_official_sources(session: AsyncSession, keys: set[str], *, restore_removed: bool = True) -> list[str]:
    now = datetime.now(timezone.utc)
    factory = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    existing = {}
    if restore_removed:
        rows = await session.scalars(
            select(Source).where(Source.kind == "official", Source.key.in_(keys)).order_by(Source.id).with_for_update()
        )
        existing = {source.key: source for source in rows}
    added = []
    for index, definition in enumerate(OFFICIAL_SOURCES):
        key = definition["key"]
        if key not in keys:
            continue
        if source := existing.get(key):
            config = dict(source.config or {})
            if OFFICIAL_REMOVED in config:
                source.enabled = bool(config.pop(OFFICIAL_REMOVED))
                source.config = config
                source.next_run_at = (
                    now + timedelta(minutes=source.interval_minutes)
                    if source.enabled and source.schedule_enabled else None
                )
                added.append(key)
            continue
        scheduled = definition["enabled"] and definition["schedule_enabled"]
        statement = factory(Source).values(
            key=key, name=definition["name"], kind="official", provider=definition["provider"],
            description=definition["description"], enabled=definition["enabled"],
            schedule_enabled=definition["schedule_enabled"], interval_minutes=definition["interval_minutes"],
            merge_priority=definition["merge_priority"], config={}, is_builtin=True,
            next_run_at=now + timedelta(minutes=20 + index * 5) if scheduled else None,
        ).on_conflict_do_nothing(index_elements=[Source.key]).returning(Source.id)
        source_id = await session.scalar(statement)
        if source_id is not None:
            added.append(key)
            if key == "cntv_cbox":
                await _seed_cntv_channels(session, source_id)
    return added


async def _seed_cntv_channels(session: AsyncSession, source_id: int) -> None:
    from .channel_library import catalog_index

    channel_index = await catalog_index(session)
    for item in CNTV_SEED:
        norm = normalize_name(item["name"])
        key = f"shared:{norm}"
        channel = (
            await session.execute(select(Channel).where(Channel.key == key))
        ).scalar_one_or_none()
        if channel is None:
            channel = channel_index.match(item["name"], item["group_name"], allow_base_fallback=False)
        if channel is None:
            xmltv_id = item["source_channel_id"]
            collision = (
                await session.execute(select(Channel).where(Channel.xmltv_id == xmltv_id))
            ).scalar_one_or_none()
            if collision is not None:
                xmltv_id = f"cntv_{item['source_channel_id']}"
            channel = Channel(
                key=key,
                xmltv_id=xmltv_id,
                name=item["name"],
                group_name=item["group_name"],
                is_shared=True,
            )
            session.add(channel)
            await session.flush()
            channel_index.add(channel)
        channel.is_shared = True
        mapping = (
            await session.execute(
                select(ChannelSource).where(
                    ChannelSource.source_id == source_id,
                    ChannelSource.source_channel_id == item["source_channel_id"],
                )
            )
        ).scalar_one_or_none()
        if mapping is None:
            session.add(
                ChannelSource(
                    channel_id=channel.id,
                    source_id=source_id,
                    source_channel_id=item["source_channel_id"],
                    source_channel_name=item["name"],
                )
            )
