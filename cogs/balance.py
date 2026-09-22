import discord
from discord.ext import commands
from discord.ui import Button, View
import typing
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.embeds import *
from tools.balance_helper import get_user_balance, ensure_wallet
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
        wallet_data = await get_user_balance(self.bot, user_id)
        user_wallet = wallet_data['raw_wallet']

        if not user_wallet or not wallet_data['balances']:
            user_wallet = await ensure_wallet(self.bot, user_id) or {'user_id': user_id, 'xp': 0, 'level': 1}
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
    async def balance_history(self, ctx: commands.Context, page: typing.Optional[int] = 1):
        user_id = str(ctx.author.id)
        await ctx.defer()

        per_page = 5
        skip = (page - 1) * per_page

        loop = asyncio.get_event_loop()
        total_txs = await loop.run_in_executor(
            None,
            lambda: self.transactions_collection.count_documents({"user_id": user_id})
        )

        if total_txs == 0:
            await ctx.send("No transactions yet!")
            return

        total_pages = max(1, (total_txs + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        skip = (page - 1) * per_page

        txs = await loop.run_in_executor(
            None,
            lambda: list(self.transactions_collection.find(
                {"user_id": user_id}
            ).sort("timestamp", -1).skip(skip).limit(per_page))
        )

        embed = discord.Embed(
            title="Transaction History",
            description=f"Your transactions - Page {page}/{total_pages}",
            color=discord.Color.blue(),
            timestamp=datetime.now(timezone.utc)
        )

        tx_icons = {
            "deposit": chr(128229), "withdraw": chr(128228), "tip": chr(128184),
            "trade": chr(128177), "mine": chr(9935), "airdrop": chr(127873),
            "boost": chr(128640), "upgrade": chr(9889), "default": chr(128176)
        }

        for tx in txs:
            tx_type = tx.get("type", "default")
            icon = tx_icons.get(tx_type, tx_icons["default"])
            amount = tx.get("amount", 0)
            token_raw = tx.get("token", "")

            if isinstance(token_raw, dict):
                token_symbol = token_raw.get("symbol", "???")
            else:
                token_symbol = str(token_raw)

            desc = tx.get("description", "")
            ts = tx.get("timestamp", "")

            try:
                if isinstance(ts, datetime):
                    dt = ts
                else:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                ts_formatted = dt.strftime("%m/%d %H:%M")
            except Exception:
                if isinstance(ts, datetime):
                    ts_formatted = ts.strftime("%m/%d %H:%M")
                else:
                    ts_formatted = str(ts)[:10] if ts else "Unknown"

            embed.add_field(
                name=f"{icon} {tx_type.upper()} - {ts_formatted}",
                value=f"`{amount:.4f} {token_symbol}`\n{desc}",
                inline=False
            )

        if total_pages > 1:
            view = HistoryPaginationView(ctx, page, total_pages, user_id, self, per_page)
            embed.set_footer(text=f"Page {page}/{total_pages} - {total_txs} total transactions - Wallet")
            await ctx.send(embed=embed, view=view)
        else:
            embed.set_footer(text=f"{total_txs} total transactions - Wallet")
            await ctx.send(embed=embed)


class BalancePaginationView(View):
    def __init__(self, ctx, balances, total_usd, user_wallet, cog, per_page=8):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.balances = balances
        self.total_usd = total_usd
        self.user_wallet = user_wallet
        self.cog = cog
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (len(balances) + per_page - 1) // per_page)

        self.first_btn = Button(emoji="\u23EE\uFE0F", style=discord.ButtonStyle.secondary, disabled=True)
        self.first_btn.callback = self.first_page
        self.add_item(self.first_btn)

        self.prev_btn = Button(emoji="\u25C0\uFE0F", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="\u25B6\uFE0F", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.last_btn = Button(emoji="\u23ED\uFE0F", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.last_btn.callback = self.last_page
        self.add_item(self.last_btn)

        self._update_buttons()

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.last_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"

    def get_embed_for_page(self, page):
        start = page * self.per_page
        end = start + self.per_page
        page_balances = self.balances[start:end]

        total_str = self.cog.format_usd(self.total_usd)
        embed = discord.Embed(
            title="Wallet Dashboard",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )

        for entry in page_balances:
            token = next((t for t in self.cog.tokens if t['symbol'] == entry['symbol']), None)
            if token:
                bal_str = self.cog.format_balance(entry['amount'], entry['precision'])
                usd_str = self.cog.format_usd(entry['usd_value'])
                embed.add_field(
                    name=f"{entry['emoji']} {entry['name']}",
                    value=f"**{bal_str}** {entry['symbol']}\n`${usd_str}`",
                    inline=True
                )

        tokens_with_balance = len([b for b in self.balances if b['amount'] > 0])
        embed.set_footer(text=f"Total Value: ${total_str} USD | Page {page + 1}/{self.total_pages}")

        return embed

    async def _check_user(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This is not your wallet.", ephemeral=True)
            return False
        return True

    async def _safe_edit(self, interaction: discord.Interaction):
        """Discord invalidates an interaction token if the response isn't
        sent within ~3s (slow event loop, network hiccup) — that shows up as
        a NotFound/"Unknown interaction" 404. It's a lost button click, not a
        bug worth an unhandled-exception log, so swallow it quietly."""
        embed = self.get_embed_for_page(self.current_page)
        try:
            await interaction.response.edit_message(embed=embed, view=self)
        except discord.InteractionResponded:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.NotFound:
            pass

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = 0
        self._update_buttons()
        await self._safe_edit(interaction)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = self.total_pages - 1
        self._update_buttons()
        await self._safe_edit(interaction)


class HistoryPaginationView(View):
    def __init__(self, ctx, current_page, total_pages, user_id, cog, per_page=5):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.current_page = current_page
        self.total_pages = total_pages
        self.user_id = user_id
        self.cog = cog
        self.per_page = per_page

        self.first_btn = Button(emoji="\u23EE\uFE0F", style=discord.ButtonStyle.secondary, disabled=(current_page <= 1))
        self.first_btn.callback = self.first_page
        self.add_item(self.first_btn)

        self.prev_btn = Button(emoji="\u25C0\uFE0F", style=discord.ButtonStyle.secondary, disabled=(current_page <= 1))
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"{current_page}/{total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="\u25B6\uFE0F", style=discord.ButtonStyle.secondary, disabled=(current_page >= total_pages))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.last_btn = Button(emoji="\u23ED\uFE0F", style=discord.ButtonStyle.secondary, disabled=(current_page >= total_pages))
        self.last_btn.callback = self.last_page
        self.add_item(self.last_btn)

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page <= 1
        self.prev_btn.disabled = self.current_page <= 1
        self.next_btn.disabled = self.current_page >= self.total_pages
        self.last_btn.disabled = self.current_page >= self.total_pages
        self.page_btn.label = f"{self.current_page}/{self.total_pages}"

    async def _check_user(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This is not your history.", ephemeral=True)
            return False
        return True

    async def _fetch_page_embed(self, page):
        skip = (page - 1) * self.per_page
        loop = asyncio.get_event_loop()
        total_txs = await loop.run_in_executor(
            None,
            lambda: self.cog.transactions_collection.count_documents({"user_id": self.user_id})
        )

        if total_txs == 0:
            return None, 0

        self.total_pages = max(1, (total_txs + self.per_page - 1) // self.per_page)

        txs = await loop.run_in_executor(
            None,
            lambda: list(self.cog.transactions_collection.find(
                {"user_id": self.user_id}
            ).sort("timestamp", -1).skip(skip).limit(self.per_page))
        )

        tx_icons = {
            "deposit": chr(128229), "withdraw": chr(128228), "tip": chr(128184),
            "trade": chr(128177), "mine": chr(9935), "airdrop": chr(127873),
            "boost": chr(128640), "upgrade": chr(9889), "default": chr(128176)
        }

        embed = discord.Embed(
            title="Transaction History",
            description=f"Your transactions - Page {page}/{self.total_pages}",
            color=discord.Color.blue(),
            timestamp=datetime.now(timezone.utc)
        )

        for tx in txs:
            tx_type = tx.get("type", "default")
            icon = tx_icons.get(tx_type, tx_icons["default"])
            amount = tx.get("amount", 0)
            token_raw = tx.get("token", "")

            if isinstance(token_raw, dict):
                token_symbol = token_raw.get("symbol", "???")
            else:
                token_symbol = str(token_raw)

            desc = tx.get("description", "")
            ts = tx.get("timestamp", "")

            try:
                if isinstance(ts, datetime):
                    dt = ts
                else:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                ts_formatted = dt.strftime("%m/%d %H:%M")
            except Exception:
                if isinstance(ts, datetime):
                    ts_formatted = ts.strftime("%m/%d %H:%M")
                else:
                    ts_formatted = str(ts)[:10] if ts else "Unknown"

            embed.add_field(
                name=f"{icon} {tx_type.upper()} - {ts_formatted}",
                value=f"`{amount:.4f} {token_symbol}`\n{desc}",
                inline=False
            )

        embed.set_footer(text=f"Page {page}/{self.total_pages} - {total_txs} total transactions - Wallet")
        return embed, total_txs

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = 1
        self._update_buttons()
        embed, _ = await self._fetch_page_embed(self.current_page)
        if embed:
            await interaction.response.edit_message(embed=embed, view=self)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page > 1:
            self.current_page -= 1
            self._update_buttons()
            embed, _ = await self._fetch_page_embed(self.current_page)
            if embed:
                await interaction.response.edit_message(embed=embed, view=self)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page < self.total_pages:
            self.current_page += 1
            self._update_buttons()
            embed, _ = await self._fetch_page_embed(self.current_page)
            if embed:
                await interaction.response.edit_message(embed=embed, view=self)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = self.total_pages
        self._update_buttons()
        embed, _ = await self._fetch_page_embed(self.current_page)
        if embed:
            await interaction.response.edit_message(embed=embed, view=self)


async def setup(bot):
    await bot.add_cog(BalanceCog(bot))