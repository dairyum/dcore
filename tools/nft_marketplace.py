"""Local catalog, private pins, consent-based showcases and market notifications."""
import asyncio
from contextlib import closing
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from uuid import uuid4

import discord

from tools.alert_digest import enqueue_digest
from tools.nft_actions import NFTActionError
from tools.nft_deposits import inventory_query
from tools.nft_listing_rules import active_deadline, active_listing
from tools.novopangea import COLLECTION
from tools.quiet_hours import quiet_delivery

ART = Path(__file__).resolve().parents[1] / "assets" / "nft-market"


def utc():
    return datetime.now(timezone.utc)


def graph(prices):
    low, high = min(prices), max(prices)
    if low == high:
        return "▄" * len(prices)
    return "".join("▁▂▃▄▅▆▇█"[round(7 * (p - low) / (high - low))] for p in prices)


def sales(db, asset_id):
    # Older individual sale receipts end in the asset ID. Never split bundle prices.
    query = {"type": "nft_sale", "status": "confirmed", "$or": [
        {"asset_ids": [asset_id]}, {"asset_ids": {"$exists": False},
        "description": {"$regex": r"^NFT purchase: .*\(" + re.escape(asset_id) + r"\)$"}}]}
    rows = list(db["transactions"].find(query).sort("timestamp", -1).limit(30))
    groups = defaultdict(list)
    for r in reversed(rows):
        groups[r["token"]].append(r)
    lines = []
    for token, group in sorted(groups.items(), key=lambda pair: pair[1][-1]["timestamp"], reverse=True)[:5]:
        prices = [r["amount"] for r in group]
        details = " · ".join(f"{str(r['timestamp'])[:10]} {r['amount']:.8g}" for r in group[-3:])
        lines.append(f"**{token}** · {len(prices)} sales · `{graph(prices)}`\n{details}")
    return "\n".join(lines) or "No individual DCORE sales recorded for this NFT."


def filters(query, rarity, days):
    if rarity is not None:
        if not 1 <= len(rarity.strip()) <= 60:
            raise NFTActionError("Enter a rarity of 1–60 characters.")
        query["rarity"] = re.compile("^" + re.escape(rarity.strip()) + "$", re.I)
    if days is not None:
        if not 1 <= days <= 3650:
            raise NFTActionError("Listing age must be between 1 and 3650 days.")
        cutoff = utc() - timedelta(days=days)
        query["$or"] = [{"listed_at": {"$gte": cutoff.isoformat()}}, {"listed_at": {"$gte": cutoff}}]


def pin(db, uid, asset_id, enabled):
    if not re.fullmatch(r"[1-9][0-9]{0,19}", asset_id):
        raise NFTActionError("Enter an asset ID.")
    if enabled and not db["user_nfts"].find_one({**inventory_query(uid), "asset_id": asset_id}):
        raise NFTActionError("This asset is not in your inventory.")
    col = db["nft_favorites"]
    # Rotate the oldest pin out if all six slots are occupied.
    new = [asset_id] if enabled else []
    col.update_one({"_id": uid}, [{"$set": {"pins": {"$slice": [{"$concatArrays": [new, {
        "$filter": {"input": {"$ifNull": ["$pins", []]}, "as": "p", "cond": {"$ne": ["$$p", asset_id]}}
    }]}, 6]}}}], upsert=True)


def pinned(db, uid, rows):
    pins = (db["nft_favorites"].find_one({"_id": uid}) or {}).get("pins", [])
    for row in rows:
        row["_pinned"] = row["asset_id"] in pins
    return sorted(rows, key=lambda r: pins.index(r["asset_id"]) if r["_pinned"] else len(pins))


def showcase(db, uid):
    rows = list(db["user_nfts"].find({**inventory_query(uid), "status": {"$in": ["deposited", "market_locked", "claimed", "auction_locked"]}},
        {"collection": 1, "asset_id": 1, "status": 1, "template_id": 1, "listing_expires": 1}))
    counts = Counter(r.get("collection") or "Unknown" for r in rows)
    now = utc()
    listed = sum(active_listing(row, now) for row in rows)
    badges = [name for name, condition in (("Collector", len(rows) >= 1), ("Curator", len(counts) >= 3),
              ("Archivist", len(rows) >= 25), ("Merchant", listed >= 1)) if condition]
    return len(rows), listed, counts, badges


async def profile(cog, ctx, member, public):
    user = member or ctx.author
    uid = str(user.id)
    if public is not None and user.id != ctx.author.id:
        return await ctx.send("Only the owner can change visibility.", ephemeral=True)
    col = cog.bot.db["nft_showcases"]
    if public is not None:
        await asyncio.to_thread(col.update_one, {"_id": uid}, {"$set": {"public": public}}, upsert=True)
    visible = (await asyncio.to_thread(col.find_one, {"_id": uid}) or {}).get("public", False)
    if not visible and user.id != ctx.author.id:
        return await ctx.send("This showcase is private.", ephemeral=True)
    total, listed, counts, badges = await asyncio.to_thread(showcase, cog.bot.db, uid)
    embed = discord.Embed(title=f"{user.display_name} · NFT showcase", color=0x8874EF,
        description=f"**{total}** NFTs · **{len(counts)}** collections · **{listed}** listed")
    embed.set_thumbnail(url=str(user.display_avatar.url))
    embed.add_field(name="Badges", value=" · ".join(badges) or "Collect your first NFT to earn a badge.")
    embed.add_field(name="Top collections", value="\n".join(f"{k} · {n}" for k, n in counts.most_common(5)) or "None", inline=False)
    embed.set_footer(text="Public showcase" if visible else "Private preview · Use /nft profile public:True to share")
    await ctx.send(embed=embed, ephemeral=not visible)


