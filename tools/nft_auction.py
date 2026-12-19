"""Transactional NFT auctions. Bid collateral is held until settlement."""
from datetime import timedelta
from decimal import Decimal
import math
from uuid import uuid4

from tools.nft_listing_rules import ListingRuleError, exact_amount, token_precision, utc
from tools.nft_web_market import listings

MAX_BIDDERS = 100


def value(raw):
    return Decimal(str(raw))


def move_wallet(db, user, token, delta, session):
    wallets = db["wallets"]
    row = wallets.find_one({"user_id": user}, {token: 1}, session=session)
    if not row:
        if delta < 0:
            raise ListingRuleError("Create a wallet before bidding.")
        wallets.update_one({"user_id": user}, {"$inc": {token: float(delta)}}, upsert=True, session=session)
        return
    balance = row.get(token, 0)
    if type(balance) not in (float, int) or not math.isfinite(balance):
        raise ListingRuleError("The wallet balance is unavailable.")
    updated = value(balance) + delta
    if updated < 0:
        raise ListingRuleError(f"Insufficient {token} balance to reserve your bid.")
    new_amount = float(updated)
    if not math.isfinite(new_amount) or new_amount == balance:
        raise ListingRuleError("The amount cannot be represented at this wallet balance.")
    guard = {token: balance} if token in row else {token: {"$exists": False}}
    if not wallets.update_one({"_id": row["_id"], **guard},
                              {"$set": {token: new_amount}}, session=session).modified_count:
        raise ListingRuleError("Wallet changed. Try again.")


def open_auction(db, seller, asset_id, raw, token, hours, guild_id, session):
    if not 1 <= hours <= 168:
        raise ListingRuleError("Choose 1–168 hours.")
    precision = token_precision(db, token, session)
    minimum = exact_amount(raw, precision)
    if not db["wallets"].find_one({"user_id": seller}, {"_id": 1}, session=session):
        raise ListingRuleError("Create a DCORE wallet before opening an auction.")
    blocked = listings(db, session)["collection"]
    guard = {"asset_id": asset_id, "user_id": seller, "status": "deposited",
             "keep_owner": {"$ne": seller}, "collection": blocked}
    nft = db["user_nfts"].find_one(guard, session=session)
    if not nft:
        raise ListingRuleError("Choose an available, unprotected NFT from your inventory.")
    auction = {"_id": uuid4().hex[:12], "seller": seller, "asset": asset_id,
               "asset_doc": nft["_id"], "name": str(nft.get("name") or "NFT")[:120], "token": token,
               "precision": precision, "minimum": str(minimum), "bids": {}, "state": "open",
               "guild_id": guild_id, "ends": utc() + timedelta(hours=hours)}
    locked = db["user_nfts"].update_one({"_id": nft["_id"], **guard},
        {"$set": {"status": "auction_locked", "auction_id": auction["_id"]}}, session=session)
    if not locked.modified_count:
        raise ListingRuleError("The NFT changed before it could be reserved.")
    db["nft_auctions"].insert_one(auction, session=session)
    return auction


def place_bid(db, ref, guild_id, bidder, raw, session):
    auctions = db["nft_auctions"]
    guard = {"_id": ref, "guild_id": guild_id, "state": "open", "ends": {"$gt": utc()}}
    row = auctions.find_one(guard, session=session)
    if not row:
        raise ListingRuleError("This auction is not open in this server.")
    if bidder == row["seller"]:
        raise ListingRuleError("You cannot bid on your own auction.")
    if not db["user_nfts"].find_one({"_id": row["asset_doc"], "auction_id": ref, "status": "auction_locked",
                                    "collection": listings(db, session)["collection"]}, {"_id": 1}, session=session):
        raise ListingRuleError("The NFT is no longer eligible for this auction.")
    price = exact_amount(raw, row["precision"])
    if price < value(row["minimum"]) or (row.get("highest") and price <= value(row["highest"])):
        raise ListingRuleError(f"Meet the minimum and exceed the current bid of {row.get('highest') or row['minimum']} {row['token']}.")
    previous = row["bids"].get(bidder)
    if previous is None and len(row["bids"]) >= MAX_BIDDERS:
        raise ListingRuleError("This auction has reached its bidder limit.")
    move_wallet(db, bidder, row["token"], -(price - value(previous or 0)), session)
    guard["ends"] = {"$gt": utc()}
    updates = {"highest": str(price), "winner": bidder, "bids": {**row["bids"], bidder: str(price)}}
    if not auctions.update_one(guard, {"$set": updates}, session=session).modified_count:
        raise ListingRuleError("The auction closed before your bid was saved.")
    return {**row, **updates}


def close_auction(db, reference, session, *, cancel_by=None):
    auctions = db["nft_auctions"]
    selector = {"_id": reference}
    if cancel_by is not None:
        selector["seller"] = cancel_by
    row = auctions.find_one(selector, session=session)
    if not row:
        raise ListingRuleError("Auction not found.")
    if row["state"] != "open":
        return row
    stamp = utc()
    ended = row["ends"].replace(tzinfo=stamp.tzinfo) <= stamp
    if cancel_by is not None and (row["bids"] or ended):
        raise ListingRuleError("Only auctions still open without bids can be cancelled.")
    if cancel_by is None and not ended:
        raise ListingRuleError("The auction has not ended yet.")
    assets = db["user_nfts"]
    guard = {"_id": row["asset_doc"], "user_id": row["seller"],
             "status": "auction_locked", "auction_id": reference}
    eligible = assets.find_one({**guard, "collection": listings(db, session)["collection"]}, {"_id": 1}, session=session)
    winner = row.get("winner") if eligible and cancel_by is None else None
    state = "sold" if winner else "cancelled" if cancel_by is not None or not eligible else "unsold"
    receipt = f"auction-{reference}" if winner else None
    update = {"$set": {"status": "deposited"}, "$unset": {"auction_id": ""}}
    if winner:
        amount = value(row["bids"][winner])
        update["$set"].update(user_id=winner, sold_at=stamp.isoformat(), sold_to=winner,
                              last_sale_price=float(amount), last_sale_token=row["token"])
        update["$push"] = {"nft_history": {"kind": "sale", "from": row["seller"],
                                           "to": winner, "at": stamp.isoformat(), "receipt": receipt}}
    moved = assets.update_one(guard, update, session=session)
    if winner and not moved.modified_count:
        raise ListingRuleError("The NFT could not be transferred. Settlement will be retried.")
    for bidder, held in row["bids"].items():
        if bidder != winner:
            move_wallet(db, bidder, row["token"], value(held), session)
    if winner:
        move_wallet(db, row["seller"], row["token"], amount, session)
        db["transactions"].insert_one({
            "_id": receipt, "tx_hash": receipt, "type": "nft_sale", "status": "confirmed",
            "from": winner, "to": row["seller"], "user_id": winner, "token": row["token"],
            "amount": float(amount), "timestamp": stamp.isoformat(), "timestamp_epoch": int(stamp.timestamp()),
            "asset_ids": [row["asset"]], "source": "discord_auction",
        }, session=session)
        db["nft_role_refresh"].insert_one({"_id": receipt, "users": [winner, row["seller"]]}, session=session)
    updates = {"state": state, "settled_at": stamp, "receipt": receipt, "winner": winner}
    if not auctions.update_one({"_id": reference, "state": "open"}, {"$set": updates}, session=session).modified_count:
        raise ListingRuleError("Auction changed during settlement.")
    return {**row, **updates}
