from tools.ratelimit import owner_cooldown
# cogs/vouch.py - Peer reputation via vouches
#
# Simple trust signal for P2P trades (NFT raffles/trades, manual deals in
# ticket channels, etc.) — one active vouch per (giver, receiver) pair, not
# a running tally you can inflate by spamming the same person repeatedly.
# Re-vouching someone just updates the reason/timestamp on the existing
# vouch instead of adding a second one.
import discord
from discord.ext import commands
import asyncio
import hashlib
import re
from datetime import datetime, timezone
from typing import Literal
from pymongo.errors import PyMongoError
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, FOOTER_TEXT

VOUCH_COOLDOWN_SECONDS = 60  # per giver, across all targets — light spam guard
EXCHANGE_TYPES = {"pay": "Payment", "nft_sale": "NFT sale"}
FEEDBACK_LABELS = {"Smooth exchange", "Good communication", "Delivered as agreed"}
TRANSACTION_ID = re.compile(r"[a-f0-9]{64}")

TIERS = [
    (30, "💎 Legend"),
    (15, "⭐ Reputable"),
    (5, "✅ Trusted"),
    (1, "🌱 New"),
    (0, "⬜ Unranked"),
]


def _tier_for(count: int) -> str:
    for threshold, label in TIERS:
        if count >= threshold:
            return label
    return TIERS[-1][1]


def exchange_query(giver, receiver):
    return {"status": "confirmed", "type": {"$in": list(EXCHANGE_TYPES)},
            "$or": [{"from": giver, "to": receiver}, {"from": receiver, "to": giver}]}


