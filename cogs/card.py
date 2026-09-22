import discord
from discord.ext import commands
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.embeds import *
from tools.balance_helper import get_user_balance, ensure_wallet
import asyncio
from datetime import datetime, timezone
import logging

from tools.card_gen import generate_card

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()])


class CardCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets_collection = bot.wallets_collection

    @commands.hybrid_command(name="card", description="Generate your DTEMPEST ID Card.", aliases=["idcard", "id"])
    async def card(self, ctx: commands.Context):
        await ctx.defer(ephemeral=True)
        user_id = str(ctx.author.id)

        loop = asyncio.get_event_loop()
        current_wallet = await loop.run_in_executor(
            None, lambda: self.wallets_collection.find_one({'user_id': user_id})
        )
        c_lvl = current_wallet.get('level', 1) if current_wallet else 1

        wallet_data = await get_user_balance(self.bot, user_id)
        c_total_usd = wallet_data['total_usd']

        avatar_url = ctx.author.display_avatar.url

        card_buffer = await loop.run_in_executor(
            None, generate_card, ctx.author.display_name, user_id, c_lvl, c_total_usd, avatar_url
        )
        card_file = discord.File(card_buffer, filename="dtempest_card.png")

        card_embed = discord.Embed(
            title=f"💳 {ctx.author.display_name}'s ID Card",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        card_embed.set_image(url="attachment://dtempest_card.png")
        await ctx.followup.send(embed=card_embed, file=card_file)


async def setup(bot):
    await bot.add_cog(CardCog(bot))
