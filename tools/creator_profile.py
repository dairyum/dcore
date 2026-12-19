"""Read-only public projections for a creator's opt-in profile."""
from datetime import datetime, timedelta, timezone
import math
import re
from urllib.parse import urlsplit
from tools.nft_listing_rules import active_deadline

PAGE_SIZE = 24
SNOWFLAKE = re.compile(r"[0-9]{15,22}")


def public_image(value):
    if not isinstance(value, str) or len(value) > 1000 or any(c.isspace() for c in value):
        return None
    if value.startswith("ipfs://"):
        value = value[7:].removeprefix("ipfs/")
    if re.fullmatch(r"[A-Za-z0-9]{32,100}(?:/[A-Za-z0-9_.-]+)*", value):
        return "https://ipfs.io/ipfs/" + value
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and not url.username and not url.password:
            return value
    except ValueError:
        pass
    return None


def public_listing(row):
    raw = row.get("data") if isinstance(row.get("data"), dict) else {}
    metadata = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    image = next((url for candidate in (row.get("image"), raw.get("img"), raw.get("image"),
                                         metadata.get("img"), metadata.get("image"))
                  if (url := public_image(candidate))), None)
    price = row.get("list_price")
    return {
        "asset_id": str(row.get("asset_id", "")),
        "name": str(row.get("name") or "Unnamed NFT")[:120],
        "collection": str(row.get("collection") or "")[:40],
        "collection_name": str(row.get("collection_display") or row.get("collection") or "Uncategorized")[:80],
        "image": image, "mint": str(row.get("mint") or raw.get("template_mint") or "")[:20],
        "price": price if isinstance(price, (int, float)) and math.isfinite(price) and price > 0 else None,
        "token": str(row.get("list_token") or "")[:12],
    }


def public_raffle(row, now, *, single=False):
    try:
        closes = datetime.fromisoformat(row["start_time" if single else "closes"])
        if closes.tzinfo is None:
            closes = closes.replace(tzinfo=timezone.utc)
        if single:
            closes += timedelta(seconds=int(row["duration"]))
        guild = str(row["guild_id" if single else "guild"])
        channel = str(row["channel_id" if single else "channel"])
        message = str(row["message_id" if single else "message"])
        winners = 1 if single else int(row["winners"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if closes <= now or not all(SNOWFLAKE.fullmatch(value) for value in (guild, channel, message)):
        return None
    prizes = row.get("prize_names") or []
    return {"closes": closes.isoformat(), "winners": winners,
            "prizes": [str(name)[:80] for name in prizes[:20]],
            "role_required": bool(row.get("role")),
            "url": f"https://discord.com/channels/{guild}/{channel}/{message}"}


def creator_profile(db, creator_id, page, collection=None, *, now=None):
    if not SNOWFLAKE.fullmatch(creator_id):
        return None
    profile = db["nft_creator_profiles"].find_one({"_id": creator_id, "public": True},
                                                 {"name": 1, "avatar": 1})
    if not profile:
        return None
    now = now or datetime.now(timezone.utc)
    active = {"user_id": creator_id, "status": "market_locked", **active_deadline(now)}
    catalog = {**active, "collection": collection} if collection else active
    assets = db["user_nfts"]
    collections = list(assets.aggregate([
        {"$match": active},
        {"$group": {"_id": "$collection", "name": {"$first": "$collection_display"}, "count": {"$sum": 1}}},
        {"$sort": {"count": -1, "_id": 1}}, {"$limit": 50},
    ]))
    listings = list(assets.find(catalog, {
        "_id": 1, "asset_id": 1, "name": 1, "collection": 1, "collection_display": 1, "mint": 1,
        "image": 1, "data.img": 1, "data.image": 1, "data.data.img": 1, "data.data.image": 1,
        "data.template_mint": 1, "list_price": 1, "list_token": 1,
    }).sort([("listed_at", -1), ("_id", -1)]).skip((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1))
    multi = db["nft_multi_raffles"].find(
        {"host": creator_id, "public_profile": True, "status": "open",
         "closes": {"$gt": now.isoformat()}, "message": {"$exists": True}},
        {"closes": 1, "guild": 1, "channel": 1, "message": 1, "prize_names": 1, "winners": 1, "role": 1},
    ).sort("closes", 1).limit(20)
    single = db["nft_airdrops"].find({"host_id": creator_id, "public_profile": True},
        {"start_time": 1, "duration": 1, "guild_id": 1, "channel_id": 1, "message_id": 1, "prize_names": 1}
    ).sort("start_time", -1).limit(20)
    raffles = [result for row in multi if (result := public_raffle(row, now))]
    raffles += [result for row in single if (result := public_raffle(row, now, single=True))]
    return {
        "creator": {"id": creator_id, "name": str(profile.get("name") or "DCORE creator")[:80],
                    "avatar": public_image(profile.get("avatar"))},
        "collections": [{"id": row["_id"], "name": str(row.get("name") or row["_id"])[:80],
                         "count": row["count"]} for row in collections if isinstance(row["_id"], str) and row["_id"]],
        "listings": [public_listing(row) for row in listings[:PAGE_SIZE]],
        "raffles": sorted(raffles, key=lambda raffle: raffle["closes"])[:20],
        "page": page, "has_more": len(listings) > PAGE_SIZE,
    }
