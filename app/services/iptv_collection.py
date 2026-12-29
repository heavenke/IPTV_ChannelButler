from __future__ import annotations

from ipaddress import ip_address
import json
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from ..channel_names import channel_identity
from ..collectors import gdct_iptv
from ..config import data_dir
from ..database import SessionLocal
from ..models import Channel, ChannelGroupMembership, ChannelSource, IptvChannelBinding, IptvLiveChannel, IptvLiveGroup, IptvLiveLine, IptvLiveMerge, LiveChannel, LiveGroup, LiveSource, Program, Setting, Source
from .live_status import recompute_live_status


IPTV_PROVIDER = "gdct_iptv"
IPTV_SOURCE_KEY = "private_gdct_iptv"
IPTV_ENABLED_SETTING = "iptv_collection_enabled"
IPTV_TASK_TYPE = "iptv_collect"
IPTV_TASK_TITLE = "广东电信 IPTV 采集"
SNAPSHOT_KEY = "iptv_last_catalogue"
GUIDE_KEY = "iptv_last_guide"
NAMES_KEY = "iptv_custom_channel_names"
REMOVED_LINES_KEY = "iptv_removed_live_lines"


async def iptv_collection_enabled(session) -> bool:
    row = await session.get(Setting, IPTV_ENABLED_SETTING)
    if row is not None:
        return bool(row.value)
    # Upgrades keep an already configured instance active. New sites opt in.
    enabled = await session.scalar(select(Source.enabled).where(Source.key == IPTV_SOURCE_KEY))
    return bool(enabled)


class IptvChannelOptions(BaseModel):
    include_epg: bool = False
    multicast_enabled: bool = False
    multicast_group: str = Field(default="", max_length=160)
    rtsp_enabled: bool = False
    rtsp_group: str = Field(default="", max_length=160)

    @field_validator("multicast_group", "rtsp_group")
    @classmethod
    def group_format(cls, value: str) -> str:
        return value.strip()


