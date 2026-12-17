"""Persistent daily delivery for opt-in price and NFT collection alerts."""
import asyncio
from datetime import datetime, timedelta, timezone

import discord
from pymongo.errors import DuplicateKeyError


async def enqueue_digest(db, owner, source, event_id, message, *, subscription_id, generation):
    now = datetime.now(timezone.utc)
    tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    event = {
        "owner": str(owner), "source": source, "message": message[:220], "due": tomorrow,
        "subscription_id": subscription_id, "generation": generation,
        "check_at": tomorrow, "sent": False,
        "expires": tomorrow + timedelta(days=7),
    }
    try:
        await asyncio.to_thread(db["alert_digest_events"].update_one, {"_id": event_id}, {"$setOnInsert": event}, upsert=True)
    except DuplicateKeyError:
        pass


def current_events(db, owner, rows):
    active = set()
    for kind, collection, filters in (
        ("price", "price_alerts", {"owner": owner, "active": True}),
        ("nft", "nft_follows", {"user": owner}),
    ):
        ids = {row["subscription_id"] for row in rows if row["source"].startswith(kind + ":")}
        if ids:
            for subscription in db[collection].find({**filters, "_id": {"$in": list(ids)}}, {"generation": 1}):
                active.add((kind, subscription["_id"], subscription.get("generation")))
    return [row for row in rows if (row["source"].split(":", 1)[0], row["subscription_id"], row.get("generation")) in active]


async def deliver_digests(bot):
    now = datetime.now(timezone.utc)
    events = bot.db["alert_digest_events"]
    leases = bot.db["alert_digest_leases"]
    owners = await asyncio.to_thread(lambda: list(events.aggregate([
        {"$match": {"sent": False, "check_at": {"$lte": now}}},
        {"$sort": {"due": 1}},
        {"$group": {"_id": "$owner", "oldest": {"$first": "$due"}}},
        {"$sort": {"oldest": 1}},
        {"$limit": 20},
    ])))
    for entry in owners:
        owner = entry["_id"]
        until = now + timedelta(minutes=5)
        try:
            await asyncio.to_thread(leases.update_one, {"_id": owner, "until": {"$lte": now}},
                                    {"$set": {"until": until}}, upsert=True)
        except DuplicateKeyError:
            continue
        rows = await asyncio.to_thread(lambda: list(events.find(
            {"owner": owner, "sent": False, "check_at": {"$lte": now}}).sort([("due", 1), ("_id", 1)]).limit(17)))
        current = await asyncio.to_thread(current_events, bot.db, owner, rows)
        invalid_ids = {row["_id"] for row in rows} - {row["_id"] for row in current}
        if invalid_ids:
            await asyncio.to_thread(events.delete_many, {"_id": {"$in": list(invalid_ids)}})
        rows = current
        if rows:
            embed = discord.Embed(title="DCORE · Daily alerts",
                                  description="\n".join(f"• {row['message']}" for row in rows), colour=0x263C50)
            batch = [row["_id"] for row in rows]
            try:
                user = bot.get_user(int(owner)) or await bot.fetch_user(int(owner))
                await user.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                await asyncio.to_thread(events.delete_many, {"owner": owner})
            except discord.HTTPException:
                await asyncio.to_thread(events.update_many, {"owner": owner, "sent": False, "check_at": {"$lte": now}},
                                        {"$set": {"check_at": now + timedelta(hours=1)}})
            else:
                await asyncio.to_thread(events.update_many, {"_id": {"$in": batch}}, {"$set": {"sent": True}})
        await asyncio.to_thread(leases.delete_one, {"_id": owner, "until": until})
