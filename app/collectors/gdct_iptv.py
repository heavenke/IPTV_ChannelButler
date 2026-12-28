from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import html
from ipaddress import IPv4Address, IPv4Network
import logging
import re
import secrets
from urllib.parse import urlsplit, urlunsplit

from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, modes
import httpx

from .base import CollectorResult, LogFn, RawProgram


EDS = "http://eds.iptv.gd.cn:8082/EDS/jsp/AuthenticationURL"
PORTAL_NETWORKS = (IPv4Network("183.59.0.0/16"), IPv4Network("125.88.0.0/16"))
PLAYBILL = "/EPG/jsp/iptvsnmv3/en/play/ajax/_ajax_getPlaybillList.jsp"
CHANNEL_LIST = "/EPG/jsp/getchannellistHWCTC.jsp"
PORTAL_PATHS = frozenset(("/EPG/oauth/v2/authorize", "/EPG/oauth/v2/token", CHANNEL_LIST, PLAYBILL))
CALL = re.compile(r'''Authentication\s*\.\s*CTCSetConfig\s*\(\s*(['"])(Channel|ChannelCount)\1\s*,\s*(['"])((?:\\.|(?!\3)[^\\])*)\3\s*\)''')
FIELD = re.compile(r'(\w+)="((?:\\.|[^"\\])*)"')
GROUP = re.compile(r'(igmp|rtp|udp)://((?:[\d.]+@)?[\d.]+:\d+)(?![\d.])', re.I)


