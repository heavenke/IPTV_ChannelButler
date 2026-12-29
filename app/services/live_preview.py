from __future__ import annotations

import asyncio
import ipaddress
import re
import secrets
import socket
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Literal

import anyio
import httpx
from fastapi import HTTPException, Response
from fastapi.responses import StreamingResponse

from .live_rtsp import RtspError, RtspUnavailable, is_rtsp_relay, live_url, network_ts_stream, read_ts, uses_network_video

PreviewFormat = Literal["hls", "mpegts", "flv", "native"]
Resource = tuple[int, int, str, str]

_PEEK_BYTES = 1024
_PLAYLIST_LIMIT = 512 * 1024
_RESOURCE_LIMIT = 8192
_RESOURCE_TTL = 900
_REDIRECTS = {301, 302, 303, 307, 308}
_URI_ATTRIBUTE = re.compile(r'(?<![\w-])URI="([^"]+)"')
_RANGE = re.compile(r"bytes=(?:\d{1,19}-\d{0,19}|-\d{1,19})")
_RESPONSE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "sandbox; default-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Accel-Buffering": "no",
}
_resources: OrderedDict[str, tuple[Resource, float]] = OrderedDict()
_resource_tokens: dict[Resource, str] = {}
_upstream_slots = asyncio.Semaphore(32)


def _media_url(value: str | httpx.URL) -> httpx.URL:
    try:
        url = httpx.URL(value)
    except (httpx.InvalidURL, ValueError) as exc:
        raise HTTPException(422, "直播线路地址无效") from exc
    if url.scheme not in {"http", "https"} or not url.host:
        raise HTTPException(422, "预览仅支持 HTTP 或 HTTPS 直播线路")
    return url.copy_with(fragment=None)


def _same_source(source: httpx.URL, target: httpx.URL) -> bool:
    if source.raw_host != target.raw_host or source.userinfo != target.userinfo:
        return False
    if source.scheme == target.scheme and source.port == target.port:
        return True
    return (
        source.scheme == "http" and target.scheme == "https"
        and source.port is None and target.port is None
    )


