"""Offline integration tests. Set DCORE_TEST_MONGOD to a local mongod executable."""
import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from pymongo import MongoClient
from pymongo.errors import OperationFailure, ServerSelectionTimeoutError

from cogs.deposit_handlers.wax import WaxDeposit
from tools.deposit_credit import credit_transfer, apply_observation
from tools.operation_receipts import operation_details
from tools.ticket_support import describe


class ReceiptTests(unittest.TestCase):
    def test_duplicate_receipt_label(self):
        row = {"kind": "deposit", "network": "wax", "token": "KIJO", "amount": "7415.6123",
               "status": "credited", "_id": "receipt", "tx_id": "abc", "created": datetime.now(timezone.utc)}
        self.assertIn("Credited to your wallet", operation_details(row))
        row["reversed_by"] = "correction"
        self.assertIn("reversed", operation_details(row))
        self.assertIn("reversed", describe(row))


@unittest.skipUnless(os.environ.get("DCORE_TEST_MONGOD"), "Requires an isolated local mongod")
class ConcurrentDeposits(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="deposit-test-")
        cls.addClassCleanup(temp.cleanup)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        host = f"127.0.0.1:{port}"
        process = subprocess.Popen([
            os.environ["DCORE_TEST_MONGOD"], "--dbpath", temp.name, "--bind_ip", "127.0.0.1",
            "--port", str(port), "--replSet", "deposit_test", "--oplogSize", "64",
            "--logpath", str(Path(temp.name) / "test.log")],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def stop():
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=20)

        cls.addClassCleanup(stop)
        cls.client = MongoClient(host, directConnection=True, serverSelectionTimeoutMS=1000)
        cls.addClassCleanup(cls.client.close)
        for _ in range(25):
            if process.poll() is not None:
                raise RuntimeError("Local test mongod exited")
            try:
                cls.client.admin.command("ping")
                break
            except ServerSelectionTimeoutError:
                continue
        else:
            raise RuntimeError("Local test mongod unavailable")
        cls.client.admin.command("replSetInitiate", {"_id": "deposit_test", "members": [{"_id": 0, "host": host}]})
        for _ in range(150):
            if cls.client.admin.command("hello")["isWritablePrimary"]:
                cls.client.close()
                cls.client = MongoClient(host, replicaSet="deposit_test", serverSelectionTimeoutMS=5000)
                cls.addClassCleanup(cls.client.close)
                return
            time.sleep(0.1)
        raise RuntimeError("No test primary")

    def setUp(self):
        self.db = self.client[self._testMethodName]
        self.db.wallets.insert_one({"user_id": "1", "wax_memo": "12345678", "KIJO": 5.0})
        self.db.create_collection("wallet_operation_receipts")
        self.db.create_collection("evm_sync")

    async def test_wax_workers(self):
        bot = SimpleNamespace(is_ready=lambda: True, db=self.db, fetch_user=AsyncMock(),
                              tokens=[{"symbol": "KIJO", "blockchain": "wax", "contract": "cryptojarcc1"}])
        workers = [WaxDeposit(bot, self.db.wallets, self.db.evm_sync, "testvault") for _ in range(2)]
        for worker in workers:
            worker.log_deposit = AsyncMock()
            await worker.load_metadata()
        tx = "a" * 64
        action = {"name": "transfer", "account": "cryptojarcc1",
                  "data": {"to": "testvault", "quantity": "7415.6123 KIJO", "memo": "12345678"}}
        with patch("cogs.deposit_handlers.wax.aiohttp.ClientSession") as session:
            http = session.return_value.__aenter__.return_value = MagicMock()
            resp = http.post.return_value.__aenter__.return_value
            resp.status = 200
            resp.json = AsyncMock(return_value={"actions": [
                {"action_trace": {"trx_id": tx, "act": action}},
                {"action_trace": {"trx_id": tx, "act": action}},
                {"action_trace": {"trx_id": "b" * 64, "act": dict(action, account="wrong")}}]})
            await asyncio.gather(*(worker.check_deposits() for worker in workers))
            for worker in workers:
                worker.processed_txs.clear()
                await worker.check_deposits()
        wallet = self.db.wallets.find_one()
        self.assertAlmostEqual(wallet["KIJO"], 7420.6123)
        self.assertEqual(wallet["processed_deposits"], [tx])
        self.assertEqual(self.db.wallet_operation_receipts.count_documents({}), 1)
        self.assertEqual(sum(w.log_deposit.await_count for w in workers), 1)
        bot.fetch_user.assert_awaited_once()

    async def test_old_markers_and_receipts(self):
        self.db.wallets.update_one({}, {"$set": {"processed_deposits": ["old"]}})
        self.db.wallet_operation_receipts.insert_one({"kind": "deposit", "network": "wax",
                                                      "tx_id": "older", "status": "credited"})
        for tx in ("old", "older"):
            self.assertIsNone(credit_transfer(self.db.wallets, "wax", "1", "KIJO", 3, tx,
                                              marker="processed_deposits"))
        self.assertEqual(self.db.wallets.find_one()["KIJO"], 5)

    async def test_abort_and_retry(self):
        self.db.wallets.update_one({}, {"$set": {"NOVO": "invalid"}})
        args = self.db.wallets, "wax", "1", "NOVO", 3, "same"
        with self.assertRaises(OperationFailure):
            credit_transfer(*args, marker="processed_deposits")
        self.assertEqual(self.db.wallet_operation_receipts.count_documents({}), 0)
        self.db.wallets.update_one({}, {"$set": {"NOVO": 0}})
        self.assertTrue(credit_transfer(*args, marker="processed_deposits"))
        self.assertIsNone(credit_transfer(*args, marker="processed_deposits"))
        self.assertEqual(self.db.wallets.find_one()["NOVO"], 3)

    async def test_snapshot(self):
        db = self.db
        async def race(old, new):
            return await asyncio.gather(*(asyncio.to_thread(
                apply_observation, db.wallets, db.evm_sync, "key", old, new, "1", "BNB", credit=True)
                for _ in range(6)))
        self.assertEqual(sum(await race(None, 1)), 1)
        old = db.evm_sync.find_one()
        self.assertEqual(sum(await race(old, 3)), 1)
        self.assertFalse(apply_observation(db.wallets, db.evm_sync, "key", old, 0, "1", "BNB", credit=False))
        self.assertEqual(db.wallets.find_one()["BNB"], 3)
        self.assertEqual(db.evm_sync.find_one()["bal"], 3)

    async def test_snapshot_failure_keeps_prior_balance(self):
        db = self.db
        db.evm_sync.insert_one({"_id": "key", "bal": 2})
        with self.assertRaises(RuntimeError):
            apply_observation(db.wallets, db.evm_sync, "key", db.evm_sync.find_one(), 5,
                              "missing", "BNB", credit=True)
        self.assertEqual(db.evm_sync.find_one()["bal"], 2)

    async def test_same_transfer_different_owners(self):
        db = self.db
        db.wallets.insert_one({"user_id": "2", "KIJO": 0})
        results = await asyncio.gather(*(asyncio.to_thread(
            credit_transfer, db.wallets, "wax", uid, "KIJO", 2, "a" * 64,
            marker="processed_deposits") for uid in ("1", "2")))
        self.assertEqual(sum(map(bool, results)), 1)
        self.assertEqual(sum(w["KIJO"] for w in db.wallets.find()), 7)

    async def test_other_transfers(self):
        db = self.db
        invoice = db.lightning_invoices.insert_one({"payment_hash": "test", "status": "pending",
                                                   "amount_btc": 2, "user_id": "1"}).inserted_id
        for network, symbol, options in [
            ("lightning", "BTC", {"invoice": invoice}), ("ton", "TON", {}),
            ("xrp", "XRP", {"marker": "processed_xrp_deposits"}),
            ("stellar", "XLM", {"marker": "processed_stellar_deposits"})]:
            results = await asyncio.gather(*(asyncio.to_thread(
                credit_transfer, db.wallets, network, "1", symbol, 2, "test", **options) for _ in range(3)))
            self.assertEqual(sum(map(bool, results)), 1)
            self.assertEqual(db.wallets.find_one()[symbol], 2)
        self.assertEqual(db.lightning_invoices.find_one()["status"], "paid")
        self.assertEqual(db.evm_sync.count_documents({"type": "ton_tx"}), 1)
