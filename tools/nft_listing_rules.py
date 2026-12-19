"""Listing expiration and seller coupons shared by NFT market entry points."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import re
from secrets import token_hex


class ListingRuleError(ValueError):
    pass


def utc():
    return datetime.now(timezone.utc)


def active_deadline(now=None):
    # Wrap this in AND so search, cursor and scope selectors can still use OR.
    return {"$and": [{"$or": [{"listing_expires": {"$exists": False}},
                              {"listing_expires": {"$gt": now or utc()}}]}]}


def active_listing(row, now):
    expires = row.get("listing_expires")
    return row.get("status") == "market_locked" and (
        "listing_expires" not in row or isinstance(expires, datetime) and
        (expires if expires.tzinfo else expires.replace(tzinfo=timezone.utc)) > now
    )


LISTING_FIELDS = ("listing_id", "listed_at", "list_price", "list_token", "store_guild", "listing_expires")
REMOVE_LISTING = {key: "" for key in LISTING_FIELDS}


def set_deadline(db, owner, asset_id, deadline):
    query = {"asset_id": asset_id, "user_id": owner, "status": "market_locked", **active_deadline()}
    update = {"$set": {"listing_expires": deadline}} if deadline else {"$unset": {"listing_expires": ""}}
    if not db["user_nfts"].update_one(query, update).matched_count:
        raise ListingRuleError("Choose one of your active fixed-price listings.")


def expire_listings(db, now=None):
    cutoff = now or utc()
    return db["user_nfts"].update_many(
        {"status": "market_locked", "listing_expires": {"$lte": cutoff}},
        {"$set": {"status": "deposited"}, "$unset": REMOVE_LISTING},
    ).modified_count


def token_precision(db, token, session=None):
    if not re.fullmatch(r"[A-Z0-9]{1,12}", token):
        raise ListingRuleError("Enter a valid token symbol.")
    record = db["tokens"].find_one({"symbol": token}, session=session)
    precision = record.get("precision", 8) if record else None
    if type(precision) is not int or not 0 <= precision <= 18:
        raise ListingRuleError("That token is unavailable or has invalid precision.")
    return precision


def exact_amount(raw, precision):
    try:
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,18})?", raw):
            raise ValueError
        amount = Decimal(raw)
        if not 0 < amount <= 1_000_000_000 or amount != amount.quantize(Decimal(1).scaleb(-precision)):
            raise ValueError
        if Decimal(str(float(amount))) != amount:
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ListingRuleError(f"Enter a positive amount up to 1 billion with at most {precision} supported decimal places.") from None
    return amount


def create_coupon(db, owner, assets, percent, hours, max_uses, session):
    if not (1 <= percent <= 90 and 1 <= hours <= 720 and 1 <= max_uses <= 500):
        raise ListingRuleError("Use 1–90% off, 1–720 hours and 1–500 uses.")
    query = {"user_id": owner, "asset_id": {"$in": assets}, "status": "market_locked",
             "listing_id": {"$type": "string"}, **active_deadline()}
    selected = list(db["user_nfts"].find(query, {"listing_id": 1}, session=session))
    if len(selected) != len(assets):
        raise ListingRuleError("Coupons only apply to your own active listings.")
    row = {"_id": token_hex(6).upper(), "seller": owner, "listing_ids": [r["listing_id"] for r in selected],
           "percent": percent, "expires": utc() + timedelta(hours=hours), "limit": max_uses,
           "uses": 0, "active": True, "assets": assets}
    db["nft_coupons"].insert_one(row, session=session)
    return row


def coupon_prices(db, code, rows, session=None):
    coupon = db["nft_coupons"].find_one({"_id": code, "active": True, "expires": {"$gt": utc()}}, session=session)
    if not coupon or coupon["uses"] >= coupon["limit"]:
        raise ListingRuleError("This coupon is expired, disabled or out of uses.")
    discounted = {}
    for row in rows:
        listing = row["listing_id"]
        if listing in coupon["listing_ids"] and row["user_id"] == coupon["seller"]:
            unit = Decimal(1).scaleb(-token_precision(db, row["list_token"], session))
            base = Decimal(str(row["list_price"]))
            if base > 1_000_000_000:
                raise ListingRuleError("Coupons support asking prices up to 1 billion tokens.")
            price = (base * (100 - coupon["percent"]) / 100).quantize(unit, ROUND_DOWN)
            if price <= 0 or Decimal(str(float(price))) != price:
                raise ListingRuleError("The discounted price is outside the supported token precision.")
            discounted[listing] = format(price.normalize(), "f")
    if not discounted:
        raise ListingRuleError("This coupon does not apply to any item in your cart.")
    return discounted


def consume_coupon(db, code, session):
    coupon = db["nft_coupons"].find_one({"_id": code, "active": True, "expires": {"$gt": utc()}}, session=session)
    if not coupon or not db["nft_coupons"].update_one(
        {"_id": code, "active": True, "expires": {"$gt": utc()}, "uses": {"$lt": coupon["limit"]}},
        {"$inc": {"uses": 1}}, session=session,
    ).modified_count:
        raise ListingRuleError("This coupon is no longer available.")
