"""低流量直播源存活探测。

``probe_live_url`` 以尽量少的流量判断一个直播地址是否可用：

* 普通直播流：``GET``（流式）并携带 ``Range: bytes=0-4095``，最多读取约 4 KB 即关闭；
  服务器忽略 ``Range`` 时同样只读取上限字节，不会下载整个流。
* HLS（``.m3u8``，或响应头/内容表明是 m3u8）：不带 ``Range`` 读取播放列表（最多约 64 KB），
  校验 ``#EXTM3U``；master 播放列表取第一个 variant，media 播放列表取第一个分片，
  分片再以 ``Range: bytes=0-2047`` 最多读取约 2 KB 验证。
* HTML 错误页、空响应、非法/无分片 m3u8 都会被判为失败。
* 4xx/5xx、超时、网络错误、非 http/https 链接分别给出中文错误信息。

接口约定（便于调用方直接展示或入库）：

* ``ok``：是否可用。
* ``kind``：成功时为 ``"direct"``（直连流）或 ``"hls"``（HLS）；失败时为错误类别
  ``"http_error"`` / ``"timeout"`` / ``"network"`` / ``"invalid"`` / ``"unsupported"``。
* ``status_code`` / ``content_type`` / ``final_url``：成功时描述入口响应（HLS 为播放列表
  响应，跟随重定向后的最终地址）；失败时描述导致失败的那次响应（例如分片返回 404 时是
  分片响应）。尚未收到响应时为 ``None``。
* ``bytes_read``：本次探测实际读取的字节总数（所有请求累加，含重试）。
* ``error``：失败时的中文说明，可直接展示给管理员；成功时为 ``None``。
* ``latency_ms``：整次探测耗时（毫秒，含重定向、HLS 子请求与一次重试）。

``timeout`` 是整次探测的总时限（默认 10 秒），包含重定向、HLS 子请求与重试，因此探测
不会长时间卡住。瞬时网络错误（连接被拒绝、连接中断、服务器意外断开等）最多重试一次；
HTTP 429/502/503/504 会做短暂退避重试（最多 3 次尝试）；超时、其他 HTTP 错误与内容
校验失败不重试。
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import time
from dataclasses import dataclass
from typing import NoReturn
from urllib.parse import urljoin, urlsplit

from .live_rtsp import LIVE_SCHEMES, RtspError, RtspUnavailable, is_rtsp_relay, live_url, network_ts_stream, uses_network_video

import httpx

# 成功结果的 kind。
KIND_DIRECT = "direct"
KIND_HLS = "hls"
# 失败结果的 kind（错误类别）。
KIND_HTTP_ERROR = "http_error"
KIND_TIMEOUT = "timeout"
KIND_NETWORK = "network"
KIND_INVALID = "invalid"
KIND_UNSUPPORTED = "unsupported"

# 读取上限与 Range 约定。
_RANGE_DIRECT = "bytes=0-4095"
_DIRECT_READ_LIMIT = 4096
_RANGE_SEGMENT = "bytes=0-2047"
_SEGMENT_READ_LIMIT = 2048
_PLAYLIST_READ_LIMIT = 64 * 1024

# 安全边界。
_MAX_PLAYLIST_FETCHES = 3  # 入口播放列表 + 最多 2 层 variant（master 嵌套上限）
_MAX_REDIRECTS = 10
_MAX_ATTEMPTS = 2  # 瞬时网络错误最多重试一次
_MAX_HTTP_ATTEMPTS = 3  # 429/502/503/504 最多尝试 3 次
_HTTP_RETRY_DELAYS = (0.25, 0.75)
_HTTP_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_RETRY_DELAY = 0.15
_RETRY_MIN_REMAINING = _RETRY_DELAY + 0.15
_CONNECT_TIMEOUT_CAP = 5.0

_USER_AGENT = "ChannelButler-LiveProbe/2.0"
_BASE_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "*/*",
    "Accept-Encoding": "identity",
}

_STAGE_ENTRY = "entry"
_STAGE_VARIANT = "variant"
_STAGE_SEGMENT = "segment"
_STAGE_FAILURE_PREFIX = {
    _STAGE_ENTRY: "",
    _STAGE_VARIANT: "请求子播放列表失败：",
    _STAGE_SEGMENT: "请求分片失败：",
}

_HLS_MIME_TYPES = {
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "application/mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
    "video/mpegurl",
    "video/x-mpegurl",
}
_HTML_MIME_TYPES = {"text/html", "application/xhtml+xml"}
_JSON_MIME_TYPES = {"application/json", "text/json"}
_XML_MIME_TYPES = {"application/xml", "text/xml"}
_HTML_PREFIXES = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<body",
    b"<title",
    b"<meta",
    b"<script",
    b"<frameset",
    b"<!--",
)
_HTML_MARKERS = (
    b"<html",
    b"<head",
    b"<body",
    b"<!doctype html",
    b"<title",
    b"<div",
    b"<table",
    b"<center",
)

_HTTP_HINTS: dict[int, str] = {
    400: "请求无效，地址可能不完整",
    401: "需要鉴权或凭据无效",
    403: "可能需要鉴权或防盗链",
    404: "地址不存在或已失效",
    405: "服务器不允许 GET 请求",
    408: "服务器等待请求超时",
    410: "地址已失效，资源已被移除",
    416: "服务器不接受 Range 请求",
    429: "请求过于频繁，可能被限流",
    451: "因法律原因不可用",
    500: "服务器内部错误",
    501: "服务器不支持该请求",
    502: "源站网关错误",
    503: "服务暂时不可用，可能正在维护或过载",
    504: "源站网关超时",
}

_TRANSIENT_ERRORS = (
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.RemoteProtocolError,
    httpx.CloseError,
    httpx.ProxyError,
)


@dataclass
class ProbeResult:
    """单次直播源探测结果。字段含义见模块文档。"""

    ok: bool
    kind: str
    status_code: int | None
    latency_ms: int
    error: str | None
    content_type: str | None
    final_url: str | None
    bytes_read: int


class _ProbeError(Exception):
    """内部失败信号：携带错误类别、中文说明以及可选的失败响应信息。"""

    def __init__(
        self,
        kind: str,
        error: str,
        *,
        status_code: int | None = None,
        content_type: str | None = None,
        final_url: str | None = None,
    ) -> None:
        super().__init__(error)
        self.kind = kind
        self.error = error
        self.status_code = status_code
        self.content_type = content_type
        self.final_url = final_url


class _RangeRejected(Exception):
    """服务器以 416 拒绝 Range 请求，内部用于触发一次不带 Range 的回退。"""


class _PlaylistError(Exception):
    """播放列表语法问题，由调用方按层级转换为中文错误。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class _FetchResult:
    """一次 GET 读取的结果（仅保留响应元信息与受限长度的正文）。"""

    status_code: int
    content_type: str | None
    final_url: str
    body: bytes = b""
    truncated: bool = False

    def failure(self, kind: str, error: str) -> NoReturn:
        """以当前响应信息构造 ``_ProbeError`` 并抛出。"""
        raise _ProbeError(
            kind,
            error,
            status_code=self.status_code,
            content_type=self.content_type,
            final_url=self.final_url,
        )


