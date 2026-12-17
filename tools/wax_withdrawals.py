"""Durable WAX reservations. No network I/O inside MongoDB transactions."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import aiohttp

from tools.nft_actions import transaction
from tools.provider_access import provider_request
from tools.swap_journal import HISTORY_NODES, transfer_total

log = logging.getLogger(__name__)


def utc():
    return datetime.now(timezone.utc)


def verified(row, body):
    block = body.get("block_num")
    last = body.get("last_irreversible_block")
    return (
        body.get("id") == row["_id"]
        and type(block) is int and type(last) is int and 0 < block <= last
        and body.get("trx", {}).get("receipt", {}).get("status") == "executed"
        and transfer_total(body.get("traces", []), row["contract"], row["sender"],
                           row["address"], row["token"]) == Decimal(row["amount"])
    )


async def in_history(row):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        for host in HISTORY_NODES:
            try:
                async with provider_request(session, "post", host.rstrip("/") + "/v1/history/get_transaction",
                                            json={"id": row["_id"]}) as response:
                    if response.status == 200 and verified(row, await response.json()):
                        return True
            except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError, TypeError, ArithmeticError):
                continue
    return False


class WaxJournal:
    def __init__(self, db):
        self.db = db
        self.rows = db["wax_withdrawals"]
        self.receipts = db["wallet_operation_receipts"]

    async def reserve(self, row):
        def apply(session):
            # A packed transaction has one ID, even across different receipts.
            self.rows.insert_one({**row, "state": "reserved", "created": utc(),
                                  "next_check": utc() + timedelta(minutes=2)}, session=session)
            receipt = self.receipts.update_one(
                {"_id": row["reference"], "user_id": row["user_id"], "status": "processing",
                 "kind": "withdrawal", "network": "wax", "token": row["token"], "amount": row["amount"]},
                {"$set": {"status": "pending", "tx_id": row["_id"], "address": row["address"]}},
                session=session)
            if not receipt.modified_count:
                raise ValueError("Receipt already used or inconsistent")
            amount = float(row["amount"])
            debit = self.db["wallets"].update_one(
                {"user_id": row["user_id"], row["token"]: {"$gte": amount}},
                {"$inc": {row["token"]: -amount}}, session=session)
            if not debit.modified_count:
                raise ValueError("Insufficient balance")
        await transaction(self.db, apply)

    async def claim(self, row):
        result = await asyncio.to_thread(self.rows.update_one,
            {"_id": row["_id"], "reference": row["reference"], "state": "reserved"},
            {"$set": {"state": "pending"}})
        return bool(result.modified_count)

    async def finish(self, row, *, unsent=False):
        # Only an unclaimed reservation may be released, even on restart.
        expected, status = ("reserved", "refunded") if unsent else ("pending", "submitted")

        def apply(session):
            updated = self.rows.update_one(
                {"_id": row["_id"], "state": expected, "reference": row["reference"]},
                {"$set": {"state": status, "closed": utc()}}, session=session)
            if not updated.modified_count:
                return False
            receipt = self.receipts.update_one(
                {"_id": row["reference"], "tx_id": row["_id"], "status": {"$in": ["pending", "review"]}},
                {"$set": {"status": status}}, session=session)
            if not receipt.modified_count:
                raise ValueError("Receipt changed during reconciliation")
            amount = float(row["amount"])
            if unsent:
                result = self.db["wallets"].update_one({"user_id": row["user_id"]},
                    {"$inc": {row["token"]: amount}}, session=session)
                if not result.modified_count:
                    raise ValueError("Missing wallet")
            else:
                self.db["transactions"].insert_one({
                    "user_id": row["user_id"], "type": "withdraw", "token": row["token"],
                    "amount": amount, "fee": 0.0, "address": row["address"], "tx_id": row["_id"],
                    "blockchain": "wax", "timestamp": utc().isoformat()
                }, session=session)
            return True
        return await transaction(self.db, apply)

    async def reconcile(self, notify):
        now = utc()
        rows = await asyncio.to_thread(lambda: list(self.rows.find({
            "state": {"$in": ["reserved", "pending"]}, "next_check": {"$lte": now}
        }).sort("next_check", 1).limit(10)))
        for row in rows:
            try:
                if row["state"] == "reserved":
                    await self.finish(row, unsent=True)
                elif await in_history(row):
                    if await self.finish(row):
                        await notify(row)
                else:
                    old = now - row["created"].replace(tzinfo=timezone.utc) >= timedelta(minutes=15)
                    await asyncio.to_thread(self.rows.update_one, {"_id": row["_id"], "state": "pending"},
                        {"$set": {"next_check": now + timedelta(minutes=60 if old else 2)}})
                    if old:
                        await asyncio.to_thread(self.receipts.update_one,
                            {"_id": row["reference"], "status": "pending"}, {"$set": {"status": "review"}})
            except Exception:
                log.exception("WAX reconciliation failed for receipt %s", row["reference"])