class Vouch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.vouches = bot.db['vouches'] if hasattr(bot, 'db') else None

    async def cog_load(self):
        if self.vouches is not None:
            await asyncio.to_thread(self.vouches.create_index, [("receiver_id", 1), ("timestamp", -1)])
            await asyncio.to_thread(self.vouches.create_index, [("receiver_id", 1), ("giver_id", 1)])
            await asyncio.to_thread(self.bot.transactions_collection.create_index,
                                    [("from", 1), ("to", 1), ("timestamp", -1)])

    def find_exchange(self, reference, giver, receiver):
        transactions = self.bot.transactions_collection
        entry = transactions.find_one({"_id": reference, **exchange_query(giver, receiver)},
                                      {"type": 1, "description": 1, "chain_id": 1})
        if not entry:
            return None
        if entry["type"] == "nft_sale":
            # Single-sale receipts can be written just before the custody
            # update. Require recovery to finish that specific purchase first.
            asset = re.fullmatch(r"NFT purchase: .* \(([0-9]+)\)", entry.get("description") or "", re.DOTALL)
            if asset and entry.get("chain_id") is not None:
                pending = self.bot.db["user_nfts"].find_one(
                    {"asset_id": asset[1], "status": "market_sold_pending"}, {"purchase.id": 1})
                purchase = (pending or {}).get("purchase") or {}
                if purchase.get("id"):
                    key = f"{entry['chain_id']}:nft_sale:{purchase['id']}"
                    if hashlib.sha256(key.encode()).hexdigest() == reference:
                        return None
        return entry["type"]

    async def verified_review(self, ctx, user, reference, feedback):
        giver_id, receiver_id = str(ctx.author.id), str(user.id)
        reference = reference.strip().lower()
        if not TRANSACTION_ID.fullmatch(reference):
            await ctx.send("Enter the 64-character transaction ID from your DCORE receipt.", ephemeral=True)
            return
        if ctx.interaction is None:
            await ctx.send("Open /vouch and enter the transaction ID privately in the transaction option.")
            return
        await ctx.defer(ephemeral=True)
        exchange = await asyncio.to_thread(self.find_exchange, reference, giver_id, receiver_id)
        if not exchange:
            await ctx.send("No completed payment or NFT sale matches that ID and both participants.", ephemeral=True)
            return
        await asyncio.to_thread(self.vouches.update_one,
            {"_id": f"exchange:{reference}:{giver_id}"},
            {"$set": {"giver_id": giver_id, "receiver_id": receiver_id,
                      "transaction_ref": reference, "exchange_type": exchange,
                      "feedback": feedback if feedback in FEEDBACK_LABELS else "Completed exchange",
                      "timestamp": datetime.now(timezone.utc).isoformat()}}, upsert=True)
        await ctx.send("Verified exchange review saved. Your public profile shows the exchange type and selected feedback.",
                       ephemeral=True)

    @commands.hybrid_command(name="vouch", description="Vouch for someone you trust (e.g. before a trade)")
    @discord.app_commands.describe(user="The user to vouch for", reason="Optional public reason for a regular vouch",
        transaction="Optional DCORE receipt ID for a verified payment or NFT sale",
        feedback="Public feedback label for a verified exchange")
    @owner_cooldown(1, VOUCH_COOLDOWN_SECONDS, commands.BucketType.user)
    async def vouch(self, ctx: commands.Context, user: discord.Member, *, reason: str = None,
                    transaction: str = None,
                    feedback: Literal["Smooth exchange", "Good communication", "Delivered as agreed"] = None):
        if self.vouches is None:
            await ctx.send("❌ Reputation database not ready.", ephemeral=True)
            return

        giver_id = str(ctx.author.id)
        receiver_id = str(user.id)

        if giver_id == receiver_id:
            await ctx.send("❌ You can't vouch for yourself.", ephemeral=True)
            return
        if user.bot:
            await ctx.send("❌ Bots don't need reputation.", ephemeral=True)
            return
        if transaction:
            if reason:
                await ctx.send("Choose a feedback label for a verified exchange. The reason option is for regular vouches.",
                               ephemeral=True)
                return
            await self.verified_review(ctx, user, transaction, feedback)
            return
        if feedback:
            await ctx.send("A feedback label requires a DCORE transaction ID.", ephemeral=True)
            return

        reason = (reason or "").strip()[:200]
        loop = asyncio.get_event_loop()

        doc_id = f"{giver_id}:{receiver_id}"
        existing = await loop.run_in_executor(None, lambda: self.vouches.find_one({"_id": doc_id}))

        await loop.run_in_executor(
            None,
            lambda: self.vouches.update_one(
                {"_id": doc_id},
                {"$set": {
                    "giver_id": giver_id,
                    "receiver_id": receiver_id,
                    "reason": reason,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }},
                upsert=True
            )
        )

        count = len(await asyncio.to_thread(self.vouches.distinct, "giver_id", {"receiver_id": receiver_id}))
        tier = _tier_for(count)

        verb = "Updated your vouch for" if existing else "Vouched for"
        embed = discord.Embed(
            title="✅ Vouch Recorded" if not existing else "🔄 Vouch Updated",
            description=f"{verb} {user.mention}.\n\n**{tier}** — {count} vouch{'es' if count != 1 else ''} total.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        if reason:
            embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @vouch.autocomplete("transaction")
    async def exchange_autocomplete(self, interaction: discord.Interaction, current: str):
        receiver = getattr(interaction.namespace, "user", None)
        receiver_id = getattr(receiver, "id", None)
        giver = str(interaction.user.id)
        hint = current.strip().lower()
        if not receiver_id or str(receiver_id) == giver or not re.fullmatch(r"[a-f0-9]{0,64}", hint):
            return []
        query = exchange_query(giver, str(receiver_id))
        if hint:
            query["_id"] = {"$regex": "^" + hint}
        try:
            rows = await asyncio.to_thread(lambda: list(self.bot.transactions_collection.find(
                query, {"type": 1, "timestamp": 1}).sort("timestamp", -1).limit(25).max_time_ms(1500)))
        except PyMongoError:
            return []
        return [
            discord.app_commands.Choice(name=f"{EXCHANGE_TYPES[row['type']]} · {str(row.get('timestamp', ''))[:10]} · {row['_id'][:12]}",
                                        value=row["_id"])
            for row in rows if isinstance(row["_id"], str) and TRANSACTION_ID.fullmatch(row["_id"])
        ]

    @vouch.error
    async def vouch_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
        elif isinstance(error, commands.MemberNotFound):
            await ctx.send("❌ Couldn't find that user.", ephemeral=True)
        else:
            raise error

    @commands.hybrid_command(name="unvouch", description="Remove a vouch you previously gave")
    @discord.app_commands.describe(user="The user to remove your vouch from",
                                   transaction="Optional receipt ID to remove a verified exchange review")
    async def unvouch(self, ctx: commands.Context, user: discord.Member, transaction: str = None):
        if self.vouches is None:
            await ctx.send("❌ Reputation database not ready.", ephemeral=True)
            return

        giver_id = str(ctx.author.id)
        receiver_id = str(user.id)
        loop = asyncio.get_event_loop()

        review = f"{giver_id}:{receiver_id}"
        if transaction:
            if ctx.interaction is None and ctx.guild:
                await ctx.send("Open /unvouch to use the transaction option privately.")
                return
            reference = transaction.strip().lower()
            if not TRANSACTION_ID.fullmatch(reference):
                await ctx.send("Enter the 64-character DCORE transaction ID.", ephemeral=True)
                return
            review = f"exchange:{reference}:{giver_id}"
        result = await loop.run_in_executor(None, lambda: self.vouches.delete_one(
            {"_id": review, "giver_id": giver_id, "receiver_id": receiver_id}))

        if result.deleted_count == 0:
            await ctx.send(f"You haven't vouched for {user.mention}.", ephemeral=True)
            return

        await ctx.send(f"🗑️ Removed your vouch for {user.mention}.", ephemeral=True)

    @commands.hybrid_command(name="reputation", description="View someone's vouch reputation", aliases=["rep"])
    @discord.app_commands.describe(user="Who to check (defaults to you)")
    async def reputation(self, ctx: commands.Context, user: discord.Member = None):
        if self.vouches is None:
            await ctx.send("❌ Reputation database not ready.", ephemeral=True)
            return

        target = user or ctx.author
        target_id = str(target.id)
        loop = asyncio.get_event_loop()

        query = {"receiver_id": target_id}
        docs, givers, verified_count = await asyncio.gather(
            asyncio.to_thread(lambda: list(self.vouches.find(query, {"giver_id": 1, "reason": 1,
                "exchange_type": 1, "feedback": 1}).sort("timestamp", -1).limit(8))),
            asyncio.to_thread(self.vouches.distinct, "giver_id", query),
            asyncio.to_thread(self.vouches.count_documents, {**query, "exchange_type": {"$in": list(EXCHANGE_TYPES)}}),
        )
        count = len(givers)
        tier = _tier_for(count)

        embed = discord.Embed(
            title=f"{tier}",
            description=f"{target.mention} has vouches from **{count}** member(s) and **{verified_count}** verified exchange review(s).",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url=target.display_avatar.url)

        if docs:
            lines = []
            for d in docs:
                giver_mention = f"<@{d['giver_id']}>"
                kind = EXCHANGE_TYPES.get(d.get("exchange_type"))
                if kind:
                    label = d.get("feedback")
                    lines.append(f"{giver_mention} · **Verified {kind.lower()}** · "
                                 f"{label if label in FEEDBACK_LABELS else 'Completed exchange'}")
                else:
                    reason = discord.utils.escape_markdown((d.get("reason") or "")[:68])
                    lines.append(f"{giver_mention}" + (f" · {reason}" if reason else ""))
            embed.add_field(name="Recent Reviews", value="\n".join(lines)[:1024], inline=False)
        else:
            embed.add_field(name="Recent Vouchers", value="None yet.", inline=False)

        next_tier = next((t for t in reversed(TIERS) if t[0] > count), None)
        if next_tier:
            embed.set_footer(text=f"{next_tier[0] - count} more to reach {next_tier[1]} • {FOOTER_TEXT}")
        else:
            embed.set_footer(text=FOOTER_TEXT)

        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Vouch(bot))
