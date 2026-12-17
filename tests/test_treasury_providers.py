import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import MagicMock

from tools.provider_access import FairWork, Provider, ProviderUnavailable, interactive_reads
from tools.treasury import make_comparison, read_snapshot, token_specs, wallet_totals
from tools.treasury_chain import TRANSFER_TOPIC, evm_transfer_matches, wax_transfer_matches


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_interactive_goes_first_but_background_cannot_starve(self):
        gate = FairWork(1, priority_burst=2)
        completed = []

        async def queue(label, interactive=False):
            scope = interactive_reads() if interactive else nullcontext()
            with scope:
                async with gate.slot():
                    completed.append(label)

        async with gate.slot():
            tasks = [asyncio.create_task(queue(label, interactive)) for label, interactive in (
                ("daily", False), ("user1", True), ("user2", True), ("user3", True), ("user4", True))]
            await asyncio.sleep(0)
            tasks[-1].cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(completed, ["user1", "user2", "daily", "user3"])
        self.assertEqual(gate.active, 0)

    async def test_rate_limit_pauses_only_that_provider_then_allows_one_probe(self):
        clock = MagicMock(return_value=100)
        alcor, gecko = Provider("alcor", clock), Provider("gecko", clock)
        statuses = iter([429, 200, 200])

        class Session:
            @asynccontextmanager
            async def get(self, url):
                yield type("Response", (), {"status": next(statuses), "headers": {"Retry-After": "45"}})()

        async with alcor.request(Session(), "get", "alcor") as response:
            self.assertEqual(response.status, 429)
        with self.assertRaises(ProviderUnavailable):
            async with alcor.request(Session(), "get", "alcor"):
                self.fail("The breaker should remain open")
        async with gecko.request(Session(), "get", "gecko") as response:
            self.assertEqual(response.status, 200)
        clock.return_value = 146
        async with alcor.request(Session(), "get", "alcor"):
            with self.assertRaises(ProviderUnavailable):
                async with alcor.request(Session(), "get", "alcor"):
                    self.fail("Only one recovery probe may run")
        self.assertEqual(alcor.resume_at, 0)


