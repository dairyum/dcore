from tools.operation_receipts import ReceiptButton, receipt_view, record_operation
from tools.wallet_channel_log import send_wallet_log
# cogs/withdraw.py - Router principal de retiros
import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View, Select
import asyncio
import logging
import math
from decimal import Decimal, ROUND_DOWN
from discord.ext import tasks
from datetime import datetime, timezone

# Importar handlers modulares
from .withdraw_handlers.wax import WaxWithdraw
from .withdraw_handlers.bnb import BnbWithdraw
from .withdraw_handlers.polygon import PolygonWithdraw
from .withdraw_handlers.banano import BananoWithdraw
from .withdraw_handlers.nano import NanoWithdraw
from .withdraw_handlers.xrp import XrpWithdraw
from .withdraw_handlers.stellar import StellarWithdraw
from .withdraw_handlers.solana import SolanaWithdraw
from .withdraw_handlers.arbitrum import ArbitrumWithdraw
from .withdraw_handlers.optimism import OptimismWithdraw
from .withdraw_handlers.avalanche import AvalancheWithdraw
from .withdraw_handlers.sonic import SonicWithdraw, FantomWithdraw
from .withdraw_handlers.lightning import LightningWithdraw
from .withdraw_handlers.tron import TronWithdraw
from .withdraw_handlers.ton import TonWithdraw
from .withdraw_handlers.doge import DogeWithdraw
from .withdraw_handlers.ltc import LtcWithdraw
from .withdraw_handlers.base import BaseWithdraw

log = logging.getLogger("withdraw")


def available_amount(current, fee, token):
    available = max(0, current - fee)
    if token.get("blockchain", "").lower() == "wax":
        unit = Decimal(1).scaleb(-int(token.get("precision", 8)))
        return float(Decimal(str(available)).quantize(unit, rounding=ROUND_DOWN))
    return available


class WithdrawConfirmView(discord.ui.View):
    def __init__(self, author):
        super().__init__(timeout=60.0)
        self.author = author
        self.value = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.green, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            return
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            return
        self.value = False
        self.stop()
        await interaction.response.defer()