class _HidePortalCredentials(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not ("UserID=" in message or "userid=" in message or "authinfo=" in message)


logging.getLogger("httpx").addFilter(_HidePortalCredentials())


class IptvUpstreamError(ValueError):
    pass


@dataclass(slots=True)
class IptvChannel:
    id: str
    name: str
    multicast: list[str]
    live: str = ""
    replay: str = ""
    multicast_protocols: dict[str, str] = field(default_factory=dict)


def business_account(value: str) -> str:
    return re.sub(r"@iptv\.gd$", "", value.strip(), flags=re.I)


def make_authinfo(account: str, password: str, mac: str, challenge: str) -> str:
    # The operator's PPPoE account portal requires this legacy challenge format.
    key = hashlib.md5(password.encode(), usedforsecurity=False).hexdigest().upper().encode()[:24]
    message = f"{secrets.randbelow(10_000_000)}${challenge}${account}$$${mac}$$CTC".encode()
    padder = padding.PKCS7(64).padder()
    encryptor = Cipher(TripleDES(key), modes.ECB()).encryptor()
    return (encryptor.update(padder.update(message) + padder.finalize()) + encryptor.finalize()).hex().upper()


def _portal(value: object) -> str:
    try:
        address = urlsplit(str(value))
        host = IPv4Address(address.hostname)
        if (
            address.scheme == "http" and address.port == 8082 and address.username is None
            and any(host in network for network in PORTAL_NETWORKS)
        ):
            return f"http://{host}:8082"
    except ValueError:
        pass
    raise IptvUpstreamError("运营商返回的 IPTV 平台地址超出广东电信专网范围")


async def _get(client: httpx.AsyncClient, url: str, stage: str, **kwargs) -> httpx.Response:
    if url != EDS:
        portal = _portal(url)
        path = urlsplit(url).path
        if path not in PORTAL_PATHS or url != portal + path:
            raise IptvUpstreamError("拒绝访问 IPTV 专网接口以外的地址")
    try:
        response = await client.get(url, follow_redirects=False, **kwargs)
    except httpx.HTTPError:
        raise IptvUpstreamError(f"{stage}请求失败，请检查 NAS 的 IPTV 专网分流") from None
    if response.is_redirect and "SessionTimeOut.jsp" in response.headers.get("location", ""):
        raise IptvUpstreamError(f"{stage}返回会话失效，请检查业务凭据")
    if response.status_code != 200:
        raise IptvUpstreamError(f"{stage}返回 HTTP {response.status_code}")
    return response


def _json(response: httpx.Response, stage: str) -> dict:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise IptvUpstreamError(f"{stage}返回了无法识别的数据")
    return payload


async def login(client: httpx.AsyncClient, account: str, password: str, mac: str, log: LogFn) -> str:
    response = await _get(client, EDS, "平台发现", params={"Action": "Login", "return_type": 1, "UserID": account})
    base = _portal(_json(response, "平台发现").get("epgurl"))
    await log("iptv", f"IPTV 平台发现成功 · {urlsplit(base).hostname}", "info")
    response = await _get(client, f"{base}/EPG/oauth/v2/authorize", "登录挑战", params={
        "response_type": "EncryToken", "client_id": "smcphone", "userid": account,
    })
    challenge = _json(response, "登录挑战").get("EncryToken")
    if not isinstance(challenge, str) or not challenge:
        raise IptvUpstreamError("运营商未返回登录挑战")
    await _get(client, f"{base}/EPG/oauth/v2/token", "PPPoE 鉴权", params={
        "client_id": "smcphone", "DeviceType": "deviceType", "UserID": account,
        "DeviceVersion": "deviceVersion", "userdomain": "2", "datadomain": "3",
        "accountType": "1", "authinfo": make_authinfo(account, password, mac, challenge),
        "grant_type": "EncryToken",
    })
    await log("iptv", "PPPoE 业务鉴权成功", "success")
    return base


def multicast_address(value: str) -> str | None:
    host, sep, port = value.rpartition(":")
    if not sep or not port.isascii() or not port.isdigit() or len(port) > 5 or not 1 <= int(port) <= 65535:
        return None
    source, at, group = host.rpartition("@")
    try:
        if not IPv4Address(group).is_multicast or (at and (IPv4Address(source).is_multicast or IPv4Address(source).is_unspecified)):
            return None
    except ValueError:
        return None
    return f"{host}:{int(port)}"


def rtsp_url(value: str) -> str:
    for part in value.replace("&amp;", "&").replace(r"\/", "/").split("|"):
        part = part.strip()
        if not part.lower().startswith("rtsp://") or re.search(r'[\x00-\x20\x7f"<>]', part):
            continue
        try:
            url = urlsplit(part)
            if url.hostname and url.path and (url.port is None or 1 <= url.port <= 65535):
                return part
        except ValueError:
            continue
    return ""


def catchup_url(value: str) -> str:
    if not value:
        return ""
    parsed = urlsplit(value)
    query = [value for value in parsed.query.split("&") if value and value.split("=", 1)[0].lower() != "playseek"]
    query.append("playseek={utc:YmdHMS}-{utcend:YmdHMS}")
    return urlunsplit(parsed._replace(query="&".join(query)))


def parse_channels(body: str) -> list[IptvChannel]:
    rows: dict[str, IptvChannel] = {}
    count = None
    for _, kind, _, value in CALL.findall(body):
        if kind == "ChannelCount":
            if value.isdigit():
                count = int(value)
            continue
        fields = dict(FIELD.findall(value))
        channel_id = fields.get("ChannelID", "").strip()
        name = " ".join(html.unescape(fields.get("ChannelName", "")).split())
        if not channel_id or not name or len(channel_id) > 150:
            continue
        catalog = (fields.get("ChannelURL", ""), fields.get("ChannelSDP", ""))
        groups: dict[str, str] = {}
        for value in catalog:
            for protocol, candidate in GROUP.findall(value):
                if address := multicast_address(candidate):
                    if protocol.lower() == "rtp":
                        groups[address] = "rtp"
                    else:
                        groups.setdefault(address, "udp")
        live = next((url for value in catalog if (url := rtsp_url(value))), "")
        replay = catchup_url(rtsp_url(fields.get("TimeShiftURL", "")))
        if channel_id in rows:
            existing = rows[channel_id]
            existing.multicast = list(dict.fromkeys(existing.multicast + list(groups)))
            for address, protocol in groups.items():
                if protocol == "rtp":
                    existing.multicast_protocols[address] = protocol
                else:
                    existing.multicast_protocols.setdefault(address, protocol)
            existing.live = existing.live or live
            existing.replay = existing.replay or replay
        else:
            rows[channel_id] = IptvChannel(channel_id, name[:200], list(groups), live, replay, groups)
    if not rows or (count is not None and count != len(rows)):
        raise IptvUpstreamError("运营商频道目录为空或频道数不完整，已保留上次线路")
    return list(rows.values())


def catalogue(channels: list[IptvChannel]) -> list[dict]:
    lines = []
    groups = set()
    for channel in channels:
        if channel.live or channel.replay:
            lines.append({"kind": "rtsp", "key": f"rtsp:{channel.id}", "epg_id": channel.id,
                          "name": channel.name, "address": channel.live or channel.replay, "catchup": channel.replay})
        for slot, address in enumerate(channel.multicast):
            if address not in groups:
                lines.append({"kind": "multicast", "key": f"mc:op:{channel.id}:{slot}", "epg_id": channel.id,
                              "name": channel.name, "address": address,
                              "protocol": channel.multicast_protocols.get(address, "udp")})
                groups.add(address)
    return lines


async def programmes(
    client: httpx.AsyncClient, base: str, channels: list[IptvChannel], start: datetime, end: datetime, log: LogFn,
) -> CollectorResult:
    params = {"begin": int(start.timestamp() * 1000), "end": int(end.timestamp() * 1000)}
    limit = asyncio.Semaphore(3)

    async def fetch(channel: IptvChannel) -> list[RawProgram] | None:
        async with limit:
            try:
                response = await _get(client, base + PLAYBILL, "节目表", params={**params, "channelId": channel.id})
                items = _json(response, "节目表").get("playbillLites")
                if not isinstance(items, list):
                    return None
            except IptvUpstreamError:
                return None
        output = []
        for item in items:
            try:
                title = item["name"].strip()
                begin = datetime.fromtimestamp(int(item["startTime"]) / 1000, timezone.utc)
                stop = datetime.fromtimestamp(int(item["endTime"]) / 1000, timezone.utc)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if title and begin < stop and stop >= start and begin <= end:
                output.append(RawProgram(channel.id, channel.name, "IPTV", title, begin, stop))
        return output

    result = CollectorResult()
    for offset in range(0, len(channels), 25):
        batch = channels[offset:offset + 25]
        for items in await asyncio.gather(*(fetch(channel) for channel in batch)):
            if items is None:
                result.errors += 1
            else:
                result.programs.extend(items)
        await log("iptv", f"运营商节目单 · 已查询 {offset + len(batch)}/{len(channels)} 个频道", "info")
    return result
