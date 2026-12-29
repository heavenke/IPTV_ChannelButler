from __future__ import annotations

import re
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app.services import live_preview
from app.services.live_probe import probe_live_url


class LivePreviewTests(unittest.IsolatedAsyncioTestCase):
    def mock_origin(self, handler) -> list[httpx.Request]:
        received: list[httpx.Request] = []
        client_class = httpx.AsyncClient

        def record(request: httpx.Request) -> httpx.Response:
            received.append(request)
            return handler(request)

        transport = httpx.MockTransport(record)
        mock = patch.object(live_preview.httpx, "AsyncClient", side_effect=(
            lambda **kwargs: client_class(transport=transport, **kwargs)
        ))
        mock.start()
        self.addCleanup(mock.stop)
        return received

    async def test_transport_stream_detected_without_video_content_type(self) -> None:
        packet = b"\x47" + bytes(187)
        data = packet * 10
        requests = self.mock_origin(lambda _: httpx.Response(200, content=data))
        url = "http://stream.example/live"

        self.assertEqual(await live_preview.inspect_preview(url), "mpegts")
        response = await live_preview.preview_media(url, 1, 1, None, None)
        self.assertEqual(response.headers["content-type"], "video/mp2t")
        self.assertEqual(b"".join([chunk async for chunk in response.body_iterator]), data)
        self.assertEqual(len(requests), 2)

    async def test_rtsp_relay_uses_one_preview_connection_and_probes_without_range(self) -> None:
        data = (b"\x47" + bytes(187)) * 10
        url = "http://gateway.example/rtsp/iptv.example:554/live?accountinfo=demo%2Ftoken&r2h-token=fixture"
        requests = self.mock_origin(lambda request: httpx.Response(
            400 if "range" in request.headers else 200, content=data,
        ))
        self.assertEqual(await live_preview.inspect_preview(url), "mpegts")
        self.assertEqual(requests, [])

        response = await live_preview.preview_media(url, 1, 1, None, "bytes=0-")
        self.assertEqual(response.headers["content-type"], "video/mp2t")
        self.assertEqual(b"".join([chunk async for chunk in response.body_iterator]), data)
        self.assertEqual(len(requests), 1)
        self.assertEqual(str(requests[0].url), url)

        probe = await probe_live_url(url)
        self.assertTrue(probe.ok)
        self.assertEqual(probe.kind, "direct")
        self.assertEqual(len(requests), 2)
        self.assertTrue(all("range" not in request.headers for request in requests))

    async def test_hls_rewrites_nested_playlist_and_limits_asset_access(self) -> None:
        root = "http://stream.example/master.m3u8"
        master = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100000\nsd/media.m3u8\n'
        media = '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:6,\npart.m4s?q=1\n'
        stored = {
            "/master.m3u8": ("application/x-mpegurl", master.encode()),
            "/sd/media.m3u8": ("application/x-mpegurl", media.encode()),
            "/sd/part.m4s": ("video/mp4", b"\x00\x00\x00\x08styp"),
        }

        def origin(request: httpx.Request) -> httpx.Response:
            mime, data = stored[request.url.path]
            return httpx.Response(200, headers={"Content-Type": mime}, content=data)

        requests = self.mock_origin(origin)
        response = await live_preview.preview_media(root, 1, 7, None, None)
        child_token, = re.findall(rb"/asset/([\w-]+)", response.body)
        child = await live_preview.preview_media(root, 1, 7, child_token.decode(), None)
        self.assertNotIn(b"stream.example", child.body)
        init_token, segment_token = re.findall(rb"/asset/([\w-]+)", child.body)
        self.assertNotEqual(init_token, segment_token)

        with self.assertRaises(HTTPException) as failure:
            await live_preview.preview_media(root, 2, 7, segment_token.decode(), None)
        self.assertEqual(failure.exception.status_code, 404)
        self.assertEqual(len(requests), 2)

        segment = await live_preview.preview_media(root, 1, 7, segment_token.decode(), None)
        self.assertEqual(await anext(segment.body_iterator), b"\x00\x00\x00\x08styp")
        await segment.body_iterator.aclose()
        self.assertEqual(requests[-1].url.query, b"q=1")

    async def test_range_returns_partial_media(self) -> None:
        requests = self.mock_origin(lambda _: httpx.Response(
            206, content=b"12", headers={"Content-Range": "bytes 0-1/20", "Content-Type": "video/mp4"},
        ))
        response = await live_preview.preview_media("https://stream.example/video.mp4", 1, 1, None, "bytes=0-1")
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["content-range"], "bytes 0-1/20")
        self.assertEqual(requests[0].headers["range"], "bytes=0-1")
        self.assertEqual(b"".join([chunk async for chunk in response.body_iterator]), b"12")

    async def test_relay_does_not_follow_redirects_to_private_origins(self) -> None:
        requests = self.mock_origin(lambda _: httpx.Response(
            302, headers={"Location": "http://127.0.0.1/media.m3u8"},
        ))
        with self.assertRaises(HTTPException) as failure:
            await live_preview.inspect_preview("http://stream.example/entry")
        self.assertEqual(failure.exception.status_code, 502)
        self.assertEqual(len(requests), 1)

    async def test_public_cdn_uses_checked_ip_and_preserves_host(self) -> None:
        root = "http://stream.example/master.m3u8"

        def origin(request: httpx.Request) -> httpx.Response:
            if request.url.host == "stream.example":
                return httpx.Response(200, text="#EXTM3U\n#EXTINF:6,\nhttps://cdn.example/segment.ts\n")
            return httpx.Response(200, headers={"Content-Type": "video/mp2t"}, content=b"\x47" * 1024)

        requests = self.mock_origin(origin)
        self.addCleanup(live_preview._resources.clear)
        self.addCleanup(live_preview._resource_tokens.clear)
        with patch.object(live_preview, "_public_addresses", AsyncMock(return_value=["93.184.216.34"])):
            playlist = await live_preview.preview_media(root, 1, 5, None, None)
            token, = re.findall(rb"/asset/([\w-]+)", playlist.body)
            segment = await live_preview.preview_media(root, 1, 5, token.decode(), None)
            await anext(segment.body_iterator)
            await segment.body_iterator.aclose()
        self.assertEqual(requests[-1].url.host, "93.184.216.34")
        self.assertEqual(requests[-1].headers["host"], "cdn.example")
        self.assertEqual(requests[-1].extensions["sni_hostname"], "cdn.example")