@dataclass
class _ProbeState:
    deadline: float
    timeout: float
    bytes_read: int = 0
    stage: str = _STAGE_ENTRY


# ---------------------------------------------------------------------------
# 入口与结果构造
# ---------------------------------------------------------------------------


async def probe_live_url(
    url: str,
    timeout: float = 10.0,
    client: httpx.AsyncClient | None = None,
) -> ProbeResult:
    """探测 ``url`` 是否为可用的直播源，返回带中文说明的 :class:`ProbeResult`。

    ``timeout`` 为整次探测的总时限（秒）。``client`` 为空时内部创建并关闭一个
    ``httpx.AsyncClient``；传入时只使用、不关闭，调用方可复用连接池。
    """
    started = time.monotonic()
    try:
        target = _normalize_url(url)
        timeout_value = _normalize_timeout(timeout)
    except _ProbeError as exc:
        return _failure_result(exc, started, bytes_read=0)

    if uses_network_video(target):
        return await _probe_network_video(target, timeout_value, started)

    state = _ProbeState(deadline=started + timeout_value, timeout=timeout_value)
    owns_client = client is None
    active_client = client
    if active_client is None:
        active_client = httpx.AsyncClient(follow_redirects=True, max_redirects=_MAX_REDIRECTS)

    try:
        try:
            async with asyncio.timeout(timeout_value):
                try:
                    kind, meta = await _run_probe(active_client, target, state)
                except _ProbeError as exc:
                    return _failure_result(exc, started, bytes_read=state.bytes_read)
                return ProbeResult(
                    ok=True,
                    kind=kind,
                    status_code=meta.status_code,
                    latency_ms=_elapsed_ms(started),
                    error=None,
                    content_type=meta.content_type,
                    final_url=meta.final_url,
                    bytes_read=state.bytes_read,
                )
        except TimeoutError:
            return ProbeResult(
                ok=False,
                kind=KIND_TIMEOUT,
                status_code=None,
                latency_ms=_elapsed_ms(started),
                error=_timeout_error(state.stage, state.timeout),
                content_type=None,
                final_url=None,
                bytes_read=state.bytes_read,
            )
    finally:
        if owns_client:
            with contextlib.suppress(Exception):
                await active_client.aclose()