class IptvOptions(IptvChannelOptions):
    auth_method: Literal["pppoe"] = "pppoe"
    domain: str = Field(default="", max_length=255)
    port: int = Field(default=32051, ge=1, le=65535)
    fcc: str = Field(default="", max_length=255)
    interval_hours: int = Field(default=6, ge=1, le=168, strict=True)
    schedule_enabled: bool = False
    address_transform: bool = Field(default=False, validation_alias=AliasChoices("address_transform", "rtsp_forward"))

    @field_validator("domain")
    @classmethod
    def domain_format(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return ""
        if "://" not in value:
            try:
                address = ip_address(value)
            except ValueError:
                pass
            else:
                if address.version == 6:
                    value = f"[{address}]"
            value = f"http://{value}"
        try:
            url = urlsplit(value)
            if url.scheme in {"http", "https"} and url.hostname and url.username is None and url.port is None and not (url.path or url.query or url.fragment):
                if re.fullmatch(r"[\w.:-]+", url.hostname):
                    return value
        except ValueError:
            pass
        raise ValueError("请填写分发域名/IP，端口单独填写")

    @field_validator("fcc")
    @classmethod
    def fcc_format(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        host, _, port = value.rpartition(":")
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host) and port.isascii() and port.isdigit() and 1 <= int(port) <= 65535:
            return f"{host}:{int(port)}"
        raise ValueError("FCC 须为主机:端口")

    @model_validator(mode="after")
    def valid_configuration(self) -> IptvOptions:
        if self.address_transform and not self.domain:
            raise ValueError("启用地址转换时须填写分发域名/IP")
        return self


class IptvSettingsWrite(IptvOptions):
    account: str = Field(default="", max_length=100)
    mac: str = Field(default="", max_length=32)
    password: str | None = Field(default=None, max_length=200)
    proxy_token: str | None = Field(default=None, max_length=400)

    @field_validator("mac")
    @classmethod
    def mac_format(cls, value: str) -> str:
        mac = re.sub(r"[:.\s-]", "", value).upper()
        if not mac:
            return ""
        if not re.fullmatch(r"[0-9A-F]{12}", mac):
            raise ValueError("请输入有效的机顶盒 MAC")
        return ":".join(mac[i:i+2] for i in range(0, 12, 2))

    @field_validator("account")
    @classmethod
    def account_format(cls, value: str) -> str:
        account = gdct_iptv.business_account(value)
        if re.search(r"[\s\x00-\x1f]", account):
            raise ValueError("业务账号包含无效字符")
        return account


def _fernet() -> Fernet:
    key = data_dir() / "iptv_credentials.key"
    if not key.is_file():
        with tempfile.NamedTemporaryFile(dir=key.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(Fernet.generate_key())
        try:
            try:
                os.link(temporary, key)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    return Fernet(key.read_bytes())


def credentials(config: dict) -> dict:
    if not config.get("sealed"):
        return {}
    try:
        return json.loads(_fernet().decrypt(config["sealed"].encode()))
    except (InvalidToken, ValueError):
        raise ValueError("IPTV 鉴权配置读取失败，请重新保存业务凭据") from None


def seal(values: dict) -> str:
    return _fernet().encrypt(json.dumps(values, ensure_ascii=False).encode()).decode()


def configured(values: dict) -> bool:
    return all(values.get(key) for key in ("account", "password", "mac"))


def _distribution_endpoint(options: IptvOptions, path: str, query: str) -> str:
    origin = urlsplit(options.domain)
    host = origin.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit((origin.scheme, f"{host}:{options.port}", path, query, ""))


def distribution_url(options: IptvOptions, address: str, token: str) -> str:
    params = [("fcc", options.fcc), ("r2h-token", token)]
    query = urlencode([(name, value) for name, value in params if value], safe=":")
    return _distribution_endpoint(options, f"/udp/{address}", query)


def rtsp_distribution_url(options: IptvOptions, address: str, token: str) -> str:
    upstream = urlsplit(address)
    authority = upstream.netloc if upstream.port else f"{upstream.netloc}:554"
    proxy_options = {"fcc", "fcc-type", "r2h-ifname", "r2h-ifname-fcc", "r2h-token"}
    # Keep signed operator parameters and catch-up placeholders in their original encoding.
    query = [part for part in upstream.query.split("&")
             if part and unquote(part.split("=", 1)[0]).lower() not in proxy_options]
    if token:
        query.append(urlencode({"r2h-token": token}))
    return _distribution_endpoint(options, f"/rtsp/{authority}{upstream.path}", "&".join(query))


async def set_value(session, key: str, value: object) -> None:
    setting = await session.get(Setting, key)
    if setting is None:
        session.add(Setting(key=key, value=value))
    else:
        setting.value = value


async def remember_removed_lines(session, keys: set[str]) -> None:
    if not keys:
        return
    row = await session.get(Setting, REMOVED_LINES_KEY, with_for_update=True)
    await set_value(session, REMOVED_LINES_KEY, sorted(keys | set(row.value if row else [])))
    await session.execute(delete(IptvLiveMerge).where(IptvLiveMerge.line_key.in_(keys)))


async def remember_channel_names(session, channel_ids: list[int], name: str) -> None:
    keys = (await session.scalars(select(IptvLiveLine.key).join(IptvLiveLine.source)
                                 .where(LiveSource.channel_id.in_(channel_ids)))).all()
    if keys:
        row = await session.get(Setting, NAMES_KEY, with_for_update=True)
        names = dict(row.value) if row else {}
        names.update(dict.fromkeys(keys, name))
        await set_value(session, NAMES_KEY, names)


def is_legacy_supplement(row: dict) -> bool:
    return "guide_name" in row or row["key"].startswith("mc:verified:") or row["epg_id"].startswith("public-")


async def remove_legacy_supplements(session) -> None:
    """Remove the previous release's supplemental feeds from IPTV-owned data only."""
    source_id = await session.scalar(select(Source.id).where(Source.key == IPTV_SOURCE_KEY))
    if source_id is None:
        return

    snapshot = await session.get(Setting, SNAPSHOT_KEY)
    rows = snapshot.value.get("lines", []) if snapshot else []
    removed_keys = {row["key"] for row in rows if is_legacy_supplement(row)}
    if removed_keys:
        lines = [row for row in rows if row["key"] not in removed_keys]
        snapshot.value = {
            **snapshot.value, "lines": lines,
            "counts": {kind: sum(row["kind"] == kind for row in lines) for kind in ("multicast", "rtsp")},
        }

    source_ids = select(IptvLiveLine.live_source_id).where(
        IptvLiveLine.key.startswith("mc:verified:") | IptvLiveLine.key.in_(removed_keys)
    )
    removed = await session.execute(delete(LiveSource).where(LiveSource.id.in_(source_ids)))
    if removed.rowcount:
        await session.execute(delete(LiveChannel).where(
            LiveChannel.id.in_(select(IptvLiveChannel.channel_id)), ~LiveChannel.sources.any(),
        ))
        await session.execute(delete(LiveGroup).where(
            LiveGroup.id.in_(select(IptvLiveGroup.group_id)), ~LiveGroup.channels.any(),
            LiveGroup.id.not_in(select(ChannelGroupMembership.group_id).where(ChannelGroupMembership.group_id.is_not(None))),
        ))
        await recompute_live_status(session)
    names = await session.get(Setting, NAMES_KEY)
    if names:
        kept_names = {key: name for key, name in names.value.items() if key not in removed_keys and not key.startswith("mc:verified:")}
        if len(kept_names) != len(names.value):
            names.value = kept_names

    guide = await session.get(Setting, GUIDE_KEY)
    cached = guide.value if guide else []
    internal = [row for row in cached if not row["source_channel_id"].startswith("public-")]
    if guide and len(internal) != len(cached):
        guide.value = internal

    supplements = ChannelSource.source_channel_id.startswith("public-")
    suspect_channels = set((await session.scalars(select(ChannelSource.channel_id).where(
        ChannelSource.source_id == source_id, supplements,
    ))).all())
    if not suspect_channels:
        return

    official_ids = dict((await session.execute(select(ChannelSource.source_channel_id, ChannelSource.channel_id).where(
        ChannelSource.source_id == source_id, ~supplements, ChannelSource.channel_id.in_(suspect_channels),
    ))).all())
    # Both origins could have mapped to the same existing channel. Keep the
    # programme rows that can be corroborated by the previous operator response.
    retained = {
        (official_ids[row["source_channel_id"]], datetime.fromisoformat(row["start_time"]),
         datetime.fromisoformat(row["end_time"]), row["title"])
        for row in internal if row["source_channel_id"] in official_ids
    }
    stored = (await session.scalars(select(Program).where(
        Program.source_id == source_id, Program.channel_id.in_(suspect_channels),
    ))).all()
    discard_ids = [row.id for row in stored if (row.channel_id, row.start_time, row.end_time, row.title) not in retained]
    await session.execute(delete(Program).where(Program.id.in_(discard_ids)))
    await session.execute(delete(ChannelSource).where(ChannelSource.source_id == source_id, supplements))
    await session.execute(delete(Channel).where(
        Channel.id.in_(suspect_channels), Channel.xmltv_id.startswith(f"custom_{source_id}_public-", autoescape=True),
        ~Channel.mappings.any(), ~Channel.programs.any(),
    ))


async def sync_live(session, options: IptvOptions, token: str, lines: list[dict], source_id: int) -> dict:
    from .channel_library import bind_catalogue, next_live_source_orders, refresh_live_channels, sync_channel_groups

    await refresh_live_channels(session)
    removed_setting = await session.get(Setting, REMOVED_LINES_KEY)
    known_removed = set(removed_setting.value if removed_setting else [])
    removed = known_removed.copy()
    existing = {item.key: item for item in (await session.scalars(
        select(IptvLiveLine).options(selectinload(IptvLiveLine.source))
    )).all()}
    managed_source_ids = {item.live_source_id for item in existing.values()}
    own_channels = set((await session.scalars(select(IptvLiveChannel.channel_id))).all())
    groups = {row.name: row for row in (await session.scalars(select(LiveGroup))).all()}
    channels = (await session.scalars(select(LiveChannel).options(selectinload(LiveChannel.sources)).order_by(LiveChannel.sort_order, LiveChannel.id))).all()
    channels_by_id = {channel.id: channel for channel in channels}
    saved_names_setting = await session.get(Setting, NAMES_KEY)
    saved_names = dict(saved_names_setting.value) if saved_names_setting else {}
    placements = {item.line_key: item for item in (await session.scalars(select(IptvLiveMerge))).all()}
    by_identity = {}
    by_name = {}
    manual = defaultdict(set)
    next_channel = defaultdict(int)
    source_scopes, next_source = await next_live_source_orders(session, channels)
    for channel in channels:
        by_identity.setdefault((channel.group_id, channel_identity(channel.name).key), channel)
        by_name.setdefault((channel.group_id, channel.name.casefold()), channel)
        next_channel[channel.group_id] = max(next_channel[channel.group_id], channel.sort_order + 1)
        manual[source_scopes[channel.id]].update(row.url for row in channel.sources if row.id not in managed_source_ids)

    registered = {
        provider_id: (name, group_id)
        for provider_id, name, group_id in (await session.execute(
            select(IptvChannelBinding.provider_id, Channel.name, ChannelGroupMembership.group_id)
            .join(Channel, Channel.id == IptvChannelBinding.channel_id)
            .join(ChannelGroupMembership, ChannelGroupMembership.channel_id == Channel.id)
        )).all()
    }
    modes = {
        "multicast": (options.multicast_enabled, groups.get(options.multicast_group)),
        "rtsp": (options.rtsp_enabled, groups.get(options.rtsp_group)),
    }
    desired = set()
    desired_urls = set()
    stats = {"multicast": 0, "rtsp": 0}
    for row in lines:
        enabled, group = modes[row["kind"]]
        if not enabled:
            continue
        legacy_key = f'mc:{row["address"]}' if row["kind"] == "multicast" else None
        if row["key"] in removed or legacy_key in removed:
            removed.add(row["key"])
            continue
        line = existing.get(row["key"]) or existing.get(legacy_key)
        prior = channels_by_id.get(line.source.channel_id) if line else None
        saved_name = saved_names.get(row["key"]) or saved_names.get(legacy_key)
        if legacy_key in saved_names and saved_name:
            saved_names[row["key"]] = saved_name
        group_id = group.id if group else None
        placement = placements.get(row["key"]) or placements.get(legacy_key)
        channel = channels_by_id.get(placement.channel_id) if placement else None
        if channel is not None and channel.group_id != group_id:
            # The selected group also supersedes placements left by old syncs.
            await session.delete(placement)
            placements.pop(placement.line_key, None)
            channel = None

        established = registered.get(row["epg_id"])
        registered_name = established[0] if established and established[1] == group_id else None
        prior_name = prior.name if prior is not None and prior.group_id == group_id else None
        name = saved_name or prior_name or registered_name or row["name"]
        identity = channel_identity(name).key
        if channel is None:
            channel = by_name.get((group_id, name.casefold())) or by_identity.get((group_id, identity))
        if channel is None:
            channel = LiveChannel(group_id=group_id, name=name, sort_order=next_channel[group_id], enabled=True)
            next_channel[group_id] += 1
            session.add(channel)
            await session.flush()
            session.add(IptvLiveChannel(channel_id=channel.id))
            own_channels.add(channel.id)
            channels_by_id[channel.id] = channel
            by_name[(group_id, name.casefold())] = channel
            by_identity[(group_id, identity)] = channel
            source_scopes[channel.id] = (group_id, -channel.id)
        url = row["address"]
        catchup = row.get("catchup") or None
        if row["kind"] == "multicast":
            protocol = "rtp" if row.get("protocol") == "rtp" else "udp"
            url = distribution_url(options, url, token) if options.address_transform else f"{protocol}://{url}"
        elif options.address_transform:
            url = rtsp_distribution_url(options, url, token)
            if catchup:
                catchup = rtsp_distribution_url(options, catchup, token)
        stats[row["kind"]] += 1
        source_scope = source_scopes[channel.id]
        delivery = (source_scope, url, catchup)
        if (not catchup and url in manual[source_scope]) or delivery in desired_urls:
            continue
        desired_urls.add(delivery)
        if line is not None and line.key != row["key"]:
            existing.pop(line.key)
            line.key = row["key"]
        if line is None:
            source = LiveSource(channel_id=channel.id, label="IPTV 组播" if row["kind"] == "multicast" else "IPTV 单播",
                                url=url, sort_order=next_source[source_scope], enabled=True)
            next_source[source_scope] += 1
            line = IptvLiveLine(key=row["key"], source=source)
            session.add(line)
        source = line.source
        if source.channel_id != channel.id:
            if source_scopes.get(source.channel_id) != source_scope:
                source.sort_order = next_source[source_scope]
                next_source[source_scope] += 1
            source.channel_id = channel.id
        if source.url.partition("?")[0] != url.partition("?")[0] or source.last_check_kind == "iptv_catalog":
            source.is_alive = None
            source.last_checked_at = None
            source.last_check_kind = None
            source.last_http_status = None
            source.last_error = None
            source.last_check_ms = None
        source.url = url
        line.catchup_url = catchup
        desired.add(row["key"])

    for key, line in existing.items():
        if key not in desired:
            await session.delete(line)
            await session.delete(line.source)
    await session.flush()
    await session.execute(delete(LiveChannel).where(
        LiveChannel.id.in_(own_channels), ~LiveChannel.sources.any(),
        LiveChannel.id.not_in(select(IptvLiveMerge.channel_id)),
    ))
    if removed != known_removed:
        await set_value(session, REMOVED_LINES_KEY, sorted(removed))
    if saved_names_setting and saved_names != saved_names_setting.value:
        await set_value(session, NAMES_KEY, saved_names)
    await bind_catalogue(session, iptv_rows=lines)
    await sync_channel_groups(session)
    await refresh_live_channels(session)
    await recompute_live_status(session)
    return stats


async def run_collection(service, source: Source, start: datetime, end: datetime, logger) -> dict:
    config = source.config
    options = IptvOptions.model_validate(config.get("options", {}))
    values = credentials(config)
    if not configured(values):
        raise ValueError("请先在 IPTV 鉴权卡片填写业务账号、密码和机顶盒 MAC")
    await logger.log("iptv", "开始从广东电信 IPTV 专网采集频道目录和节目单", "info")
    async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=6), follow_redirects=False, trust_env=False,
                                 headers={"User-Agent": "ChannelButler IPTV"}) as client:
        portal = await gdct_iptv.login(client, values["account"], values["password"], values["mac"], logger.log)
        directory = await gdct_iptv._get(client, portal + gdct_iptv.CHANNEL_LIST, "频道目录")
        channels = gdct_iptv.parse_channels(directory.content.decode("utf-8-sig", errors="replace"))
        lines = gdct_iptv.catalogue(channels)
        counts = {kind: sum(row["kind"] == kind for row in lines) for kind in ("multicast", "rtsp")}
        await logger.log("iptv", f"目录已取得 · 业务频道 {len(channels)} · 组播 {counts['multicast']} · 单播 {counts['rtsp']}", "success")

        # Refresh signed RTSP addresses as soon as the complete catalogue is received.
        async with SessionLocal() as session:
            active = await session.get(Source, source.id, with_for_update=True)
            if active is None or active.config.get("revision") != config.get("revision"):
                raise ValueError("采集期间配置已更新，请使用新配置重新执行")
            previous = await session.get(Setting, SNAPSHOT_KEY)
            for kind in counts:
                if not counts[kind] and previous:
                    lines.extend(item for item in previous.value.get("lines", []) if item["kind"] == kind and not is_legacy_supplement(item))
            await set_value(session, SNAPSHOT_KEY, {"lines": lines, "counts": counts, "channels": len(channels)})
            from .channel_library import bind_catalogue, sync_channel_groups

            await bind_catalogue(session, iptv_rows=lines)
            await sync_channel_groups(session)
            published = await sync_live(session, options, values.get("proxy_token", ""), lines, source.id)
            await session.commit()
        await logger.log("iptv", f"直播列表已同步 · 组播 {published['multicast']} · 单播 {published['rtsp']}", "success")
        guide = await gdct_iptv.programmes(client, portal, channels, start, end, logger.log)
    await logger.log("iptv", f"节目单采集完成 · {len(guide.programs)} 条 · 上游频道请求异常 {guide.errors} 次", "info")
    stats = {"iptv_catalogue": len(channels), "multicast": counts["multicast"], "rtsp": counts["rtsp"],
             "iptv_programmes": len(guide.programs), "published_multicast": published["multicast"], "published_rtsp": published["rtsp"]}
    if options.include_epg and guide.programs:
        stats.update(await service.store_programmes(source, guide, start, end, logger))
    elif not options.include_epg:
        await logger.log("iptv", "EPG 入库开关关闭，本次节目单保存在采集结果中", "info")
    async with SessionLocal() as session:
        active = await session.get(Source, source.id, with_for_update=True)
        if active is None or active.config.get("revision") != config.get("revision"):
            raise ValueError("采集期间配置已更新，请使用新配置重新执行")
        if guide.programs:
            await set_value(session, GUIDE_KEY, [{**asdict(row), "start_time": row.start_time.isoformat(),
                                                  "end_time": row.end_time.isoformat()} for row in guide.programs])
        active.last_run_at = datetime.now(start.tzinfo)
        active.last_status = "success"
        active.last_error = f"{guide.errors} 个频道节目单请求异常" if guide.errors else None
        await session.commit()
    return stats
