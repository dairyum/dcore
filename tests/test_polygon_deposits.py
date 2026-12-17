import asyncio
import copy
import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cogs.deposit_handlers.polygon import (
    NATIVE_TRANSFER_TOPIC,
    ERC20_TRANSFER_TOPIC,
    PolygonDeposit,
)

USER = "42"
ADDRESS = "0x" + "a" * 40


def _get(doc, path):
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _set(doc, path, value):
    parts = path.split(".")
    cur = doc
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


class Wallets:
    def __init__(self, doc=None):
        self.doc = copy.deepcopy(doc) if doc is not None else {
            "_id": "wid", "user_id": USER, "MATIC": 0.0
        }

    def find_one(self, query):
        if self.doc is None:
            return None
        for key, expected in query.items():
            if key in ("user_id", "_id"):
                if self.doc.get(key) != expected:
                    return None
            elif isinstance(expected, dict) and "$exists" in expected:
                if (_get(self.doc, key) is not None) != expected["$exists"]:
                    return None
            elif _get(self.doc, key) != expected:
                return None
        return copy.deepcopy(self.doc)

    def update_one(self, query, update):
        for key, expected in query.items():
            if key in ("user_id", "_id"):
                if self.doc.get(key) != expected:
                    return SimpleNamespace(modified_count=0)
            elif isinstance(expected, dict) and "$exists" in expected:
                if (_get(self.doc, key) is not None) != expected["$exists"]:
                    return SimpleNamespace(modified_count=0)
        for path, value in update.get("$set", {}).items():
            _set(self.doc, path, value)
        for symbol, value in update.get("$inc", {}).items():
            self.doc[symbol] = self.doc.get(symbol, 0) + value
        return SimpleNamespace(modified_count=1)


class FakeEth:
    def __init__(self, logs, block_number):
        self.block_number = block_number
        self._logs = logs
        self.calls = []

    def get_logs(self, params):
        self.calls.append(params)
        return self._logs


class FakeW3:
    def __init__(self, logs, block_number=200):
        self.eth = FakeEth(logs, block_number)


class RangeLimitedEth(FakeEth):
    """Mimics Alchemy's free tier: rejects eth_getLogs ranges over `limit`."""
    def __init__(self, logs, block_number, limit=10):
        super().__init__(logs, block_number)
        self.limit = limit

    def get_logs(self, params):
        self.calls.append(params)
        frm, to = params["fromBlock"], params["toBlock"]
        if isinstance(frm, str):
            frm = int(frm, 16)
        if isinstance(to, str):
            to = int(to, 16)
        if to - frm + 1 > self.limit:
            raise Exception("Under the Free tier plan, up to a 10 block range")
        return self._logs


def native_log(value_wei, tx="0x" + "ab" * 32, log_index="0x1"):
    return {
        "data": "0x" + format(value_wei, "064x"),
        "transactionHash": tx,
        "logIndex": log_index,
        "topics": [NATIVE_TRANSFER_TOPIC],
    }


