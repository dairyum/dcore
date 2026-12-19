"""Public listings and authenticated custody purchases for the dashboard."""
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pymongo.errors import PyMongoError
from tools.nft_listing_rules import REMOVE_LISTING, active_deadline, utc

PAGE_SIZE = 16


class MarketError(Exception):
    pass


def listings(db, session=None):
    config = db["nft_config"].find_one({"_id": "blocked_collections"}, session=session) or {}
    blocked = [*os.getenv("NFT_BLOCKED_COLLECTIONS", "").split(","), *config.get("collections", [])]
    return {"status": "market_locked", "collection": {"$nin": [v.strip() for v in blocked if v.strip()]},
            "listing_id": {"$exists": True}, "list_price": {"$gt": 0}, **active_deadline()}


def card(row):
    data = (row.get("data") or {}).get("data") or {}
    image = row.get("image") or row.get("img") or data.get("img") or data.get("image")
    if not isinstance(image, str) or not image:
        image = None
    elif not image.startswith("https://"):
        image = "https://ipfs.io/ipfs/" + image.removeprefix("ipfs://")
    result = {"asset_id": row["asset_id"], "listing_id": row["listing_id"],
            "name": str(row.get("name") or "NFT")[:150], "img": image,
            "collection_name": row.get("collection"), "rarity": row.get("rarity"),
            "template": row.get("template_id"), "price": row["list_price"],
            "currency": row["list_token"], "listed_at": str(row.get("listed_at") or "")}
    if isinstance(row.get("listing_expires"), datetime):
        result["expires_at"] = row["listing_expires"].replace(tzinfo=timezone.utc).isoformat()
    return result


def review(db, uid, listing_id, session=None):
    row = db["user_nfts"].find_one({**listings(db, session), "listing_id": listing_id}, session=session)
    if not row or not row.get("user_id") or not row.get("asset_id"):
        raise MarketError("Listing unavailable. Refresh the market.")
    if str(row["user_id"]) == uid:
        raise MarketError("You cannot buy your own listing.")
    token, price = row.get("list_token"), row.get("list_price")
    if (not isinstance(token, str) or not re.fullmatch("[A-Z0-9]{1,12}", token)
            or type(price) not in (float, int) or not math.isfinite(price) or price <= 0
            or not db["tokens"].find_one({"symbol": token}, session=session)):
        raise MarketError("This price or payment token is unavailable.")
    wallet = db["wallets"].find_one({"user_id": uid}, {token: 1}, session=session)
    if not wallet:
        raise MarketError("Create a DCORE wallet with /register in Discord first.")
    balance = wallet.get(token, 0)
    if type(balance) not in (int, float) or not math.isfinite(balance):
        raise MarketError("Balance unavailable.")
    return row, balance


def terms(row, uid):
    snapshot = {"seller": str(row["user_id"]), "document": str(row["_id"]), **card(row)}
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return {"buyer": uid, "listing_id": row["listing_id"], "snapshot": digest}


def receipt_id(quote):
    return hashlib.sha256(f"web-nft:{quote['listing_id']}:{quote['buyer']}".encode()).hexdigest()


def settle(db, quote, session, *, source="dashboard"):
    uid = quote["buyer"]
    receipt = receipt_id(quote)
    if db["transactions"].find_one({"_id": receipt, "from": uid, "status": "confirmed"}, session=session):
        return receipt
    row, balance = review(db, uid, quote["listing_id"], session)
    if terms(row, uid) != quote:
        raise MarketError("Listing changed. Review the new terms before paying.")
    token, price = row["list_token"], row["list_price"]
    if balance < price:
        raise MarketError("Insufficient DCORE balance.")
    debit = db["wallets"].update_one({"user_id": uid, token: {"$gte": price}},
                                     {"$inc": {token: -price}}, session=session)
    if not debit.modified_count:
        raise MarketError("Could not debit the exact price.")
    return deliver_sale(db, row, uid, receipt, session, source=source)


