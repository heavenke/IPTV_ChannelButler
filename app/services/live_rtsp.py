from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlsplit

import anyio

LIVE_SCHEMES = frozenset({"http", "https", "rtsp"})


def live_url(value: str) -> str:
    """Validate a configured source URL and return its scheme."""
    if not value or any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ValueError("直播地址包含空格或控制字符")
    parts = urlsplit(value)
    if parts.scheme not in LIVE_SCHEMES or not parts.hostname or parts.port == 0:
        raise ValueError("直播地址必须包含受支持的协议和主机")
    return parts.scheme


def is_live_url(value: str) -> bool:
    try:
        live_url(value)
    except ValueError:
        return False
    return True


def is_rtsp(value: str) -> bool:
    return value[:7].lower() == "rtsp://"


class RtspError(Exception):
    pass


class RtspUnavailable(RtspError):
    pass


# Keep bulk detection from monopolizing preview capacity.
_probe_slots = asyncio.Semaphore(8)
_preview_slots = asyncio.Semaphore(6)


async def _open(url: str, transport: str, timeout: float) -> asyncio.subprocess.Process:
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        os.environ.get("FFMPEG_PATH") or "ffmpeg",
        "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "tcp,udp,rtp",
        "-rtsp_transport", transport, "-rtsp_flags", "filter_src",
        "-timeout", str(int(max(1, timeout) * 1_000_000)),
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
        raise RtspUnavailable("找不到 FFmpeg，无法读取 RTSP 线路") from exc
    except (OSError, NotImplementedError) as exc:
        raise RtspUnavailable("无法启动 FFmpeg 读取 RTSP 线路") from exc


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
async def rtsp_stream(
    url: str, timeout: float, *, preview: bool = False,
) -> AsyncIterator[tuple[bytes, asyncio.StreamReader]]:
    """Open an RTSP unicast source and yield an MPEG-TS prefix and pipe."""
    if live_url(url) != "rtsp":
        raise ValueError("RTSP 地址无效")

    url = "rtsp://" + url[7:].partition("#")[0]
    deadline = time.monotonic() + timeout
    slots = _preview_slots if preview else _probe_slots
    async with asyncio.timeout(timeout):
        await slots.acquire()
    process = None
    try:
        for transport in ("tcp", "udp"):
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
                if transport == "udp":
                    if isinstance(exc, TimeoutError):
                        raise
                    raise RtspError("RTSP 线路未返回可用的音视频数据") from exc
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
