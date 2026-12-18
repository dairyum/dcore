import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from cogs.tokensales import TokenSales
from tools.provider_access import ProviderUnavailable
from tools.runtime_metrics import RuntimeMetrics
from tools.wax_reads import AtomicMirrors, alcor_read


class Session:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    @asynccontextmanager
    async def get(self, url, **kwargs):
        self.calls.append(url)
        value = next(self.responses)
        if isinstance(value, BaseException):
            raise value
        status, body = value
        yield SimpleNamespace(status=status, headers={}, json=AsyncMock(return_value=body))


class ReadTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.metrics = RuntimeMetrics()
        for name in ("tools.wax_reads.runtime_metrics", "tools.provider_access.runtime_metrics"):
            self.enterContext(patch(name, self.metrics))
        self.sleep = self.enterContext(patch("tools.wax_reads.asyncio.sleep", new_callable=AsyncMock))

    async def test_prefer_working_mirror_after_timeout(self):
        ok = (200, {"success": True, "data": []})
        session = Session(asyncio.TimeoutError(), ok, ok)
        mirrors = AtomicMirrors()
        roots = ["https://a.test", "https://b.test"]
        for _ in range(2):
            self.assertEqual(await mirrors.read(session, roots, "/assets"), ok[1])
        self.assertEqual(session.calls, [roots[0]+"/assets", roots[1]+"/assets", roots[1]+"/assets"])
        self.assertEqual(self.metrics.counts["attempt.a.test"], [1, 1])
        self.assertEqual(self.metrics.counts["service.atomicassets"], [2, 0])

    async def test_failed_mirrors_are_not_empty_inventory(self):
        with self.assertRaises(ProviderUnavailable):
            await AtomicMirrors().read(Session((503, {}), (404, {})), ["https://a.test", "https://b.test"], "/assets")
        self.assertEqual(self.metrics.counts["service.atomicassets"], [1, 1])

    async def test_alcor_recovers(self):
        session = Session(asyncio.TimeoutError(), (200, [{"pool": 982}]))
        self.assertEqual(await alcor_read(session, "https://sales.test/swaps"), [{"pool": 982}])
        self.sleep.assert_awaited_once()
        self.assertEqual(self.metrics.counts["service.alcor.swaps"], [1, 0])

    async def test_rate_limit_is_respected(self):
        session = Session((429, {}))
        for _ in range(2):
            with self.assertRaises(ProviderUnavailable):
                await alcor_read(session, "https://sales.test/swaps")
        self.assertEqual(len(session.calls), 1)
        self.sleep.assert_not_awaited()

    async def test_retry_budget(self):
        session = Session((503, {}), (503, {}))
        with self.assertRaises(ProviderUnavailable):
            await alcor_read(session, "https://sales.test/swaps")
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(self.metrics.counts["service.alcor.swaps"], [1, 1])

    async def test_only_recently_validated_pool_is_reused(self):
        sales = object.__new__(TokenSales)
        sales.pool = (982, False)
        sales.pool_expiry = asyncio.get_running_loop().time() - 10
        with patch("cogs.tokensales.alcor_read", side_effect=asyncio.TimeoutError):
            self.assertEqual(await sales.sales_pool(None), (982, False))
            sales.pool_expiry -= 3600
            with self.assertRaises(asyncio.TimeoutError):
                await sales.sales_pool(None)

    async def test_price_unavailable_is_not_zero(self):
        sales = object.__new__(TokenSales)
        sales.get_wax_price = AsyncMock(return_value=None)
        embed = await sales.create_sale_embed({"tokenA": 2, "tokenB": -1}, 982, False)
        self.assertIn("NOVO BUY", embed.title)
        self.assertNotIn("USD", str(embed.to_dict()))
