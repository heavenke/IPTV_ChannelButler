from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path
from datetime import datetime, timezone

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..channel_names import channel_identity
from ..config import channel_icon_dir, logo_upload_dir
from ..models import LiveChannel, Logo, Setting


MAX_LOGO_BYTES = 5 * 1024 * 1024
PRESET_REPLACEMENTS = 'preset_logo_replacements'
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_MIME_BY_EXTENSION = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_EXTENSION_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_IMAGE_SUFFIX_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.IGNORECASE)


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """Return (mime, extension) for supported raster image bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data[:6] in {b"GIF87a", b"GIF89a"}:
        return "image/gif", ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def image_mime_from_extension(filename: str) -> str | None:
    return _MIME_BY_EXTENSION.get(Path(filename).suffix.lower())


def logo_lookup_key(name: str) -> str:
    return channel_identity((name or "").strip()).key


def logo_file_path(logo: Logo) -> Path:
    if _is_stored_upload(logo):
        return logo_upload_dir() / logo.filename
    directory = channel_icon_dir() if logo.is_preset else None
    bundled = directory / logo.filename if directory else None
    if bundled is not None and bundled.is_file():
        return bundled
    return logo_upload_dir() / logo.filename


def _is_stored_upload(logo: Logo) -> bool:
    return not logo.is_preset or bool(re.match(
        r"^(?:replacement-[0-9a-f]{32}|restore-[0-9]+-[0-9a-f]{64})[.]", logo.filename,
    ))


def _clean_name(value: str) -> str:
    name = (value or "").strip()
    if not name:
        raise ValueError("台标名称不能为空")
    if len(name) > 240:
        raise ValueError("台标名称不能超过 240 个字符")
    if "/" in name or "\\" in name:
        raise ValueError("台标名称不能包含斜杠")
    if any(ord(char) < 32 for char in name):
        raise ValueError("台标名称包含不可见控制字符")
    return name


async def _name_exists(session: AsyncSession, name: str, exclude_id: int | None = None) -> bool:
    statement = select(Logo.id).where(func.lower(Logo.name) == name.casefold())
    if exclude_id is not None:
        statement = statement.where(Logo.id != exclude_id)
    return (await session.execute(statement)).first() is not None


async def sync_preset_logos(session: AsyncSession) -> dict:
    """Import files from channel_icon/ as preset logos.

    Existing filenames are never overwritten so user edits and custom logos are
    preserved.  Re-running the import adds only files not yet present.
    """
    directory = channel_icon_dir()
    if directory is None:
        return {"added": 0, "skipped": 0, "directory": None}

    files = sorted(
        (path for path in directory.iterdir() if path.is_file()),
        key=lambda path: path.name.casefold(),
    )
    valid_files: list[tuple[Path, str, int]] = []
    valid_filenames: set[str] = set()
    skipped = 0
    for path in files:
        extension = path.suffix.lower()
        if extension not in _IMAGE_EXTENSIONS:
            continue
        try:
            with path.open("rb") as handle:
                head = await asyncio.to_thread(handle.read, 32)
            size_bytes = path.stat().st_size
        except OSError:
            skipped += 1
            continue
        detected = sniff_image(head)
        if detected is None:
            skipped += 1
            continue
        mime, _ = detected
        valid_files.append((path, mime, size_bytes))
        valid_filenames.add(path.name)

    existing_logos = (await session.execute(select(Logo))).scalars().all()
    row = await session.get(Setting, PRESET_REPLACEMENTS)
    existing_ids = {logo.id for logo in existing_logos}
    suppressed = {name for name, logo_id in (row.value or {}).items() if logo_id in existing_ids} if row else set()
    removed_ids = set()
    for logo in existing_logos:
        if not _is_stored_upload(logo) and logo.filename not in valid_filenames:
            channels = (
                await session.execute(
                    select(LiveChannel).where(LiveChannel.logo_id == logo.id)
                )
            ).scalars().all()
            for channel in channels:
                channel.logo_id = None
            await session.delete(logo)
            removed_ids.add(logo.id)
    if removed_ids:
        await session.flush()
        existing_logos = [logo for logo in existing_logos if logo.id not in removed_ids]

    existing_filenames = {logo.filename for logo in existing_logos}
    existing_names = {logo.name.casefold() for logo in existing_logos}
    for logo in existing_logos:
        expected_key = logo_lookup_key(logo.name)
        if logo.lookup_key != expected_key:
            logo.lookup_key = expected_key

    added = 0
    for path, mime, size_bytes in valid_files:
        filename = path.name
        if filename in existing_filenames or filename in suppressed:
            skipped += 1
            continue
        name = path.stem.strip()
        if not name or name.casefold() in existing_names:
            skipped += 1
            continue
        session.add(
            Logo(
                name=name,
                filename=filename,
                lookup_key=logo_lookup_key(name),
                is_preset=True,
                mime=mime,
                size_bytes=size_bytes,
            )
        )
        existing_filenames.add(filename)
        existing_names.add(name.casefold())
        added += 1
        if added % 400 == 0:
            await session.flush()
    await session.commit()
    return {
        "added": added,
        "skipped": skipped,
        "removed": len(removed_ids),
        "directory": str(directory),
    }


async def ensure_preset_logos(session: AsyncSession) -> dict | None:
    """Import the bundled preset library once on first boot."""
    row = await session.get(Setting, "logo_presets_imported")
    if row is not None and bool(row.value):
        return None
    result = await sync_preset_logos(session)
    if result.get("directory"):
        if row is None:
            session.add(Setting(key="logo_presets_imported", value=True))
        else:
            row.value = True
        await session.commit()
    return result


async def _read_uploaded_image(upload: UploadFile) -> tuple[bytes, str, str]:
    data = await upload.read(MAX_LOGO_BYTES + 1)
    if not data:
        raise ValueError("请选择台标图片文件")
    if len(data) > MAX_LOGO_BYTES:
        raise ValueError("台标图片不能超过 5 MB")
    detected = sniff_image(data)
    if detected is None:
        raise ValueError("仅支持 PNG、JPEG、WebP 或 GIF 图片")
    mime, extension = detected
    return data, mime, extension


async def create_custom_logo(
    session: AsyncSession,
    name: str,
    upload: UploadFile,
) -> Logo:
    clean = _clean_name(name)
    if await _name_exists(session, clean):
        raise ValueError(f"台标名称「{clean}」已存在")

    data, mime, extension = await _read_uploaded_image(upload)

    filename = f"{uuid.uuid4().hex}{extension}"
    path = logo_upload_dir() / filename
    await asyncio.to_thread(path.write_bytes, data)
    logo = Logo(
        name=clean,
        filename=filename,
        lookup_key=logo_lookup_key(clean),
        is_preset=False,
        mime=mime,
        size_bytes=len(data),
    )
    session.add(logo)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    await session.refresh(logo)
    return logo


async def rename_logo(session: AsyncSession, logo: Logo, name: str) -> Logo:
    clean = _clean_name(name)
    if clean != logo.name and await _name_exists(session, clean, exclude_id=logo.id):
        raise ValueError(f"台标名称「{clean}」已存在")
    logo.name = clean
    logo.lookup_key = logo_lookup_key(clean)
    await session.commit()
    await session.refresh(logo)
    return logo


async def replace_logo_image(session: AsyncSession, logo: Logo, name: str, upload: UploadFile) -> Logo:
    clean = _clean_name(name)
    if clean != logo.name and await _name_exists(session, clean, exclude_id=logo.id):
        raise ValueError(f"台标名称「{clean}」已存在")
    data, mime, extension = await _read_uploaded_image(upload)
    previous_upload = logo_file_path(logo) if _is_stored_upload(logo) else None
    filename = f"replacement-{uuid.uuid4().hex}{extension}"
    target = logo_upload_dir() / filename
    try:
        await asyncio.to_thread(target.write_bytes, data)
        if logo.is_preset and previous_upload is None:
            row = await session.get(Setting, PRESET_REPLACEMENTS, with_for_update=True)
            replacements = dict(row.value or {}) if row else {}
            replacements[logo.filename] = logo.id
            if row:
                row.value = replacements
            else:
                session.add(Setting(key=PRESET_REPLACEMENTS, value=replacements))
        logo.name = clean
        logo.lookup_key = logo_lookup_key(clean)
        logo.filename = filename
        logo.mime = mime
        logo.size_bytes = len(data)
        logo.updated_at = datetime.now(timezone.utc)
        await session.commit()
    except Exception:
        await session.rollback()
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if previous_upload is not None:
        try:
            previous_upload.unlink(missing_ok=True)
        except OSError:
            pass
    await session.refresh(logo)
    return logo


async def delete_logo(session: AsyncSession, logo: Logo) -> None:
    from sqlalchemy import update
    from ..models import Channel, LiveChannel
    from .channel_library import logo_url

    await session.execute(update(Channel).where(Channel.logo_url == logo_url(logo.id)).values(logo_url=None))

    channels = (
        await session.execute(select(LiveChannel).where(LiveChannel.logo_id == logo.id))
    ).scalars().all()
    for channel in channels:
        channel.logo_id = None
    path = logo_file_path(logo) if _is_stored_upload(logo) else None
    await session.delete(logo)
    await session.commit()
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


async def find_logo_by_name(session: AsyncSession, name: str) -> Logo | None:
    value = (name or "").strip()
    if not value:
        return None
    candidates: list[str] = [value]
    stripped = _IMAGE_SUFFIX_RE.sub("", value)
    if stripped and stripped != value:
        candidates.append(stripped)
    # Query strings turn "+" into a space; TVBox templates also sometimes
    # concatenate a display name that uses a space or a full-width plus.
    for candidate in list(candidates):
        if " " in candidate:
            candidates.append(candidate.replace(" ", "+"))
        if "＋" in candidate:
            candidates.append(candidate.replace("＋", "+"))

    for candidate in candidates:
        logo = (
            await session.execute(select(Logo).where(Logo.name == candidate))
        ).scalar_one_or_none()
        if logo is not None:
            return logo
        logo = (
            await session.execute(
                select(Logo).where(func.lower(Logo.name) == candidate.casefold())
            )
        ).scalars().first()
        if logo is not None:
            return logo

    for candidate in candidates:
        target_key = logo_lookup_key(candidate)
        if not target_key or target_key == "g:":
            continue
        logo = (
            await session.execute(
                select(Logo).where(Logo.lookup_key == target_key).order_by(Logo.name)
            )
        ).scalars().first()
        if logo is not None:
            return logo
    # Compatibility fallback for rows created before lookup_key was populated.
    logos = (await session.execute(select(Logo).order_by(Logo.name))).scalars().all()
    target_keys = {
        logo_lookup_key(candidate)
        for candidate in candidates
        if logo_lookup_key(candidate) and logo_lookup_key(candidate) != "g:"
    }
    for logo in logos:
        if logo_lookup_key(logo.name) in target_keys:
            return logo
    return None
