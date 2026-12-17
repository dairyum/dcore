# cogs/pay.py - Formal peer-to-peer payment with a mandatory concept/receipt
import asyncio
import logging
import math
import os
import sys
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord import app_commands

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price
from cogs.mine import create_onchain_tx
from tools.nft_actions import NFTActionError
from tools.payment_requests import PaymentRequests, ReviewRequest, card, request_state
from tools.ratelimit import owner_cooldown

logger = logging.getLogger("PaySystem")

MAX_PAY_AMOUNT = 1_000_000
MIN_PAY_AMOUNT = 0.00000001


def format_amount(amount, precision=8):
    formatted = f"{amount:.{precision}f}"
    if '.' in formatted:
        formatted = formatted.rstrip('0').rstrip('.')
    return formatted or "0.0"


class PaySystem(commands.Cog):
    """Single-recipient payment with a required concept, meant to read as a
    formal invoice/receipt rather than a casual tip."""

    def __init__(self, bot):
        self.bot = bot
        self.requests = PaymentRequests(bot)
        logger.info("PaySystem cog loaded successfully.")

    async def cog_load(self):
        await self.requests.indexes()
        self.bot.add_dynamic_items(ReviewRequest)

    def cog_unload(self):
        self.bot.remove_dynamic_items(ReviewRequest)

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get('balances', {}).get(token, 0.0))

    @commands.hybrid_group(name="pay", description="Send payments and manage payment requests", fallback="send",
                           invoke_without_command=True)
    @app_commands.describe(
        user="User to pay",
        amount="Amount to send",
        token="Token symbol",
        concept="What this payment is for (shown on the receipt)"
    )
    async def pay(self, ctx: commands.Context, user: discord.Member, amount: float, token: str, concept: str):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)

        if user.bot:
            await ctx.send("❌ **Error**: You can't pay a bot.", ephemeral=True)
            return
        if user.id == ctx.author.id:
            await ctx.send("❌ **Error**: You can't pay yourself.", ephemeral=True)
            return

        if not concept or not concept.strip():
            await ctx.send("❌ **Error**: A concept/note is required for `/pay` — use `/tip` if you don't need one.", ephemeral=True)
            return
        concept = concept.strip()[:200]

        if amount is None or not math.isfinite(amount) or amount < MIN_PAY_AMOUNT:
            await ctx.send("❌ **Error**: Amount must be positive.", ephemeral=True)
            return
        if amount > MAX_PAY_AMOUNT:
            await ctx.send(f"❌ **Error**: Maximum payment amount is {MAX_PAY_AMOUNT:,.0f}.", ephemeral=True)
            return

        token = token.upper()
        token_info = next((t for t in self.tokens if t.get('symbol', '').upper() == token), None)
        if not token_info:
            supported = ", ".join(t.get('symbol', '') for t in self.tokens[:20]) or "none"
            embed = discord.Embed(
                title="❌ Token Not Found",
                description=f"**{token}** is not a supported token.",
                color=discord.Color.red()
            )
            embed.add_field(name="💡 Supported Tokens", value=f"`{supported}`", inline=False)
            await ctx.send(embed=embed, ephemeral=True)
            return

        precision = token_info.get('precision', 8)
        sender_id = str(ctx.author.id)
        recipient_id = str(user.id)
        loop = asyncio.get_event_loop()

        # Atomic deduction — only succeeds if balance >= amount
        deduct_result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
            {'user_id': sender_id, token: {'$gte': amount}},
            {'$inc': {token: -amount}},
            return_document=True
        ))

        if not deduct_result:
            sender_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': sender_id}))
            sender_balance = self._get_balance(sender_wallet, token)
            await ctx.send(
                f"❌ **Insufficient Balance**: You have `{format_amount(sender_balance, precision)} {token}`",
                ephemeral=True
            )
            return

        await loop.run_in_executor(None, lambda: self.bot.wallets_collection.update_one(
            {'user_id': recipient_id},
            {'$inc': {token: amount}},
            upsert=True
        ))

        usd_value = None
        try:
            price = await get_token_price(token_info)
            if price and price > 0:
                usd_value = amount * price
        except Exception:
            pass

        tx_hash = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="pay", from_addr=sender_id, to_addr=recipient_id,
            token_symbol=token, amount=amount,
            precision=precision,
            description=concept,
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id,
            extra={"concept": concept}
        )

        amount_str = f"{format_amount(amount, precision)} {token}"
        if usd_value is not None and usd_value > 0:
            amount_str += f" (≈ ${usd_value:,.2f})" if usd_value >= 1 else f" (≈ ${usd_value:.4f})"

        embed = discord.Embed(
            title="🧾 Payment Sent",
            color=0x00C2A8,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="From", value=ctx.author.mention, inline=True)
        embed.add_field(name="To", value=user.mention, inline=True)
        embed.add_field(name="Amount", value=f"**{amount_str}**", inline=True)
        embed.add_field(name="Concept", value=concept, inline=False)
        embed.set_footer(text="DTEMPEST Payment System")

        await ctx.send(embed=embed)

        try:
            dm_embed = discord.Embed(
                title="🧾 You received a payment!",
                color=0x00C2A8,
                timestamp=datetime.now(timezone.utc)
            )
            dm_embed.add_field(name="From", value=ctx.author.mention, inline=True)
            dm_embed.add_field(name="Amount", value=f"**{amount_str}**", inline=True)
            dm_embed.add_field(name="Concept", value=concept, inline=False)
            dm_embed.set_footer(text="DTEMPEST Wallet")
            await user.send(embed=dm_embed)
        except discord.Forbidden:
            logger.debug(f"Cannot send DM to {recipient_id}")
        except Exception as e:
            logger.warning(f"DM error for {recipient_id}: {e}")

        if hasattr(self.bot, "log_transaction_event"):
            try:
                await self.bot.log_transaction_event(recipient_id, "pay", token, amount, tx_hash=tx_hash)
            except Exception:
                pass

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "pay", {
                "sender_id": sender_id,
                "recipient_id": recipient_id,
                "amount": amount,
                "symbol": token,
                "concept": concept,
                "tx_id": tx_hash,
            })
        except Exception:
            pass

    @pay.command(name="request", description="Ask another member to pay you by a deadline")
    @app_commands.describe(payer="Member who can review and pay", amount="Requested amount", token="Token symbol",
                           concept="What the payment is for", expires_in="Minutes until the request expires")
    @commands.guild_only()
    @owner_cooldown(3, 60, commands.BucketType.user)
    async def pay_request(self, ctx, payer: discord.Member, amount: float, token: str, concept: str, expires_in: int = 1440):
        if not ctx.interaction:
            await ctx.send("Open /pay request in Discord to create a private payment request.")
            return
        await ctx.defer(ephemeral=True)
        if payer.bot or payer.id == ctx.author.id:
            await ctx.send("Choose another member who can pay this request.", ephemeral=True)
            return
        token = token.strip().upper()
        definition = next((entry for entry in self.tokens if entry.get("symbol", "").upper() == token), None)
        if not definition:
            await ctx.send("Choose a token from /supported.", ephemeral=True)
            return
        try:
            row = await self.requests.create(requester=ctx.author.id, payer=payer.id, amount=amount, token=token,
                precision=int(definition.get("precision", 8)), concept=concept, expires_in=expires_in,
                guild=ctx.guild.id, channel=ctx.channel.id)
        except NFTActionError as error:
            await ctx.send(str(error), ephemeral=True)
            return
        await ctx.send(embed=card(row), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        view = discord.ui.View(timeout=None)
        view.add_item(ReviewRequest(row["_id"]))
        try:
            await payer.send(embed=card(row), view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await ctx.send("Discord could not deliver the DM. Share the request ID with the payer. They can open it with /pay requests.", ephemeral=True)

    @pay.command(name="requests", description="Privately review incoming and outgoing payment requests")
    @app_commands.describe(request_id="Payment request ID, or leave blank to list recent requests")
    async def pay_requests(self, ctx, request_id: str = None):
        if not ctx.interaction:
            await ctx.send("Open /pay requests in Discord to view your requests privately.")
            return
        await ctx.defer(ephemeral=True)
        if request_id:
            row = await self.requests.lookup(request_id.strip().lower(), ctx.author.id)
            if row:
                await self.requests.send_status(ctx.send, row, ctx.author.id)
            else:
                await ctx.send("Payment request not found.", ephemeral=True)
            return
        rows = await self.requests.recent(ctx.author.id)
        if not rows:
            await ctx.send("You do not have any payment requests yet.", ephemeral=True)
            return
        view = discord.ui.View(timeout=180)
        picker = discord.ui.Select(placeholder="Open a request", options=[
            discord.SelectOption(label=f"{format_amount(row['amount'], row['precision'])} {row['token']} · {request_state(row)}",
                                 description=("Incoming" if str(ctx.author.id) == row["payer"] else "Outgoing") + f" · {row['concept'][:82]}",
                                 value=row["_id"]) for row in rows])

        async def show(interaction):
            if interaction.user.id != ctx.author.id:
                await interaction.response.send_message("Open your own request list.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            row = await self.requests.lookup(picker.values[0], interaction.user.id)
            if not row:
                await interaction.followup.send("Payment request not found.", ephemeral=True)
                return
            await self.requests.send_status(interaction.followup.send, row, interaction.user.id)

        picker.callback = show
        view.add_item(picker)
        await ctx.send("Showing your ten latest incoming and outgoing requests.", view=view, ephemeral=True)

async def setup(bot):
    await bot.add_cog(PaySystem(bot))