async def _probe_network_video(url: str, timeout: float, started: float) -> ProbeResult:
    try:
        async with network_ts_stream(url, timeout) as (prefix, _):
            return ProbeResult(True, KIND_DIRECT, None, _elapsed_ms(started), None, "video/mp2t", None, len(prefix))
    except TimeoutError:
        error = _ProbeError(KIND_TIMEOUT, "直播线路读取超时")
    except RtspUnavailable as exc:
        error = _ProbeError(KIND_UNSUPPORTED, str(exc))
    except (RtspError, ValueError):
        error = _ProbeError(KIND_NETWORK, "直播线路未返回可用的音视频数据")
    return _failure_result(error, started, bytes_read=0)


def _failure_result(error: _ProbeError, started: float, *, bytes_read: int) -> ProbeResult:
    return ProbeResult(
        ok=False,
        kind=error.kind,
        status_code=error.status_code,
        latency_ms=_elapsed_ms(started),
        error=error.error,
        content_type=error.content_type,
        final_url=error.final_url,
        bytes_read=bytes_read,
    )


def _elapsed_ms(started: float) -> int:
    return max(0, int(round((time.monotonic() - started) * 1000.0)))


def _normalize_url(raw: object) -> str:
    if not isinstance(raw, str):
        raise _ProbeError(KIND_INVALID, "链接为空或格式无效，无法探测")
    text = raw.strip()
    if not text:
        raise _ProbeError(KIND_INVALID, "链接为空，无法探测")
    try:
        parts = urlsplit(text)
        # 访问 hostname/port 同时校验主机与端口格式。
        hostname = parts.hostname
        _ = parts.port
    except ValueError as exc:
        raise _ProbeError(KIND_INVALID, "链接格式无效，无法解析主机名或端口") from exc

    scheme = parts.scheme.lower()
    if scheme not in LIVE_SCHEMES:
        if scheme:
            raise _ProbeError(KIND_UNSUPPORTED, f"支持 HTTP、HTTPS 和 RTSP 链接，以及 UDP/RTP 组播（当前协议：{scheme}）")
        raise _ProbeError(KIND_UNSUPPORTED, "支持 HTTP、HTTPS 和 RTSP 链接，以及 UDP/RTP 组播（链接缺少协议头）")
    if not parts.netloc or not hostname:
        raise _ProbeError(KIND_INVALID, "链接格式无效：缺少主机名")
    try:
        live_url(text)
    except ValueError as exc:
        raise _ProbeError(KIND_INVALID, "直播链接格式无效") from exc
    return text


def _normalize_timeout(timeout: object) -> float:
    try:
        value = float(timeout)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise _ProbeError(KIND_INVALID, "超时时间设置无效，必须是大于 0 的数字") from exc
    if not math.isfinite(value) or value <= 0:
        raise _ProbeError(KIND_INVALID, "超时时间设置无效，必须是大于 0 的数字")
    return value


