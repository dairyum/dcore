"""Commit deposit evidence and balance together. Never fall back to a blind increment."""
from datetime import datetime, timezone
from hashlib import sha256
import math
import re
from uuid import uuid4

from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern


def _transaction(wallets, callback):
    with wallets.database.client.start_session() as session:
        return session.with_transaction(callback, write_concern=WriteConcern("majority"))


def _validate(uid, symbol, amount):
    if (not uid or not re.fullmatch(r"[A-Z0-9]{1,12}", symbol)
            or not math.isfinite(amount) or amount <= 0):
        raise ValueError("Invalid deposit")


def credit_transfer(wallets, network, uid, symbol, amount, tx_id, *, marker=None,
                    owner=None, invoice=None, preimage=""):
    """One immutable receipt per network/transfer, even across users and workers."""
    _validate(uid, symbol, amount)
    if not isinstance(tx_id, str) or not tx_id.strip():
        raise ValueError("Missing deposit ID")
    db = wallets.database
    receipts = db["wallet_operation_receipts"]
    ref = sha256(f"deposit:{network}:{tx_id}".encode()).hexdigest()[:32]
    now = datetime.now(timezone.utc)

    def commit(session):
        # Older versions wrote random receipt IDs and/or wallet markers.
        if receipts.find_one({"kind": "deposit", "network": network, "tx_id": tx_id,
                              "status": "credited"}, {"_id": 1}, session=session):
            return None
        query = {"user_id": uid, **(owner or {})}
        change = {"$inc": {symbol: amount}}
        if marker:
            if wallets.find_one({marker: tx_id}, {"_id": 1}, session=session):
                return None
            query[marker] = {"$ne": tx_id}
            change["$addToSet"] = {marker: tx_id}
        if network == "ton":
            sync = db["evm_sync"]
            if sync.find_one({"type": "ton_tx", "txid": tx_id}, {"_id": 1}, session=session):
                return None
            sync.insert_one({"type": "ton_tx", "txid": tx_id, "user_id": uid,
                             "amount": amount, "timestamp": now.isoformat()}, session=session)
        if network == "lightning":
            paid = db["lightning_invoices"].update_one(
                {"_id": invoice, "user_id": uid, "payment_hash": tx_id,
                 "amount_btc": amount, "status": "pending"},
                {"$set": {"status": "paid", "paid_at": now.isoformat(), "preimage": preimage}},
                session=session)
            if not paid.modified_count:
                return None
        receipts.insert_one({"_id": ref, "user_id": str(uid), "kind": "deposit",
                             "network": network, "token": symbol, "amount": str(amount),
                             "status": "credited", "tx_id": tx_id, "created": now}, session=session)
        result = wallets.update_one(query, change, session=session, upsert=not marker and not owner)
        if not result.modified_count and result.upserted_id is None:
            raise RuntimeError("Deposit wallet changed or no longer exists")
        return ref

    try:
        return _transaction(wallets, commit)
    except DuplicateKeyError:
        if receipts.find_one({"_id": ref, "tx_id": tx_id, "status": "credited"}, {"_id": 1}):
            return None
        raise


def apply_observation(wallets, sync, key, previous, balance, uid, symbol, *, credit):
    """Consume one balance snapshot once. Read previous BEFORE requesting the RPC balance."""
    if not math.isfinite(balance) or balance < 0:
        raise ValueError("Invalid observed balance")
    amount = balance - (previous or {}).get("bal", 0.0)
    if credit:
        _validate(uid, symbol, amount)
    revision = uuid4().hex

    def commit(session):
        state = {"bal": balance, "deposit_revision": revision, "last_update": datetime.now(timezone.utc)}
        if previous is None:
            if sync.find_one({"_id": key}, {"_id": 1}, session=session):
                return False
            sync.insert_one({"_id": key, **state}, session=session)
        else:
            expected = {"_id": key, "bal": previous.get("bal"),
                        "deposit_revision": previous.get("deposit_revision")}
            if not sync.update_one(expected, {"$set": state}, session=session).modified_count:
                return False
        if credit:
            if not wallets.update_one({"user_id": uid}, {"$inc": {symbol: amount}},
                                      session=session).modified_count:
                raise RuntimeError("Missing deposit wallet")
        return credit

    try:
        return _transaction(wallets, commit)
    except DuplicateKeyError:
        if previous is None and sync.find_one({"_id": key}, {"_id": 1}):
            return False
        raise
