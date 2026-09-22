# cogs/swap.py - Direct WAX-to-WAX token swaps via Alcor's on-chain AMM
# (swap.alcor). See tools/wax_swap.py for the contract/memo research this
# is built on, and why the preview quote is a spot-price estimate while
# the actual credit always comes from the real on-chain result.
import discord
from discord.ext import commands
import asyncio
import logging
import os
from datetime import datetime, timezone
from tools.wax_swap import (
    find_best_pool, estimate_output, get_currency_balance, send_token_transfer,
    SWAP_CONTRACT, SLIPPAGE_TOLERANCE,
)
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, WARNING_COLOR, FOOTER_TEXT

logger = logging.getLogger("swap")

WAX_ACCOUNT = "tempestgame1"
WAX_PRIVATE_KEY = os.getenv("WAX_PRIVATE_KEY", "")
SETTLE_WAIT_SECONDS = 3  # brief pause before reading the post-swap balance


class SwapConfirmView(discord.ui.View):
    def __init__(self, author):
        super().__init__(timeout=45.0)
        self.author = author
        self.value = None

    @discord.ui.button(label="Confirm Swap", style=discord.ButtonStyle.green, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message("Not your swap.", ephemeral=True)
            return
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message("Not your swap.", ephemeral=True)
            return
        self.value = False
        self.stop()
        await interaction.response.defer()


class Swap(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _get_wax_token(self, symbol: str):
        symbol = symbol.upper()
        return next((t for t in self.tokens if t['symbol'] == symbol and t.get('blockchain') == 'wax'), None)

    def _get_balance(self, wallet: dict, symbol: str) -> float:
        if not wallet:
            return 0.0
        return float(wallet.get(symbol, wallet.get('balances', {}).get(symbol, 0.0)))

    @commands.hybrid_command(name="swap", description="Swap one WAX token for another via Alcor")
    @discord.app_commands.describe(
        from_token="Token you're sending",
        to_token="Token you want to receive",
        amount="Amount of from_token to swap"
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def swap(self, ctx: commands.Context, from_token: str, to_token: str, amount: float):
        if not WAX_PRIVATE_KEY:
            await ctx.send("❌ Swaps are temporarily unavailable (hot wallet not configured). Contact support.", ephemeral=True)
            return

        if amount <= 0:
            await ctx.send("❌ Amount must be positive.", ephemeral=True)
            return

        from_token = from_token.upper()
        to_token = to_token.upper()
        if from_token == to_token:
            await ctx.send("❌ Can't swap a token for itself.", ephemeral=True)
            return

        from_info = self._get_wax_token(from_token)
        to_info = self._get_wax_token(to_token)
        if not from_info or not to_info:
            missing = from_token if not from_info else to_token
            await ctx.send(f"❌ **{missing}** isn't a supported WAX token — swaps only work between WAX tokens.", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        wallet = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))
        current_bal = self._get_balance(wallet, from_token)

        if current_bal < amount:
            await ctx.send(
                f"❌ Insufficient balance. You have **{current_bal:.{from_info.get('precision', 8)}f} {from_token}**.",
                ephemeral=True
            )
            return

        pool, direction = await loop.run_in_executor(
            None, lambda: find_best_pool(from_info.get('contract'), from_token, to_info.get('contract'), to_token)
        )
        if not pool:
            await ctx.send(
                f"❌ No direct Alcor pool between **{from_token}** and **{to_token}** yet — routing through a third token isn't supported.",
                ephemeral=True
            )
            return

        estimated_out, fee_rate = estimate_output(pool, direction, amount)
        to_precision = to_info.get('precision', 8)
        from_precision = from_info.get('precision', 8)
        min_receive = estimated_out * (1 - SLIPPAGE_TOLERANCE)

        embed = discord.Embed(
            title="🔄 Confirm Swap",
            description=f"Review before confirming — the final amount is set by the real on-chain trade, not this estimate.",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="📤 You Send", value=f"`{amount:.{from_precision}f} {from_token}`", inline=True)
        embed.add_field(name="📥 Estimated Receive", value=f"~`{estimated_out:.{to_precision}f} {to_token}`", inline=True)
        embed.add_field(name="⛽ Pool Fee", value=f"{fee_rate * 100:.2f}%", inline=True)
        embed.add_field(name="🛡️ Minimum Guaranteed", value=f"`{min_receive:.{to_precision}f} {to_token}`", inline=True)
        embed.add_field(name="🌊 Pool", value=f"Alcor #{pool['id']} (${pool.get('tvlUSD', 0):,.0f} TVL)", inline=True)
        embed.set_footer(text=f"Slippage protected at {SLIPPAGE_TOLERANCE*100:.1f}% • {FOOTER_TEXT}")

        view = SwapConfirmView(ctx.author)
        msg = await ctx.send(embed=embed, view=view)
        await view.wait()

        if view.value is None:
            await msg.edit(content="⏱️ Timed out — swap cancelled.", embed=None, view=None)
            return
        if not view.value:
            await msg.edit(content="❌ Swap cancelled.", embed=None, view=None)
            return

        await msg.edit(content="⏳ Executing swap on-chain...", embed=None, view=None)

        debited = False
        try:
            debit_result = await loop.run_in_executor(
                None,
                lambda: self.wallets.update_one(
                    {"user_id": user_id, from_token: {"$gte": amount}},
                    {"$inc": {from_token: -amount}}
                )
            )
            if debit_result.modified_count == 0:
                await msg.edit(content="❌ Balance changed before confirmation — swap aborted, nothing was taken.")
                return
            debited = True

            hot_balance = await get_currency_balance(WAX_ACCOUNT, from_info.get('contract'), from_token)
            if hot_balance + 1e-9 < amount:
                raise ValueError(f"{from_token} hot wallet has insufficient funds. Contact support.")

            balance_before = await get_currency_balance(WAX_ACCOUNT, to_info.get('contract'), to_token)

            quantity_str = f"{amount:.{from_precision}f} {from_token}"
            memo = f"swapexactin#{pool['id']}#{WAX_ACCOUNT}#{min_receive:.{to_precision}f} {to_token}@{to_info.get('contract')}#0"

            result = await send_token_transfer(
                WAX_ACCOUNT, SWAP_CONTRACT, from_info.get('contract'), quantity_str, memo, WAX_PRIVATE_KEY
            )
            if not result.get("success"):
                raise ValueError(f"On-chain transfer failed: {result.get('error', 'unknown error')}")

            tx_id = result.get("transaction_id", "N/A")
            await asyncio.sleep(SETTLE_WAIT_SECONDS)

            balance_after = await get_currency_balance(WAX_ACCOUNT, to_info.get('contract'), to_token)
            actual_received = round(balance_after - balance_before, to_precision)

            if actual_received <= 0:
                raise ValueError("The swap didn't return any output (likely reverted from slippage) — refunded.")

            await loop.run_in_executor(
                None,
                lambda: self.wallets.update_one({"user_id": user_id}, {"$inc": {to_token: actual_received}}, upsert=True)
            )

            if hasattr(self.bot, 'transactions_collection'):
                await loop.run_in_executor(
                    None,
                    lambda: self.bot.transactions_collection.insert_one({
                        "user_id": user_id, "type": "swap",
                        "from_token": from_token, "from_amount": amount,
                        "to_token": to_token, "to_amount": actual_received,
                        "pool_id": pool['id'], "tx_id": tx_id,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                )
            try:
                from tools.event_webhooks import dispatch_event
                await dispatch_event(self.bot, "swap", {
                    "user_id": user_id, "from_symbol": from_token, "from_amount": amount,
                    "to_symbol": to_token, "to_amount": actual_received, "tx_id": tx_id,
                    "amount": amount, "symbol": from_token,  # for threshold gating, matches other event types
                })
            except Exception as e:
                logger.warning(f"Webhook dispatch error (swap): {e}")

            explorer_url = f"https://waxblock.io/transaction/{tx_id}"
            effective_rate = actual_received / amount if amount else 0

            result_embed = discord.Embed(
                title="✅ Swap Complete!",
                color=SUCCESS_COLOR,
                timestamp=datetime.now(timezone.utc)
            )
            result_embed.add_field(name="📤 Sent", value=f"`{amount:.{from_precision}f} {from_token}`", inline=True)
            result_embed.add_field(name="📥 Received", value=f"`{actual_received:.{to_precision}f} {to_token}`", inline=True)
            result_embed.add_field(name="📊 Rate", value=f"`1 {from_token} ≈ {effective_rate:.{to_precision}f} {to_token}`", inline=True)
            result_embed.add_field(name="🔗 Transaction", value=f"[{tx_id[:16]}...]({explorer_url})", inline=False)
            result_embed.set_footer(text=FOOTER_TEXT)
            await msg.edit(content=None, embed=result_embed)
            logger.info(f"Swap: user={user_id} sent {amount} {from_token} -> received {actual_received} {to_token} (tx {tx_id})")

        except Exception as e:
            if debited:
                await loop.run_in_executor(
                    None,
                    lambda: self.wallets.update_one({"user_id": user_id}, {"$inc": {from_token: amount}}, upsert=True)
                )
            logger.error(f"Swap error for user {user_id}: {e}")
            error_embed = discord.Embed(
                title="❌ Swap Failed",
                description=f"{str(e)}\n\nYour **{from_token}** balance has been refunded.",
                color=ERROR_COLOR
            )
            await msg.edit(content=None, embed=error_embed)

    @staticmethod
    def _usage_embed(command: str) -> discord.Embed:
        embed = discord.Embed(
            title="❌ Invalid or Incomplete Command",
            description=(
                f"**Usage:** `/{command} <from_token> <to_token> <amount>`\n"
                f"**Example:** `/{command} WAX TLM 10`\n\n"
                f"Make sure you give all three: the token you're sending, the token "
                f"you want, and a numeric amount (e.g. `10` or `10.5`, no letters)."
            ),
            color=ERROR_COLOR
        )
        embed.set_footer(text=FOOTER_TEXT)
        return embed

    async def _handle_command_error(self, ctx: commands.Context, error, command_name: str):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
        elif isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument, commands.UserInputError)):
            await ctx.send(embed=self._usage_embed(command_name), ephemeral=True)
        else:
            raise error

    @swap.error
    async def swap_error(self, ctx: commands.Context, error):
        await self._handle_command_error(ctx, error, "swap")

    @commands.hybrid_command(name="swap_quote", description="Preview a swap without executing it")
    @discord.app_commands.describe(from_token="Token you'd send", to_token="Token you'd receive", amount="Amount")
    async def swap_quote(self, ctx: commands.Context, from_token: str, to_token: str, amount: float):
        from_token = from_token.upper()
        to_token = to_token.upper()
        from_info = self._get_wax_token(from_token)
        to_info = self._get_wax_token(to_token)
        if not from_info or not to_info:
            missing = from_token if not from_info else to_token
            await ctx.send(f"❌ **{missing}** isn't a supported WAX token.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        pool, direction = await loop.run_in_executor(
            None, lambda: find_best_pool(from_info.get('contract'), from_token, to_info.get('contract'), to_token)
        )
        if not pool:
            await ctx.send(f"❌ No direct Alcor pool between **{from_token}** and **{to_token}**.", ephemeral=True)
            return

        estimated_out, fee_rate = estimate_output(pool, direction, amount)
        to_precision = to_info.get('precision', 8)

        embed = discord.Embed(
            title="🔍 Swap Quote (preview only)",
            description=f"`{amount} {from_token}` ≈ `{estimated_out:.{to_precision}f} {to_token}`",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Fee", value=f"{fee_rate * 100:.2f}%", inline=True)
        embed.add_field(name="Pool", value=f"Alcor #{pool['id']}", inline=True)
        embed.set_footer(text=f"Use /swap to actually execute • {FOOTER_TEXT}")
        await ctx.send(embed=embed, ephemeral=True)

    @swap_quote.error
    async def swap_quote_error(self, ctx: commands.Context, error):
        await self._handle_command_error(ctx, error, "swap_quote")


async def setup(bot):
    await bot.add_cog(Swap(bot))
