"""AtomicAssets deposits: durable memo routing and custody-checked reconciliation."""
import asyncio
from datetime import datetime, timezone
import logging
import re
import secrets
from time import monotonic

from pymongo.errors import DuplicateKeyError

from tools.nft_actions import NFTActionError
from tools.novopangea import OWNED_STATUSES

log = logging.getLogger(__name__)
VAULT = "tempestgame1"
PAGE_SIZE = 100
LEGACY = re.compile(r"[0-9]{8}")
PERMANENT = re.compile(r"nft-[a-f0-9]{16}")


def inventory_query(user_id):
    return {"user_id": str(user_id), "status": {"$in": [*OWNED_STATUSES, "withdraw_pending"]}}


def milliseconds(value):
    if not value:
        return 0
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not value.tzinfo:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1000)


class DepositMemos:
    def __init__(self, db):
        self.records = db["nft_deposit_memos"]
        self.previous = db["nft_pending_deposits"]
        self.wallets = db["wallets"]

    def indexes(self):
        # _id is the Discord account. Both sides of the mapping are unique.
        self.records.create_index("memo", unique=True)
        self.previous.create_index("memo")
        self.wallets.create_index("wax_memo")

    def _legacy(self, memo):
        """Original temporary codes were valid from expiration minus five minutes."""
        owners, issued = set(), []
        values = [memo, int(memo)] if memo[0] != "0" else [memo]
        for row in self.previous.find({"memo": {"$in": values}}):
            if row.get("bot_wax_address", VAULT) != VAULT or not row.get("user_id"):
                return None, 0
            owners.add(str(row["user_id"]))
            try:
                expiry = milliseconds(row.get("expiration_time"))
            except (TypeError, ValueError, OverflowError):
                return None, 0
            if not expiry:
                return None, 0
            issued.append(expiry - 5 * 60 * 1000)
        for row in self.wallets.find({"wax_memo": {"$in": values}}, {"user_id": 1}):
            if not row.get("user_id"):
                return None, 0
            owners.add(str(row["user_id"]))
        if len(owners) != 1:
            return None, 0
        return owners.pop(), min(issued, default=0)

    def get(self, user_id):
        uid = str(user_id)
        existing = self.records.find_one({"_id": uid})
        if existing:
            return existing["memo"]
        previous = self.previous.find_one({"user_id": uid})
        old = str((previous or {}).get("memo", ""))
        owner, start = self._legacy(old) if LEGACY.fullmatch(old) else (None, 0)
        for attempt in range(5):
            reuse = attempt == 0 and owner == uid and start > 0
            memo = old if reuse else "nft-" + secrets.token_hex(8)
            now = datetime.now(timezone.utc)
            try:
                self.records.insert_one({"_id": uid, "memo": memo, "created_at": now.isoformat(),
                                         "valid_from": start if reuse else milliseconds(now)})
                return memo
            except DuplicateKeyError:
                winner = self.records.find_one({"_id": uid})
                if winner:
                    return winner["memo"]
        raise NFTActionError("Could not reserve a unique deposit memo. Please retry.")

    def resolve(self, memo, received_ms):
        if not (LEGACY.fullmatch(memo) or PERMANENT.fullmatch(memo)):
            return None
        row = self.records.find_one({"memo": memo})
        if row:
            return row["_id"] if received_ms >= row["valid_from"] else None
        if not LEGACY.fullmatch(memo):
            return None
        owner, issued = self._legacy(memo)
        if not owner or received_ms < issued:
            return None
        if issued:
            # Preserve a reliably attributed old NFT memo, even after its old timeout.
            self.get(owner)
            bound = self.records.find_one({"memo": memo})
            if bound and bound["_id"] != owner:
                return None
        return owner


