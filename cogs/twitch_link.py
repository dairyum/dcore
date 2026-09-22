# cogs/twitch_link.py - Discord <-> Twitch Account Linking
import discord
from discord.ext import commands
import random
import string
import logging
import os
from datetime import datetime, timezone

log = logging.getLogger("twitch_link")
TWITCH_BOT_USERNAME = os.getenv("TWITCH_BOT_USERNAME", "dtempest_bot")


class TwitchLink(commands.Cog):
    """Module to sync and link accounts between Discord and Twitch"""

    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.link_codes = bot.db["link_codes"]

    def _generate_code(self) -> str:
        """Generates a unique code with format DT-XXXXXX"""
        chars = string.ascii_uppercase + string.digits
        random_str = ''.join(random.choices(chars, k=6))
        return f"DT-{random_str}"

    @commands.hybrid_command(
        name="twitch",
        aliases=["link_twitch"],
        description="Link your Twitch account with Discord to sync your wallet"
    )
    async def twitch(self, ctx: commands.Context):
        """Generates a linking code valid for 15 minutes"""
        user_id = str(ctx.author.id)

        wallet = self.wallets.find_one({"user_id": user_id})
        if wallet and wallet.get("twitch_id"):
            tw_username = wallet.get("twitch_username", "")
            tw_display = f"@{tw_username}" if tw_username else f"ID: `{wallet.get('twitch_id')}`"
            embed = discord.Embed(
                title="✅ Account Already Linked",
                description=f"Your Discord account is already linked to Twitch: **{tw_display}**\n\nYour balances, wallets, and inventory are synchronized across platforms.",
                color=0x2ECC71
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        code = self._generate_code()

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
            title="🔗 Twitch Account Linking (Cross-Platform)",
            description=(
                "Sync your crypto balances, mining, and vault between Discord and Twitch!\n\n"
                "### 🎮 Steps to link:\n"
                f"1. Go to **twitch.tv/{TWITCH_BOT_USERNAME}** (or any channel where the bot is active) and open chat.\n"
                f"2. Type in chat:\n\n"
                f"```\n!link {code}\n```\n"
                "3. Done! Your accounts and balances across all supported blockchains are unified."
            ),
            color=0x9146FF,  # Twitch purple
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text=f"Code: {code} • DCORE Protocol (DTEMPEST Ecosystem)")

        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(TwitchLink(bot))