class PolygonTests(unittest.IsolatedAsyncioTestCase):
    def make_handler(self, logs, wallets=None, block_number=200):
        wallets = wallets or Wallets()
        handler = PolygonDeposit(SimpleNamespace(), wallets, Mock())
        handler.w3 = FakeW3(logs, block_number)
        handler.notify_user = AsyncMock()
        handler.log_deposit = AsyncMock()
        return handler, wallets

    async def scan(self, handler, token=None, confirmed_block=200, backfill_from=1, **kwargs):
        loop = asyncio.get_running_loop()
        token = token or {"symbol": "MATIC", "precision": 18}
        with patch.dict(os.environ, {"POLYGON_DEPOSIT_START_BLOCK": str(backfill_from)}):
            return await handler._scan_asset(loop, USER, ADDRESS, token, confirmed_block,
                                             wallet_id="wid", **kwargs)

    async def test_native_deposit_credited_exactly_once(self):
        handler, wallets = self.make_handler([native_log(10**18)])
        await self.scan(handler)
        # Same log seen again on a later pass must not credit twice.
        await self.scan(handler, confirmed_block=201)
        self.assertEqual(wallets.doc["MATIC"], 1.0)
        handler.notify_user.assert_awaited_once()

    async def test_deposit_still_credited_after_sweep_emptied_balance(self):
        # Regression for the reported bug: the transfer happened, the sweeper
        # later moved the funds out (on-chain balance is 0), but the deposit
        # must still be credited because detection is log-based.
        handler, wallets = self.make_handler([native_log(5 * 10**18)])
        self.assertEqual(wallets.doc["MATIC"], 0.0)
        await self.scan(handler)
        self.assertEqual(wallets.doc["MATIC"], 5.0)

    async def test_multiple_deposits_sum(self):
        logs = [native_log(5 * 10**18, tx="0x" + "11" * 32),
                native_log(10**18, tx="0x" + "22" * 32)]
        handler, wallets = self.make_handler(logs)
        await self.scan(handler)
        self.assertEqual(wallets.doc["MATIC"], 6.0)

    async def test_erc20_deposit_uses_token_decimals(self):
        token = {"symbol": "USDC", "precision": 6, "contract": "0x" + "b" * 40}
        handler, wallets = self.make_handler([native_log(100 * 10**6)])
        await self.scan(handler, token=token)
        self.assertEqual(wallets.doc["USDC"], 100.0)

    async def test_cursor_advances_to_confirmed_block(self):
        handler, wallets = self.make_handler([])
        await self.scan(handler, confirmed_block=150)
        cursor = wallets.doc["polygon_deposit_cursors"][ADDRESS.lower()]["native"]
        self.assertEqual(cursor, 150)

    async def test_first_run_does_not_backfill_history(self):
        handler, wallets = self.make_handler([native_log(10**18)])
        loop = asyncio.get_running_loop()
        os.environ.pop("POLYGON_DEPOSIT_START_BLOCK", None)
        await handler._scan_asset(loop, USER, ADDRESS,
                                  {"symbol": "MATIC", "precision": 18}, confirmed_block=200,
                                  wallet_id="wid")
        self.assertEqual(wallets.doc["MATIC"], 0.0)
        self.assertEqual(handler.w3.eth.calls, [])

    async def test_start_block_env_enables_backfill(self):
        handler, wallets = self.make_handler([native_log(10**18)])
        loop = asyncio.get_running_loop()
        with patch.dict(os.environ, {"POLYGON_DEPOSIT_START_BLOCK": "101"}):
            await handler._scan_asset(loop, USER, ADDRESS,
                                      {"symbol": "MATIC", "precision": 18}, confirmed_block=200,
                                      wallet_id="wid")
        self.assertEqual(wallets.doc["MATIC"], 1.0)
        self.assertEqual(handler.w3.eth.calls[0]["fromBlock"], 101)
        self.assertEqual(handler.w3.eth.calls[0]["toBlock"], 200)

    async def test_check_deposits_scans_up_to_confirmed_block(self):
        handler, wallets = self.make_handler([], wallets=Wallets(), block_number=200)
        handler.bot = SimpleNamespace(is_ready=lambda: True, tokens=[])
        handler.wallets.find = Mock(return_value=[{"_id": "wid", "user_id": USER, "address": ADDRESS}])
        with patch.dict(os.environ, {"POLYGON_DEPOSIT_START_BLOCK": "1"}), patch(
            "cogs.deposit_handlers.polygon.get_main_wallet_address", return_value=""
        ), patch("cogs.deposit_handlers.polygon.asyncio.sleep", new=AsyncMock()):
            await handler.check_deposits()
        self.assertEqual(handler.w3.eth.calls[0]["toBlock"], 73)
        # Native is detected via the 0x1010 pseudo-log filtered to the recipient.
        topics = handler.w3.eth.calls[0]["topics"]
        self.assertEqual(topics[0], NATIVE_TRANSFER_TOPIC)
        self.assertEqual(topics[3], "0x" + ADDRESS[2:].lower().rjust(64, "0"))

    async def test_provider_range_cap_falls_back_to_chunks(self):
        handler, wallets = self.make_handler([])
        handler.w3 = FakeW3([native_log(10**18)], 200)
        handler.w3.eth = RangeLimitedEth([native_log(10**18)], 200, limit=10)
        await self.scan(handler)  # backfill 1..200, wider than the provider cap
        self.assertEqual(wallets.doc["MATIC"], 1.0)
        self.assertEqual(handler._log_chunk, 10)
        # No successful request may exceed the provider limit.
        for call in handler.w3.eth.calls[1:]:
            self.assertLessEqual(call["toBlock"] - call["fromBlock"] + 1, 10)

    async def test_polygon_sweep_uses_post_credit_path(self):
        from tools.sweeper import Sweeper
        sweeper = Sweeper.__new__(Sweeper)
        sweeper._sweep_polygon = AsyncMock(return_value=0)
        self.assertEqual(await sweeper.sweep_all("polygon"), 0)
        sweeper._sweep_polygon.assert_awaited_once()

    async def test_router_runs_detection_before_sweep(self):
        import ast
        from pathlib import Path
        source = Path(__file__).resolve().parents[1] / "cogs" / "deposit.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        callback = next(node for node in ast.walk(tree)
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == "check_all_deposits")
        callback.decorator_list = []
        namespace = {"asyncio": asyncio, "log": logging.getLogger("deposit")}
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(source), "exec"), namespace)
        order = []
        detector = SimpleNamespace(check_deposits=AsyncMock(side_effect=lambda **kw: order.append("credit")))
        sweeper = SimpleNamespace(sweep_all=AsyncMock(side_effect=lambda network: order.append("sweep")))
        router = SimpleNamespace(
            bot=SimpleNamespace(is_ready=lambda: True, tokens=[{"blockchain": "polygon"}]),
            handlers={"polygon": detector},
            sweeper=sweeper,
            wallets=SimpleNamespace(find=lambda q: []),
            DEPOSIT_CHAINS=[("polygon", "polygon", {"polygon"})],
            EVM_CHAINS={"polygon"},
        )
        await namespace["check_all_deposits"](router)
        self.assertEqual(order, ["credit", "sweep"])

        # Si la deteccion falla, no se hace sweep y el loop NO se cae (sigue vivo).
        detector.check_deposits.side_effect = RuntimeError("credit failed")
        sweeper.sweep_all.reset_mock()
        await namespace["check_all_deposits"](router)
        sweeper.sweep_all.assert_not_awaited()

    async def test_router_skips_chains_without_tokens(self):
        import ast
        from pathlib import Path
        source = Path(__file__).resolve().parents[1] / "cogs" / "deposit.py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        callback = next(node for node in ast.walk(tree)
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == "check_all_deposits")
        callback.decorator_list = []
        namespace = {"asyncio": asyncio, "log": logging.getLogger("deposit")}
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(source), "exec"), namespace)
        # Solo polygon tiene token: bnb (sin token) no debe ejecutarse.
        poly = SimpleNamespace(check_deposits=AsyncMock(return_value=None))
        bnb = SimpleNamespace(check_deposits=AsyncMock(return_value=None))
        sweeper = SimpleNamespace(sweep_all=AsyncMock(return_value=0))
        router = SimpleNamespace(
            bot=SimpleNamespace(is_ready=lambda: True, tokens=[{"blockchain": "polygon"}]),
            handlers={"polygon": poly, "bnb": bnb},
            sweeper=sweeper,
            wallets=SimpleNamespace(find=lambda q: []),
            DEPOSIT_CHAINS=[("bnb", "bnb", {"bnb"}), ("polygon", "polygon", {"polygon"})],
            EVM_CHAINS={"bnb", "polygon"},
        )
        await namespace["check_all_deposits"](router)
        bnb.check_deposits.assert_not_awaited()
        poly.check_deposits.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
