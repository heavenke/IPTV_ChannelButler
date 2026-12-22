from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit


class HostConcurrencyLimiter:
    """Limit total probes and probes per origin host.

    Some IPTV gateways accept only a few simultaneous connections and answer
    extra requests with HTTP 503. Limiting per host keeps a large import from
    falsely marking healthy lines as dead, while still allowing different
    providers to be probed concurrently.
    """

    def __init__(self, *, per_host: int, global_limit: int) -> None:
        self._per_host = per_host
        self._global = asyncio.Semaphore(global_limit)
        self._hosts: dict[str, asyncio.Semaphore] = {}

    @staticmethod
    def _host_key(url: str) -> str:
        try:
            return urlsplit(url).netloc.lower() or "__invalid__"
        except ValueError:
            return "__invalid__"

    @asynccontextmanager
    async def slot(self, url: str) -> AsyncIterator[None]:
        host = self._host_key(url)
        host_semaphore = self._hosts.get(host)
        if host_semaphore is None:
            host_semaphore = asyncio.Semaphore(self._per_host)
            self._hosts[host] = host_semaphore
        await host_semaphore.acquire()
        try:
            await self._global.acquire()
            try:
                yield
            finally:
                self._global.release()
        finally:
            host_semaphore.release()