# ---------------------------------------------------------------------------
# 探测主流程
# ---------------------------------------------------------------------------


async def _run_probe(
    client: httpx.AsyncClient,
    url: str,
    state: _ProbeState,
) -> tuple[str, _FetchResult]:
    """返回 ``(kind, 决定成功/失败的响应信息)``。"""
    if _looks_like_hls_url(url):
        playlist = await _fetch(
            client,
            url,
            stage=_STAGE_ENTRY,
            limit=_PLAYLIST_READ_LIMIT,
            range_header=None,
            state=state,
        )
        return await _probe_hls(client, playlist, hop=0, entry=playlist, state=state)

    # rtp2httpd 的 RTSP 实时转发使用普通 GET。读取仍受字节上限约束。
    initial = await _fetch(
        client,
        url,
        stage=_STAGE_ENTRY,
        limit=_DIRECT_READ_LIMIT,
        range_header=None if is_rtsp_relay(url) else _RANGE_DIRECT,
        state=state,
    )
    detected_hls = _is_hls_content_type(initial.content_type) or _has_m3u8_header(initial.body)
    if not detected_hls:
        _validate_direct(initial)
        return KIND_DIRECT, initial

    # 非 .m3u8 地址返回了 HLS：若首次 4 KB 读取被截断，则补一次不带 Range 的读取（≤64 KB）。
    if initial.truncated:
        playlist = await _fetch(
            client,
            initial.final_url,
            stage=_STAGE_ENTRY,
            limit=_PLAYLIST_READ_LIMIT,
            range_header=None,
            state=state,
        )
        return await _probe_hls(client, playlist, hop=0, entry=playlist, state=state)

    return await _probe_hls(client, initial, hop=0, entry=initial, state=state)


async def _probe_hls(
    client: httpx.AsyncClient,
    first_playlist: _FetchResult,
    *,
    hop: int,
    entry: _FetchResult,
    state: _ProbeState,
) -> tuple[str, _FetchResult]:
    """沿 master → variant → media → 首个分片 验证 HLS 链。"""
    playlist = first_playlist
    visited: set[str] = set()
    while True:
        if playlist.final_url in visited:
            playlist.failure(KIND_INVALID, "m3u8 播放列表存在循环引用")
        visited.add(playlist.final_url)

        problem = _playlist_body_problem(playlist, hop=hop)
        if problem is not None:
            playlist.failure(KIND_INVALID, problem)

        try:
            playlist_kind, raw_target = _parse_playlist(
                _decode_playlist(playlist.body),
                truncated=playlist.truncated,
            )
        except _PlaylistError as exc:
            playlist.failure(KIND_INVALID, _playlist_parse_message(exc.code, hop=hop))

        if playlist_kind == "master":
            if hop + 1 >= _MAX_PLAYLIST_FETCHES:
                playlist.failure(KIND_INVALID, "m3u8 播放列表嵌套层级过深，无法解析到分片")
            variant_url = _resolve_playlist_target(playlist, raw_target, target_kind="variant", hop=hop)
            if variant_url in visited:
                playlist.failure(KIND_INVALID, "m3u8 播放列表存在循环引用")
            hop += 1
            playlist = await _fetch(
                client,
                variant_url,
                stage=_STAGE_VARIANT,
                limit=_PLAYLIST_READ_LIMIT,
                range_header=None,
                state=state,
            )
            continue

        segment_url = _resolve_playlist_target(playlist, raw_target, target_kind="segment", hop=hop)
        segment = await _fetch(
            client,
            segment_url,
            stage=_STAGE_SEGMENT,
            limit=_SEGMENT_READ_LIMIT,
            range_header=_RANGE_SEGMENT,
            state=state,
        )
        _validate_segment(segment)
        return KIND_HLS, entry


# ---------------------------------------------------------------------------
# HTTP 读取
# ---------------------------------------------------------------------------


