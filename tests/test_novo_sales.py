import unittest
from unittest.mock import AsyncMock

from cogs.tokensales import TokenSales, novo_pool


class NovoSalesTests(unittest.IsolatedAsyncioTestCase):
    def test_alcor_router_ids(self):
        pool = {"tokenA": {"id": "wax-eosio.token", "symbol": "WAX"},
                "tokenB": {"id": "novo-tokens.novo", "symbol": "NOVO"}}
        data = {"swaps": [{"route": [982]}], "pools": {"982": pool}}
        self.assertEqual(novo_pool(data), (982, False))
        pool["tokenA"], pool["tokenB"] = pool["tokenB"], pool["tokenA"]
        self.assertEqual(novo_pool(data), (982, True))
        for token in [{"symbol": "NOVO"}, {"symbol": "NOVO", "id": "novo-other.token"},
                      {"symbol": "NOVO", "id": "novo-tokens.novo", "contract": "other.token"}]:
            pool["tokenA"] = token
            with self.assertRaises(ValueError):
                novo_pool(data)
        for invalid in [{}, {"swaps": []}, {"swaps": [{"route": [982]}], "pools": {}}]:
            with self.assertRaises(ValueError):
                novo_pool(invalid)

    def route(self, first=True, contract="tokens.novo", symbol="NOVO"):
        novo = {"symbol": symbol, "contract": contract}
        wax = {"symbol": "WAX", "contract": "eosio.token"}
        return {"swaps": [{"route": [42]}], "pools": {"42": {
            "tokenA": novo if first else wax, "tokenB": wax if first else novo}}}

    def test_wrong_contract_and_legacy_pool_rejected(self):
        for contract, symbol in [("tempestgame1", "DTEM"), ("other.token", "NOVO")]:
            with self.assertRaises(ValueError):
                novo_pool(self.route(contract=contract, symbol=symbol))

    async def test_both_orders(self):
        sales = object.__new__(TokenSales)
        sales.get_wax_price = AsyncMock(return_value=0.25)
        sales.log_error = AsyncMock()
        for first in (True, False):
            pool = novo_pool(self.route(first))
            self.assertEqual(pool, (42, first))
            for direction in (1, -1):
                a, b = (-50, 2) if first else (2, -50)
                swap = {"tokenA": a * direction, "tokenB": b * direction}
                embed = await TokenSales.create_sale_embed(sales, swap, *pool)
                self.assertIn("NOVO BUY" if direction == 1 else "NOVO SELL", embed.title)
                self.assertIn("0.010000 USD", embed.fields[3].value)
