"""A buyer's cart and atomic settlement through the existing NFT market flow."""
from datetime import datetime, timezone
from decimal import Decimal
import re
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from tools.nft_listing_rules import ListingRuleError, consume_coupon, coupon_prices
from tools.nft_web_market import MarketError, deliver_sale, listings, receipt_id, review, terms

MAX_ITEMS = 5
ASSET = re.compile(r"[1-9][0-9]{0,19}")


class CartChanged(MarketError):
    pass


def parse_assets(text):
    ids = text.replace(",", " ").split()
    if not 1 <= len(ids) <= MAX_ITEMS or len(set(ids)) != len(ids) or not all(ASSET.fullmatch(i) for i in ids):
        raise MarketError("Enter up to five different numeric NFT asset IDs.")
    return ids


def read_cart(db, uid, session=None):
    return db["nft_carts"].find_one({"_id": uid}, session=session) or {"items": [], "revision": None}


def current_items(db, uid, asset_ids, session=None):
    rows, unavailable = [], []
    active = listings(db, session)
    for asset in asset_ids:
        candidate = db["user_nfts"].find_one({**active, "asset_id": asset}, session=session)
        if not candidate:
            unavailable.append(asset)
            continue
        try:
            row, _ = review(db, uid, candidate["listing_id"], session)
        except MarketError:
            unavailable.append(asset)
            continue
        if str(row["asset_id"]) != asset:
            unavailable.append(asset)
        else:
            rows.append(row)
    return rows, unavailable


def change_cart(db, uid, action, assets=()):
    collection = db["nft_carts"]
    for _ in range(4):
        before = read_cart(db, uid)
        items = before["items"]
        if action == "add":
            combined = list(dict.fromkeys([*items, *assets]))
            if len(combined) > MAX_ITEMS:
                raise MarketError("Your cart can hold at most five NFTs.")
            rows, invalid = current_items(db, uid, combined)
            if invalid:
                raise MarketError("Unavailable or not eligible: " + ", ".join(invalid) + ". Remove unavailable items to continue.")
            if len({r["list_token"] for r in rows}) != 1:
                raise MarketError("All items must use the same token.")
        elif action == "remove":
            combined = [asset for asset in items if asset not in assets]
        else:
            combined = []
        if combined == items:
            return
        try:
            result = collection.update_one({"_id": uid, "revision": before["revision"]},
                                           {"$set": {"items": combined, "revision": uuid4().hex}},
                                           upsert=before["revision"] is None)
        except DuplicateKeyError:
            continue
        if result.modified_count or result.upserted_id is not None:
            return
    raise MarketError("The cart was changed elsewhere. Open it again and retry.")


def inspect_cart(db, uid, session=None, *, coupon=None):
    cart = read_cart(db, uid, session)
    rows, unavailable = current_items(db, uid, cart["items"], session) if cart["items"] else ([], [])
    currencies = {row["list_token"] for row in rows}
    payable = bool(rows and not unavailable and len(currencies) == 1 and len(rows) <= MAX_ITEMS)
    checkout = {"buyer": uid, "revision": cart["revision"],
                "terms": [terms(row, uid) for row in rows]} if payable else None
    if coupon and not payable:
        raise ListingRuleError("Add eligible items in one currency before applying a coupon.")
    discounted = coupon_prices(db, coupon, rows, session) if coupon else {}
    if coupon:
        checkout["coupon"] = coupon
        checkout["discounted"] = discounted
    total = None
    if payable:
        total = sum((Decimal(discounted.get(row["listing_id"], str(row["list_price"]))) for row in rows), Decimal(0))
        rows = [{**row, "cart_price": discounted.get(row["listing_id"], str(row["list_price"]))} for row in rows]
    return rows, unavailable, checkout, total


def buy_cart(db, checkout, session):
    uid, revision = checkout["buyer"], checkout["revision"]
    receipts = db["nft_cart_receipts"]
    existing = receipts.find_one({"_id": revision, "buyer": uid}, session=session)
    if existing:
        return existing
    coupon = checkout.get("coupon")
    try:
        rows, _, latest, total = inspect_cart(db, uid, session, coupon=coupon)
    except ListingRuleError as exc:
        raise CartChanged(str(exc) + " Review a new quote to continue.") from exc
    if latest != checkout or not latest:
        raise CartChanged("The cart or a listing changed. Review the updated cart before confirming again.")
    token = rows[0]["list_token"]
    wallet = db["wallets"].find_one({"user_id": uid}, {token: 1}, session=session)
    balance = Decimal(str(wallet.get(token, 0))) if wallet else Decimal(0)
    if balance < total:
        raise MarketError(f"Insufficient {token} balance. Nothing was charged.")
    sales = db["transactions"]
    if any(sales.find_one({"_id": receipt_id(quote)}, {"_id": 1}, session=session) for quote in checkout["terms"]):
        raise CartChanged("A listing was already purchased. Review the updated cart before confirming again.")
    # Lock against simultaneous cart edits/checkouts in the same database transaction as the sales.
    cleared = db["nft_carts"].update_one({"_id": uid, "revision": revision},
        {"$set": {"items": [], "revision": uuid4().hex}}, session=session)
    if not cleared.modified_count:
        raise CartChanged("The cart changed. Review the updated cart before confirming again.")
    debit = db["wallets"].update_one({"_id": wallet["_id"], token: wallet[token]},
        {"$set": {token: float(balance - total)}}, session=session)
    if not debit.modified_count:
        raise MarketError("Could not debit the cart total. Nothing was purchased.")
    if coupon:
        try:
            consume_coupon(db, coupon, session)
        except ListingRuleError as exc:
            raise CartChanged(str(exc)) from exc
    purchased = [deliver_sale(db, row, uid, receipt_id(quote), session, source="discord_cart",
                              paid_price=float(row["cart_price"]) if row["listing_id"] in checkout.get("discounted", {}) else None,
                              coupon=coupon if row["listing_id"] in checkout.get("discounted", {}) else None)
                 for row, quote in zip(rows, checkout["terms"])]
    result = {"_id": revision, "buyer": uid, "items": [str(row["asset_id"]) for row in rows],
              "sales": purchased, "token": token, "total": format(total, "f"), "created": datetime.now(timezone.utc)}
    receipts.insert_one(result, session=session)
    return result