async def _fetch(
    client: httpx.AsyncClient,
    url: str,
    *,
    stage: str,
    limit: int,
    range_header: str | None,
    state: _ProbeState,
) -> _FetchResult:
    """带有限重试的读取；服务器以 416 拒绝 Range 时去掉 Range 再试一次。"""
    try:
        return await _fetch_with_retry(
            client,
            url,
            stage=stage,
            limit=limit,
            range_header=range_header,
            state=state,
        )
    except _RangeRejected:
        return await _fetch_with_retry(
            client,
            url,
            stage=stage,
            limit=limit,
            range_header=None,
            state=state,
        )


async def _fetch_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    stage: str,
    limit: int,
    range_header: str | None,
    state: _ProbeState,
) -> _FetchResult:
    prefix = _STAGE_FAILURE_PREFIX[stage]
    attempt = 1
    http_attempt = 1
    while True:
        try:
            return await _fetch_once(
                client,
                url,
                stage=stage,
                limit=limit,
                range_header=range_header,
                state=state,
            )
        except _RangeRejected:
            raise
        except _ProbeError as exc:
            if (
                exc.status_code in _HTTP_RETRY_STATUSES
                and http_attempt < _MAX_HTTP_ATTEMPTS
            ):
                delay = _HTTP_RETRY_DELAYS[
                    min(http_attempt - 1, len(_HTTP_RETRY_DELAYS) - 1)
                ]
                remaining = state.deadline - time.monotonic()
                if remaining > delay + 0.1:
                    await asyncio.sleep(min(delay, max(0.0, remaining - 0.1)))
                    http_attempt += 1
                    continue
            raise
        except _TRANSIENT_ERRORS as exc:
            remaining = state.deadline - time.monotonic()
            if attempt < _MAX_ATTEMPTS and remaining > _RETRY_MIN_REMAINING:
                attempt += 1
                await asyncio.sleep(min(_RETRY_DELAY, max(0.0, remaining - 0.1)))
                continue
            raise _ProbeError(
                KIND_NETWORK,
                f"{prefix}{_network_error_message(exc)}",
            ) from exc
        except httpx.TimeoutException as exc:
            raise _ProbeError(KIND_TIMEOUT, f"{prefix}{_timeout_exception_message(exc)}") from exc
        except httpx.TooManyRedirects as exc:
            raise _ProbeError(
                KIND_HTTP_ERROR,
                f"{prefix}重定向次数过多，无法完成请求",
                final_url=_request_url(exc),
            ) from exc
        except httpx.UnsupportedProtocol as exc:
            raise _ProbeError(
                KIND_UNSUPPORTED,
                f"{prefix}重定向目标协议不受支持，仅支持 http/https",
            ) from exc
        except httpx.InvalidURL as exc:
            raise _ProbeError(
                KIND_INVALID,
                f"{prefix}链接格式无效，无法发起请求",
            ) from exc
        except httpx.DecodingError as exc:
            raise _ProbeError(
                KIND_INVALID,
                f"{prefix}响应内容解压失败，无法读取",
            ) from exc
        except httpx.StreamError as exc:
            raise _ProbeError(KIND_NETWORK, f"{prefix}读取响应流失败") from exc
        except RuntimeError as exc:
            raise _ProbeError(
                KIND_NETWORK,
                f"{prefix}请求失败（HTTP 客户端不可用或已关闭）",
            ) from exc


async def _fetch_once(
    client: httpx.AsyncClient,
    url: str,
    *,
    stage: str,
    limit: int,
    range_header: str | None,
    state: _ProbeState,
) -> _FetchResult:
    remaining = state.deadline - time.monotonic()
    if remaining <= 0:
        raise _ProbeError(KIND_TIMEOUT, _timeout_error(stage, state.timeout))

    state.stage = stage
    headers = dict(_BASE_HEADERS)
    if range_header is not None:
        headers["Range"] = range_header
    request_timeout = httpx.Timeout(remaining, connect=min(remaining, _CONNECT_TIMEOUT_CAP))

    async with client.stream(
        "GET",
        url,
        headers=headers,
        timeout=request_timeout,
        follow_redirects=True,
    ) as response:
        status_code = response.status_code
        raw_content_type = response.headers.get("content-type")
        content_type = raw_content_type.strip() if raw_content_type else None
        final_url = str(response.url)

        if status_code == 416 and range_header is not None:
            # 交由 _fetch 去掉 Range 后重试一次。
            raise _RangeRejected()

        if not 200 <= status_code < 300:
            prefix = _STAGE_FAILURE_PREFIX[stage]
            if 300 <= status_code < 400:
                message = _redirect_response_message(status_code)
            else:
                message = _http_error_message(status_code)
            raise _ProbeError(
                KIND_HTTP_ERROR,
                prefix + message,
                status_code=status_code,
                content_type=content_type,
                final_url=final_url,
            )

        body = bytearray()
        truncated = False
        async for chunk in response.aiter_bytes():
            if not chunk:
                continue
            room = limit - len(body)
            if room <= 0:
                truncated = True
                break
            piece = chunk[:room]
            body.extend(piece)
            state.bytes_read += len(piece)
            if len(body) >= limit:
                truncated = True
                break

        return _FetchResult(
            status_code=status_code,
            content_type=content_type,
            final_url=final_url,
            body=bytes(body),
            truncated=truncated,
        )