def incoming(asset, transfer, irreversible):
    """Require the latest transfer and current ownership to describe the same receipt."""
    aid = str(asset.get("asset_id", ""))
    if not re.fullmatch(r"[1-9][0-9]{0,18}", aid) or asset.get("owner") != VAULT:
        return None
    if any(row.get("contract", "atomicassets") != "atomicassets" for row in (asset, transfer)):
        return None
    sender = transfer.get("sender_name") or transfer.get("sender")
    recipient = transfer.get("recipient_name") or transfer.get("recipient")
    if not sender or sender == VAULT or recipient != VAULT:
        return None
    if not any(str(item.get("asset_id")) == aid for item in transfer.get("assets") or []):
        return None
    txid = str(transfer.get("txid") or transfer.get("transaction_id") or "").lower()
    if not re.fullmatch("[0-9a-f]{64}", txid):
        return None
    try:
        block = int(transfer.get("created_at_block") or 0)
        received = int(transfer.get("created_at_time") or 0)
        if not 0 < block <= irreversible or block != int(asset.get("transferred_at_block") or 0):
            return None
        if received <= 0 or received != int(asset.get("transferred_at_time") or received):
            return None
        timestamp = datetime.fromtimestamp(received / 1000, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    collection = asset.get("collection") or {}
    name = collection.get("collection_name")
    if not name:
        return None
    data = asset.get("data") or {}
    return {"asset_id": aid, "owner": VAULT, "name": asset.get("name") or data.get("name") or "Unnamed NFT",
            "collection": name, "collection_display": collection.get("name") or name,
            "video": data.get("video"), "imgback": data.get("imgback"), "rarity": data.get("rarity"),
            "image": data.get("img") or data.get("image"), "mint": asset.get("template_mint"),
            "template_id": str((asset.get("template") or {}).get("template_id") or "0"),
            "deposited_at": timestamp, "deposit_block": block, "deposit_txid": txid,
            "deposit_memo": str(transfer.get("memo") or "").strip(), "deposit_sender": sender}


class NFTDeposits:
    def __init__(self, db, api, final_block):
        self.memos = DepositMemos(db)
        self.assets = db["user_nfts"]
        self.config = db["nft_config"]
        self.api, self.final_block = api, final_block
        self.lock = asyncio.Lock()
        self.last_scan = -100.0

    def _candidates(self, ids):
        # Legacy records may store an integer ID. Never guess between duplicates.
        found = {}
        for row in self.assets.find({"asset_id": {"$in": [*ids, *(int(i) for i in ids)]}},
                                    {"asset_id": 1, "status": 1, "user_id": 1, "deposit_txid": 1,
                                     "withdrawn_at": 1, "deposit_block": 1, "transaction_id": 1}):
            key = str(row["asset_id"])
            found[key] = row if key not in found else {}
        return {aid: found.get(aid) for aid in ids if aid not in found
                or found[aid].get("status") == "withdrawn"
                or (found[aid].get("status") == "pending_claim" and not found[aid].get("user_id"))}

    def record(self, data, previous, blocked, requested_by=None):
        """One insert or compare-and-set per asset. Existing sales and locks always win."""
        txid = data["deposit_txid"]
        received = milliseconds(data["deposited_at"])
        if previous is not None:
            status = previous.get("status")
            if status == "withdrawn":
                if (not previous.get("withdrawn_at") or received <= milliseconds(previous["withdrawn_at"])
                        or txid in (previous.get("deposit_txid"), previous.get("transaction_id"))):
                    return None
            elif status != "pending_claim" or previous.get("user_id"):
                return None
            old_block = previous.get("deposit_block") or 0
            if old_block > data["deposit_block"] or (old_block == data["deposit_block"]
                                                     and previous.get("deposit_txid") != txid):
                return None
        owner = self.memos.resolve(data["deposit_memo"], received)
        if requested_by is not None and owner != str(requested_by):
            return None
        row = dict(data, user_id=owner, status="deposited" if owner else "pending_claim")
        if data["collection"] in blocked:
            row.update(status="blocked", attempted_by=owner, user_id=None)
            owner = None
        if previous and not owner and previous.get("deposit_txid") == txid and previous.get("status") == row["status"]:
            return None
        event = {"kind": "deposit", "from": data["deposit_sender"], "to": owner,
                 "at": data["deposited_at"], "txid": txid}
        if previous is None:
            try:
                self.assets.insert_one(dict(row, _id="wax:" + data["asset_id"],
                                            nft_history=[event] if owner else []))
            except DuplicateKeyError:
                return None
        else:
            guard = {field: previous.get(field) for field in
                     ("_id", "asset_id", "status", "user_id", "deposit_txid", "withdrawn_at")}
            if previous.get("status") == "withdrawn":
                row["last_withdrawal_txid"] = previous.get("transaction_id")
            update = {"$set": row, "$unset": {key: "" for key in
                      ("withdrawal_id", "withdraw_to", "withdrawn_at", "withdraw_requested_at",
                       "transaction_id", "keep_owner", "claimed_at", "data")}}
            if owner:
                update["$push"] = {"nft_history": event}
            if not self.assets.update_one(guard, update).modified_count:
                return None
        return row if owner else None

    async def _apply(self, holdings, blocked, requested_by=None):
        assets = {str(a["asset_id"]): a for a in holdings if a.get("owner") == VAULT
                  and re.fullmatch(r"[1-9][0-9]{0,18}", str(a.get("asset_id", "")))}
        candidates = await asyncio.to_thread(self._candidates, list(assets))
        if not candidates:
            return []
        irreversible = await self.final_block()
        credited = []
        ids = list(candidates)
        for start in range(0, len(ids), 20):
            group = ids[start:start + 20]
            transfers = await self.api("/transfers", {"account": VAULT, "asset_id": ",".join(group),
                                       "order": "desc", "sort": "created", "limit": 100})
            latest = {}
            for tx in transfers:
                for item in tx.get("assets") or []:
                    latest.setdefault(str(item.get("asset_id")), tx)
            for aid in group:
                try:
                    tx = latest.get(aid)
                    if not tx and len(transfers) == 100:
                        # A frequently traded asset can crowd out the rest of a batch.
                        matches = await self.api("/transfers", {"account": VAULT, "asset_id": aid, "order": "desc", "limit": 1})
                        tx = matches[0] if matches else None
                    if not tx:
                        continue
                    data = incoming(assets[aid], tx, irreversible)
                    if data:
                        result = await asyncio.to_thread(self.record, data, candidates[aid], blocked, requested_by)
                        if result:
                            credited.append(result)
                except (ValueError, TypeError, AttributeError, OverflowError):
                    log.exception("Malformed NFT metadata for asset %s", aid)
        return credited

    async def scan(self, blocked, *, asset_id=None, requested_by=None, background=False):
        async with self.lock:
            if asset_id is not None:
                if not re.fullmatch(r"[1-9][0-9]{0,18}", asset_id):
                    raise NFTActionError("Enter a numeric WAX asset ID.")
                asset = await self.api("/assets/" + asset_id)
                if str(asset.get("asset_id")) != asset_id:
                    raise NFTActionError("WAX did not return this asset. Try again later.")
                return await self._apply([asset], blocked, requested_by)
            if not background and monotonic() - self.last_scan < 15:
                return []
            params = {"owner": VAULT, "order": "desc", "sort": "transferred", "limit": PAGE_SIZE}
            holdings = await self.api("/assets", dict(params, page=1))
            credited = await self._apply(holdings, blocked)
            self.last_scan = monotonic()
            if background and len(holdings) == PAGE_SIZE:
                # Always check the newest arrivals and advance through older holdings across restarts.
                key = {"_id": "vault_scan_page"}
                progress = await asyncio.to_thread(self.config.find_one, key)
                page = (progress or {}).get("page", 2)
                older = await self.api("/assets", dict(params, page=page))
                credited.extend(await self._apply(older, blocked))
                await asyncio.to_thread(self.config.update_one, key,
                                        {"$set": {"page": page + 1 if len(older) == PAGE_SIZE else 2}}, upsert=True)
            return credited
