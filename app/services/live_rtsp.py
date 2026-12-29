from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from ipaddress import IPv4Address
from urllib.parse import urlsplit

import anyio

MULTICAST_SCHEMES = frozenset({"udp", "rtp"})
NETWORK_VIDEO_SCHEMES = MULTICAST_SCHEMES | {"rtsp"}
LIVE_SCHEMES = NETWORK_VIDEO_SCHEMES | {"http", "https"}


def live_url(value: str) -> str:
    """Validate a configured source URL and return its scheme."""
    if not value or any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ValueError("直播地址包含空格或控制字符")
    parts = urlsplit(value)
    if parts.scheme not in LIVE_SCHEMES or not parts.hostname or parts.port == 0:
        raise ValueError("直播地址必须包含受支持的协议和主机")
    if parts.scheme in MULTICAST_SCHEMES:
        if not parts.port or parts.path or parts.query or parts.fragment or parts.password is not None:
            raise ValueError("组播地址仅接受组播 IP 和端口")
        if not IPv4Address(parts.hostname).is_multicast:
            raise ValueError("UDP/RTP 直播地址须使用 IPv4 组播地址")
        if parts.username:
            sender = IPv4Address(parts.username)
            if sender.is_multicast or sender.is_unspecified:
                raise ValueError("组播源 IP 无效")
    return parts.scheme


def is_live_url(value: str) -> bool:
    try:
        live_url(value)
    except ValueError:
        return False
    return True


def uses_network_video(value: str) -> bool:
    return value.partition("://")[0].lower() in NETWORK_VIDEO_SCHEMES


def is_rtsp_relay(value: str) -> bool:
    """Recognize rtp2httpd's HTTP unicast URL format."""
    try:
        url = urlsplit(value)
        prefix, marker, authority, *_ = url.path.split("/")
        if url.scheme not in {"http", "https"} or prefix or marker != "rtsp" or not authority:
            return False
        upstream = urlsplit(f"//{authority}")
        return bool(upstream.hostname and upstream.port)
    except ValueError:
        return False


class RtspError(Exception):
    pass


class RtspUnavailable(RtspError):
    pass


# Keep bulk detection from monopolizing preview capacity.
_probe_slots = asyncio.Semaphore(8)
_preview_slots = asyncio.Semaphore(6)


async def _open(url: str, transport: str | None, timeout: float) -> asyncio.subprocess.Process:
    input_options = ["-protocol_whitelist", "udp,rtp"]
    if transport:
        input_options = ["-protocol_whitelist", "tcp,udp,rtp", "-rtsp_transport", transport, "-rtsp_flags", "filter_src",
                         "-timeout", str(int(max(1, timeout) * 1_000_000))]
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        os.environ.get("FFMPEG_PATH") or "ffmpeg",
        "-nostdin", "-hide_banner", "-loglevel", "error",
        *input_options,
        "-analyzeduration", "1500000", "-probesize", "524288", "-i", url,
        "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
        "-flush_packets", "1", "-muxdelay", "0", "-f", "mpegts", "pipe:1",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=64 * 1024,
    ))
    try:
        return await asyncio.shield(spawn)
    except asyncio.CancelledError:
        with anyio.CancelScope(shield=True), suppress(OSError, NotImplementedError):
            await _close(await spawn)
        raise
    except FileNotFoundError as exc:
        raise RtspUnavailable("找不到 FFmpeg，无法读取直播线路") from exc
    except (OSError, NotImplementedError) as exc:
        raise RtspUnavailable("无法启动 FFmpeg 读取直播线路") from exc


async def _close(process: asyncio.subprocess.Process) -> None:
    with anyio.CancelScope(shield=True):
        try:
            if process.returncode is None:
                process.kill()
        except ProcessLookupError:
            pass
        # Drain after termination so a full pipe cannot hold up process.wait().
        await process.communicate()


@asynccontextmanager
async def network_ts_stream(
    url: str, timeout: float, *, preview: bool = False,
) -> AsyncIterator[tuple[bytes, asyncio.StreamReader]]:
    """Read a direct IPTV source and yield an MPEG-TS prefix and pipe."""
    scheme = live_url(url)
    if scheme == "rtsp":
        url = "rtsp://" + url[7:].partition("#")[0]
        transports = ("tcp", "udp")
    elif scheme in MULTICAST_SCHEMES:
        parts = urlsplit(url)
        url = f"{scheme}://{parts.hostname}:{parts.port}"
        if parts.username:
            url += f"?sources={parts.username}"
        transports = (None,)
    else:
        raise ValueError("组播或 RTSP 直播地址无效")
    deadline = time.monotonic() + timeout
    slots = _preview_slots if preview else _probe_slots
    async with asyncio.timeout(timeout):
        await slots.acquire()
    process = None
    try:
        for transport in transports:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            attempt_timeout = remaining * 0.65 if transport == "tcp" else remaining
            try:
                async with asyncio.timeout(attempt_timeout):
                    process = await _open(url, transport, remaining)
                    assert process.stdout is not None
                    prefix = await process.stdout.readexactly(3 * 188)
            except (TimeoutError, asyncio.IncompleteReadError) as exc:
                if process is not None:
                    await _close(process)
                    process = None
                if transport != "tcp":
                    if isinstance(exc, TimeoutError):
                        raise
                    raise RtspError("直播线路未返回可用的音视频数据") from exc
                continue
            yield prefix, process.stdout
            return
    finally:
        try:
            if process is not None:
                await _close(process)
        finally:
            slots.release()


async def read_ts(reader: asyncio.StreamReader) -> bytes:
    async with asyncio.timeout(12):
        return await reader.read(64 * 1024)
