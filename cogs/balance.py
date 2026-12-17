import discord
from discord.ext import commands
from discord.ui import Button, View
import typing
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.embeds import *
from tools.balance_helper import get_user_balance, ensure_wallet
from tools.provider_access import interactive_reads
import asyncio
from datetime import datetime, timezone
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()])


class BalanceCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets_collection = bot.wallets_collection
        self.transactions_collection = bot.transactions_collection

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    @property
    def supported_tokens(self):
        return [t['symbol'] for t in self.tokens]

    def format_balance(self, amount, precision):
        if amount == 0:
            return "0.0"
        display_precision = min(precision, 6)
        formatted = f"{amount:.{display_precision}f}"
        if '.' in formatted:
            formatted = formatted.rstrip('0').rstrip('.')
        if formatted == "": formatted = "0.0"
        elif '.' not in formatted: formatted += ".0"
        return formatted

    def format_usd(self, value):
        if value == 0: return "0.00"
        elif value < 0.01: return f"{value:.6f}"
        elif value < 1: return f"{value:.4f}"
        else: return f"{value:.2f}"

    @commands.hybrid_command(name="balance", description="Check your token balances.", aliases=["bals", "bal"])
    async def balance(self, ctx: commands.Context, arg: typing.Optional[str] = None):
        await ctx.defer()
        user_id = str(ctx.author.id)

        loading = await send_loading(ctx, "Loading balances...", "Pulling your wallet balances and live prices, one moment.")

        await ensure_wallet(self.bot, user_id)
        with interactive_reads():
            wallet_data = await get_user_balance(self.bot, user_id)
        user_wallet = wallet_data['raw_wallet']

        if not user_wallet or not wallet_data['balances']:
            user_wallet = await ensure_wallet(self.bot, user_id) or {'user_id': user_id, 'xp': 0, 'level': 1}
            with interactive_reads():
                wallet_data = await get_user_balance(self.bot, user_id)
        if not wallet_data['balances']:
            for token in self.tokens:
                wallet_data['balances'].append({
                    'symbol': token['symbol'],
                    'name': token['name'],
                    'amount': 0.0,
                    'price': 0.0,
                    'usd_value': 0.0,
                    'emoji': token.get('emoji', ''),
                    'precision': token.get('precision', 6),
                    'blockchain': token['blockchain'],
                    'is_reward_eligible': token.get('is_reward_eligible', False)
                })

        total_usd = wallet_data['total_usd']
        balances = wallet_data['balances']

        if arg and arg.upper() != "TOP":
            token_symbol = arg.upper()
            token = next((t for t in self.tokens if t['symbol'] == token_symbol), None)
            if not token:
                await loading.edit(content=None, embed=error_embed("Token Not Found", f"Token '{token_symbol}' not found."))
                return

            bal_entry = next((b for b in balances if b['symbol'] == token_symbol), None)
            if not bal_entry:
                bal_entry = {'symbol': token_symbol, 'amount': 0.0, 'usd_value': 0.0, 'price': 0.0}

            balance_embed = discord.Embed(title=f"{token['name']} Holdings", color=ECONOMY_COLOR, timestamp=datetime.now(timezone.utc))
            balance_embed.add_field(name="Token Balance", value=f"### {token.get('emoji', '')} {self.format_balance(bal_entry['amount'], token['precision'])} {token['symbol']}\n> *Network: {token['blockchain'].upper()}*", inline=False)

            if bal_entry['price']:
                usd_val = self.format_usd(bal_entry['usd_value'])
                price_val = self.format_usd(bal_entry['price'])
                balance_embed.add_field(name="USD Value", value=f"```diff\n+ ${usd_val} USD\n```", inline=False)
                balance_embed.add_field(name="Market Price", value=f"`${price_val}` per token", inline=True)

            balance_embed.set_author(name=f"{ctx.author.display_name} Portfolio", icon_url=ctx.author.avatar.url if ctx.author.avatar else ctx.author.default_avatar.url)
            balance_embed.set_footer(text=f"Token ID: {token['symbol']} - Wallet")

            await loading.edit(content=None, embed=balance_embed)
            return

        if arg and arg.upper() == "TOP":
            await loading.edit(content=None, embed=info_embed("Top Balances", "Top functionality is active but showing simplified version."))
            return

        view = BalancePaginationView(ctx, balances, total_usd, user_wallet, self)
        await loading.edit(content=None, embed=view.get_embed_for_page(0), view=view)

    @commands.hybrid_command(name="balance_history", description="View your transaction history", aliases=["history", "txhistory"])
    async def balance_history(self, ctx: commands.Context, page: typing.Optional[int] = 1,
                              token: str = None, kind: str = None, since: str = None, until: str = None):
        from tools.history_ui import FilteredHistoryView, history_query
        await ctx.defer(ephemeral=True)
        try:
            query = history_query(ctx.author.id, token, kind, since, until)
        except ValueError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        view = FilteredHistoryView(ctx, self, query, page or 1)
        embed = await view.render()
        await ctx.send(embed=embed, view=view if view.count else None, ephemeral=True)


from tools.balance_controls import BalancePaginationView


from tools.history_ui import FilteredHistoryView


class HistoryPaginationView(FilteredHistoryView):
    def __init__(self, ctx, current_page, total_pages, user_id, cog, per_page=5):
        super().__init__(ctx, cog, {"user_id": user_id}, current_page, per_page)


async def setup(bot):
    await bot.add_cog(BalanceCog(bot))
