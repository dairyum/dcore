"""Earned activity badges and an opt-in public showcase."""
import asyncio
from datetime import datetime, timezone
from typing import Literal

import discord
from discord.ext import commands

from tools.mine_decor import decoration_progress
from tools.nft_actions import NFTActionError
from tools.ratelimit import owner_cooldown


BADGES = {
    "first_block": ("First Block", "Mine your first block."),
    "mining_streak": ("Seven-Day Streak", "Mine on seven consecutive days."),
    "rare_block": ("Rare Discovery", "Mine a rare block."),
    "trivia_winner": ("Trivia Champion", "Finish first in a trivia tournament."),
    "album_complete": ("Collector", "Complete a NovoPangea NFT album. Verify with /achievements refresh."),
    "challenge_complete": ("Challenger", "Claim a reward from a community challenge."),
}
Badge = Literal["first_block", "mining_streak", "rare_block", "trivia_winner", "album_complete", "challenge_complete"]


class Achievements(commands.Cog):
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows = self.db["achievement_profiles"]

    async def cog_load(self):
        await asyncio.to_thread(self.db["challenge_claims"].create_index, [("user_id", 1)])

    def local_badges(self, user, earned):
        mining = self.db["mining"].find_one({"user_id": user},
            {"total_blocks": 1, "streak": 1, "best_streak": 1}) or {}
        wallet = self.db["wallets"].find_one({"user_id": user}, {"mining_points": 1, "mine_rare_blocks": 1}) or {}
        mining = decoration_progress(mining, wallet)
        badges = {key for key, count, target in (
            ("first_block", mining["blocks"], 1), ("mining_streak", mining["streak"], 7),
            ("rare_block", mining["rare_blocks"], 1),
        ) if count >= target}
        if "challenge_complete" not in earned and self.db["challenge_claims"].find_one({"user_id": user}, {"_id": 1}):
            badges.add("challenge_complete")
        if "trivia_winner" not in earned:
            score = f"$scores.{user}"
            won = self.db["trivia_sessions"].find_one({
                "state": {"$in": ["paid", "completed"]}, "cancelled": {"$ne": True}, f"scores.{user}": {"$gt": 0},
                "$expr": {"$eq": [score, {"$max": {"$map": {
                    "input": {"$objectToArray": "$scores"}, "as": "score", "in": "$$score.v",
                }}}]},
            }, {"_id": 1})
            if won:
                badges.add("trivia_winner")
        return badges - earned

    async def unlock(self, user, badges):
        acquired = datetime.now(timezone.utc)
        for badge in badges:
            # Keep the earliest unlock time across concurrent refreshes.
            await asyncio.to_thread(self.rows.update_one, {"_id": user},
                                    {"$min": {f"earned.{badge}": acquired}}, upsert=True)

    async def refresh_local(self, user):
        profile = await asyncio.to_thread(self.rows.find_one, {"_id": user}) or {}
        new = await asyncio.to_thread(self.local_badges, user, set(profile.get("earned", {})))
        await self.unlock(user, new)
        return await asyncio.to_thread(self.rows.find_one, {"_id": user}) or {}

    @commands.hybrid_group(name="achievements", fallback="view", description="Browse your achievements and choose public badges")
    async def achievements(self, ctx, member: discord.User = None):
        await ctx.defer(ephemeral=True)
        owner = member or ctx.author
        private = owner.id == ctx.author.id
        if private and not ctx.interaction:
            await ctx.send("Use /achievements view to see your full achievement list privately.")
            return
        user = str(owner.id)
        if private:
            profile = await self.refresh_local(user)
        else:
            profile = await asyncio.to_thread(self.rows.find_one, {"_id": user}) or {}
        earned = profile.get("earned", {})
        featured = set(profile.get("featured", []))
        embed = discord.Embed(title=f"{discord.utils.escape_markdown(owner.display_name)} · Achievements", color=0x263C50)
        if private:
            embed.description = "Choose what others can see with /achievements feature. Unlock an album badge with /achievements refresh."
        for key, (title, description) in BADGES.items():
            if private or (key in featured and key in earned):
                state = "Earned" if key in earned else "Locked"
                if key in featured and key in earned:
                    state += " · Featured"
                embed.add_field(name=title, value=f"{description}\n{state}" if private else description, inline=False)
        if not embed.fields:
            embed.description = "This member has no featured achievements."
        await ctx.send(embed=embed, ephemeral=True)

    @achievements.command(name="feature", description="Show or hide one earned badge on your public achievement profile")
    async def feature(self, ctx, badge: Badge, enabled: bool = True):
        await ctx.defer(ephemeral=True)
        user = str(ctx.author.id)
        if enabled:
            await self.refresh_local(user)
        update = {"$addToSet": {"featured": badge}} if enabled else {"$pull": {"featured": badge}}
        result = await asyncio.to_thread(self.rows.update_one,
            {"_id": user, f"earned.{badge}": {"$exists": True}}, update)
        await ctx.send(f"{BADGES[badge][0]} is {'featured' if enabled else 'hidden'}."
                       if result.matched_count else "Earn this achievement before featuring it.", ephemeral=True)

    @achievements.command(name="refresh", description="Check your activity and optionally verify a completed NFT album")
    @owner_cooldown(2, 60, commands.BucketType.user)
    async def refresh(self, ctx, album_id: str = None):
        await ctx.defer(ephemeral=True)
        user = str(ctx.author.id)
        await self.refresh_local(user)
        if not album_id:
            await ctx.send("Achievements updated. Select an album from /nft album sets to check your collection badge.", ephemeral=True)
            return
        nft = self.bot.get_cog("NFTWallet")
        if not nft:
            await ctx.send("The NFT inventory is temporarily unavailable.", ephemeral=True)
            return
        try:
            _, missing, _ = await nft.novopangea.album(user, album_id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        if missing:
            await ctx.send(f"This album still needs {len(missing)} template(s).", ephemeral=True)
            return
        await self.unlock(user, {"album_complete"})
        await ctx.send("Collector achievement earned. Use /achievements feature to show it on your profile.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Achievements(bot))
