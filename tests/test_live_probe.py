"""``app.services.live_probe`` 的离线测试。

所有请求都发往本机 127.0.0.1 上的临时 ``ThreadingHTTPServer``，不访问外网；
测试用服务端记录每个请求的路径、Range 头和实际写出的字节数，用来验证低流量策略。
"""

from __future__ import annotations

import http.server
import socket
import threading
import time
import unittest
from typing import Any, Callable
from unittest import mock
from urllib.parse import SplitResult, urlsplit

import httpx

from app.services import live_probe
from app.services.live_probe import ProbeResult, probe_live_url

# ---------------------------------------------------------------------------
# 测试数据
# ---------------------------------------------------------------------------

# 一段带非 ASCII 字节的伪 TS 数据：不会被误判为 HTML / 纯文本 / JSON / XML。
_TS_PACKET = b"\x47\x40\x00\x10" + bytes(range(256))
STREAM_CHUNK = (_TS_PACKET * 16)[:4096]
DIRECT_STREAM_BODY = STREAM_CHUNK * 3  # 12 KiB：服务器忽略 Range 时也只应读取 4 KiB
DIRECT_SMALL_BODY = STREAM_CHUNK[:1024]
SEGMENT_BODY = STREAM_CHUNK  # 4 KiB，Range 0-2047 时返回前 2 KiB

HTML_ERROR_PAGE = (
    '<!DOCTYPE html>\n<html lang="zh-CN">\n<head><meta charset="utf-8">'
    "<title>403 Forbidden</title></head>\n"
    "<body><h1>403 Forbidden</h1><p>Access denied by CDN.</p></body>\n</html>\n"
).encode("utf-8")

STATUS_BODY = b"<html><body><h1>error</h1></body></html>"

MASTER_PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-VERSION:3\n"
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="English",URI="audio.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1280000,RESOLUTION=1280x720,AUDIO="audio"\n'
    "# 首个 variant 前的注释行\n"
    "media.m3u8\n"
    "#EXT-X-STREAM-INF:BANDWIDTH=640000,RESOLUTION=640x360\n"
    "media-low.m3u8\n"
).encode("utf-8")

MEDIA_PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-VERSION:3\n"
    "#EXT-X-TARGETDURATION:6\n"
    "#EXT-X-MEDIA-SEQUENCE:100\n"
    "#EXTINF:6.0,\n"
    "seg-000.ts?token=abc\n"
    "#EXTINF:6.0,\n"
    "seg-001.ts?token=abc\n"
).encode("utf-8")


def _master_playlist(variant_uri: str) -> bytes:
    return (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=1000000\n"
        f"{variant_uri}\n"
    ).encode("utf-8")


def _media_playlist(segment_uri: str) -> bytes:
    return (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        "#EXT-X-TARGETDURATION:6\n"
        "#EXTINF:6.0,\n"
        f"{segment_uri}\n"
    ).encode("utf-8")


NESTED_MASTER = _master_playlist("nested-media.m3u8")
NESTED_MEDIA = _master_playlist("media.m3u8")
LOOP_MASTER = _master_playlist("loop.m3u8")
BAD_VARIANT_MASTER = _master_playlist("missing-variant.m3u8")
SEG_404_MEDIA = _media_playlist("missing.ts")
SEG_HTML_MEDIA = _media_playlist("seg-html.ts")
RTMP_MEDIA = _media_playlist("rtmp://example.com/live/1")
LARGE_SEG_MEDIA = _media_playlist("big.ts")
NO_SEGMENT_PLAYLIST = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n#EXT-X-ENDLIST\n"
MASTER_NO_VARIANT = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000\n"
INVALID_PLAYLIST = b"#EXT-X-VERSION:3\n#EXTINF:6.0,\nseg.ts\n"

# 无扩展名、靠 Content-Type 识别为 HLS 的播放列表：总长 > 4 KiB，首请求会被 Range 截断。
DETECT_PLAYLIST = (
    "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n"
    + "".join(f"#EXTINF:6.0,\nseg-{index:03d}.ts\n" for index in range(200))
).encode("utf-8")

# 无扩展名、靠正文 #EXTM3U 识别为 HLS 的小播放列表：一次 Range 读取即可读完整。
PLAIN_HLS = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nplain-seg.ts\n"

# 超大播放列表：首个分片在最前面，总长 4 MiB，用来验证 64 KiB 读取上限。
HUGE_PLAYLIST_BODY = (
    b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n#EXTINF:6.0,\nseg-000.ts\n"
    + b"#EXTINF:6.0,\npad-0000.ts\n" * 160_000
)

HUGE_STREAM_SIZE = 8 * 1024 * 1024
LARGE_SEGMENT_SIZE = 4 * 1024 * 1024

STATUS_EXPECTATIONS: dict[int, str] = {
    400: "HTTP 400（请求无效，地址可能不完整）",
    401: "HTTP 401（需要鉴权或凭据无效）",
    405: "HTTP 405（服务器不允许 GET 请求）",
    408: "HTTP 408（服务器等待请求超时）",
    410: "HTTP 410（地址已失效，资源已被移除）",
    429: "HTTP 429（请求过于频繁，可能被限流）",
    451: "HTTP 451（因法律原因不可用）",
    500: "HTTP 500（服务器内部错误）",
    501: "HTTP 501（服务器不支持该请求）",
    502: "HTTP 502（源站网关错误）",
    503: "HTTP 503（服务暂时不可用，可能正在维护或过载）",
    504: "HTTP 504（源站网关超时）",
    418: "HTTP 418（客户端错误，可能地址无效或需要鉴权）",
    599: "HTTP 599（服务器错误，源站暂时不可用）",
}

