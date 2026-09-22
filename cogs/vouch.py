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
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, FOOTER_TEXT

VOUCH_COOLDOWN_SECONDS = 60  # per giver, across all targets — light spam guard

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


class Vouch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.vouches = bot.db['vouches'] if hasattr(bot, 'db') else None

    async def cog_load(self):
        if self.vouches is not None:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, lambda: self.vouches.create_index("receiver_id"))

    @commands.hybrid_command(name="vouch", description="Vouch for someone you trust (e.g. before a trade)")
    @discord.app_commands.describe(user="The user to vouch for", reason="Optional — why you trust them")
    @commands.cooldown(1, VOUCH_COOLDOWN_SECONDS, commands.BucketType.user)
    async def vouch(self, ctx: commands.Context, user: discord.Member, *, reason: str = None):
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

        count = await loop.run_in_executor(None, lambda: self.vouches.count_documents({"receiver_id": receiver_id}))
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
        await ctx.send(embed=embed)

    @vouch.error
    async def vouch_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
        elif isinstance(error, commands.MemberNotFound):
            await ctx.send("❌ Couldn't find that user.", ephemeral=True)
        else:
            raise error

    @commands.hybrid_command(name="unvouch", description="Remove a vouch you previously gave")
    @discord.app_commands.describe(user="The user to remove your vouch from")
    async def unvouch(self, ctx: commands.Context, user: discord.Member):
        if self.vouches is None:
            await ctx.send("❌ Reputation database not ready.", ephemeral=True)
            return

        giver_id = str(ctx.author.id)
        receiver_id = str(user.id)
        loop = asyncio.get_event_loop()

        result = await loop.run_in_executor(
            None,
            lambda: self.vouches.delete_one({"_id": f"{giver_id}:{receiver_id}"})
        )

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

        docs = await loop.run_in_executor(
            None,
            lambda: list(self.vouches.find({"receiver_id": target_id}).sort("timestamp", -1))
        )
        count = len(docs)
        tier = _tier_for(count)

        embed = discord.Embed(
            title=f"{tier}",
            description=f"{target.mention} has **{count}** vouch{'es' if count != 1 else ''}.",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url=target.display_avatar.url)

        if docs:
            lines = []
            for d in docs[:8]:
                giver_mention = f"<@{d['giver_id']}>"
                reason = d.get("reason")
                lines.append(f"{giver_mention}" + (f" — *{reason}*" if reason else ""))
            if count > 8:
                lines.append(f"...and {count - 8} more")
            embed.add_field(name="Recent Vouchers", value="\n".join(lines), inline=False)
        else:
            embed.add_field(name="Recent Vouchers", value="None yet.", inline=False)

        next_tier = next((t for t in reversed(TIERS) if t[0] > count), None)
        if next_tier:
            embed.set_footer(text=f"{next_tier[0] - count} more to reach {next_tier[1]} • {FOOTER_TEXT}")
        else:
            embed.set_footer(text=FOOTER_TEXT)

        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Vouch(bot))
