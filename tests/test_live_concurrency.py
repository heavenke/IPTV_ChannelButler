from __future__ import annotations

import asyncio
import unittest

from app.services.live_concurrency import HostConcurrencyLimiter


class HostConcurrencyLimiterTests(unittest.IsolatedAsyncioTestCase):
    async def test_limits_concurrency_per_host(self) -> None:
        limiter = HostConcurrencyLimiter(per_host=2, global_limit=10)
        active = 0
        peak = 0

        async def worker() -> None:
            nonlocal active, peak
            async with limiter.slot("http://gateway.example.test:32051/udp/1"):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(*(worker() for _ in range(8)))
        self.assertEqual(peak, 2)

    async def test_different_hosts_are_not_blocked_by_each_other(self) -> None:
        limiter = HostConcurrencyLimiter(per_host=1, global_limit=4)
        active = 0
        peak = 0

        async def worker(url: str) -> None:
            nonlocal active, peak
            async with limiter.slot(url):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.05)
                active -= 1

        await asyncio.gather(
            worker("http://one.example.test/live.ts"),
            worker("http://two.example.test/live.ts"),
            worker("http://three.example.test/live.ts"),
        )
        self.assertGreaterEqual(peak, 2)

    async def test_global_limit_is_respected(self) -> None:
        limiter = HostConcurrencyLimiter(per_host=5, global_limit=2)
        active = 0
        peak = 0

        async def worker(host: str) -> None:
            nonlocal active, peak
            async with limiter.slot(f"http://{host}.example.test/live.ts"):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(*(worker(f"h{i}") for i in range(6)))
        self.assertLessEqual(peak, 2)


if __name__ == "__main__":
    unittest.main()