async def _public_addresses(target: httpx.URL) -> list[str]:
    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            target.raw_host.decode("ascii"), target.port or (443 if target.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise HTTPException(502, "无法解析直播 CDN 地址") from exc

    addresses: dict[str, None] = {}
    for record in records:
        ip = ipaddress.ip_address(record[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_global and not ip.is_reserved and not ip.is_multicast:
            addresses[str(ip)] = None
    if not addresses:
        raise HTTPException(502, "跨域直播资源必须使用公网 CDN")
    return list(addresses)[:4]


def _remember(resource: Resource) -> str:
    now = time.monotonic()
    while _resources and (
        len(_resources) >= _RESOURCE_LIMIT
        or next(iter(_resources.values()))[1] + _RESOURCE_TTL < now
    ):
        _, (old, _) = _resources.popitem(last=False)
        _resource_tokens.pop(old, None)
    token = _resource_tokens.get(resource)
    if token is None:
        token = secrets.token_urlsafe(18)
        _resource_tokens[resource] = token
    _resources[token] = (resource, now)
    _resources.move_to_end(token)
    return token


def _lookup(token: str, user_id: int, source_id: int, source: str) -> str:
    entry = _resources.get(token)
    if entry is None or entry[0][:3] != (user_id, source_id, source) or entry[1] + _RESOURCE_TTL < time.monotonic():
        raise HTTPException(404, "预览资源已过期，请重新播放")
    resource, _ = entry
    _resources[token] = (resource, time.monotonic())
    _resources.move_to_end(token)
    return resource[3]


def _format(prefix: bytes, mime: str) -> PreviewFormat:
    if prefix.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"#EXTM3U") or (
        mime.endswith("mpegurl")
    ):
        return "hls"
    if prefix.startswith(b"FLV") or mime == "video/x-flv":
        return "flv"
    if mime in {"video/mp2t", "video/mpegts"} or any(
        prefix[offset] == prefix[offset + size] == prefix[offset + 2 * size] == 0x47
        for size in (188, 192, 204)
        for offset in range(min(size, len(prefix) - 2 * size))
    ):
        return "mpegts"
    return "native"


def _mime(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()


async def _prefix(chunks: AsyncIterator[bytes]) -> bytes:
    prefix = bytearray()
    async for chunk in chunks:
        prefix.extend(chunk)
        if len(prefix) >= _PEEK_BYTES:
            break
    if not prefix:
        raise HTTPException(502, "源站没有返回直播数据")
    return bytes(prefix)


async def _open(
    stack: AsyncExitStack, source: httpx.URL, target: httpx.URL, range_header: str | None = None, *, read_timeout: float = 12,
) -> tuple[httpx.Response, httpx.URL]:
    try:
        await asyncio.wait_for(_upstream_slots.acquire(), timeout=3)
    except TimeoutError as exc:
        raise HTTPException(503, "预览请求较多，请稍后重试") from exc
    stack.callback(_upstream_slots.release)
    client = await stack.enter_async_context(httpx.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(read_timeout, connect=5),
        limits=httpx.Limits(max_keepalive_connections=0),
    ))
    headers = {"Accept": "*/*", "Accept-Encoding": "identity"}
    if range_header:
        headers["Range"] = range_header
    for _ in range(5):
        if _same_source(source, target):
            response = await client.send(client.build_request("GET", target, headers=headers), stream=True)
        else:
            if target.userinfo or (target.port is not None and target.port != source.port):
                raise HTTPException(502, "跨域直播资源的地址不受支持")
            addresses = await _public_addresses(target)
            for index, address in enumerate(addresses):
                # Connect to the checked IP while using the original hostname for TLS and HTTP.
                request = client.build_request(
                    "GET", target.copy_with(host=address),
                    headers={**headers, "Host": target.netloc.decode("ascii")},
                    extensions={"sni_hostname": target.raw_host.decode("ascii")},
                )
                try:
                    response = await client.send(request, stream=True)
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if index == len(addresses) - 1:
                        raise
        if response.status_code not in _REDIRECTS:
            stack.push_async_callback(response.aclose)
            if response.status_code in {200, 206, 416}:
                return response, target
            raise HTTPException(502, f"源站返回 HTTP {response.status_code}")
        location = response.headers.get("location")
        await response.aclose()
        if not location:
            break
        try:
            target = _media_url(target.join(location))
        except (httpx.InvalidURL, ValueError) as exc:
            raise HTTPException(502, "源站返回了无效的重定向地址") from exc
    raise HTTPException(502, "直播地址重定向失败")


async def inspect_preview(source: str) -> PreviewFormat:
    if uses_network_video(source):
        try:
            live_url(source)
        except ValueError as exc:
            raise HTTPException(422, "组播或 RTSP 直播地址无效") from exc
        return "mpegts"
    url = _media_url(source)
    if is_rtsp_relay(source):
        # The relay is already an MPEG-TS endpoint. Open it only when the
        # player requests media so discovery doesn't create a second session.
        return "mpegts"
    try:
        async with asyncio.timeout(15), AsyncExitStack() as stack:
            response, _ = await _open(stack, url, url)
            prefix = await _prefix(response.aiter_bytes())
            mime = _mime(response)
            mode = _format(prefix, mime)
            _output_type(mode, prefix, mime)
            return mode
    except (httpx.HTTPError, TimeoutError) as exc:
        raise HTTPException(502, "NAS 无法连接直播源或读取视频数据") from exc


def _output_type(mode: PreviewFormat, prefix: bytes, mime: str) -> str:
    if mode == "hls":
        return "application/vnd.apple.mpegurl"
    if mode == "mpegts":
        return "video/mp2t"
    if mode == "flv":
        return "video/x-flv"
    if prefix[4:8] in {b"ftyp", b"styp"}:
        return "video/mp4"
    if mime.startswith(("video/", "audio/")):
        return mime
    if mime in {"application/octet-stream", "binary/octet-stream", ""} and not prefix.lstrip().lower().startswith(
        (b"<!doctype html", b"<html", b"<head", b"<body", b"<?xml")
    ):
        return "application/octet-stream"
    if mime == "text/vtt" and prefix.lstrip().startswith(b"WEBVTT"):
        return "text/vtt"
    raise HTTPException(502, "源站返回的内容不是可预览的媒体")


async def _rewrite_playlist(
    prefix: bytes, chunks: AsyncIterator[bytes], base: httpx.URL,
    user_id: int, source_id: int, configured: str,
) -> bytes:
    data = bytearray(prefix)
    async for chunk in chunks:
        if len(data) + len(chunk) > _PLAYLIST_LIMIT:
            raise HTTPException(502, "HLS 播放列表过长")
        data.extend(chunk)
    playlist = data.decode("utf-8-sig", errors="replace").lstrip()
    if not playlist.startswith("#EXTM3U"):
        raise HTTPException(502, "源站未返回有效的 HLS 播放列表")

    def rewrite(value: str) -> str:
        try:
            target = _media_url(base.join(value))
        except (HTTPException, httpx.InvalidURL, ValueError):
            return value
        token = _remember((user_id, source_id, configured, str(target)))
        return f"/api/live/preview/{source_id}/asset/{token}"

    lines = []
    for line in playlist.splitlines():
        if line.startswith("#"):
            line = _URI_ATTRIBUTE.sub(lambda match: f'URI="{rewrite(match[1])}"', line)
        elif line.strip():
            line = rewrite(line.strip())
        lines.append(line)
    return ("\n".join(lines) + "\n").encode()


class _RtspResponse(StreamingResponse):
    def __init__(self, prefix: bytes, reader: asyncio.StreamReader, stack: AsyncExitStack):
        self.stack = stack

        async def stream() -> AsyncIterator[bytes]:
            yield prefix
            try:
                while chunk := await read_ts(reader):
                    yield chunk
            except TimeoutError:
                return

        super().__init__(stream(), media_type="video/mp2t", headers=_RESPONSE_HEADERS)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self.stack.aclose()


async def _preview_network_video(configured: str) -> Response:
    stack = AsyncExitStack()
    try:
        prefix, reader = await stack.enter_async_context(network_ts_stream(configured, 15, preview=True))
        return _RtspResponse(prefix, reader, stack)
    except RtspUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except (RtspError, TimeoutError) as exc:
        raise HTTPException(502, "频道管家无法连接直播线路或读取视频数据") from exc
    except ValueError as exc:
        raise HTTPException(422, "组播或 RTSP 直播地址无效") from exc


async def preview_media(
    configured: str, user_id: int, source_id: int, token: str | None, range_header: str | None,
) -> Response:
    if uses_network_video(configured):
        if token:
            raise HTTPException(404, "此直播线路没有 HLS 分片")
        return await _preview_network_video(configured)
    source = _media_url(configured)
    target = _media_url(_lookup(token, user_id, source_id, configured)) if token else source
    relay = token is None and is_rtsp_relay(configured)
    if relay:
        range_header = None
    if range_header and not _RANGE.fullmatch(range_header):
        raise HTTPException(416, "不支持此媒体范围请求")
    stack = AsyncExitStack()
    streaming = False
    try:
        async with asyncio.timeout(25 if relay else 18):
            response, effective_url = await _open(stack, source, target, range_header, read_timeout=20 if relay else 12)
            headers = dict(_RESPONSE_HEADERS)
            for key in ("accept-ranges", "content-range"):
                if key in response.headers:
                    headers[key] = response.headers[key]
            if response.status_code == 416:
                return Response(status_code=416, headers=headers)
            chunks = response.aiter_bytes()
            prefix = await _prefix(chunks)
            mime = _mime(response)
            mode = _format(prefix, mime)
            if relay and mode != "mpegts":
                raise HTTPException(502, "单播转发网关未返回有效的 MPEG-TS 数据")
            media_type = _output_type(mode, prefix, mime)
            if mode == "hls":
                content = await _rewrite_playlist(prefix, chunks, effective_url, user_id, source_id, configured)
                return Response(content, media_type=media_type, headers=_RESPONSE_HEADERS)
            if response.headers.get("content-encoding", "identity") == "identity" and "content-length" in response.headers:
                headers["content-length"] = response.headers["content-length"]

        async def stream() -> AsyncIterator[bytes]:
            try:
                yield prefix
                async for chunk in chunks:
                    yield chunk
            except httpx.HTTPError:
                return
            finally:
                with anyio.CancelScope(shield=True):
                    await stack.aclose()

        streaming = True
        return StreamingResponse(stream(), status_code=response.status_code, media_type=media_type, headers=headers)
    except (httpx.HTTPError, TimeoutError) as exc:
        raise HTTPException(502, "NAS 无法连接直播源或读取视频数据") from exc
    finally:
        if not streaming:
            with anyio.CancelScope(shield=True):
                await stack.aclose()