def wish_query(sub):
    field = "asset_id" if sub["kind"] == "asset" else "template_id"
    return {"status": "market_locked", **active_deadline(), field: sub["target"], "user_id": {"$ne": sub["uid"]},
            "listing_id": {"$exists": True}, "$or": [{"listed_at": {"$gt": sub["cursor"]}},
            {"listed_at": sub["cursor"], "listing_id": {"$gt": sub["tie"]}}]}


async def wishlist(cog, ctx, action, kind, target):
    uid = str(ctx.author.id)
    col = cog.bot.db["nft_wishes"]
    if action == "list":
        wishes = await asyncio.to_thread(lambda: list(col.find({"uid": uid}).limit(30)))
        return await ctx.send("\n".join(f"{w['kind']} · `{w['target']}`" for w in wishes) or "Your wishlist is empty.",
                              ephemeral=True)
    if not re.fullmatch(r"[1-9][0-9]{0,19}", target or ""):
        return await ctx.send("Enter a numeric asset or template ID.", ephemeral=True)
    key = {"_id": f"{uid}:{kind}:{target}"}
    if action == "remove":
        await asyncio.to_thread(col.delete_one, key)
        return await ctx.send("Wish removed.", ephemeral=True)
    if not await asyncio.to_thread(col.find_one, key) and await asyncio.to_thread(col.count_documents, {"uid": uid}) >= 30:
        return await ctx.send("Remove a wish before adding another (30 maximum).", ephemeral=True)
    sub = {"uid": uid, "kind": kind, "target": target, "cursor": "", "tie": "", "generation": uuid4().hex}
    await asyncio.to_thread(col.update_one, key, {"$setOnInsert": sub}, upsert=True)
    await ctx.send("Saved. DCORE will DM you when it finds matching active listings.", ephemeral=True)


async def wish_alerts(bot):
    wishes = bot.db["nft_wishes"]
    rows = await asyncio.to_thread(lambda: list(wishes.find({}).sort("checked", 1).limit(50)))
    for sub in rows:
        lock = {"_id": sub["_id"], "generation": sub["generation"], "checked": sub.get("checked", {"$exists": False})}
        stamp = utc().isoformat()
        if not (await asyncio.to_thread(wishes.update_one, lock, {"$set": {"checked": stamp}})).modified_count:
            continue
        found = await asyncio.to_thread(lambda: list(bot.db["user_nfts"].find(wish_query(sub))
                                       .sort([("listed_at", 1), ("listing_id", 1)]).limit(8)))
        if not found:
            continue
        text = "\n".join(f"{r['asset_id']} · {str(r.get('name') or 'NFT')[:60]} · {r['list_price']} {r['list_token']}" for r in found)
        try:
            due = await quiet_delivery(bot.db, sub["uid"], "nft")
            if due:
                source = f"wish:{sub['_id']}"
                for listing in found:
                    await enqueue_digest(bot.db, sub["uid"], source,
                        f"{source}:{sub['generation']}:{listing['listing_id']}:{listing['listed_at']}",
                        f"Wishlist · {str(listing.get('name') or 'NFT')[:60]} · {listing['list_price']} "
                        f"{listing['list_token']} · `{listing['asset_id']}`",
                        subscription_id=sub["_id"], generation=sub["generation"], due=due)
            else:
                user = bot.get_user(int(sub["uid"])) or await bot.fetch_user(int(sub["uid"]))
                await user.send("Wishlist matches · /nft market\n" + text, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound):
            pass
        except discord.HTTPException:
            continue
        await asyncio.to_thread(wishes.update_one, {**lock, "checked": stamp},
            {"$set": {"cursor": found[-1]["listed_at"], "tie": found[-1]["listing_id"]}})


def sources(db, missing):
    ids = [str(item["id"]) for item in missing]
    if not ids:
        return {}
    rows = db["user_nfts"].find({"status": "market_locked", **active_deadline(), "collection": COLLECTION,
                                 "template_id": {"$in": ids}}).sort("listed_at", -1)
    matches = {}
    for r in rows:
        matches.setdefault(r["template_id"], f"DCORE · {r['asset_id']} · {r['list_price']} {r['list_token']}")
        if len(matches) == len(ids):
            break
    return matches


async def gift_card(recipient, sender, nft, message):
    embed = discord.Embed(title="A surprise from " + sender.display_name, color=0x8874EF,
                          description=discord.utils.escape_markdown(message) if message else "Your gift is in /nft balance.")
    embed.add_field(name="Reveal your gift", value=f"||{discord.utils.escape_markdown(str(nft.get('name') or 'NFT')[:100])} · {nft['asset_id']}||")
    try:
        with closing(discord.File(ART / "gift.png", filename="gift.png")) as file:
            embed.set_image(url="attachment://gift.png")
            await recipient.send(embed=embed, file=file, allowed_mentions=discord.AllowedMentions.none())
        return True
    except (discord.HTTPException, OSError):
        return False
