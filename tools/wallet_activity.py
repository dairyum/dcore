"""Read-only views over wallet receipts, transaction records and log failures."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import re

from tools.history_ui import history_csv_amount, history_network, history_transaction, token_symbol

HISTORY_LIMIT = 100
KINDS = {"deposit", "withdrawal", "tip", "nft"}
STATUSES = {"processing", "pending", "review", "refunded", "credited", "submitted", "confirmed", "reversed"}
NETWORK_ALIASES = {"btc": "lightning", "sats": "lightning", "ln": "lightning", "arbitrum_one": "arbitrum",
                   "op": "optimism", "avax": "avalanche", "trx": "tron", "toncoin": "ton",
                   "dogecoin": "doge", "litecoin": "ltc", "basechain": "base"}


@dataclass(frozen=True)
class HistoryFilters:
    start: datetime
    end: datetime
    token: str = ""
    network: str = ""
    status: str = ""
    kind: str = ""


def parse_filters(raw, today=None):
    options = {}
    for item in raw.split():
        key, sep, value = item.lower().partition("=")
        if not sep or not value or key not in {"since", "until", "token", "network", "status", "kind"} or key in options:
            raise ValueError("Use filters like `token=NOVO network=wax status=credited since=2026-12-01`.")
        options[key] = value
    try:
        if any(not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", options[key])
               for key in ("since", "until") if key in options):
            raise ValueError("Invalid date format")
        last = date.fromisoformat(options["until"]) if "until" in options else (today or datetime.now(timezone.utc).date())
        first = date.fromisoformat(options["since"]) if "since" in options else last - timedelta(days=29)
        end = datetime.combine(last + timedelta(days=1), time.min, timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("Use valid UTC dates in YYYY-MM-DD format.") from None
    if first > last:
        raise ValueError("The start date must not be after the end date.")
    token = options.get("token", "").upper()
    network = options.get("network", "")
    status = options.get("status", "")
    kind = options.get("kind", "")
    if token and not re.fullmatch(r"[A-Z0-9]{1,12}", token):
        raise ValueError("Enter a valid token symbol.")
    if network and not re.fullmatch(r"[a-z0-9_]{1,24}", network):
        raise ValueError("Enter a valid network, for example wax, bnb or dcore.")
    if status and status not in STATUSES:
        raise ValueError("Status options: " + ", ".join(sorted(STATUSES)))
    if kind and kind not in KINDS:
        raise ValueError("Type options: deposit, withdrawal, tip, nft.")
    return HistoryFilters(datetime.combine(first, time.min, timezone.utc), end, token,
                          NETWORK_ALIASES.get(network, network), status, kind)


def receipt_status(row, now):
    if row.get("reversed_by"):
        return "reversed"
    status = row.get("status", "unknown")
    if status == "processing" and row["created"].replace(tzinfo=timezone.utc) <= now - timedelta(minutes=2):
        return "review"
    return status


def receipt_query(uid, filters, now):
    kinds = ["deposit", "withdrawal", "withdraw"]
    if filters.kind == "withdrawal":
        kinds = ["withdrawal", "withdraw"]
    elif filters.kind:
        kinds = [filters.kind]
    query = {"user_id": str(uid), "kind": {"$in": kinds},
             "created": {"$gte": filters.start, "$lt": filters.end}}
    if filters.token:
        query["token"] = filters.token
    if filters.network:
        query["network"] = {"$in": [filters.network, *(k for k, v in NETWORK_ALIASES.items() if v == filters.network)]}
    if filters.status == "reversed":
        query["reversed_by"] = {"$exists": True, "$nin": [None, "", False]}
    elif filters.status:
        query["reversed_by"] = {"$in": [None, "", False]}
        cutoff = now - timedelta(minutes=2)
        if filters.status == "review":
            query["$or"] = [{"status": "review"}, {"status": "processing", "created": {"$lte": cutoff}}]
        else:
            query["status"] = filters.status
            if filters.status == "processing":
                query["created"]["$gt"] = cutoff
    return query


def wallet_history(db, uid, filters, now=None):
    uid = str(uid)
    now = now or datetime.now(timezone.utc)
    result = []
    if filters.kind not in {"tip", "nft"}:
        fields = {key: 1 for key in ("kind", "network", "token", "amount", "status", "tx_id", "created", "reversed_by")}
        records = db["wallet_operation_receipts"].find(receipt_query(uid, filters, now), fields)
        for row in records.sort([("created", -1), ("_id", -1)]).limit(HISTORY_LIMIT + 1):
            result.append(dict(kind="deposit" if row["kind"] == "deposit" else "withdrawal",
                               network=history_network(row), token=token_symbol(row), amount=history_csv_amount(row.get("amount")),
                               status=receipt_status(row, now), tx=row.get("tx_id"), reference=str(row["_id"]),
                               date=row["created"].replace(tzinfo=timezone.utc), internal=False))

    if (filters.kind not in {"deposit", "withdrawal"} and filters.network in {"", "dcore"}
            and filters.status in {"", "confirmed"}):
        tip_types = ["tip", "tipa"] if filters.kind != "nft" else []
        types = tip_types + (["nft_sale"] if filters.kind != "tip" else [])
        selector = {"type": {"$in": types}, "status": "confirmed",
                    "timestamp": {"$gte": filters.start.isoformat(), "$lt": filters.end.isoformat()},
                    "$or": [{"from": uid}]}
        if tip_types:
            selector["$or"].extend([
                {"type": {"$in": tip_types}, "recipient_ids": uid},
                {"type": {"$in": tip_types}, "recipient_ids": {"$exists": False},
                 "to": {"$regex": rf"(?:^|,){re.escape(uid)}(?:,|$)"}},
            ])
        if filters.token:
            selector["token"] = filters.token
        fields = {key: 1 for key in ("type", "from", "to", "amount", "amount_per_recipient", "token",
                                      "timestamp", "tx_hash", "asset_ids")}
        rows = db["transactions"].find(selector, fields)
        for row in rows.sort([("timestamp", -1), ("_id", -1)]).limit(HISTORY_LIMIT + 1):
            incoming = row.get("from") != uid
            is_tip = row["type"] in {"tip", "tipa"}
            amount = row.get("amount")
            if incoming:
                amount = row.get("amount_per_recipient")
                if amount is None:
                    recipients = str(row.get("to") or "").split(",")
                    if len(recipients) < 20:
                        total = history_csv_amount(row.get("amount"))
                        amount = Decimal(total) / len(recipients) if total else None
            try:
                when = datetime.fromisoformat(row["timestamp"])
                when = when.astimezone(timezone.utc) if when.tzinfo else when.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            receipt = str(row.get("tx_hash") or row["_id"])
            # A received anonymous tip can be inspected without exposing the sender or the shared ledger identifier.
            if row["type"] == "tipa" and incoming:
                receipt = None
            result.append(dict(kind=("tip_received" if incoming else "tip_sent") if is_tip else "nft",
                               network="dcore", token=token_symbol(row), amount=history_csv_amount(amount),
                               status="confirmed", tx=None, reference=receipt, date=when, internal=True,
                               assets=row.get("asset_ids", []) if not is_tip else []))
    result.sort(key=lambda row: row["date"], reverse=True)
    return result[:HISTORY_LIMIT], len(result) > HISTORY_LIMIT


def wallet_health(db, now=None):
    now = now or datetime.now(timezone.utc)
    receipts = db["wallet_operation_receipts"]
    withdrawals = {"kind": {"$in": ["withdrawal", "withdraw"]},
                   "status": {"$in": ["pending", "processing", "review"]}}
    reviews = db["wallet_deposit_reviews"]
    deposit_review = {"kind": "deposit", "status": "review"}
    failures = db["wallet_log_failures"]
    recent = {"created": {"$gte": now - timedelta(days=7)}}
    return {
        "withdrawals": receipts.count_documents(withdrawals),
        "deposit_reviews": receipts.count_documents(deposit_review) + reviews.count_documents({"status": "review"}),
        "log_failures": failures.count_documents(recent),
        "withdrawal_rows": list(receipts.find(withdrawals).sort("created", -1).limit(5)),
        "deposit_rows": list(receipts.find(deposit_review).sort("created", -1).limit(5)),
        "ambiguous_rows": list(reviews.find({"status": "review"}).sort("created", -1).limit(5)),
        "failure_rows": list(failures.find(recent).sort("created", -1).limit(5)),
    }
