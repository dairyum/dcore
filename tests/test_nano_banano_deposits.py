"""Isolated deposit regressions: no SDK RPC, Mongo, dotenv or package side effects."""
import asyncio
import copy
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def isolated_modules():
    stubs = {
        "dotenv": types.SimpleNamespace(load_dotenv=Mock()),
        "tools.crypto_utils": types.SimpleNamespace(
            encrypt_private_key=Mock(), decrypt_if_needed=Mock(), is_encrypted=Mock()),
        "deposit_test": types.ModuleType("deposit_test"),
    }
    for sdk in ("nanohakase", "bananopie"):
        util = types.ModuleType(sdk + ".util")
        util.raw_to_whole = lambda raw, precision=10: raw / 10**6
        package = types.ModuleType(sdk)
        package.raw_to_whole = util.raw_to_whole
        stubs[sdk] = package
        stubs[sdk + ".util"] = util
    with patch.dict(sys.modules, stubs):
        load_module("deposit_test.base", "cogs/deposit_handlers/base.py")
        result = []
        for chain, symbol, cls, dust in (
                ("nano", "NANO", "NanoDeposit", 0.000001),
                ("banano", "BAN", "BananoDeposit", 0.0001)):
            helper = load_module("tools." + chain + "_helper", "tools/" + chain + "_helper.py")
            handler = load_module("deposit_test." + chain, "cogs/deposit_handlers/" + chain + ".py")
            result.append((chain, symbol, helper, handler, getattr(handler, cls), dust))
        yield result


class Collection:
    def __init__(self, doc=None):
        self.doc = copy.deepcopy(doc)
        self.fail_next = False

    def find_one(self, query):
        if self.doc is None:
            return None
        for key, expected in query.items():
            if isinstance(expected, dict) and "$exists" in expected:
                if (key in self.doc) != expected["$exists"]:
                    return None
            elif self.doc.get(key) != expected:
                return None
        return copy.deepcopy(self.doc)

    def update_one(self, query, update, upsert=False):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("simulated database failure")
        if self.find_one(query) is None:
            if not upsert:
                return types.SimpleNamespace(modified_count=0)
            self.doc = dict(query)
        for key, amount in update.get("$inc", {}).items():
            self.doc[key] = self.doc.get(key, 0) + amount
        self.doc.update(copy.deepcopy(update.get("$set", {})))
        for key in update.get("$unset", {}):
            self.doc.pop(key, None)
        return types.SimpleNamespace(modified_count=1)


class DepositTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.modules = isolated_modules()
        self.cases = next(self.modules)

    def tearDown(self):
        try:
            next(self.modules)
        except StopIteration:
            pass

    def setup_case(self, case, tracked=2):
        chain, symbol, helper, module, cls, dust = case
        wallets = Collection({"user_id": "123", chain + "_address": "address",
                              chain + "_seed_index": 1, symbol: 0})
        sync = Collection({"_id": chain + "_address", "bal": tracked,
                           "observed_bal": tracked, "credited_bal": tracked})
        wallet = Mock()
        helper.get_user_wallet_instance = lambda *args: (wallets.find_one({"user_id": "123"}), wallet)
        helper.get_main_wallet = lambda: Mock(get_address=lambda: "main")
        helper.check_balance = Mock(return_value=10)
        helper.receive_pending = Mock(side_effect=AssertionError("sweep must not receive"))
        wallet.send.return_value = {"hash": "send_hash"}
        handler = cls(Mock(), wallets, sync)
        handler.notify_user = AsyncMock()
        handler.log_deposit = AsyncMock()
        module.get_user_wallet_instance = helper.get_user_wallet_instance
        module.receive_pending = Mock(return_value=([], 0))
        module.check_balance = Mock(return_value=tracked)
        module.sweep_user_wallet_to_main = Mock(return_value={"success": False, "error": "Balance too low to sweep"})
        return wallets, sync, wallet, handler

    async def check(self, handler, wallets):
        await handler._check_and_sweep_user(asyncio.get_running_loop(), "123", "address", wallets.doc)

    async def test_skip_and_legacy_reject_missing_eligibility_without_receiving(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            for tracking in (None, Collection({"_id": chain + "_address", "bal": 10})):
                for skip in (True, False):
                    result = helper.sweep_user_wallet_to_main(wallets, "123", tracking, skip)
                    self.assertFalse(result["success"])
            wallet.send.assert_not_called()
            helper.receive_pending.assert_not_called()
            self.assertEqual(wallets.doc[symbol], 0)

    async def test_sweep_caps_credit_and_preserves_dust_despite_caller_reset(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            result = helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            self.assertTrue(result["success"])
            self.assertAlmostEqual(result["amount"], 2 - dust)
            self.assertAlmostEqual(sync.doc["credited_bal"], dust)
            self.assertAlmostEqual(sync.doc["observed_bal"], dust)
            sync.doc["bal"] = 0  # Existing out-of-scope periodic caller.
            module.check_balance.return_value = 10  # Old pre-send snapshot.
            wallet.get_account_info.return_value = {"frontier": "old", "balance": 10000000}
            wallet.rpc.get_block_info.side_effect = RuntimeError("stale")
            await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 0)
            self.assertAlmostEqual(sync.doc["observed_bal"], dust)

    async def test_sweep_caps_onchain_and_does_not_consume_tracking_on_failure(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            helper.check_balance.return_value = 1
            result = helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            self.assertAlmostEqual(result["amount"], 1 - dust)
            self.assertAlmostEqual(sync.doc["credited_bal"], 1 + dust)
            wallets, sync, wallet, handler = self.setup_case(case)
            wallet.send.side_effect = TimeoutError("ambiguous RPC result")
            result = helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            self.assertFalse(result["success"])
            self.assertEqual(sync.doc["credited_bal"], 2)
            self.assertIn("sweep_inflight", sync.doc)
            helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            wallet.send.assert_called_once()

    async def test_receive_only_counts_verified_blocks(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            # Reload setup overrides only for this direct helper test.
            receiver = load_module("receiver_" + chain, "tools/" + chain + "_helper.py")
            for blocks in (["ok", "bad", "throws", "unknown"],
                           {h: "1000000" for h in ("ok", "bad", "throws", "unknown")}):
                wallet = Mock()
                wallet.get_receivable.return_value = {"blocks": blocks}
                wallet.rpc.get_block_info.side_effect = lambda h: {} if h == "unknown" else {"amount": "1000000"}
                def receive(h):
                    if h == "throws":
                        raise RuntimeError("failed")
                    return {"hash": "receive_hash"} if h == "ok" else {"error": "rejected"}
                wallet.receive_specific.side_effect = receive
                self.assertEqual(receiver.receive_pending(wallet), (["ok"], 1.0))
                wallet.receive_all.assert_not_called()

    async def test_credit_sync_notify_log_precede_sweep(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case, tracked=0)
            module.receive_pending.return_value = (["received"], 1)
            module.check_balance.return_value = 0  # Read-after-receive lag.
            order = []
            async def notify(*args):
                self.assertEqual(wallets.doc[symbol], 1)
                self.assertEqual(sync.doc["credited_bal"], 1)
                order.append("notify")
            handler.notify_user.side_effect = notify
            handler.log_deposit.side_effect = lambda *args: order.append("log")
            def sweep(*args, **kwargs):
                self.assertNotIn(chain + "_deposit_event", wallets.doc)
                order.append("sweep")
                return {"success": False}
            module.sweep_user_wallet_to_main.side_effect = sweep
            await self.check(handler, wallets)
            self.assertEqual(order, ["notify", "log", "sweep"])
            module.receive_pending.return_value = ([], 0)
            module.check_balance.return_value = 1
            await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 1)

    async def test_crash_after_credit_recovers_without_second_credit(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case, tracked=0)
            module.receive_pending.return_value = (["received"], 1)
            sync.fail_next = True
            with self.assertRaises(RuntimeError):
                await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 1)
            self.assertIn(chain + "_deposit_event", wallets.doc)
            self.assertFalse(helper.sweep_user_wallet_to_main(wallets, "123", sync, True)["success"])
            restarted = cls(Mock(), wallets, sync)
            restarted.notify_user = AsyncMock()
            restarted.log_deposit = AsyncMock()
            await self.check(restarted, wallets)
            self.assertEqual(wallets.doc[symbol], 1)
            self.assertEqual(sync.doc["credited_bal"], 1)
            self.assertNotIn(chain + "_deposit_event", wallets.doc)
            restarted.notify_user.assert_awaited_once()

    async def test_stale_or_error_zero_never_lowers_tracking(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            module.check_balance.return_value = 0
            await self.check(handler, wallets)
            self.assertEqual(sync.doc["observed_bal"], 2)
            self.assertEqual(sync.doc["credited_bal"], 2)
            self.assertEqual(wallets.doc[symbol], 0)

    async def test_notification_failure_blocks_sweep_and_preserves_event(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case, tracked=0)
            module.receive_pending.return_value = (["received"], 1)
            handler.notify_user.side_effect = RuntimeError("notification failed")
            with self.assertRaises(RuntimeError):
                await self.check(handler, wallets)
            module.sweep_user_wallet_to_main.assert_not_called()
            self.assertIn(chain + "_deposit_event", wallets.doc)

    async def test_post_send_sync_failure_blocks_retry(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            def send(*args):
                sync.fail_next = True
                return {"hash": "accepted"}
            wallet.send.side_effect = send
            result = helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            self.assertFalse(result["success"])
            self.assertIn("sweep_inflight", sync.doc)
            helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            wallet.send.assert_called_once()
            await self.check(handler, wallets)
            module.receive_pending.assert_called_once()
            wallet.send.assert_called_once()

    async def test_verified_post_sweep_snapshot_recovers_uncredited_balance(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case, tracked=0)
            sync.doc["last_sweep_hash"] = "send_hash"
            wallet.get_account_info.return_value = {"frontier": "receive_hash", "balance": 1000000}
            wallet.rpc.get_block_info.side_effect = lambda h: {
                "block_account": "address", "height": "10" if h == "send_hash" else "110"
            }
            await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 1)
            self.assertEqual(sync.doc["credited_bal"], 1)

    async def test_pending_sweep_does_not_block_new_deposit_credit(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            sync.doc["sweep_inflight"] = {"amount": 2}
            module.receive_pending.return_value = (["new_deposit"], 1)
            module.check_balance.return_value = 100  # Ambiguous snapshot ignored.
            await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 1)
            self.assertEqual(sync.doc["credited_bal"], 3)
            self.assertFalse(helper.sweep_user_wallet_to_main(wallets, "123", sync, True)["success"])
            wallet.send.assert_not_called()

    async def test_failed_receive_responses_and_empty_hashes_are_not_success(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            sender = load_module("sender_" + chain, "tools/" + chain + "_helper.py")
            for response in ({"hash": ""}, {"hash": "h", "error": "rejected"}, None):
                wallet = Mock()
                wallet.send.return_value = response
                result = getattr(sender, "send_" + chain)(wallet, "main", "1")
                self.assertFalse(result["success"])

    async def test_fractional_deposits_are_floored_not_overcredited(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case, tracked=0)
            module.receive_pending.return_value = (["received"], 1 + dust * 0.9)
            module.check_balance.return_value = 1 + dust * 0.9
            await self.check(handler, wallets)
            self.assertEqual(wallets.doc[symbol], 1)
            self.assertEqual(sync.doc["credited_bal"], 1)

    async def test_balance_rpc_error_does_not_authorize_sweep(self):
        for case in self.cases:
            chain, symbol, helper, module, cls, dust = case
            wallets, sync, wallet, handler = self.setup_case(case)
            helper.check_balance.return_value = 0
            result = helper.sweep_user_wallet_to_main(wallets, "123", sync, True)
            self.assertFalse(result["success"])
            self.assertEqual(sync.doc["credited_bal"], 2)
            wallet.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