def deliver_sale(db, row, uid, receipt, session, *, source, paid_price=None, coupon=None):
    """Transfer a reviewed listing and credit its seller after the caller debits the buyer in the same transaction."""
    token, seller = row["list_token"], row["user_id"]
    price = row["list_price"] if paid_price is None else paid_price
    now = utc()
    stamp = now.isoformat()
    selector = {k: row[k] for k in ("_id", "status", "listing_id", "user_id", "list_token", "list_price", "asset_id")}
    changed = db["user_nfts"].update_one({**selector, **active_deadline(now)}, {
        "$set": {"user_id": uid, "status": "deposited", "sold_at": stamp, "sold_to": uid,
                 "last_sale_price": price, "last_sale_token": token},
        "$unset": REMOVE_LISTING,
        "$push": {"nft_history": {"kind": "sale", "from": seller, "to": uid, "at": stamp, "receipt": receipt}},
    }, session=session)
    if not changed.modified_count:
        raise MarketError("Listing already sold or withdrawn.")
    credit = db["wallets"].update_one({"user_id": seller}, {"$inc": {token: price}}, upsert=True, session=session)
    if not credit.modified_count and credit.upserted_id is None:
        raise MarketError("Could not credit the seller.")
    db["nft_role_refresh"].insert_one({"_id": receipt, "users": [uid, seller]}, session=session)
    db["transactions"].insert_one({
        "_id": receipt, "tx_hash": receipt, "type": "nft_sale", "status": "confirmed",
        "user_id": uid, "from": uid, "to": seller, "token": token, "amount": price,
        "timestamp": stamp, "timestamp_epoch": int(now.timestamp()), "asset_ids": [row["asset_id"]],
        "listing_id": row["listing_id"], "source": source,
        **({"coupon": coupon, "original_price": row["list_price"]} if coupon else {}),
    }, session=session)
    return receipt


def commit(db, quote):
    with db.client.start_session() as session:
        return session.with_transaction(lambda active: settle(db, quote, active))


def market_routes(db, current_user, base_url):
    bp = Blueprint("nft_market", __name__, url_prefix="/api/nft-market")

    @bp.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @bp.errorhandler(MarketError)
    def conflict(error):
        return jsonify(error=str(error)), 409

    @bp.errorhandler(PyMongoError)
    def unavailable(error):
        current_app.logger.warning("NFT market database error: %s", type(error).__name__)
        return jsonify(error="Market unavailable. Check your purchase history before trying again."), 503

    @bp.get("")
    def catalog():
        page = max(1, min(request.args.get("page", 1, type=int), 10000))
        query = listings(db)
        search = request.args.get("q", "").strip()[:80]
        if search:
            pattern = re.compile(re.escape(search), re.I)
            query["$or"] = [{key: pattern} for key in ("name", "collection", "rarity", "asset_id", "template_id")]
        token = request.args.get("token", "").strip().upper()
        if token:
            query["list_token"] = token[:12]
        order = {"low": ("list_price", 1), "high": ("list_price", -1)}.get(request.args.get("sort"), ("listed_at", -1))
        collection = db["user_nfts"]
        fields = {key: 1 for key in ("asset_id", "listing_id", "name", "img", "image", "collection", "rarity",
                                       "template_id", "list_price", "list_token", "listed_at", "listing_expires",
                                       "data.data.img", "data.data.image")}
        rows = collection.find(query, fields).sort([order, ("_id", -1)]).skip((page-1)*PAGE_SIZE).limit(PAGE_SIZE)
        return jsonify(items=[card(row) for row in rows], total=collection.count_documents(query),
                       page=page, page_size=PAGE_SIZE)

    @bp.post("/<action>")
    def purchase(action):
        origin = request.headers.get("Origin", "")
        if (origin not in {request.host_url.rstrip("/"), base_url.rstrip("/")} or not origin
                or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                or not request.is_json or request.headers.get("X-DCORE-Market") != "1"):
            return jsonify(error="Invalid purchase request."), 403
        if request.content_length is None or request.content_length > 4096:
            return jsonify(error="Invalid request."), 400
        user = current_user()
        if not user:
            return jsonify(error="Sign in with Discord again."), 401
        uid = str(user["user_id"])
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not current_app.secret_key:
            return jsonify(error="Invalid request."), 400
        signer = URLSafeTimedSerializer(current_app.secret_key, salt="nft-market-v1")
        if action == "review":
            listing_id = body.get("listing_id")
            if not isinstance(listing_id, str) or not re.fullmatch("[a-f0-9]{32}", listing_id):
                return jsonify(error="Invalid listing."), 400
            row, balance = review(db, uid, listing_id)
            return jsonify(item=card(row), balance=balance, quote=signer.dumps(terms(row, uid)))
        if action == "buy":
            try:
                quote = signer.loads(str(body.get("quote", "")), max_age=120)
            except BadSignature:
                return jsonify(error="Confirmation expired or invalid. Review the listing again."), 409
            if quote["buyer"] != uid:
                return jsonify(error="This confirmation belongs to another account."), 403
            return jsonify(receipt=commit(db, quote))
        return jsonify(error="Unknown action."), 404

    return bp