# 路径 -> (Content-Type, 正文, 预期错误)
TEXTUAL_ERROR_CASES: list[tuple[str, str, bytes, str]] = [
    (
        "/plain-error",
        "text/plain",
        b"Not Found\n",
        "返回内容为纯文本，不是有效的直播流（可能已失效或需要鉴权）",
    ),
    (
        "/json-error",
        "application/json",
        b'{"code": 403, "message": "forbidden"}',
        "返回内容为 JSON 数据，不是有效的直播流（可能已失效或需要鉴权）",
    ),
    (
        "/xml-error",
        "application/xml",
        b'<?xml version="1.0"?><error>forbidden</error>',
        "返回内容为 XML 数据，不是有效的直播流（可能已失效或需要鉴权）",
    ),
    (
        "/json-as-plain",
        "text/plain",
        b'{"error": "forbidden"}',
        "返回内容为 JSON 数据，不是有效的直播流（可能已失效或需要鉴权）",
    ),
    (
        "/plain-bom",
        "text/plain",
        b"\xef\xbb\xbfNot Found\n",
        "返回内容为纯文本，不是有效的直播流（可能已失效或需要鉴权）",
    ),
]

# 路径 -> (Content-Type, 正文)
HTML_CASES: list[tuple[str, str, bytes]] = [
    ("/html", "text/html", HTML_ERROR_PAGE),
    ("/html-as-binary", "application/octet-stream", HTML_ERROR_PAGE),
    ("/html-bom-as-binary", "application/octet-stream", b"\xef\xbb\xbf" + HTML_ERROR_PAGE),
]

# 带 BOM 和 CRLF 的播放列表：解析时应容错。
CRLF_BOM_MEDIA = b"\xef\xbb\xbf" + MEDIA_PLAYLIST.replace(b"\n", b"\r\n")


# ---------------------------------------------------------------------------
# 本机测试 HTTP 服务器
# ---------------------------------------------------------------------------

Route = Callable[["_ProbeHandler", SplitResult, dict[str, Any]], None]


class _ProbeHandler(http.server.BaseHTTPRequestHandler):
    """记录请求并按路由返回响应的测试处理器。"""

    protocol_version = "HTTP/1.1"
    server: "_ProbeHTTPServer"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 与基类签名一致
        return

    def handle_one_request(self) -> None:
        # 客户端提前关闭 keep-alive 连接时保持测试输出干净。
        try:
            super().handle_one_request()
        except OSError:
            self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802 - 基类约定
        parsed = urlsplit(self.path)
        path_key = parsed.path
        with self.server.lock:
            count = self.server.counts.get(path_key, 0) + 1
            self.server.counts[path_key] = count
            info: dict[str, Any] = {
                "path": self.path,
                "path_only": path_key,
                "range": self.headers.get("Range"),
                "user_agent": self.headers.get("User-Agent"),
                "bytes_sent": 0,
                "count": count,
            }
            self.server.records.append(info)
            self.server.active += 1
        try:
            route = self.server.routes.get(path_key)
            if route is None:
                self._respond(404, b"not found", "text/plain", info)
            else:
                route(self, parsed, info)
        except OSError:
            # 包括 BrokenPipeError / ConnectionResetError / ConnectionAbortedError。
            info["aborted"] = True
            self.close_connection = True
        finally:
            with self.server.lock:
                self.server.active -= 1
                self.server.cond.notify_all()

    def _respond(
        self,
        status: int,
        body: bytes,
        content_type: str | None = "application/octet-stream",
        info: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        if content_type is not None:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if info is not None:
            info["bytes_sent"] += len(body)
        if body:
            self.wfile.write(body)

    def _redirect(self, status: int, location: str | None = None) -> None:
        self.send_response(status)
        if location is not None:
            self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _stream(
        self,
        info: dict[str, Any],
        *,
        total_size: int | None = None,
        body: bytes | None = None,
        content_type: str = "video/mp2t",
        chunk_size: int = 4096,
        delay: float = 0.0,
    ) -> None:
        """发送一个超大响应（忽略 Range），由客户端提前关闭连接来中止。"""
        payload = body
        total = len(payload) if payload is not None else (total_size or 0)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(total))
        self.end_headers()
        chunk = STREAM_CHUNK[:chunk_size]
        sent = 0
        while sent < total:
            if payload is None:
                piece = chunk[: min(len(chunk), total - sent)]
            else:
                piece = payload[sent : sent + chunk_size]
            self.wfile.write(piece)
            sent += len(piece)
            info["bytes_sent"] = sent
            if delay:
                time.sleep(delay)