def _request_url(exc: httpx.HTTPError) -> str | None:
    request = getattr(exc, "request", None)
    if request is None:
        return None
    try:
        return str(request.url)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 内容识别与校验
# ---------------------------------------------------------------------------


def _mime(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _is_hls_content_type(content_type: str | None) -> bool:
    mime = _mime(content_type)
    return bool(mime) and (mime in _HLS_MIME_TYPES or mime.endswith("mpegurl"))


def _looks_like_hls_url(url: str) -> bool:
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    return path.endswith(".m3u8")


def _trim_leading(body: bytes) -> bytes:
    data = body
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.lstrip(b" \t\r\n")


def _has_m3u8_header(body: bytes) -> bool:
    head = _trim_leading(body[:2048])
    if not head:
        return False
    first_line = head.splitlines()[0].strip().upper()
    return first_line == b"#EXTM3U"


def _decode_playlist(body: bytes) -> str:
    return body.decode("utf-8-sig", errors="replace")


def _is_printable_text(body: bytes) -> bool:
    """判断正文是否基本是可打印的 UTF-8 文本（二进制流返回 False）。"""
    if not body:
        return False
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    if not text:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return printable / len(text) >= 0.95


def _has_html_markers(head: bytes) -> bool:
    lowered = head.lower()
    if lowered.startswith(_HTML_PREFIXES):
        return True
    if lowered.startswith(b"<") and any(marker in lowered for marker in _HTML_MARKERS):
        return True
    return False


def _looks_like_html(content_type: str | None, body: bytes) -> bool:
    head = _trim_leading(body[:2048])
    if _has_html_markers(head):
        return True
    mime = _mime(content_type)
    if mime in _HTML_MIME_TYPES:
        # 内容类型声明为 HTML 时，若正文实际是二进制流（例如被错误标注的 TS），仍按流处理。
        return head.startswith(b"<") or _is_printable_text(body)
    return False


def _error_payload_kind(content_type: str | None, body: bytes) -> str | None:
    """识别 JSON/XML 形式的错误/接口响应；二进制流返回 ``None``。"""
    mime = _mime(content_type)
    if not _is_printable_text(body):
        return None
    head = _trim_leading(body[:1024])
    if mime in _JSON_MIME_TYPES or mime.endswith("+json"):
        return "json"
    if mime in _XML_MIME_TYPES or mime.endswith("+xml"):
        return "xml"
    if mime in ("", "application/octet-stream", "binary/octet-stream") or mime.startswith("text/"):
        if head.startswith((b"{", b"[")):
            return "json"
        if head.startswith(b"<?xml"):
            return "xml"
    return None


def _looks_like_plain_text(content_type: str | None, body: bytes) -> bool:
    mime = _mime(content_type)
    if not (mime.startswith("text/") or mime in ("application/x-www-form-urlencoded",)):
        return False
    return _is_printable_text(body)


def _validate_direct(result: _FetchResult) -> None:
    """校验普通直播流响应；失败时抛出带响应信息的 ``_ProbeError``。"""
    body = result.body
    if not body:
        result.failure(KIND_INVALID, "服务器返回空响应（0 字节）")
    if _looks_like_html(result.content_type, body):
        result.failure(
            KIND_INVALID,
            "返回内容为 HTML 页面，不是有效的直播流（可能已失效或需要鉴权）",
        )
    payload = _error_payload_kind(result.content_type, body)
    if payload == "json":
        result.failure(
            KIND_INVALID,
            "返回内容为 JSON 数据，不是有效的直播流（可能已失效或需要鉴权）",
        )
    if payload == "xml":
        result.failure(
            KIND_INVALID,
            "返回内容为 XML 数据，不是有效的直播流（可能已失效或需要鉴权）",
        )
    if b"#EXTM3U" in body[:4096]:
        result.failure(
            KIND_INVALID,
            "返回内容疑似 m3u8 播放列表但格式无效（缺少开头的 #EXTM3U）",
        )
    if _looks_like_plain_text(result.content_type, body):
        result.failure(
            KIND_INVALID,
            "返回内容为纯文本，不是有效的直播流（可能已失效或需要鉴权）",
        )


def _validate_segment(result: _FetchResult) -> None:
    """校验 HLS 分片响应；失败时抛出带响应信息的 ``_ProbeError``。"""
    body = result.body
    if not body:
        result.failure(KIND_INVALID, "m3u8 分片响应为空（0 字节）")
    if _has_m3u8_header(body):
        result.failure(KIND_INVALID, "m3u8 分片返回的是播放列表，不是有效的媒体数据")
    if _looks_like_html(result.content_type, body):
        result.failure(
            KIND_INVALID,
            "m3u8 分片返回的是 HTML 页面，不是有效的直播流（可能已失效或需要鉴权）",
        )
    payload = _error_payload_kind(result.content_type, body)
    if payload is not None:
        label = "JSON" if payload == "json" else "XML"
        result.failure(
            KIND_INVALID,
            f"m3u8 分片返回的是 {label} 错误信息，不是有效的直播流",
        )
    if _looks_like_plain_text(result.content_type, body):
        result.failure(KIND_INVALID, "m3u8 分片返回的是纯文本，不是有效的媒体数据")


# ---------------------------------------------------------------------------
# 播放列表解析
# ---------------------------------------------------------------------------


def _playlist_body_problem(result: _FetchResult, *, hop: int) -> str | None:
    body = result.body
    if not body:
        return "m3u8 播放列表内容为空" if hop == 0 else "子播放列表内容为空"
    if _has_m3u8_header(body):
        return None
    if _looks_like_html(result.content_type, body):
        if hop == 0:
            return "返回内容为 HTML 页面，不是有效的 m3u8 播放列表（可能已失效或需要鉴权）"
        return "子播放列表返回的是 HTML 页面，不是有效的 m3u8 播放列表（可能已失效或需要鉴权）"
    if hop == 0:
        return "返回内容不是有效的 m3u8 播放列表（缺少 #EXTM3U 标记）"
    return "子播放列表不是有效的 m3u8 播放列表（缺少 #EXTM3U 标记）"


def _playlist_parse_message(code: str, *, hop: int) -> str:
    if code == "no_header":
        if hop == 0:
            return "返回内容不是有效的 m3u8 播放列表（缺少 #EXTM3U 标记）"
        return "子播放列表不是有效的 m3u8 播放列表（缺少 #EXTM3U 标记）"
    if code == "no_variant":
        if hop == 0:
            return "m3u8 master 播放列表中没有可用的子播放列表"
        return "子播放列表 master 中没有可用的子播放列表"
    if hop == 0:
        return "m3u8 播放列表中没有可用的分片"
    return "子播放列表中没有可用的分片"


def _parse_playlist(text: str, *, truncated: bool) -> tuple[str, str]:
    """解析 m3u8，返回 ``("master", variant_uri)`` 或 ``("media", segment_uri)``。

    取 master 的第一个 ``#EXT-X-STREAM-INF`` 之后的第一个 URI 行；media 取第一个
    非注释 URI 行。``truncated`` 为真时丢弃末尾可能被截断的半行。
    """
    if truncated and text and not text.endswith(("\n", "\r")):
        cut = max(text.rfind("\n"), text.rfind("\r"))
        text = text[: cut + 1] if cut >= 0 else ""

    lines = [line.strip() for line in text.splitlines()]
    first_line = next((line for line in lines if line), None)
    if first_line is None or first_line.upper() != "#EXTM3U":
        raise _PlaylistError("no_header")

    master_index = next(
        (index for index, line in enumerate(lines) if line.upper().startswith("#EXT-X-STREAM-INF")),
        None,
    )
    if master_index is not None:
        for line in lines[master_index + 1 :]:
            if line and not line.startswith("#"):
                return "master", line
        raise _PlaylistError("no_variant")

    for line in lines:
        if line and not line.startswith("#"):
            return "media", line
    raise _PlaylistError("no_segment")


def _clip(text: str, limit: int = 160) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _resolve_playlist_target(
    playlist: _FetchResult,
    raw_uri: str,
    *,
    target_kind: str,
    hop: int,
) -> str:
    """把播放列表中的相对/绝对 URI 解析为可请求的 http/https 地址。"""
    if target_kind == "variant":
        label = "m3u8 master 播放列表中的子播放列表地址"
    elif hop == 0:
        label = "m3u8 播放列表中的分片地址"
    else:
        label = "子播放列表中的分片地址"

    try:
        resolved = urljoin(playlist.final_url, raw_uri)
        parts = urlsplit(resolved)
        scheme = parts.scheme.lower()
        hostname = parts.hostname
        valid = scheme in ("http", "https") and bool(parts.netloc) and bool(hostname)
    except ValueError:
        playlist.failure(KIND_INVALID, f"{label}无效（{_clip(raw_uri)}）")

    if not valid:
        playlist.failure(
            KIND_UNSUPPORTED,
            f"{label}不是有效的 http/https 链接（{_clip(raw_uri)}）",
        )
    return resolved


# ---------------------------------------------------------------------------
# 错误文案
# ---------------------------------------------------------------------------


def _http_error_message(status_code: int) -> str:
    hint = _HTTP_HINTS.get(status_code)
    if hint is None:
        if 400 <= status_code < 500:
            hint = "客户端错误，可能地址无效或需要鉴权"
        elif 500 <= status_code < 600:
            hint = "服务器错误，源站暂时不可用"
        else:
            hint = "意外的响应状态"
    return f"HTTP {status_code}（{hint}）"


def _redirect_response_message(status_code: int) -> str:
    if status_code in (301, 302, 303, 307, 308):
        return f"HTTP {status_code}（重定向缺少 Location 头，无法跟随）"
    if status_code == 304:
        return "HTTP 304（服务器返回“未修改”响应，无法获取内容）"
    return f"HTTP {status_code}（重定向响应无法自动跟随）"


def _network_error_message(exc: httpx.TransportError) -> str:
    if isinstance(exc, httpx.ConnectError):
        return "网络连接失败（连接被拒绝、域名无法解析或网络不可达）"
    if isinstance(exc, httpx.ReadError):
        return "读取响应时连接中断"
    if isinstance(exc, httpx.WriteError):
        return "发送请求时连接中断"
    if isinstance(exc, (httpx.RemoteProtocolError, httpx.CloseError)):
        return "服务器意外断开连接或返回了无法解析的响应"
    if isinstance(exc, httpx.ProxyError):
        return "代理服务器连接失败"
    return "网络请求失败"


def _timeout_exception_message(exc: httpx.TimeoutException) -> str:
    if isinstance(exc, httpx.ConnectTimeout):
        return "连接超时（无法在限定时间内建立连接）"
    if isinstance(exc, httpx.ReadTimeout):
        return "读取响应超时（服务器响应过慢）"
    if isinstance(exc, httpx.WriteTimeout):
        return "发送请求超时"
    if isinstance(exc, httpx.PoolTimeout):
        return "等待可用连接超时"
    return "请求超时"


def _timeout_error(stage: str, timeout: float) -> str:
    if stage == _STAGE_VARIANT:
        return f"请求子播放列表超时（超过 {timeout:g} 秒）"
    if stage == _STAGE_SEGMENT:
        return f"请求分片超时（超过 {timeout:g} 秒）"
    return f"探测超时（超过 {timeout:g} 秒）"