class TreasuryTests(unittest.TestCase):
    def test_legacy_amounts_are_used_without_reviving_an_overwritten_balance(self):
        totals, unknown, problems = wallet_totals([
            {"user_id": "7", "NOVO": 0, "balances": {"NOVO_wax": 12, "USDC_polygon": 3}},
            {"user_id": "8", "USDC": 12, "balances": {"NOVC_wax": 2}},
            {"user_id": "bot", "balances": {"NOVO_wax": 10}},
        ], {"NOVO": [("wax", "NOVO")], "USDC": [("polygon", "USDC"), ("base", "USDC")]})
        self.assertEqual(totals["wax", "NOVO"], {"user_balances": 0, "bot_balance": 10})
        self.assertEqual(totals["polygon", "USDC"]["user_balances"], 3)
        self.assertEqual(unknown["USDC"], 12)
        self.assertEqual(problems["USDC"], 1)

    def test_reserved_and_pending_are_distinct_from_unavailable_or_stale_chain_data(self):
        spec = token_specs([{"symbol": "NOVO", "blockchain": "wax", "contract": "tokens.novo"}])["wax", "NOVO"]
        ledger = defaultdict(Decimal, {"user_balances": Decimal("12.5"), "reserved": Decimal("2.5")})
        stale = make_comparison(spec, ledger, {"source_status": "stale", "balance": "10"}, unresolved=0, pending=0)
        self.assertEqual(stale["difference"], "")
        self.assertEqual(stale["status"], "stale")
        pending = make_comparison(spec, ledger, {"source_status": "current", "balance": "10"}, unresolved=0, pending=1)
        self.assertEqual((pending["status"], pending["expected"], pending["difference"]), ("needs_review", "15.0", "-5.0"))

    def test_snapshot_counts_only_unsettled_budget_and_reads_one_consistent_view(self):
        db = MagicMock()
        collections = defaultdict(MagicMock)
        db.__getitem__.side_effect = collections.__getitem__
        db.client.start_session.return_value = nullcontext("snapshot")
        collections["wallets"].find.return_value = [{"user_id": "owner", "NOVO": 8}]
        collections["token_giveaways"].find.return_value = [{
            "_id": "giveaway", "state": "settling", "token": "NOVO", "total_amount": 5,
            "payouts": [{"operation": "paid", "amount": 3}, {"operation": "waiting", "amount": 2}],
            "settled_payouts": {"paid": {"amount": 3}},
        }]
        specs = token_specs([{"symbol": "NOVO", "blockchain": "wax", "contract": "tokens.novo"}])
        totals, _, _, reserves, _, _, _ = read_snapshot(db, specs, datetime.now(timezone.utc))
        self.assertEqual(totals["wax", "NOVO"]["reserved"], 2)
        self.assertEqual(reserves[0]["reference"], "giveaway")
        db.client.start_session.assert_called_once_with(snapshot=True)
        self.assertEqual(collections["token_giveaways"].find.call_args.kwargs["session"], "snapshot")

    def test_pending_wax_debit_is_still_a_treasury_reserve(self):
        db = MagicMock()
        collections = defaultdict(MagicMock)
        db.__getitem__.side_effect = collections.__getitem__
        db.client.start_session.return_value = nullcontext("snapshot")
        collections["wax_withdrawals"].find.return_value = [
            {"reference": "receipt", "amount": "6.0", "token": "WAX"}]
        specs = token_specs([{"symbol": "WAX", "blockchain": "wax", "contract": "eosio.token"}])
        totals, _, _, reserves, _, _, _ = read_snapshot(db, specs, datetime.now(timezone.utc))
        self.assertEqual(totals["wax", "WAX"]["reserved"], 6)
        self.assertEqual(reserves[0]["reference"], "receipt")
        self.assertEqual(collections["wax_withdrawals"].find.call_args.args[0],
                         {"state": {"$in": ["reserved", "pending"]}})

    def test_wax_receipt_requires_matching_transfer_and_irreversible_block(self):
        tx_id = "7" * 64
        event = {"id": tx_id, "block_num": 10, "trx": {"receipt": {"status": "executed"}}, "traces": [{
            "act": {"account": "tokens.novo", "name": "transfer", "data": {"from": "sender.wam",
                      "to": "tempestgame1", "quantity": "2.0000 NOVO"}}, "receipt": {"receiver": "tokens.novo"}}]}
        ref = {"tx_id": tx_id, "token": "NOVO", "amount": "2", "kind": "deposit"}
        self.assertFalse(wax_transfer_matches(event, ref, 9, "tempestgame1", "tokens.novo"))
        self.assertFalse(wax_transfer_matches(event, {**ref, "amount": "3"}, 10, "tempestgame1", "tokens.novo"))
        self.assertTrue(wax_transfer_matches(event, ref, 10, "tempestgame1", "tokens.novo"))

    def test_erc20_receipt_checks_contract_deposit_address_and_amount(self):
        tx_id, address, contract = "0x" + "7" * 64, "0x" + "5" * 40, "0x" + "9" * 40
        receipt = {"transactionHash": tx_id, "status": "0x1", "blockNumber": "0x10", "logs": [
            {"address": contract, "data": hex(2000), "topics": [TRANSFER_TOPIC, "0x" + "0" * 64,
                "0x" + address[2:].rjust(64, "0")]}]}
        ref = {"tx_id": tx_id, "kind": "deposit", "amount": "2", "deposit_address": address}
        self.assertTrue(evm_transfer_matches(receipt, None, ref, 16, "", contract, 3))
        self.assertFalse(evm_transfer_matches(receipt, None, ref, 15, "", contract, 3))
        self.assertFalse(evm_transfer_matches(receipt, None, ref, 16, "", "0x" + "8" * 40, 3))
