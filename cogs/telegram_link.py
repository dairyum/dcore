# cogs/telegram_link.py - Discord <-> Telegram Account Linking
import discord
from discord.ext import commands
from discord.ui import View, Button
import random
import string
import logging
import os
from datetime import datetime, timezone

log = logging.getLogger("telegram_link")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "DCORE_bot").replace("@", "")


class TelegramLinkView(View):
    def __init__(self, code: str):
        super().__init__(timeout=900)  # 15 min
        tg_url = f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=link_{code}"
        self.add_item(Button(label="📱 Link on Telegram in 1-Click", url=tg_url, style=discord.ButtonStyle.link, emoji="⚡"))


class TelegramLink(commands.Cog):
    """Module to sync and link accounts between Discord and Telegram"""

    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.link_codes = bot.db["link_codes"]

    def _generate_code(self) -> str:
        """Generates a unique code with format DT-XXXXXX"""
        chars = string.ascii_uppercase + string.digits
        random_str = ''.join(random.choices(chars, k=6))
        return f"DT-{random_str}"

    @commands.hybrid_command(name="link_telegram", description="Generates a code to link your Telegram account with Discord")
    async def link_telegram(self, ctx: commands.Context):
        """Generates a linking code valid for 15 minutes"""
        user_id = str(ctx.author.id)

        # Check if already linked
        wallet = self.wallets.find_one({"user_id": user_id})
        if wallet and wallet.get("telegram_id"):
            tg_username = wallet.get("telegram_username", "")
            tg_display = f"@{tg_username}" if tg_username else f"ID: `{wallet.get('telegram_id')}`"
            embed = discord.Embed(
                title="✅ Account Already Linked",
                description=f"Your Discord account is already linked to Telegram: **{tg_display}**\n\nYour balances, wallets, and inventory are synchronized across platforms.",
                color=0x2ECC71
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
            title="🔗 Telegram Account Linking (Cross-Platform)",
            description=(
                "Sync your crypto balances, mining, and vault between Discord and Telegram!\n\n"
                "### 📱 Steps to link:\n"
                "1. Click the button below or open **@" + TELEGRAM_BOT_USERNAME + "** on Telegram.\n"
                f"2. If sending manually in chat, type:\n\n"
                f"```\n/link {code}\n```\n"
                "3. Done! Your accounts and balances across all 14 blockchains will be unified."
            ),
            color=0x0088CC,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url="https://i.ibb.co/3s6Zg7c/ton-logo.png")
        embed.set_footer(text=f"Code: {code} • DCORE Protocol (DTEMPEST Ecosystem)")

        view = TelegramLinkView(code)
        await ctx.send(embed=embed, view=view, ephemeral=True)


async def setup(bot):
    await bot.add_cog(TelegramLink(bot))
