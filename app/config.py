from __future__ import annotations

import os
import secrets
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_VERSION = "2.1.2"


class Settings(BaseSettings):
    app_name: str = "ChannelButler"
    app_title: str = "频道管家"
    database_url: str | None = None
    database_backend: Literal["sqlite", "postgresql"] | None = None
    data_dir: str = "./data"
    channel_icon_dir: str | None = None
    enable_official_sources: bool = False
    enable_preset_logos: bool = True
    initial_admin_username: str | None = None
    initial_admin_password: SecretStr | None = None
    initial_admin_password_file: str | None = None
    cookie_name: str = "channelbutler_session"
    cookie_secure: bool = False
    session_max_age_days: int = 7
    max_retention_days: int = 7
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def data_dir() -> Path:
    path = Path(settings.data_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def channel_icon_dir() -> Path | None:
    """Locate the bundled preset logo directory.

    The project ships with ``channel_icon/``.  ``chennel_icon`` is accepted as
    a compatibility fallback for installations that kept the original folder
    spelling.
    """
    candidates: list[Path] = []
    if settings.channel_icon_dir:
        candidates.append(Path(settings.channel_icon_dir))
    candidates.extend([PROJECT_ROOT / "channel_icon", PROJECT_ROOT / "chennel_icon"])
    for path in candidates:
        if path.is_dir():
            return path
    return None


def logo_upload_dir() -> Path:
    path = data_dir() / "logos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_private_text(path: Path, value: str) -> None:
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(value)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def rotate_session_secret() -> str:
    secret = secrets.token_urlsafe(48)
    write_private_text(data_dir() / "session_secret", secret)
    return secret


def get_session_secret() -> str:
    """Load a persistent signing secret, generating it on first boot."""
    path = data_dir() / "session_secret"
    if path.exists():
        secret = path.read_text(encoding="utf-8").strip()
        if secret:
            return secret
    return rotate_session_secret()
