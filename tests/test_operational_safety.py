import asyncio
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from flask import Flask

from economy_fakes import Database, transaction
from tools.admin_access import panel_admin, bot_admin, configured_ids
from tools.guild_policy import read_policy
from tools.guild_policy_web import policy_routes
from tools.wax_withdrawals import WaxJournal, verified, utc


class AccessTests(unittest.TestCase):
    def test_configuration_only(self):
        with patch.dict("os.environ", {"ADMIN_ID": "41,42", "DASHBOARD_ADMIN_ID": "43, bad"}):
            bot = SimpleNamespace(admin_ids=configured_ids("ADMIN_ID"))
            self.assertTrue(panel_admin("43"))
            self.assertTrue(bot_admin(bot, 42))
            self.assertFalse(bot_admin(bot, 43))
            self.assertFalse(panel_admin(44))
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(panel_admin(41))
            self.assertFalse(panel_admin(0))

    def setUp(self):
        self.db = Database()["bot_config"]
        self.id = "123456789012345678"
        self.db.insert_one({"_id": "guild_config", "whitelisted": [int(self.id)]})
        app = Flask(__name__)
        app.register_blueprint(policy_routes(self.db, lambda f: f, lambda: {"user_id": "42"}))
        self.client = app.test_client()
        self.url = "/api/admin/guild_config"

    def test_flask_requires_admin_for_reads_and_writes(self):
        with patch("tools.shared_database.open_database", return_value=Database()), \
                patch("dotenv.load_dotenv"), patch.dict("os.environ", {"ADMIN_ID": "42", "DASHBOARD_ADMIN_ID": ""}):
            from dashboard import app as dashboard
            client = dashboard.app.test_client()
            dashboard.db["wallet_operation_receipts"].insert_one({
                "_id": "pending-a", "user_id": "42", "kind": "withdrawal", "status": "pending",
                "network": "wax", "amount": "2", "token": "WAX", "created": utc()})
            with patch.object(dashboard, "get_current_user", return_value={"user_id": "42"}):
                result = client.get("/api/user/dashboard?part=pending")
                self.assertEqual(result.json["operations"][0]["reference"], "pending-a")
            for user, status in ((None, 401), ({"user_id": "43"}, 403), ({"user_id": "42"}, 200)):
                with patch.object(dashboard, "get_current_user", return_value=user):
                    self.assertEqual(client.get(self.url).status_code, status)
                    if status != 200:
                        self.assertEqual(client.post(self.url, json={"revision": 0}).status_code, status)

    def test_round_trip_and_conflict(self):
        data = self.client.get(self.url).json
        self.assertEqual(data["whitelisted"], [self.id])
        data["minimum_members"] = 23
        self.assertEqual(self.client.post(self.url, json=data).status_code, 200)
        self.assertEqual(self.client.post(self.url, json=data).status_code, 409)
        self.assertEqual(read_policy(self.db)["minimum_members"], 23)
        self.assertEqual(read_policy(self.db)["whitelisted"], [int(self.id)])
        response = self.client.post(self.url + "/entry", json={"revision": 1, "action": "remove",
                                    "list": "whitelisted", "guild_id": self.id})
        self.assertEqual(response.json["config"]["whitelisted"], [])

    def test_invalid_or_overlapping_ids_never_clear_lists(self):
        for data in ({"blacklisted": [self.id]}, {"whitelisted": [int(self.id)]},
                     {"whitelisted": ["invalid"]}, {"minimum_members": False}):
            self.assertEqual(self.client.post(self.url, json={"revision": 0, **data}).status_code, 400)
        self.assertEqual(read_policy(self.db)["whitelisted"], [int(self.id)])


class WithdrawalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.journal = WaxJournal(self.db)
        self.db["wallets"].insert_one({"user_id": "1", "WAX": 10.0})
        self.row = {"_id": "a"*64, "reference": "receipt", "user_id": "1", "amount": "6.0",
                    "token": "WAX", "contract": "eosio.token", "sender": "sender", "address": "dest"}
        self.journal.receipts.insert_one({"_id": "receipt", "user_id": "1", "kind": "withdrawal",
            "network": "wax", "amount": "6.0", "token": "WAX", "status": "processing"})
        self.enterContext(patch("tools.wax_withdrawals.transaction", transaction))

    def balance(self):
        return self.db["wallets"].find_one({})["WAX"]

    def due(self):
        self.journal.rows.update_one({}, {"$set": {"next_check": utc() - timedelta(minutes=1)}})

    async def test_reused_receipt_or_transaction_cannot_debit_twice(self):
        await self.journal.reserve(self.row)
        for row in (self.row, {**self.row, "_id": "b"*64}):
            with self.assertRaises(Exception):
                await self.journal.reserve(row)
        self.assertEqual(len(self.journal.rows.docs), 1)
        self.assertEqual(self.balance(), 4)

    async def test_insufficient_funds_roll_back_receipt_and_reservation(self):
        self.db["wallets"].update_one({}, {"$set": {"WAX": 5}})
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            await self.journal.reserve(self.row)
        self.assertEqual(self.balance(), 5)
        self.assertFalse(self.journal.rows.docs)
        self.assertEqual(self.journal.receipts.find_one({})["status"], "processing")

    async def test_success_is_not_reversed_by_notification_failure(self):
        from cogs.withdraw_handlers import wax
        handler = wax.WaxWithdraw(SimpleNamespace(db=self.db), self.db["wallets"])
        handler.notify = AsyncMock(side_effect=RuntimeError("offline"))
        signed = Mock(signatures=["fake"])
        signed.pack.return_value = "1234"
        client = AsyncMock()
        client.__aenter__.return_value = client
        response = Mock()
        response.json.return_value = {"transaction_id": wax.hashlib.sha256(bytes.fromhex("1234")).hexdigest(),
                                      "processed": {"receipt": {"status": "executed"}}}
        client.post.return_value = response
        with patch.object(wax, "WAX_PRIVATE_KEY", "fake"), patch.object(handler, "_prepare", return_value=signed), \
             patch.object(wax.httpx, "AsyncClient", return_value=client), self.assertLogs(wax.log, level="ERROR"):
            result = await handler.execute_withdraw("1", "dest", 6.0, {"symbol": "WAX"}, reference="receipt")
        self.assertTrue(result[0])
        self.assertEqual(self.balance(), 4)
        self.assertEqual(self.journal.receipts.find_one({})["status"], "submitted")
        self.assertEqual(len(self.db["transactions"].docs), 1)

    async def test_recovery_only_refunds_unclaimed_once(self):
        await self.journal.reserve(self.row)
        self.due()
        await self.journal.reconcile(AsyncMock())
        self.assertFalse(await self.journal.claim(self.row))
        self.assertFalse(await self.journal.finish(self.row, unsent=True))
        self.assertEqual(self.balance(), 10)

    async def test_timeout_then_recovery_after_restart(self):
        from cogs.withdraw_handlers import wax
        handler = wax.WaxWithdraw(SimpleNamespace(db=self.db), self.db["wallets"])
        signed = Mock(signatures=["fake"])
        signed.pack.return_value = "1234"
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.side_effect = TimeoutError()
        with patch.object(wax, "WAX_PRIVATE_KEY", "fake"), patch.object(handler, "_prepare", return_value=signed), \
             patch.object(wax.httpx, "AsyncClient", return_value=client):
            result = await handler.execute_withdraw("1", "dest", 6.0, {"symbol": "WAX"}, reference="receipt")
        self.assertIsNone(result[0])
        client.post.assert_awaited_once()
        row = self.journal.rows.find_one({})
        self.assertFalse(await self.journal.finish(row, unsent=True))
        worker = WaxJournal(self.db)
        notify = AsyncMock()
        with patch("tools.wax_withdrawals.in_history", side_effect=[False, True]):
            self.due()
            await worker.reconcile(notify)
            self.assertEqual(self.balance(), 4)
            self.assertEqual(self.journal.receipts.find_one({})["status"], "pending")
            self.due()
            await worker.reconcile(notify)
        notify.assert_awaited_once()
        self.assertEqual(self.balance(), 4)
        self.assertEqual(self.journal.receipts.find_one({})["status"], "submitted")
        self.assertEqual(len(self.db["transactions"].docs), 1)
        self.assertFalse(await worker.finish(row))

    async def test_old_unknown_outcome_is_reviewed_without_refund(self):
        await self.journal.reserve(self.row)
        await self.journal.claim(self.row)
        self.due()
        self.journal.rows.update_one({}, {"$set": {"created": utc() - timedelta(hours=1)}})
        with patch("tools.wax_withdrawals.in_history", return_value=False):
            await self.journal.reconcile(AsyncMock())
        self.assertEqual(self.journal.receipts.find_one({})["status"], "review")
        self.assertEqual(self.balance(), 4)

    async def test_only_one_worker_can_claim(self):
        await self.journal.reserve(self.row)
        claims = await asyncio.gather(*(self.journal.claim(self.row) for _ in range(2)))
        self.assertEqual(sum(claims), 1)

    def test_history_must_match_irreversible_transfer(self):
        body = {"id": self.row["_id"], "block_num": 4, "last_irreversible_block": 5,
                "trx": {"receipt": {"status": "executed"}}, "traces": [
                    {"receipt": {"receiver": "eosio.token", "global_sequence": 1},
                     "act": {"account": "eosio.token", "name": "transfer",
                             "data": {"from": "sender", "to": "dest", "quantity": "6.00000000 WAX"}}}]}
        self.assertTrue(verified(self.row, body))
        self.assertFalse(verified(self.row, {**body, "last_irreversible_block": 3}))
        self.assertFalse(verified({**self.row, "address": "other"}, body))
        self.assertFalse(verified({**self.row, "amount": "7"}, body))
