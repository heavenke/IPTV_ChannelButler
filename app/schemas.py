from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class SetupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=256)


class SourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    schedule_enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    merge_priority: int | None = Field(default=None, ge=1, le=1000)
    config: dict | None = None


class CustomSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    source_type: Literal["xmltv", "diyp"]
    url: str = Field(min_length=5, max_length=2000)
    channels: list[str] = Field(default_factory=list)
    merge_priority: int = Field(default=100, ge=1, le=1000)
    enabled: bool = True
    schedule_enabled: bool = False
    interval_minutes: int = Field(default=360, ge=5, le=10080)


class RunRequest(BaseModel):
    source_id: int | None = None


class SettingsPatch(BaseModel):
    scheduler_enabled: bool | None = None
    iptv_collection_enabled: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=7)
    collect_days: int | None = Field(default=None, ge=1, le=7)
    live_check_enabled: bool | None = None
    live_check_interval_hours: int | None = Field(default=None, ge=1, le=720)
    live_plain_enabled: bool | None = None


class LiveGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    sort_order: int | None = Field(default=None, ge=0)
    enabled: bool = True


class LiveGroupPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    sort_order: int | None = Field(default=None, ge=0)
    enabled: bool | None = None


class LiveChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    group_id: int | None = None
    logo_id: int | None = None
    sort_order: int | None = Field(default=None, ge=0)
    enabled: bool = True
    source_url: str | None = Field(default=None, min_length=8, max_length=4000)


class LiveChannelPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    group_id: int | None = None
    logo_id: int | None = None
    sort_order: int | None = Field(default=None, ge=0)
    enabled: bool | None = None


class LiveChannelMerge(BaseModel):
    target_id: int = Field(gt=0)
    target_name: str = Field(min_length=1, max_length=200)


class LiveSourceCreate(BaseModel):
    channel_id: int | None = Field(default=None, gt=0)
    catalog_channel_id: int | None = Field(default=None, gt=0)
    url: str = Field(min_length=8, max_length=4000)
    label: str = Field(default="", max_length=120)
    logo_id: int | None = None
    enabled: bool = True
    sort_order: int | None = Field(default=None, ge=0)


class LiveSourcePatch(BaseModel):
    group_id: int | None = Field(default=None, gt=0)
    label: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=4000)
    enabled: bool | None = None
    sort_order: int | None = Field(default=None, ge=0)


class LiveSourceReorder(BaseModel):
    source_id: int = Field(gt=0)
    anchor_id: int = Field(gt=0)
    placement: Literal["before", "after"]


class DisabledLiveSourcesDelete(BaseModel):
    ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1)


class LiveGroupReorder(BaseModel):
    ids: list[int] = Field(min_length=1)


class LiveChannelReorder(BaseModel):
    group_id: int | None = None
    ids: list[int] = Field(min_length=1)


class LiveProbeRequest(BaseModel):
    url: str = Field(min_length=8, max_length=4000)


class LogoPatch(BaseModel):
    name: str = Field(min_length=1, max_length=240)