class _ProbeHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, routes: dict[str, Route]) -> None:
        self.routes = routes
        self.records: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {}
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.active = 0
        super().__init__(("127.0.0.1", 0), _ProbeHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        # 连接被客户端中止属于预期情况，不打印 traceback。
        return

    def reset(self) -> None:
        with self.lock:
            self.records.clear()
            self.counts.clear()

    def wait_idle(self, timeout: float = 2.0) -> bool:
        """等待正在写响应的处理器结束（用于检查大响应实际写出了多少）。"""
        deadline = time.monotonic() + timeout
        with self.cond:
            while self.active > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.cond.wait(remaining)
            return True


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


def _build_routes() -> dict[str, Route]:
    routes: dict[str, Route] = {}

    def add(path: str, handler: Route) -> None:
        routes[path] = handler

    def file_route(body: bytes, content_type: str, status: int = 200) -> Route:
        def handler(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
            h._respond(status, body, content_type, info)

        return handler

    def range_route(
        body: bytes,
        content_type: str,
        expected_range: str,
        part_size: int,
    ) -> Route:
        def handler(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
            if info["range"] == expected_range:
                h._respond(
                    206,
                    body[:part_size],
                    content_type,
                    info,
                    headers={
                        "Content-Range": f"bytes 0-{part_size - 1}/{len(body)}",
                        "Accept-Ranges": "bytes",
                    },
                )
            else:
                h._respond(200, body, content_type, info)

        return handler

    def drop_connection(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        """模拟服务器未返回任何响应就断开连接（瞬时网络错误）。"""
        h.close_connection = True
        try:
            h.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        h.connection.close()

    # --- 普通直连流 ---
    add("/stream", file_route(DIRECT_STREAM_BODY, "video/mp2t"))  # 忽略 Range
    add("/range-stream", range_route(DIRECT_STREAM_BODY, "video/mp2t", "bytes=0-4095", 4096))

    def huge_stream_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._stream(info, total_size=HUGE_STREAM_SIZE, chunk_size=4096, delay=0.002)

    add("/huge-stream", huge_stream_route)

    # --- 错误页 / 空响应 ---
    for path, content_type, body in HTML_CASES:
        add(path, file_route(body, content_type))
    for path, content_type, body, _expected in TEXTUAL_ERROR_CASES:
        add(path, file_route(body, content_type))
    add("/empty", file_route(b"", "video/mp2t"))
    add("/forbidden", file_route(HTML_ERROR_PAGE, "text/html", status=403))

    for code in STATUS_EXPECTATIONS:
        add(f"/status/{code}", file_route(STATUS_BODY, "text/html", status=code))

    # --- 重定向 ---
    def redirect_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._redirect(302, "/stream")

    def redirect_hls_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._redirect(302, "/hls/master.m3u8")

    def loop_redirect_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._redirect(302, "/loop-redirect")

    def no_location_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._redirect(302, None)

    add("/redirect", redirect_route)
    add("/redirect-hls", redirect_hls_route)
    add("/loop-redirect", loop_redirect_route)
    add("/redirect-no-location", no_location_route)

    # --- 瞬时 / 持续网络错误、超时 ---
    def flaky_stream_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        if info["count"] == 1:
            drop_connection(h, parsed, info)
            return
        h._respond(200, DIRECT_SMALL_BODY, "video/mp2t", info)

    add("/flaky-stream", flaky_stream_route)
    add("/always-reset", drop_connection)

    def slow_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        time.sleep(0.8)
        h._respond(200, STREAM_CHUNK[:512], "video/mp2t", info)

    add("/slow", slow_route)

    def trickle_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h.send_response(200)
        h.send_header("Content-Type", "video/mp2t")
        h.send_header("Content-Length", "20")
        h.end_headers()
        for _ in range(20):
            h.wfile.write(b"\x47")
            info["bytes_sent"] += 1
            time.sleep(0.04)

    add("/trickle", trickle_route)

    # --- Range 被拒绝（416）时的回退 ---
    def range_rejected_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        if info["range"] is not None:
            h._respond(416, b"", "text/plain", info)
        else:
            h._respond(200, DIRECT_SMALL_BODY, "video/mp2t", info)

    add("/range-rejected", range_rejected_route)

    # --- HLS ---
    add("/hls/master.m3u8", file_route(MASTER_PLAYLIST, "application/vnd.apple.mpegurl"))
    add("/hls/media.m3u8", file_route(MEDIA_PLAYLIST, "application/vnd.apple.mpegurl"))
    add("/hls/crlf-bom.m3u8", file_route(CRLF_BOM_MEDIA, "application/vnd.apple.mpegurl"))
    add("/hls/seg-000.ts", range_route(SEGMENT_BODY, "video/mp2t", "bytes=0-2047", 2048))
    add("/hls/nested-master.m3u8", file_route(NESTED_MASTER, "application/vnd.apple.mpegurl"))
    add("/hls/nested-media.m3u8", file_route(NESTED_MEDIA, "application/vnd.apple.mpegurl"))
    add("/hls/loop.m3u8", file_route(LOOP_MASTER, "application/vnd.apple.mpegurl"))
    add("/hls/invalid.m3u8", file_route(INVALID_PLAYLIST, "text/plain"))
    add("/hls/empty.m3u8", file_route(b"", "application/vnd.apple.mpegurl"))
    add("/hls/no-segments.m3u8", file_route(NO_SEGMENT_PLAYLIST, "application/vnd.apple.mpegurl"))
    add("/hls/master-no-variant.m3u8", file_route(MASTER_NO_VARIANT, "application/vnd.apple.mpegurl"))
    add("/hls/html.m3u8", file_route(HTML_ERROR_PAGE, "text/html"))
    add("/hls/seg-404/media.m3u8", file_route(SEG_404_MEDIA, "application/vnd.apple.mpegurl"))
    add("/hls/seg-html/media.m3u8", file_route(SEG_HTML_MEDIA, "application/vnd.apple.mpegurl"))
    add("/hls/seg-html/seg-html.ts", file_route(HTML_ERROR_PAGE, "text/html"))
    add("/hls/bad-variant/master.m3u8", file_route(BAD_VARIANT_MASTER, "application/vnd.apple.mpegurl"))
    add("/hls/rtmp/media.m3u8", file_route(RTMP_MEDIA, "application/vnd.apple.mpegurl"))
    add("/hls/large-seg/media.m3u8", file_route(LARGE_SEG_MEDIA, "application/vnd.apple.mpegurl"))

    def large_segment_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._stream(info, total_size=LARGE_SEGMENT_SIZE, chunk_size=4096, delay=0.002)

    add("/hls/large-seg/big.ts", large_segment_route)

    def huge_playlist_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        h._stream(
            info,
            body=HUGE_PLAYLIST_BODY,
            content_type="application/vnd.apple.mpegurl",
            chunk_size=4096,
            delay=0.002,
        )

    add("/hls/huge-playlist.m3u8", huge_playlist_route)

    # --- 非 .m3u8 地址返回 HLS ---
    def detect_playlist_route(h: _ProbeHandler, parsed: SplitResult, info: dict[str, Any]) -> None:
        if info["range"] == "bytes=0-4095":
            h._respond(
                206,
                DETECT_PLAYLIST[:4096],
                "application/vnd.apple.mpegurl",
                info,
                headers={
                    "Content-Range": f"bytes 0-4095/{len(DETECT_PLAYLIST)}",
                    "Accept-Ranges": "bytes",
                },
            )
        else:
            h._respond(200, DETECT_PLAYLIST, "application/vnd.apple.mpegurl", info)

    add("/detect/playlist", detect_playlist_route)
    add("/detect/seg-000.ts", range_route(SEGMENT_BODY, "video/mp2t", "bytes=0-2047", 2048))
    add("/detect/plain", file_route(PLAIN_HLS, "text/plain"))
    add("/detect/plain-seg.ts", file_route(DIRECT_SMALL_BODY, "video/mp2t"))

    return routes


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


class LiveProbeTests(unittest.IsolatedAsyncioTestCase):
    server: _ProbeHTTPServer
    base: str
    client: httpx.AsyncClient

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = _ProbeHTTPServer(_build_routes())
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2.0)

    async def asyncSetUp(self) -> None:
        self.server.reset()
        # follow_redirects=False：验证 probe_live_url 对传入的 client 也会启用重定向跟随。
        self.client = httpx.AsyncClient(trust_env=False, follow_redirects=False)

    async def asyncTearDown(self) -> None:
        await self.client.aclose()

    # --- 辅助方法 ---

    async def _probe(self, path: str, *, timeout: float = 5.0) -> ProbeResult:
        url = path if "://" in path else self.base + path
        return await probe_live_url(url, timeout=timeout, client=self.client)

    def record_paths(self) -> list[str]:
        return [record["path_only"] for record in self.server.records]

    def record_ranges(self) -> list[str | None]:
        return [record["range"] for record in self.server.records]

    # --- 普通直播流 ---

    async def test_direct_stream_success_when_range_ignored(self) -> None:
        result = await self._probe("/stream")
        self.assertIsInstance(result, ProbeResult)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(result.error)
        self.assertEqual(result.content_type, "video/mp2t")
        self.assertEqual(result.final_url, self.base + "/stream")
        self.assertIsInstance(result.latency_ms, int)
        self.assertGreaterEqual(result.latency_ms, 0)
        # 服务器忽略 Range 并写出 12 KiB，客户端只读取 4 KiB 上限。
        self.assertEqual(result.bytes_read, 4096)
        self.assertEqual(self.record_paths(), ["/stream"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095"])

    async def test_direct_stream_success_when_range_honored(self) -> None:
        result = await self._probe("/range-stream")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 206)
        self.assertEqual(result.content_type, "video/mp2t")
        self.assertEqual(result.final_url, self.base + "/range-stream")
        self.assertEqual(result.bytes_read, 4096)
        self.assertEqual(self.record_paths(), ["/range-stream"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095"])

    async def test_huge_stream_is_not_downloaded(self) -> None:
        started = time.monotonic()
        result = await self._probe("/huge-stream", timeout=5.0)
        elapsed = time.monotonic() - started
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.bytes_read, 4096)
        self.assertLess(elapsed, 2.0)
        # 等服务器端写完/因客户端关闭而中断，再检查它实际写出的字节数。
        self.assertTrue(self.server.wait_idle(timeout=3.0))
        record = self.server.records[0]
        self.assertEqual(record["range"], "bytes=0-4095")
        self.assertLess(record["bytes_sent"], 512 * 1024)
        self.assertLess(record["bytes_sent"], HUGE_STREAM_SIZE // 4)

    # --- 错误页 / 空响应 / 文本型错误 ---

    async def test_html_error_page_is_rejected(self) -> None:
        for path, content_type, body in HTML_CASES:
            with self.subTest(path=path):
                self.server.reset()
                result = await self._probe(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "invalid")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(
                    result.error,
                    "返回内容为 HTML 页面，不是有效的直播流（可能已失效或需要鉴权）",
                )
                self.assertEqual(result.content_type, content_type)
                self.assertEqual(result.final_url, self.base + path)
                self.assertEqual(result.bytes_read, len(body))
                self.assertEqual(self.record_paths(), [path])
                self.assertEqual(self.record_ranges(), ["bytes=0-4095"])

    async def test_textual_error_payloads_are_rejected(self) -> None:
        for path, content_type, _body, expected_error in TEXTUAL_ERROR_CASES:
            with self.subTest(path=path):
                self.server.reset()
                result = await self._probe(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "invalid")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.error, expected_error)
                self.assertEqual(result.content_type, content_type)
                self.assertEqual(result.final_url, self.base + path)
                self.assertEqual(self.record_paths(), [path])

    async def test_empty_response_is_rejected(self) -> None:
        result = await self._probe("/empty")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "invalid")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.error, "服务器返回空响应（0 字节）")
        self.assertEqual(result.bytes_read, 0)
        self.assertEqual(result.final_url, self.base + "/empty")
        self.assertEqual(self.record_paths(), ["/empty"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095"])

    # --- HTTP 状态码 ---

    async def test_http_403_and_404_messages(self) -> None:
        cases = [
            ("/forbidden", 403, "HTTP 403（可能需要鉴权或防盗链）"),
            ("/missing", 404, "HTTP 404（地址不存在或已失效）"),
        ]
        for path, status, message in cases:
            with self.subTest(path=path):
                self.server.reset()
                result = await self._probe(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "http_error")
                self.assertEqual(result.status_code, status)
                self.assertEqual(result.error, message)
                self.assertEqual(result.bytes_read, 0)
                self.assertEqual(result.final_url, self.base + path)
                self.assertIsNotNone(result.content_type)
                self.assertEqual(self.record_paths(), [path])
                self.assertEqual(self.record_ranges(), ["bytes=0-4095"])

    async def test_http_error_messages_for_other_statuses(self) -> None:
        for code, expected_error in STATUS_EXPECTATIONS.items():
            path = f"/status/{code}"
            with self.subTest(code=code):
                self.server.reset()
                result = await self._probe(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "http_error")
                self.assertEqual(result.status_code, code)
                self.assertEqual(result.error, expected_error)
                self.assertEqual(result.content_type, "text/html")
                self.assertEqual(result.final_url, self.base + path)
                self.assertEqual(result.bytes_read, 0)
                # 429/502/503/504 会做短暂退避重试；其他 HTTP 错误只请求一次。
                attempts = 3 if code in (429, 502, 503, 504) else 1
                self.assertEqual(self.record_paths(), [path] * attempts)
                self.assertEqual(self.record_ranges(), ["bytes=0-4095"] * attempts)

    async def test_http_503_is_retried_until_stream_succeeds(self) -> None:
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                return httpx.Response(
                    503,
                    headers={"content-type": "text/html; charset=utf-8"},
                    content=b"<html><body>busy</body></html>",
                    request=request,
                )
            return httpx.Response(
                200,
                headers={"content-type": "video/mp2t"},
                content=b"\x47" * 2048,
                request=request,
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            result = await probe_live_url(
                "http://example.invalid/live.ts",
                timeout=4.0,
                client=client,
            )
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.bytes_read, 2048)
        self.assertEqual(attempts, 3)

    # --- 重定向 ---

    async def test_redirect_is_followed(self) -> None:
        result = await self._probe("/redirect")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.final_url, self.base + "/stream")
        self.assertEqual(result.bytes_read, 4096)
        self.assertEqual(self.record_paths(), ["/redirect", "/stream"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095", "bytes=0-4095"])

    async def test_redirect_to_hls_is_followed(self) -> None:
        result = await self._probe("/redirect-hls")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content_type, "application/vnd.apple.mpegurl")
        self.assertEqual(result.final_url, self.base + "/hls/master.m3u8")
        self.assertEqual(result.bytes_read, len(MASTER_PLAYLIST) + len(MEDIA_PLAYLIST) + 2048)
        self.assertEqual(
            self.record_paths(),
            ["/redirect-hls", "/hls/master.m3u8", "/hls/media.m3u8", "/hls/seg-000.ts"],
        )
        self.assertEqual(
            self.record_ranges(),
            ["bytes=0-4095", "bytes=0-4095", None, "bytes=0-2047"],
        )

    async def test_redirect_without_location_is_reported(self) -> None:
        result = await self._probe("/redirect-no-location")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "http_error")
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result.error, "HTTP 302（重定向缺少 Location 头，无法跟随）")
        self.assertEqual(result.final_url, self.base + "/redirect-no-location")
        self.assertEqual(result.bytes_read, 0)
        self.assertEqual(self.record_paths(), ["/redirect-no-location"])

    async def test_too_many_redirects_is_reported(self) -> None:
        async with httpx.AsyncClient(trust_env=False, max_redirects=2) as client:
            result = await probe_live_url(
                self.base + "/loop-redirect",
                timeout=2.0,
                client=client,
            )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "http_error")
        self.assertIsNone(result.status_code)
        self.assertEqual(result.error, "重定向次数过多，无法完成请求")
        self.assertEqual(result.final_url, self.base + "/loop-redirect")
        self.assertEqual(result.bytes_read, 0)
        self.assertGreaterEqual(len(self.server.records), 2)
        self.assertTrue(all(path == "/loop-redirect" for path in self.record_paths()))

    # --- HLS 成功路径 ---

    async def test_hls_master_media_segment_success(self) -> None:
        result = await self._probe("/hls/master.m3u8")
        self.assertIsInstance(result, ProbeResult)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(result.error)
        self.assertEqual(result.content_type, "application/vnd.apple.mpegurl")
        self.assertEqual(result.final_url, self.base + "/hls/master.m3u8")
        self.assertEqual(result.bytes_read, len(MASTER_PLAYLIST) + len(MEDIA_PLAYLIST) + 2048)
        self.assertGreaterEqual(result.latency_ms, 0)
        # master / media 不带 Range；分片带 Range 且只读 2 KiB；只访问首个 variant、首个分片。
        self.assertEqual(
            self.record_paths(),
            ["/hls/master.m3u8", "/hls/media.m3u8", "/hls/seg-000.ts"],
        )
        self.assertEqual(self.record_ranges(), [None, None, "bytes=0-2047"])
        self.assertEqual(self.server.records[2]["path"], "/hls/seg-000.ts?token=abc")

    async def test_hls_media_playlist_with_query_and_relative_segment(self) -> None:
        result = await self._probe("/hls/media.m3u8?token=xyz")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content_type, "application/vnd.apple.mpegurl")
        self.assertEqual(result.final_url, self.base + "/hls/media.m3u8?token=xyz")
        self.assertEqual(result.bytes_read, len(MEDIA_PLAYLIST) + 2048)
        self.assertEqual(self.record_paths(), ["/hls/media.m3u8", "/hls/seg-000.ts"])
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])
        self.assertEqual(self.server.records[0]["path"], "/hls/media.m3u8?token=xyz")
        self.assertEqual(self.server.records[1]["path"], "/hls/seg-000.ts?token=abc")

    async def test_hls_playlist_with_crlf_and_bom(self) -> None:
        result = await self._probe("/hls/crlf-bom.m3u8")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.bytes_read, len(CRLF_BOM_MEDIA) + 2048)
        self.assertEqual(self.record_paths(), ["/hls/crlf-bom.m3u8", "/hls/seg-000.ts"])
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])

    async def test_hls_nested_master_success(self) -> None:
        result = await self._probe("/hls/nested-master.m3u8")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.final_url, self.base + "/hls/nested-master.m3u8")
        self.assertEqual(
            result.bytes_read,
            len(NESTED_MASTER) + len(NESTED_MEDIA) + len(MEDIA_PLAYLIST) + 2048,
        )
        self.assertEqual(
            self.record_paths(),
            [
                "/hls/nested-master.m3u8",
                "/hls/nested-media.m3u8",
                "/hls/media.m3u8",
                "/hls/seg-000.ts",
            ],
        )
        self.assertEqual(self.record_ranges(), [None, None, None, "bytes=0-2047"])

    async def test_hls_detected_by_content_type_and_refetched(self) -> None:
        result = await self._probe("/detect/playlist")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content_type, "application/vnd.apple.mpegurl")
        self.assertEqual(result.final_url, self.base + "/detect/playlist")
        # 首次 Range 读取 4 KiB 发现被截断 -> 不带 Range 补读完整播放列表（≤64 KiB）-> 分片 2 KiB。
        self.assertEqual(result.bytes_read, 4096 + len(DETECT_PLAYLIST) + 2048)
        self.assertEqual(
            self.record_paths(),
            ["/detect/playlist", "/detect/playlist", "/detect/seg-000.ts"],
        )
        self.assertEqual(
            self.record_ranges(),
            ["bytes=0-4095", None, "bytes=0-2047"],
        )

    async def test_hls_detected_by_body_without_extension(self) -> None:
        result = await self._probe("/detect/plain")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        # 入口响应本身（Content-Type: text/plain）作为结果信息。
        self.assertEqual(result.content_type, "text/plain")
        self.assertEqual(result.final_url, self.base + "/detect/plain")
        self.assertEqual(result.bytes_read, len(PLAIN_HLS) + len(DIRECT_SMALL_BODY))
        # 首次读取已完整拿到播放列表，无需补读。
        self.assertEqual(self.record_paths(), ["/detect/plain", "/detect/plain-seg.ts"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095", "bytes=0-2047"])

    # --- HLS 失败路径 ---

    async def test_hls_invalid_playlists_are_rejected(self) -> None:
        cases = [
            ("/hls/invalid.m3u8", "返回内容不是有效的 m3u8 播放列表（缺少 #EXTM3U 标记）"),
            ("/hls/empty.m3u8", "m3u8 播放列表内容为空"),
            ("/hls/no-segments.m3u8", "m3u8 播放列表中没有可用的分片"),
            ("/hls/master-no-variant.m3u8", "m3u8 master 播放列表中没有可用的子播放列表"),
            (
                "/hls/html.m3u8",
                "返回内容为 HTML 页面，不是有效的 m3u8 播放列表（可能已失效或需要鉴权）",
            ),
        ]
        for path, expected_error in cases:
            with self.subTest(path=path):
                self.server.reset()
                result = await self._probe(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "invalid")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.error, expected_error)
                self.assertEqual(result.final_url, self.base + path)
                self.assertEqual(self.record_paths(), [path])
                self.assertEqual(self.record_ranges(), [None])

    async def test_hls_unsupported_segment_scheme_is_rejected(self) -> None:
        result = await self._probe("/hls/rtmp/media.m3u8")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "unsupported")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            result.error,
            "m3u8 播放列表中的分片地址不是有效的 http/https 链接（rtmp://example.com/live/1）",
        )
        self.assertEqual(result.final_url, self.base + "/hls/rtmp/media.m3u8")
        self.assertEqual(result.bytes_read, len(RTMP_MEDIA))
        # 不会真的去请求 rtmp 地址。
        self.assertEqual(self.record_paths(), ["/hls/rtmp/media.m3u8"])
        self.assertEqual(self.record_ranges(), [None])

    async def test_hls_playlist_loop_is_rejected(self) -> None:
        result = await self._probe("/hls/loop.m3u8")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "invalid")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.error, "m3u8 播放列表存在循环引用")
        self.assertEqual(result.final_url, self.base + "/hls/loop.m3u8")
        self.assertEqual(result.bytes_read, len(LOOP_MASTER))
        # 发现 variant 指向自身后不再重复请求。
        self.assertEqual(self.record_paths(), ["/hls/loop.m3u8"])

    async def test_hls_playlist_read_is_capped(self) -> None:
        started = time.monotonic()
        result = await self._probe("/hls/huge-playlist.m3u8", timeout=5.0)
        elapsed = time.monotonic() - started
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.content_type, "application/vnd.apple.mpegurl")
        self.assertEqual(result.final_url, self.base + "/hls/huge-playlist.m3u8")
        # 播放列表最多读取 64 KiB，分片再读 2 KiB；4 MiB 的播放列表不会被整份下载。
        self.assertEqual(result.bytes_read, 64 * 1024 + 2048)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(
            self.record_paths(),
            ["/hls/huge-playlist.m3u8", "/hls/seg-000.ts"],
        )
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])
        self.assertTrue(self.server.wait_idle(timeout=3.0))
        playlist_record = self.server.records[0]
        self.assertLess(playlist_record["bytes_sent"], 1024 * 1024)
        self.assertLess(playlist_record["bytes_sent"], len(HUGE_PLAYLIST_BODY) // 2)

    async def test_hls_missing_segment_is_reported(self) -> None:
        result = await self._probe("/hls/seg-404/media.m3u8")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "http_error")
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.error, "请求分片失败：HTTP 404（地址不存在或已失效）")
        self.assertEqual(result.content_type, "text/plain")
        self.assertEqual(result.final_url, self.base + "/hls/seg-404/missing.ts")
        self.assertEqual(result.bytes_read, len(SEG_404_MEDIA))
        self.assertEqual(
            self.record_paths(),
            ["/hls/seg-404/media.m3u8", "/hls/seg-404/missing.ts"],
        )
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])

    async def test_hls_html_segment_is_rejected(self) -> None:
        result = await self._probe("/hls/seg-html/media.m3u8")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "invalid")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            result.error,
            "m3u8 分片返回的是 HTML 页面，不是有效的直播流（可能已失效或需要鉴权）",
        )
        self.assertEqual(result.content_type, "text/html")
        self.assertEqual(result.final_url, self.base + "/hls/seg-html/seg-html.ts")
        self.assertEqual(result.bytes_read, len(SEG_HTML_MEDIA) + len(HTML_ERROR_PAGE))
        self.assertEqual(
            self.record_paths(),
            ["/hls/seg-html/media.m3u8", "/hls/seg-html/seg-html.ts"],
        )
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])

    async def test_hls_missing_variant_is_reported(self) -> None:
        result = await self._probe("/hls/bad-variant/master.m3u8")
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "http_error")
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.error, "请求子播放列表失败：HTTP 404（地址不存在或已失效）")
        self.assertEqual(result.content_type, "text/plain")
        self.assertEqual(result.final_url, self.base + "/hls/bad-variant/missing-variant.m3u8")
        self.assertEqual(result.bytes_read, len(BAD_VARIANT_MASTER))
        self.assertEqual(
            self.record_paths(),
            ["/hls/bad-variant/master.m3u8", "/hls/bad-variant/missing-variant.m3u8"],
        )
        self.assertEqual(self.record_ranges(), [None, None])

    async def test_hls_large_segment_is_not_downloaded(self) -> None:
        result = await self._probe("/hls/large-seg/media.m3u8")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "hls")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.bytes_read, len(LARGE_SEG_MEDIA) + 2048)
        self.assertEqual(
            self.record_paths(),
            ["/hls/large-seg/media.m3u8", "/hls/large-seg/big.ts"],
        )
        self.assertEqual(self.record_ranges(), [None, "bytes=0-2047"])
        self.assertTrue(self.server.wait_idle(timeout=3.0))
        big_segment = self.server.records[1]
        self.assertLess(big_segment["bytes_sent"], 512 * 1024)
        self.assertLess(big_segment["bytes_sent"], LARGE_SEGMENT_SIZE // 4)

    # --- Range 416 回退 ---

    async def test_range_416_falls_back_without_range(self) -> None:
        result = await self._probe("/range-rejected")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.bytes_read, len(DIRECT_SMALL_BODY))
        self.assertEqual(result.content_type, "video/mp2t")
        self.assertEqual(result.final_url, self.base + "/range-rejected")
        self.assertEqual(self.record_paths(), ["/range-rejected", "/range-rejected"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095", None])

    # --- 超时与网络错误 ---

    async def test_timeout_returns_timeout_failure(self) -> None:
        started = time.monotonic()
        result = await self._probe("/slow", timeout=0.25)
        elapsed = time.monotonic() - started
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIsNotNone(result.error)
        self.assertIn("超时", result.error or "")
        self.assertIsNone(result.status_code)
        self.assertIsNone(result.final_url)
        self.assertIsNone(result.content_type)
        self.assertEqual(result.bytes_read, 0)
        self.assertLess(elapsed, 1.5)
        self.assertLess(result.latency_ms, 1500)
        # 超时不重试。
        self.assertEqual(self.record_paths(), ["/slow"])

    async def test_trickling_response_does_not_hang(self) -> None:
        started = time.monotonic()
        result = await self._probe("/trickle", timeout=0.3)
        elapsed = time.monotonic() - started
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "timeout")
        self.assertIn("超时", result.error or "")
        self.assertIsNone(result.status_code)
        self.assertLess(elapsed, 1.5)
        # 总时限封顶：不应读完 20 字节（正常读完需要约 0.8 秒）。
        self.assertGreaterEqual(result.bytes_read, 0)
        self.assertLess(result.bytes_read, 20)
        self.assertTrue(self.server.wait_idle(timeout=3.0))

    async def test_transient_network_error_is_retried_once(self) -> None:
        result = await self._probe("/flaky-stream", timeout=2.0)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.kind, "direct")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.error, None)
        self.assertEqual(result.content_type, "video/mp2t")
        self.assertEqual(result.final_url, self.base + "/flaky-stream")
        self.assertEqual(result.bytes_read, len(DIRECT_SMALL_BODY))
        # 第一次服务器直接断开，重试一次后成功。
        self.assertEqual(self.record_paths(), ["/flaky-stream", "/flaky-stream"])
        self.assertEqual(self.record_ranges(), ["bytes=0-4095", "bytes=0-4095"])
        self.assertEqual(self.server.counts["/flaky-stream"], 2)

    async def test_persistent_network_error_is_reported(self) -> None:
        started = time.monotonic()
        result = await self._probe("/always-reset", timeout=2.0)
        elapsed = time.monotonic() - started
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "network")
        self.assertEqual(result.error, "服务器意外断开连接或返回了无法解析的响应")
        self.assertIsNone(result.status_code)
        self.assertIsNone(result.final_url)
        self.assertIsNone(result.content_type)
        self.assertEqual(result.bytes_read, 0)
        self.assertLess(elapsed, 1.5)
        # 瞬时网络错误只重试一次，总共两次请求。
        self.assertEqual(self.record_paths(), ["/always-reset", "/always-reset"])

    async def test_connect_error_is_retried_and_classified(self) -> None:
        attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            raise httpx.ConnectError("connection refused", request=request)

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            result = await probe_live_url(
                "http://example.invalid/live.ts",
                timeout=2.0,
                client=client,
            )
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, "network")
        self.assertEqual(result.error, "网络连接失败（连接被拒绝、域名无法解析或网络不可达）")
        self.assertIsNone(result.status_code)
        self.assertEqual(result.bytes_read, 0)
        self.assertEqual(attempts, 2)

    # --- 输入校验 ---

    async def test_non_http_and_malformed_urls_are_rejected(self) -> None:
        cases = [
            ("", "invalid", "链接为空"),
            ("   ", "invalid", "链接为空"),
            ("ftp://example.com/live.m3u8", "unsupported", "ftp"),
            ("rtmp://example.com/live", "unsupported", "rtmp"),
            ("not a url", "unsupported", "HTTP、HTTPS 和 RTSP"),
            ("http://", "invalid", "缺少主机名"),
            ("http://example.com:not-a-port/live", "invalid", "端口"),
        ]
        for raw, expected_kind, fragment in cases:
            with self.subTest(url=raw):
                result = await probe_live_url(raw, timeout=1.0, client=self.client)
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, expected_kind)
                self.assertIsNotNone(result.error)
                self.assertIn(fragment, result.error or "")
                self.assertIsNone(result.status_code)
                self.assertIsNone(result.final_url)
                self.assertIsNone(result.content_type)
                self.assertEqual(result.bytes_read, 0)
                self.assertGreaterEqual(result.latency_ms, 0)
        # 非 http/https 链接不应发起任何请求。
        self.assertEqual(self.server.records, [])

    async def test_invalid_timeout_is_rejected(self) -> None:
        for timeout in (0, -1, float("inf"), float("nan"), "abc", None):
            with self.subTest(timeout=timeout):
                result = await probe_live_url(
                    self.base + "/stream",
                    timeout=timeout,  # type: ignore[arg-type]
                    client=self.client,
                )
                self.assertFalse(result.ok)
                self.assertEqual(result.kind, "invalid")
                self.assertIn("超时", result.error or "")
                self.assertIsNone(result.status_code)
                self.assertEqual(result.bytes_read, 0)
        self.assertEqual(self.server.records, [])

    # --- client 生命周期 ---

    async def test_provided_client_is_not_closed_and_redirects_are_followed(self) -> None:
        client = httpx.AsyncClient(trust_env=False, follow_redirects=False)
        try:
            result = await probe_live_url(
                self.base + "/redirect",
                timeout=2.0,
                client=client,
            )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.final_url, self.base + "/stream")
            self.assertFalse(client.is_closed)
        finally:
            await client.aclose()
        self.assertTrue(client.is_closed)

    async def test_default_client_is_created_and_closed(self) -> None:
        created: list[httpx.AsyncClient] = []
        real_client = httpx.AsyncClient

        class TrackingClient(real_client):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                created.append(self)

        with mock.patch.object(live_probe.httpx, "AsyncClient", TrackingClient):
            result = await probe_live_url(self.base + "/stream", timeout=3.0)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].is_closed)


if __name__ == "__main__":
    unittest.main()
