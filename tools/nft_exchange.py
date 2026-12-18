"""Negotiation and two-party custody swaps. No Discord calls inside transactions."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import discord

from tools.nft_actions import asset_ids, confirm, transaction, NFTActionError


def now():
    return datetime.now(timezone.utc)


def expiry(hours):
    if not 1 <= hours <= 168:
        raise NFTActionError("Choose a duration of 1–168 hours.")
    return (now() + timedelta(hours=hours)).isoformat()


def turn(row):
    return row.get("turn", row["seller"])


def open_query(identifier, uid):
    return {"_id": identifier, "status": "open", "expires": {"$gt": now().isoformat()},
            "$or": [{"seller": uid}, {"buyer": uid}]}


def offer_selector(row, uid):
    if turn(row) != uid:
        raise NFTActionError("Wait for the other party to respond.")
    return {**open_query(row["_id"], uid), "revision": row.get("revision"),
            "price": row["price"], "token": row["token"], "turn": row.get("turn")}


def counter(orders, row, uid, price, token, hours):
    history = row.get("history") or [{"by": row["buyer"], "price": row["price"], "token": row["token"]}]
    if len(history) >= 20:
        raise NFTActionError("Negotiation limit reached. Start a new offer.")
    other = row["buyer"] if uid == row["seller"] else row["seller"]
    revision = uuid4().hex
    result = orders.update_one(offer_selector(row, uid), {"$set": {
        "price": price, "token": token, "turn": other, "revision": revision, "expires": expiry(hours),
        "history": [*history, {"by": uid, "price": price, "token": token, "at": now().isoformat()}]}})
    if not result.modified_count:
        raise NFTActionError("Terms changed or expired. Refresh /nft offer list.")


def terms(row, uid):
    direction = "Buy" if uid == row["buyer"] else "Sell"
    return f"{direction} NFT `{row['asset_id']}` for **{row['price']} {row['token']}**"


async def notify(bot, uid, text):
    try:
        user = bot.get_user(int(uid)) or await bot.fetch_user(int(uid))
        await user.send(text, allowed_mentions=discord.AllowedMentions.none())
        return True
    except discord.HTTPException:
        return False


def trade_card(row):
    embed = discord.Embed(title="Confirm direct NFT exchange", color=0x8874EF,
                          description="Both sides transfer together. No token payment. The proposal does not lock assets.")
    for owner, group in ((row["sender"], "give"), (row["recipient"], "receive")):
        lines = [f"`{item['asset_id']}` · {discord.utils.escape_markdown(item['name'])[:45]} · `{item['collection']}`"
                 for item in row[group]]
        embed.add_field(name="Sent by " + owner, value=f"<@{owner}>\n" + "\n".join(lines), inline=False)
    embed.set_footer(text="Expires " + row["expires"][:16].replace("T", " ") + " UTC")
    return embed


def prepare_trade(cog, sender, recipient, give, receive, hours):
    offered, wanted = asset_ids(give), asset_ids(receive)
    if sender == recipient or max(len(offered), len(wanted)) > 5 or set(offered) & set(wanted):
        raise NFTActionError("Choose another member and 1–5 distinct assets on each side.")

    def snapshot(owner, ids):
        rows = cog._owned_nft_batch(owner, ids, None, exclude_kept=True)
        if {r["asset_id"] for r in rows} != set(ids):
            raise NFTActionError("Could not verify these assets.")
        return [{"_id": r["_id"], "asset_id": r["asset_id"], "name": str(r.get("name") or "NFT")[:80],
                 "collection": str(r.get("collection") or "")[:32], "history_size": len(r.get("nft_history") or [])}
                for r in rows]

    return {"_id": uuid4().hex, "sender": sender, "recipient": recipient, "status": "open",
            "expires": expiry(hours), "give": snapshot(sender, offered), "receive": snapshot(recipient, wanted)}


def complete_trade(cog, proposal, uid, session):
    trades = cog.bot.db["nft_trades"]
    query = {"_id": proposal["_id"], "recipient": uid, "status": "open", "expires": {"$gt": now().isoformat()}}
    row = trades.find_one(query, session=session)
    if (not row or not row.get("confirmed_by_sender") or row["sender"] == uid
            or any(row[k] != proposal[k] for k in ("give", "receive", "sender", "recipient", "expires"))):
        raise NFTActionError("This exchange is closed, expired or changed.")
    for side, owner, target in (("give", row["sender"], uid), ("receive", uid, row["sender"])):
        for item in row[side]:
            selector = {"_id": item["_id"], "asset_id": item["asset_id"], "user_id": owner,
                        "status": "deposited", "keep_owner": {"$ne": owner}}
            asset = cog.user_nfts.find_one(selector, session=session)
            if (not asset or len(asset.get("nft_history") or []) != item["history_size"]
                    or str(asset.get("collection") or "")[:32] != item["collection"]):
                raise NFTActionError("An asset changed, is protected or is unavailable. Nothing transferred.")
            event = {**cog._nft_event("exchange", owner, target), "trade": row["_id"]}
            moved = cog.user_nfts.update_one(selector, {"$set": {"user_id": target},
                "$push": {"nft_history": event}}, session=session)
            if not moved.modified_count:
                raise NFTActionError("An asset changed. Nothing transferred.")
    if not trades.update_one(query, {"$set": {"status": "completed", "completed": now().isoformat()}},
                             session=session).modified_count:
        raise NFTActionError("This trade is no longer open.")


async def propose(cog, ctx, member, give, receive, hours):
    if member.bot:
        return await ctx.send("Select a person.", ephemeral=True)
    await ctx.defer(ephemeral=True)
    try:
        row = await asyncio.to_thread(prepare_trade, cog, str(ctx.author.id), str(member.id), give, receive, hours)
    except NFTActionError as exc:
        return await ctx.send(str(exc), ephemeral=True)
    if not await confirm(ctx, trade_card(row)):
        return
    row["confirmed_by_sender"] = now().isoformat()
    await asyncio.to_thread(cog.bot.db["nft_trades"].insert_one, row)
    delivered = await notify(cog.bot, member.id, f"<@{ctx.author.id}> proposed an exchange. Review with "
                             f"/nft offer respond trade_id:{row['_id']} action:accept. You will see all items first.")
    await ctx.send(f"Proposal `{row['_id']}` saved. " + ("DM sent." if delivered else
                   "DM unavailable. The recipient can check /nft offer list."), ephemeral=True)


async def respond(cog, ctx, trade_id, action):
    await ctx.defer(ephemeral=True)
    uid = str(ctx.author.id)
    trades = cog.bot.db["nft_trades"]
    query = {"_id": trade_id, "status": "open", "expires": {"$gt": now().isoformat()}}
    if action == "cancel":
        result = await asyncio.to_thread(trades.update_one, {**query, "$or": [{"sender": uid}, {"recipient": uid}]},
                                         {"$set": {"status": "closed"}})
        return await ctx.send("Exchange closed." if result.modified_count else "No active exchange.", ephemeral=True)
    row = await asyncio.to_thread(trades.find_one, {**query, "recipient": uid})
    if not row or not row.get("confirmed_by_sender") or action != "accept":
        return await ctx.send("No active exchange for you.", ephemeral=True)
    if not await confirm(ctx, trade_card(row)):
        return
    try:
        await transaction(cog.bot.db, lambda session: complete_trade(cog, row, uid, session))
    except NFTActionError as exc:
        return await ctx.send(str(exc), ephemeral=True)
    await ctx.send(f"Exchange completed · `{trade_id}`", ephemeral=True)
    await notify(cog.bot, row["sender"], f"Exchange completed · `{trade_id}`")
    await asyncio.gather(*(cog._sync_user_nft_roles(user) for user in (uid, row["sender"])))