class Withdraw(commands.Cog):
    """Router principal para retiros - delega a handlers especificos"""

    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection

        # Inicializar handlers por blockchain
        self.handlers = {
            'wax': WaxWithdraw(bot, self.wallets),
            'bnb': BnbWithdraw(bot, self.wallets),
            'polygon': PolygonWithdraw(bot, self.wallets),
            'banano': BananoWithdraw(bot, self.wallets),
            'nano': NanoWithdraw(bot, self.wallets),
            'xrp': XrpWithdraw(bot, self.wallets),
            'stellar': StellarWithdraw(bot, self.wallets),
            'solana': SolanaWithdraw(bot, self.wallets),
            'arbitrum': ArbitrumWithdraw(bot, self.wallets),
            'arbitrum_one': ArbitrumWithdraw(bot, self.wallets),
            'optimism': OptimismWithdraw(bot, self.wallets),
            'op': OptimismWithdraw(bot, self.wallets),
            'avalanche': AvalancheWithdraw(bot, self.wallets),
            'avax': AvalancheWithdraw(bot, self.wallets),
            'sonic': SonicWithdraw(bot, self.wallets),
            'fantom': FantomWithdraw(bot, self.wallets),
            'lightning': LightningWithdraw(bot, self.wallets),
            'btc': LightningWithdraw(bot, self.wallets),
            'sats': LightningWithdraw(bot, self.wallets),
            'ln': LightningWithdraw(bot, self.wallets),
            'tron': TronWithdraw(bot, self.wallets),
            'trx': TronWithdraw(bot, self.wallets),
            'ton': TonWithdraw(bot, self.wallets),
            'toncoin': TonWithdraw(bot, self.wallets),
            'doge': DogeWithdraw(bot, self.wallets),
            'dogecoin': DogeWithdraw(bot, self.wallets),
            'ltc': LtcWithdraw(bot, self.wallets),
            'base': BaseWithdraw(bot, self.wallets),
            'litecoin': LtcWithdraw(bot, self.wallets),
        }

    async def cog_load(self):
        self.bot.add_dynamic_items(ReceiptButton)
        self.reconcile_wax.start()

    @tasks.loop(minutes=1)
    async def reconcile_wax(self):
        try:
            handler = self.handlers["wax"]
            await handler.journal.reconcile(handler.notify)
        except Exception:
            log.exception("WAX reconciliation unavailable")

    async def cog_unload(self):
        self.reconcile_wax.cancel()
        self.bot.remove_dynamic_items(ReceiptButton)

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def get_val(self, doc, key, blockchain=None):
        """Obtiene balance del documento"""
        if not doc:
            return 0.0
        val = doc.get(key, doc.get('balances', {}).get(key, 0.0))
        if val == 0.0 and blockchain:
            b_key = f"{key}_{blockchain}"
            val = doc.get('balances', {}).get(b_key, 0.0)
        return val

    def format_balance(self, amount, precision=8):
        """Formatea el balance para mostrar"""
        if amount == 0:
            return "0.0"
        formatted = f"{amount:.{precision}f}"
        if '.' in formatted:
            formatted = formatted.rstrip('0').rstrip('.')
        if formatted == "":
            formatted = "0.0"
        return formatted

    @commands.hybrid_command(name="withdraw", description="Withdraw tokens to external wallet")
    @app_commands.describe(
        token_symbol="Token symbol (WAX, BNB, MATIC, etc)",
        amount="Amount to withdraw (or 'all' for maximum)",
        address="Destination address"
    )
    async def withdraw(self, ctx: commands.Context, token_symbol: str = None, amount: str = None, address: str = None):
        """Main withdraw command"""
        user_id = str(ctx.author.id)

        # Show help if no arguments
        if not token_symbol:
            await self.show_withdraw_help(ctx)
            return

        # Parse amount - handle "all" case
        token_symbol = token_symbol.upper()
        token_info = next((t for t in self.tokens if t['symbol'] == token_symbol), None)

        if not token_info:
            embed = discord.Embed(
                title="❌ Token Not Found",
                description=f"Token **{token_symbol}** is not supported.",
                color=discord.Color.red()
            )
            embed.add_field(name="💡 Tip", value="Use `/withdraw` without arguments to see available tokens.", inline=False)
            await ctx.send(embed=embed, ephemeral=True)
            return

        blockchain = token_info.get('blockchain', '').lower()
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))
        current_bal = self.get_val(user_doc, token_symbol, blockchain)

        # Handle "all" amount
        if amount and isinstance(amount, str) and amount.lower() == "all":
            handler = self.handlers.get(blockchain)
            if not handler:
                await ctx.send(f"❌ Blockchain **{blockchain}** not supported for withdrawals.", ephemeral=True)
                return

            fee = await handler.estimate_fee(token_info)
            if fee is None:
                await ctx.send("⚠️ Could not price the network fee right now. Try again shortly.", ephemeral=True)
                return
            amount_float = available_amount(current_bal, fee, token_info)

            if not math.isfinite(amount_float) or amount_float <= 0:
                embed = discord.Embed(
                    title="❌ Insufficient Balance",
                    description=f"Your balance is too low to cover the network fee.",
                    color=discord.Color.red()
                )
                embed.add_field(name="💰 Balance", value=f"`{self.format_balance(current_bal, token_info.get('precision', 8))} {token_symbol}`", inline=True)
                embed.add_field(name="⛽ Network Fee", value=f"`{fee:.8f} {token_symbol}`", inline=True)
                await ctx.send(embed=embed, ephemeral=True)
                return

            if not address:
                await self.ask_for_address(ctx, token_info, amount_float, current_bal, fee)
                return

            await self.process_withdraw(ctx, token_symbol, amount_float, address)
            return

        # Validate numeric amount
        if amount:
            # Convert to string if it's a number (from slash command)
            amount_str = str(amount) if not isinstance(amount, str) else amount

            try:
                amount_float = float(amount_str)
                if not math.isfinite(amount_float) or amount_float <= 0:
                    raise ValueError("Enter a positive amount")
            except ValueError:
                embed = discord.Embed(
                    title="❌ Invalid Amount",
                    description=f"**{amount_str}** is not a valid amount.",
                    color=discord.Color.red()
                )
                embed.add_field(name="💡 Valid Formats", value="• Numbers: `10.5`, `100`\n• `all` — Withdraw maximum available", inline=False)
                await ctx.send(embed=embed, ephemeral=True)
                return
        else:
            # Interactive mode
            await self.interactive_withdraw(ctx, token_symbol, None, address)
            return

        if not address:
            await self.ask_for_address(ctx, token_info, amount_float, current_bal, 0)
            return

        await self.process_withdraw(ctx, token_symbol, amount_float, address)

    async def show_withdraw_help(self, ctx):
        """Shows withdraw help with available tokens"""
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))

        # Get available tokens with balance
        available = []
        for t in self.tokens:
            bal = self.get_val(user_doc, t['symbol'], t.get('blockchain'))
            if bal > 0:
                available.append({
                    'symbol': t['symbol'],
                    'name': t['name'],
                    'blockchain': t['blockchain'],
                    'balance': bal,
                    'emoji': t.get('emoji', ''),
                    'precision': t.get('precision', 8)
                })

        if not available:
            embed = discord.Embed(
                title="💸 Withdrawals",
                description="You don't have any tokens to withdraw.",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="💡 Tip", value="Use `/deposit <TOKEN>` to add funds to your wallet.", inline=False)
            embed.set_author(name=f"{self.bot.user.display_name} Withdraw System", icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None)
            await ctx.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title="💸 Withdrawals",
            description="Select a token to withdraw or use the command with parameters:",
            color=0x5865F2,
            timestamp=datetime.now(timezone.utc)
        )

        embed.add_field(
            name="📝 Usage",
            value="`/withdraw <TOKEN> <AMOUNT> <ADDRESS>`\n`/withdraw <TOKEN> all <ADDRESS>`",
            inline=False
        )

        embed.add_field(
            name="💡 Examples",
            value=(
                "• `/withdraw WAX 10 wax.account`\n"
                "• `/withdraw BNB all 0x123...`\n"
                "• `/withdraw MATIC 5.5 0xabc...`"
            ),
            inline=False
        )

        # Show tokens with balance
        tokens_list = []
        for t in available[:10]:
            formatted_bal = self.format_balance(t['balance'], t['precision'])
            tokens_list.append(f"{t['emoji']} **{t['symbol']}** — `{formatted_bal}` ({t['blockchain'].upper()})")

        if len(available) > 10:
            tokens_list.append(f"_...and {len(available) - 10} more_")

        embed.add_field(
            name="💰 Your Tokens",
            value="\n".join(tokens_list),
            inline=False
        )

        embed.set_author(name=f"{self.bot.user.display_name} Withdraw System", icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None)
        embed.set_footer(text="DTEMPEST Security Protocol")

        # Add token selection buttons if few tokens
        if len(available) <= 5:
            view = TokenSelectionView(available, ctx.author)
            await ctx.send(embed=embed, view=view, ephemeral=True)
        else:
            await ctx.send(embed=embed, ephemeral=True)

    async def ask_for_address(self, ctx, token_info, amount_float, current_bal, fee):
        """Asks user for destination address with embed"""
        blockchain = token_info.get('blockchain', '').upper()

        embed = discord.Embed(
            title="📍 Destination Address",
            description=f"Enter your **{blockchain}** address.",
            color=0xF0B90B
        )

        embed.add_field(
            name="📤 Sending",
            value=f"{token_info.get('emoji', '')} **{self.format_balance(amount_float, token_info.get('precision', 8))} {token_info['symbol']}**",
            inline=False
        )

        if fee > 0:
            embed.add_field(
                name="⛽ Fee",
                value=f"`{fee:.8f} {token_info['symbol']}`",
                inline=False
            )

        embed.add_field(
            name="⚠️ Warning",
            value=f"Only **{blockchain}** addresses. Wrong network = lost funds.",
            inline=False
        )

        await ctx.send(embed=embed, ephemeral=True)

        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel

        try:
            msg = await self.bot.wait_for('message', check=check, timeout=60.0)
            address = msg.content.strip()

            # Validate address format based on blockchain
            if blockchain.lower() == 'wax':
                if not address or len(address) < 6:
                    await ctx.send("❌ Invalid WAX account format. Example: `myaccount123`", ephemeral=True)
                    return

                # Ask for memo
                memo_embed = discord.Embed(
                    title="📝 Withdrawal Memo",
                    description="Type your memo or `none` for no memo.",
                    color=0xFFA500
                )
                memo_embed.set_footer(text="DTEMPEST Wallet")

                await ctx.send(embed=memo_embed, ephemeral=True)

                try:
                    memo_msg = await self.bot.wait_for('message', check=check, timeout=60.0)
                    memo = memo_msg.content.strip()

                    if memo.lower() == 'none':
                        memo = "Withdrawal successful. Thanks for using DTEMPEST!"
                except asyncio.TimeoutError:
                    memo = "Withdrawal successful. Thanks for using DTEMPEST!"

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address, memo)

            elif blockchain.lower() in ['bnb', 'polygon']:
                if not address.startswith('0x') or len(address) != 42:
                    await ctx.send(f"❌ Invalid {blockchain} address. Must start with `0x` and be 42 characters.", ephemeral=True)
                    return

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address)

            elif blockchain.lower() == 'banano':
                if not address.startswith('ban_') or len(address) != 64:
                    await ctx.send("❌ Invalid Banano address. Must start with `ban_` and be 64 characters.", ephemeral=True)
                    return

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address)

            elif blockchain.lower() == 'nano':
                if not address.startswith('nano_') or len(address) != 65:
                    await ctx.send("❌ Invalid Nano address. Must start with `nano_` and be 65 characters.", ephemeral=True)
                    return

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address)

            elif blockchain.lower() == 'solana':
                try:
                    from solders.pubkey import Pubkey
                    Pubkey.from_string(address)
                except Exception:
                    await ctx.send("❌ Invalid Solana address.", ephemeral=True)
                    return

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address)

            elif blockchain.lower() in ('ltc', 'litecoin'):
                valid = (address.startswith('ltc1') and 42 <= len(address) <= 62) or (
                    address[:1] in ('L', 'M') and 26 <= len(address) <= 34
                )
                if not valid:
                    await ctx.send("❌ Invalid Litecoin address.", ephemeral=True)
                    return

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address)

            elif blockchain.lower() in ('xrp', 'stellar'):
                if blockchain.lower() == 'xrp':
                    valid = address.startswith('r') and 25 <= len(address) <= 35
                    network_name, tag_name = "XRP Ledger", "Destination Tag"
                else:
                    valid = address.startswith('G') and len(address) == 56
                    network_name, tag_name = "Stellar", "Memo ID"

                if not valid:
                    await ctx.send(f"❌ Invalid {network_name} address.", ephemeral=True)
                    return

                tag_embed = discord.Embed(
                    title=f"📝 {tag_name}",
                    description=(
                        f"If you're withdrawing to an exchange, it almost certainly requires a "
                        f"**{tag_name}** — check your exchange's deposit page. Type the number, "
                        f"or `none` if you don't need one."
                    ),
                    color=0xFFA500
                )
                tag_embed.set_footer(text="DTEMPEST Wallet")
                await ctx.send(embed=tag_embed, ephemeral=True)

                try:
                    tag_msg = await self.bot.wait_for('message', check=check, timeout=60.0)
                    tag = tag_msg.content.strip()
                    if tag.lower() == 'none':
                        tag = None
                    elif not tag.isdigit():
                        await ctx.send(f"❌ Invalid {tag_name} — must be a whole number or `none`.", ephemeral=True)
                        return
                except asyncio.TimeoutError:
                    tag = None

                await self.process_withdraw(ctx, token_info['symbol'], amount_float, address, tag)

            else:
                await ctx.send(f"❌ Blockchain **{blockchain}** address validation not implemented.", ephemeral=True)

        except asyncio.TimeoutError:
            await ctx.send("⏱️ Timeout. Please try again with `/withdraw`", ephemeral=True)

    async def interactive_withdraw(self, ctx, token_symbol, amount, address):
        """Interactive mode for withdrawals"""
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": str(ctx.author.id)}))

        if not token_symbol:
            await self.show_withdraw_help(ctx)
            return

        token_info = next((t for t in self.tokens if t['symbol'] == token_symbol.upper()), None)
        if not token_info:
            embed = discord.Embed(
                title="❌ Invalid Token",
                description=f"Token **{token_symbol}** not found.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        blockchain = token_info.get('blockchain', '').lower()
        current_bal = self.get_val(user_doc, token_info['symbol'], blockchain)

        if current_bal <= 0:
            embed = discord.Embed(
                title="❌ Insufficient Balance",
                description=f"You don't have any **{token_info['symbol']}** to withdraw.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Ask for amount
        embed = discord.Embed(
            title=f"💸 Withdraw {token_info['symbol']}",
            description=f"How much **{token_info['symbol']}** do you want to withdraw?",
            color=0x5865F2,
            timestamp=datetime.now(timezone.utc)
        )

        formatted_bal = self.format_balance(current_bal, token_info.get('precision', 8))
        embed.add_field(name="💰 Your Balance", value=f"`{formatted_bal} {token_info['symbol']}`", inline=False)
        embed.add_field(
            name="💡 Options",
            value=f"• Type a number (e.g., `10`)\n• Type `all` to withdraw everything",
            inline=False
        )
        embed.set_footer(text="Type your answer below")

        await ctx.send(embed=embed, ephemeral=True)

        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel

        try:
            msg = await self.bot.wait_for('message', check=check, timeout=60.0)
            amount_str = msg.content.strip().lower()

            if amount_str == "all":
                handler = self.handlers.get(blockchain)
                if not handler:
                    await ctx.send(f"❌ Blockchain **{blockchain}** not supported.", ephemeral=True)
                    return

                fee = await handler.estimate_fee(token_info)
                if fee is None:
                    await ctx.send("⚠️ Could not price the network fee right now. Try again shortly.", ephemeral=True)
                    return
                amount_float = available_amount(current_bal, fee, token_info)
            else:
                try:
                    amount_float = float(amount_str)
                except ValueError:
                    await ctx.send("❌ Invalid amount. Please use a number or `all`.", ephemeral=True)
                    return

            if not math.isfinite(amount_float) or amount_float <= 0:
                await ctx.send("❌ Amount must be greater than zero.", ephemeral=True)
                return

            await self.ask_for_address(ctx, token_info, amount_float, current_bal, 0)

        except asyncio.TimeoutError:
            await ctx.send("⏱️ Timeout. Please try again.", ephemeral=True)

    async def process_withdraw(self, ctx, token_symbol, amount, address, memo=None):
        """Procesa el retiro usando el handler apropiado"""
        user_id = str(ctx.author.id)
        token_info = next((t for t in self.tokens if t['symbol'] == token_symbol), None)

        if not token_info:
            embed = discord.Embed(
                title="❌ Token Not Found",
                description=f"Token **{token_symbol}** is not supported.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if not math.isfinite(amount) or amount <= 0:
            embed = discord.Embed(
                title="❌ Invalid Amount",
                description="Amount must be greater than zero.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        blockchain = token_info.get('blockchain', '').lower()

        # Router: seleccionar handler segun blockchain
        handler = self.handlers.get(blockchain)

        if not handler:
            embed = discord.Embed(
                title="❌ Unsupported Blockchain",
                description=f"Blockchain **{blockchain}** is not supported for withdrawals.",
                color=discord.Color.red()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Verificar balance
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))
        current_bal = self.get_val(user_doc, token_symbol, blockchain)

        # Estimar fee (en vivo, en las unidades del token que se retira)
        fee = await handler.estimate_fee(token_info)
        if fee is None:
            embed = discord.Embed(
                title="⚠️ Fee Unavailable",
                description="Could not price the network fee right now (price data unavailable). Try again shortly.",
                color=discord.Color.orange()
            )
            await ctx.send(embed=embed, ephemeral=True)
            return
        total_needed = amount + fee

        log.info(f"Withdraw request: user={user_id}, token={token_symbol}, amount={amount}, fee={fee}, balance={current_bal}")

        if current_bal < total_needed:
            embed = discord.Embed(
                title="❌ Insufficient Balance",
                description="You don't have enough balance for this withdrawal.",
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="💰 Your Balance", value=f"`{self.format_balance(current_bal, token_info.get('precision', 8))} {token_symbol}`", inline=True)
            embed.add_field(name="💸 Amount Needed", value=f"`{self.format_balance(total_needed, token_info.get('precision', 8))} {token_symbol}`", inline=True)
            embed.add_field(name="💡 Amount + Fee", value=f"Amount: `{self.format_balance(amount, token_info.get('precision', 8))}`\nFee: `{fee:.8f}`", inline=False)
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Embed de confirmacion
        confirm_embed = discord.Embed(
            title="⚠️ Confirm Withdrawal",
            description="Please review the details before confirming:",
            color=discord.Color.orange(),
            timestamp=datetime.now(timezone.utc)
        )
        confirm_embed.add_field(name="🪙 Token", value=f"{token_info.get('emoji', '')} **{token_symbol}**", inline=True)
        confirm_embed.add_field(name="📊 Amount", value=f"`{self.format_balance(amount, token_info.get('precision', 8))}`", inline=True)
        confirm_embed.add_field(name="⛽ Fee", value=f"`{fee:.8f}`", inline=True)
        confirm_embed.add_field(name="📤 Total Deducted", value=f"**`{self.format_balance(total_needed, token_info.get('precision', 8))}`**", inline=True)
        confirm_embed.add_field(name="📍 Destination", value=f"`{address}`", inline=False)
        confirm_embed.add_field(name="🌐 Network", value=f"**{blockchain.upper()}**", inline=False)

        view = WithdrawConfirmView(ctx.author)
        msg = await ctx.send(embed=confirm_embed, view=view, ephemeral=True)

        await view.wait()

        if view.value is None:
            await msg.edit(content="⏱️ Timeout. Withdrawal cancelled.", embed=None, view=None)
            return
        elif not view.value:
            await msg.edit(content="❌ Withdrawal cancelled.", embed=None, view=None)
            return

        reference = await record_operation(self.bot, user_id, "withdrawal", blockchain,
                                           token_symbol, amount, "processing")
        view = receipt_view(reference)
        try:
            await msg.edit(content="⏳ Processing withdrawal...", embed=None, view=view)
        except discord.HTTPException:
            pass
        try:
            kwargs = {"reference": reference} if blockchain == "wax" else {}
            success, tx_id, error_msg = await handler.execute_withdraw(user_id, address, amount, token_info, memo, **kwargs)
        except Exception:
            success, tx_id, error_msg = False, None, "Could not verify the outcome. Contact support before retrying."
        if success is None:
            pending = discord.Embed(title="Withdrawal pending", description=error_msg, color=discord.Color.orange())
            pending.add_field(name="Receipt", value=reference)
            await msg.edit(content=None, embed=pending, view=view)
            return
        try:
            await asyncio.to_thread(self.bot.db["wallet_operation_receipts"].update_one, {"_id": reference, "status": "processing"},
                                    {"$set": {"status": "submitted" if success else "review", "tx_id": tx_id}})
        except Exception:
            log.exception("Could not update withdrawal receipt %s", reference)

        if success:
            # WAX logs in its journal callback, including withdrawals recovered later.
            if blockchain != "wax":
                await send_wallet_log(self.bot, "withdraw", user_id, token_symbol, amount,
                                      network=blockchain, tx_id=tx_id, reference=reference)
            success_embed = discord.Embed(
                title="✅ Withdrawal Successful",
                description="Your withdrawal has been processed successfully!",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            success_embed.add_field(name="📤 Sent", value=f"`{self.format_balance(amount, token_info.get('precision', 8))} {token_symbol}`", inline=True)
            success_embed.add_field(name="⛽ Fee", value=f"`{fee:.8f} {token_symbol}`", inline=True)
            success_embed.add_field(name="📝 Transaction ID", value=f"`{tx_id}`", inline=False)

            # FIX: Link al explorer segun blockchain — todos dentro del bloque if success
            if blockchain == 'wax':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Waxblock](https://waxblock.io/transaction/{tx_id})", inline=False)
            elif blockchain == 'bnb':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on BscScan](https://bscscan.com/tx/{tx_id})", inline=False)
            elif blockchain == 'polygon':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Polygonscan](https://polygonscan.com/tx/{tx_id})", inline=False)
            elif blockchain == 'banano':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Creeper](https://creeper.banano.cc/explorer/block/{tx_id})", inline=False)
            elif blockchain == 'nano':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Blocklattice](https://blocklattice.io/block/{tx_id})", inline=False)
            elif blockchain == 'xrp':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on XRPScan](https://xrpscan.com/tx/{tx_id})", inline=False)
            elif blockchain == 'stellar':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on StellarExpert](https://stellar.expert/explorer/public/tx/{tx_id})", inline=False)
            elif blockchain == 'solana':
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Solscan](https://solscan.io/tx/{tx_id})", inline=False)
            elif blockchain in ('ltc', 'litecoin'):
                success_embed.add_field(name="🔗 Explorer", value=f"[View on Litecoinspace](https://litecoinspace.org/tx/{tx_id})", inline=False)

            success_embed.set_footer(text="DTEMPEST Wallet • Withdrawal Complete")
            await msg.edit(content=None, embed=success_embed, view=view)

        else:
            error_embed = discord.Embed(
                title="❌ Withdrawal Failed",
                description="An error occurred during the withdrawal process.",
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc)
            )
            error_embed.add_field(name="Error", value=f"```\n{error_msg}\n```", inline=False)
            error_embed.add_field(name="💡 What to do", value="• Open View status to contact support before retrying", inline=False)
            await msg.edit(content=None, embed=error_embed, view=view)


class TokenSelectionView(discord.ui.View):
    """View for token selection buttons"""

    def __init__(self, tokens, author):
        super().__init__(timeout=60)
        self.author = author
        self.selected_token = None

        for i, token in enumerate(tokens[:5]):
            btn = Button(
                label=token['symbol'],
                style=discord.ButtonStyle.primary,
                emoji=token.get('emoji', '💰')
            )
            btn.callback = self._make_callback(token['symbol'])
            self.add_item(btn)

    def _make_callback(self, symbol):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.author.id:
                await interaction.response.send_message("❌ This is not your withdrawal.", ephemeral=True)
                return

            self.selected_token = symbol
            self.stop()

            # Trigger interactive withdraw for this token
            ctx = await interaction.client.get_context(interaction.message)
            ctx.author = interaction.user

            cog = interaction.client.get_cog('Withdraw')
            if cog:
                await cog.interactive_withdraw(ctx, symbol, None, None)

        return callback


async def setup(bot):
    await bot.add_cog(Withdraw(bot))
