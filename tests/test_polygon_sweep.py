import asyncio
import copy
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from web3 import Web3

from tools.sweeper import Sweeper, _polygon_locks


ADDRESS = "0x" + "a" * 40
HOT = "0x" + "b" * 40
TOKEN = "0x" + "c" * 40
UNIT = 10**18
MISSING = object()


def get_path(doc, path):
    for part in path.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return MISSING
        doc = doc[part]
    return doc


class Wallets:
    """Thread-safe mock of equality/exists CAS, including Mongo _id pinning."""

    def __init__(self, doc):
        self.doc = copy.deepcopy(doc)
        self.lock = threading.Lock()
        self.updates = []
        self.reject = False
        self.after_claim = None

    def find(self, query):
        return [copy.deepcopy(self.doc)]

    def find_one(self, query):
        with self.lock:
            return copy.deepcopy(self.doc) if query.get("_id") == self.doc["_id"] else None

    def update_one(self, query, update):
        with self.lock:
            self.updates.append((copy.deepcopy(query), copy.deepcopy(update)))
            if self.reject:
                return SimpleNamespace(modified_count=0)
            for path, expected in query.items():
                actual = get_path(self.doc, path)
                if isinstance(expected, dict) and "$exists" in expected:
                    if (actual is not MISSING) != expected["$exists"]:
                        return SimpleNamespace(modified_count=0)
                elif actual != expected:
                    return SimpleNamespace(modified_count=0)
            for path, value in update["$set"].items():
                parts = path.split(".")
                target = self.doc
                for part in parts[:-1]:
                    target = target.setdefault(part, {})
                target[parts[-1]] = copy.deepcopy(value)
            if self.after_claim:
                self.after_claim(self)
            return SimpleNamespace(modified_count=1)


class PolygonSweepTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _polygon_locks.clear()
        self.hot_patch = patch("tools.sweeper.get_main_wallet_address", return_value=HOT)
        self.key_patch = patch("tools.sweeper.get_user_private_key", return_value="mock-key")
        self.hot_patch.start()
        self.key_patch.start()
        self.addCleanup(self.hot_patch.stop)
        self.addCleanup(self.key_patch.stop)

    def make(self, entries=None, balance=10 * UNIT, tokens=None):
        entries = entries if entries is not None else {"tx_1": {"raw": str(UNIT)}}
        wallets = Wallets({"_id": "wallet-id", "user_id": "42", "address": ADDRESS,
                           "evm_seed_index": 1, "POL": 999999.0,
                           "polygon_credited": {ADDRESS: {"native": entries}},
                           "polygon_deposit_cursors": {ADDRESS: {"native": 100}}})
        bot = SimpleNamespace(is_ready=lambda: True, tokens=tokens or [])
        sweeper = Sweeper(bot, wallets, Mock())
        sweeper._log_sweep = AsyncMock()
        eth = Mock()
        eth.gas_price = 10**9
        eth.get_balance.return_value = balance
        eth.get_transaction_count.return_value = 7
        eth.estimate_gas.return_value = 21000
        eth.account.from_key.return_value = SimpleNamespace(address=ADDRESS)
        eth.account.sign_transaction.return_value = SimpleNamespace(rawTransaction=b"signed-mock")
        eth.send_raw_transaction.return_value = Web3.keccak(b"signed-mock")
        eth.get_transaction_receipt.side_effect = TimeoutError("receipt unavailable")
        sweeper.w3_polygon = SimpleNamespace(eth=eth)
        return sweeper, wallets, eth

    def state(self, wallets):
        return wallets.doc.get("polygon_sweep", {}).get(ADDRESS, {})

    def receipt(self, sweeper, wallets, status=1, gas_used=21000, gas_price=10**9):
        pending = self.state(wallets)["pending"]
        sweeper.w3_polygon.eth.get_transaction_receipt.side_effect = None
        sweeper.w3_polygon.eth.get_transaction_receipt.return_value = {
            "transactionHash": bytes.fromhex(pending["tx_hash"][2:]), "status": status,
            "gasUsed": gas_used, "effectiveGasPrice": gas_price,
        }

    async def test_legacy_first_credit_and_new_raw_integer_cap(self):
        entries = {"old_1": {"amount": 0.12345678901234568, "precision": 18, "symbol": "MATIC"},
                   "new_2": {"raw": "1000000000000000001", "amount": 99999, "symbol": "POL"}}
        sweeper, wallets, eth = self.make(entries)
        before = copy.deepcopy(wallets.doc)
        self.assertEqual(await sweeper.sweep_all("polygon"), 0)
        tx = eth.account.sign_transaction.call_args.args[0]
        total = 123456789012345680 + 1000000000000000001
        self.assertIsInstance(tx["value"], int)
        self.assertEqual(tx["value"] + tx["gas"] * tx["gasPrice"], total)
        self.assertEqual(tx["chainId"], 137)
        self.assertEqual(tx["nonce"], 7)
        self.assertEqual(tx["to"], Web3.to_checksum_address(HOT))
        eth.get_balance.assert_called_with(Web3.to_checksum_address(ADDRESS), "pending")
        self.assertEqual(eth.get_transaction_count.call_args_list[0].args[1], "pending")
        self.assertEqual(self.state(wallets)["pending"]["raw_tx"], Web3.to_hex(b"signed-mock"))
        self.receipt(sweeper, wallets)
        self.assertEqual(await sweeper.sweep_all("polygon"), 1)
        self.assertEqual(int(self.state(wallets)["consumed_raw"]), total)
        self.assertIsNone(self.state(wallets)["pending"])
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_called_once()
        for key in ("POL", "polygon_credited", "polygon_deposit_cursors"):
            self.assertEqual(wallets.doc[key], before[key])
        sweeper.sync_col.update_one.assert_not_called()
        self.assertTrue(all(q["_id"] == "wallet-id" for q, _ in wallets.updates))

    async def test_no_credit_does_not_use_internal_or_onchain_balance(self):
        sweeper, wallets, eth = self.make({})
        await sweeper.sweep_all("polygon")
        eth.get_balance.assert_not_called()
        eth.send_raw_transaction.assert_not_called()
        self.assertEqual(wallets.updates, [])

    async def test_onchain_cap_and_actual_fee_consumption(self):
        sweeper, wallets, eth = self.make(balance=UNIT // 2)
        await sweeper.sweep_all("polygon")
        pending = self.state(wallets)["pending"]
        self.assertEqual(int(pending["value_raw"]) + pending["gas"] * pending["gas_price"], UNIT // 2)
        self.receipt(sweeper, wallets, gas_price=5 * 10**8)
        await sweeper.sweep_all("polygon")
        self.assertEqual(int(self.state(wallets)["consumed_raw"]),
                         int(pending["value_raw"]) + 21000 * 5 * 10**8)

    async def test_new_credit_after_success_only_sweeps_delta(self):
        sweeper, wallets, eth = self.make()
        await sweeper.sweep_all("polygon")
        self.receipt(sweeper, wallets)
        await sweeper.sweep_all("polygon")
        wallets.doc["polygon_credited"][ADDRESS]["native"]["tx_2"] = {"raw": str(2 * UNIT)}
        await sweeper.sweep_all("polygon")
        pending = self.state(wallets)["pending"]
        self.assertEqual(int(pending["budget_raw"]), 2 * UNIT)
        self.assertEqual(self.state(wallets)["consumed_raw"], str(UNIT))

    async def test_legacy_fractional_wei_rounds_down(self):
        sweeper, wallets, eth = self.make({"tx_1": {"amount": "1.0000000000000000009", "precision": 18}})
        await sweeper.sweep_all("polygon")
        self.assertEqual(self.state(wallets)["pending"]["budget_raw"], str(UNIT))

    async def test_claim_is_persisted_before_broadcast(self):
        sweeper, wallets, eth = self.make()

        def send(raw):
            pending = self.state(wallets)["pending"]
            self.assertEqual(pending["tx_hash"], Web3.to_hex(Web3.keccak(raw)))
            self.assertNotIn("consumed_raw", self.state(wallets))
            return Web3.keccak(raw)

        eth.send_raw_transaction.side_effect = send
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_called_once()

    async def test_crash_after_claim_before_send_survives_restart(self):
        sweeper, wallets, eth = self.make()

        def crash(collection):
            raise RuntimeError("crash after durable claim")

        wallets.after_claim = crash
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()
        pending = copy.deepcopy(self.state(wallets)["pending"])
        wallets.after_claim = None
        # A separate instance simulates restart, using the same durable wallet.
        restarted = Sweeper(sweeper.bot, wallets, sweeper.sync_col)
        restarted.w3_polygon = sweeper.w3_polygon
        restarted._log_sweep = AsyncMock()
        await restarted.sweep_all("polygon")
        eth.get_transaction_receipt.assert_called_once_with(pending["tx_hash"])
        eth.send_raw_transaction.assert_not_called()
        self.assertEqual(self.state(wallets)["pending"], pending)

    async def test_send_errors_and_receipt_timeout_do_not_retry_or_consume(self):
        for error in (TimeoutError("send timeout"), ValueError("nonce too low")):
            with self.subTest(error=error):
                sweeper, wallets, eth = self.make()
                eth.send_raw_transaction.side_effect = error
                await sweeper.sweep_all("polygon")
                pending = copy.deepcopy(self.state(wallets)["pending"])
                await sweeper.sweep_all("polygon")
                await sweeper.sweep_all("polygon")
                eth.send_raw_transaction.assert_called_once()
                self.assertEqual(self.state(wallets)["pending"], pending)
                self.assertNotIn("consumed_raw", self.state(wallets))

    async def test_send_timeout_later_success_finalizes_without_resend(self):
        sweeper, wallets, eth = self.make()
        eth.send_raw_transaction.side_effect = TimeoutError()
        await sweeper.sweep_all("polygon")
        self.receipt(sweeper, wallets)
        self.assertEqual(await sweeper.sweep_all("polygon"), 1)
        eth.send_raw_transaction.assert_called_once()
        self.assertEqual(self.state(wallets)["consumed_raw"], str(UNIT))

    async def test_reverted_receipt_does_not_consume_transfer_but_accounts_gas(self):
        sweeper, wallets, eth = self.make()
        await sweeper.sweep_all("polygon")
        self.receipt(sweeper, wallets, status=0)
        self.assertEqual(await sweeper.sweep_all("polygon"), 0)
        self.assertNotIn("consumed_raw", self.state(wallets))
        fee = 21000 * 10**9
        self.assertEqual(self.state(wallets)["failed_fee_raw"], str(fee))
        self.assertIsNone(self.state(wallets)["pending"])
        await sweeper.sweep_all("polygon")
        tx = eth.account.sign_transaction.call_args.args[0]
        self.assertEqual(tx["value"] + tx["gas"] * tx["gasPrice"], UNIT - fee)

    async def test_cas_loss_never_broadcasts(self):
        sweeper, wallets, eth = self.make()
        wallets.reject = True
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()

    async def test_local_lock_shared_across_instances(self):
        sweeper, wallets, eth = self.make()
        second = Sweeper(sweeper.bot, wallets, sweeper.sync_col)
        second.w3_polygon = sweeper.w3_polygon
        await asyncio.gather(sweeper.sweep_all("polygon"), second.sweep_all("polygon"))
        eth.send_raw_transaction.assert_called_once()

    async def test_failed_finalization_cas_does_not_double_consume(self):
        sweeper, wallets, eth = self.make()
        await sweeper.sweep_all("polygon")
        self.receipt(sweeper, wallets)
        wallets.reject = True
        await sweeper.sweep_all("polygon")
        self.assertNotIn("consumed_raw", self.state(wallets))
        self.assertIsNotNone(self.state(wallets)["pending"])
        wallets.reject = False
        self.assertEqual(await sweeper.sweep_all("polygon"), 1)
        await sweeper.sweep_all("polygon")
        self.assertEqual(self.state(wallets)["consumed_raw"], str(UNIT))
        eth.send_raw_transaction.assert_called_once()

    async def test_reserves_gas_for_uncredited_pending_erc20(self):
        sweeper, wallets, eth = self.make(balance=UNIT,
                                        tokens=[{"blockchain": "polygon", "contract": TOKEN}])
        contract = eth.contract.return_value
        contract.functions.balanceOf.return_value.call.return_value = 123456
        contract.functions.transfer.return_value.estimate_gas.return_value = 80000
        await sweeper.sweep_all("polygon")
        tx = eth.account.sign_transaction.call_args.args[0]
        self.assertEqual(tx["value"] + tx["gas"] * tx["gasPrice"], UNIT - 160000 * 10**9)
        contract.functions.balanceOf.return_value.call.assert_called_once_with(block_identifier="pending")
        # This scope never signs/broadcasts an ERC20 transfer.
        self.assertEqual(tx["to"], Web3.to_checksum_address(HOT))

    async def test_reserves_for_ledger_token_not_in_configuration(self):
        sweeper, wallets, eth = self.make(balance=UNIT)
        wallets.doc["polygon_credited"][ADDRESS][TOKEN] = {"tx_1": {"raw": "10"}}
        eth.contract.return_value.functions.balanceOf.return_value.call.return_value = 10
        eth.contract.return_value.functions.transfer.return_value.estimate_gas.return_value = 30000
        await sweeper.sweep_all("polygon")
        self.assertEqual(int(self.state(wallets)["pending"]["budget_raw"]), UNIT - 100000 * 10**9)

    async def test_token_reserve_failure_blocks_native(self):
        sweeper, wallets, eth = self.make(tokens=[{"blockchain": "polygon", "contract": TOKEN}])
        eth.contract.return_value.functions.balanceOf.return_value.call.side_effect = TimeoutError()
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()

    async def test_insufficient_credit_for_gas_skips(self):
        sweeper, wallets, eth = self.make({"tx_1": {"raw": "10"}})
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()

    async def test_destination_gas_estimate_included_in_credit_cap(self):
        sweeper, wallets, eth = self.make()
        eth.estimate_gas.return_value = 45000
        await sweeper.sweep_all("polygon")
        tx = eth.account.sign_transaction.call_args.args[0]
        self.assertEqual(tx["gas"], 45000)
        self.assertEqual(tx["value"] + tx["gas"] * tx["gasPrice"], UNIT)

    async def test_ambiguous_external_pending_nonce_skips(self):
        sweeper, wallets, eth = self.make()
        eth.get_transaction_count.side_effect = [8, 7]
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()
        self.assertEqual(wallets.updates, [])

    async def test_hot_wallet_and_wrong_key_excluded(self):
        sweeper, wallets, eth = self.make()
        wallets.doc["address"] = HOT
        await sweeper.sweep_all("polygon")
        eth.get_balance.assert_not_called()
        wallets.doc["address"] = ADDRESS
        eth.account.from_key.return_value.address = HOT
        await sweeper.sweep_all("polygon")
        eth.send_raw_transaction.assert_not_called()

    async def test_duplicate_wallet_address_is_not_swept(self):
        sweeper, wallets, eth = self.make()
        duplicate = copy.deepcopy(wallets.doc)
        duplicate["_id"] = "other-wallet"
        duplicate["address"] = ADDRESS.upper()
        wallets.find = Mock(return_value=[wallets.doc, duplicate])
        await sweeper.sweep_all("polygon")
        eth.get_balance.assert_not_called()
        eth.send_raw_transaction.assert_not_called()

    async def test_invalid_credit_fails_closed(self):
        for entry in ({"raw": "1.5"}, {"raw": "NaN"}, {"raw": "-1"},
                      {"amount": 1, "precision": 6}):
            with self.subTest(entry=entry):
                sweeper, wallets, eth = self.make({"tx_1": entry})
                await sweeper.sweep_all("polygon")
                eth.send_raw_transaction.assert_not_called()

    async def test_receipt_mismatch_or_excess_fee_preserves_pending(self):
        for field, value in (("transactionHash", b"wrong"), ("gasUsed", 22000),
                             ("effectiveGasPrice", 2 * 10**9), ("status", None)):
            with self.subTest(field=field):
                sweeper, wallets, eth = self.make()
                await sweeper.sweep_all("polygon")
                self.receipt(sweeper, wallets)
                eth.get_transaction_receipt.return_value[field] = value
                await sweeper.sweep_all("polygon")
                self.assertIsNotNone(self.state(wallets)["pending"])
                self.assertNotIn("consumed_raw", self.state(wallets))

    async def test_poa_v6_middleware_injected(self):
        with patch("tools.sweeper.Web3") as web3:
            Sweeper(SimpleNamespace(), Mock(), Mock())
        web3.return_value.middleware_onion.inject.assert_called_once()
        self.assertEqual(web3.return_value.middleware_onion.inject.call_args.kwargs, {"layer": 0})


if __name__ == "__main__":
    unittest.main()
