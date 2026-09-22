# cogs/reddit_link.py - Discord <-> Reddit Account Linking
import discord
from discord.ext import commands
import random
import string
import logging
from datetime import datetime, timezone

log = logging.getLogger("reddit_link")


class RedditLink(commands.Cog):
    """Module to sync and link accounts between Discord and Reddit"""

    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.link_codes = bot.db["link_codes"]

    def _generate_code(self) -> str:
        """Generates a unique code with format DT-RD-XXXXXX"""
        chars = string.ascii_uppercase + string.digits
        random_str = ''.join(random.choices(chars, k=6))
        return f"DT-RD-{random_str}"

    @commands.hybrid_command(name="link_reddit", description="Generates a code to link your Reddit account with Discord")
    async def link_reddit(self, ctx: commands.Context):
        """Generates a Reddit linking code valid for 15 minutes"""
        user_id = str(ctx.author.id)

        # Check if already linked
        wallet = self.wallets.find_one({"user_id": user_id})
        if wallet and wallet.get("reddit_username"):
            reddit_username = wallet.get("reddit_username", "")
            embed = discord.Embed(
                title="✅ Account Already Linked with Reddit",
                description=f"Your Discord account is already linked to Reddit: **u/{reddit_username}**\n\nYour balances across all 14 blockchains and inventory are synchronized.",
                color=0xFF4500  # Reddit Orange
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Generate unique code
        code = self._generate_code()

        # Save to database
        self.link_codes.delete_many({"discord_user_id": user_id, "used": False})
        self.link_codes.insert_one({
            "code": code,
            "discord_user_id": user_id,
            "discord_username": str(ctx.author),
            "used": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": datetime.now(timezone.utc).timestamp() + 900
        })

        embed = discord.Embed(
            title="🔴 Reddit TipBot Linking (Cross-Platform)",
            description=(
                "Sync your cryptocurrencies, tips, and balances between Discord and Reddit!\n\n"
                "### 📱 Steps to link:\n"
                "1. Open Reddit and send a Private Message (PM) to **u/DCORE_Bot**.\n"
                f"2. In the message body, write:\n\n"
                f"```\nlink {code}\n```\n"
                "3. Done! You will be able to send and receive tips on Reddit (`!tip`) using your unified Discord balance."
            ),
            color=0xFF4500,  # Reddit Orange
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url="https://www.redditstatic.com/desktop2x/img/favicon/favicon-96x96.png")
        embed.set_footer(text=f"Code: {code} • DCORE Protocol (DTEMPEST Ecosystem)")

        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(RedditLink(bot))
