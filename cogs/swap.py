from tools.ratelimit import owner_cooldown
import discord
from discord.ext import commands, tasks
import asyncio
import math
from decimal import Decimal
from typing import Literal
from uuid import uuid4
from tools.swap_journal import SwapJournal, TERMINAL
from tools.nft_actions import NFTActionError
from pymongo.errors import AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError
import logging
import os
from datetime import datetime, timedelta, timezone
from tools.wax_swap import get_swap_quote, wax_contract, token_precision, SwapQuoteError, SLIPPAGE_TOLERANCE
from tools.provider_access import interactive_reads
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, WARNING_COLOR, FOOTER_TEXT

logger = logging.getLogger("swap")

WAX_ACCOUNT = os.getenv("WAX_ACCOUNT", "tempestgame1")
WAX_PRIVATE_KEY = os.getenv("WAX_PRIVATE_KEY", "")
QUOTE_LIFETIME = timedelta(seconds=90)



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
        if self.value is not None:
            await interaction.response.send_message("This swap already has a decision.", ephemeral=True)
            return
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message("Not your swap.", ephemeral=True)
            return
        if self.value is not None:
            await interaction.response.send_message("This swap already has a decision.", ephemeral=True)
            return
        self.value = False
        self.stop()
        await interaction.response.defer()


class Swap(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.journal = SwapJournal(bot)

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

    @commands.hybrid_command(name="swap", description="Swap WAX tokens via direct or multi-pool Alcor routes")
    @discord.app_commands.describe(
        from_token="Token you're sending",
        to_token="Token you want to receive",
        amount="Amount of from_token to swap",
        route="Best route (up to three pools) or direct only"
    )
    @owner_cooldown(1, 10, commands.BucketType.user)
    async def swap(self, ctx: commands.Context, from_token: str, to_token: str, amount: float,
                   route: Literal["best", "direct"] = "best"):
        if not WAX_PRIVATE_KEY:
            await ctx.send("❌ Swaps are temporarily unavailable (hot wallet not configured). Contact support.", ephemeral=True)
            return

        if not math.isfinite(amount) or not 0 < amount <= 1_000_000:
            await ctx.send("❌ Amount must be positive.", ephemeral=True)
            return

        from_token = from_token.strip().upper()
        to_token = to_token.strip().upper()
        if from_token == to_token:
            await ctx.send("❌ Can't swap a token for itself.", ephemeral=True)
            return

        from_info = self._get_wax_token(from_token)
        to_info = self._get_wax_token(to_token)
        if not from_info or not to_info:
            missing = from_token if not from_info else to_token
            await ctx.send(f"❌ **{missing}** isn't a supported WAX token — swaps only work between WAX tokens.", ephemeral=True)
            return

        try:
            input_amount = self._amount_for_token(amount, from_info)
        except SwapQuoteError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return

        user_id = str(ctx.author.id)
        wallet = await asyncio.to_thread(self.wallets.find_one, {"user_id": user_id})
        current_bal = self._get_balance(wallet, from_token)

        if current_bal < amount:
            await ctx.send(
                f"❌ Insufficient balance. You have **{current_bal:.{token_precision(from_info)}f} {from_token}**.",
                ephemeral=True
            )
            return

        await ctx.defer()
        try:
            with interactive_reads():
                quote = await get_swap_quote(from_info, to_info, input_amount, WAX_ACCOUNT, direct=route == 'direct')
        except SwapQuoteError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return

        quote_time = datetime.now(timezone.utc)
        embed = self._quote_embed(quote, to_token, preview=False)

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

        reference = uuid4().hex
        row = {'_id': reference, 'user_id': user_id, 'account': WAX_ACCOUNT,
               'from_token': from_token, 'to_token': to_token, 'amount': format(input_amount, 'f'),
               'from_contract': wax_contract(from_info), 'to_contract': wax_contract(to_info),
               'to_precision': token_precision(to_info), 'pool_id': quote.pools[0],
               'pool_ids': list(quote.pools), 'route_path': list(quote.path), 'fee_tiers': list(quote.fee_tiers),
               'expected_receive': format(quote.expected, 'f'), 'minimum': format(quote.minimum, 'f'),
               'quoted_at': quote_time.isoformat(), 'quote_expires': (quote_time + QUOTE_LIFETIME).isoformat(),
               'quantity': quote.quantity, 'memo': quote.memo,
               'channel_id': ctx.channel.id, 'message_id': msg.id}
        try:
            await self.journal.reserve(row)
        except NFTActionError as exc:
            await msg.edit(content=str(exc), embed=None, view=None)
            return
        try:
            row = await self.journal.advance(reference, WAX_PRIVATE_KEY)
        except Exception:
            logger.exception('Swap %s will be checked by recovery', reference)
            row = await asyncio.to_thread(self.journal.rows.find_one, {'_id': reference})
        await msg.edit(content=None, embed=self.status_embed(row), view=self.status_view(row))
        if row['state'] in TERMINAL:
            await self.notify_finished(row)

    async def cog_load(self):
        await asyncio.to_thread(self.journal.rows.create_index, [('state', 1), ('next_check', 1)])
        self.bot.add_dynamic_items(SwapStatus)
        self.recover.add_exception_type(AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError)
        self.recover.start()

    async def cog_unload(self):
        self.recover.cancel()
        self.bot.remove_dynamic_items(SwapStatus)

    @staticmethod
    def _amount_for_token(amount, token):
        precision = token_precision(token)
        value = Decimal(str(amount))
        if value != value.quantize(Decimal(1).scaleb(-precision)):
            raise SwapQuoteError(f"Use at most {precision} decimal places for {token['symbol']}.")
        return value

    @staticmethod
    def _add_route_fields(embed, pools, path, fee_tiers):
        label = 'Alcor #' + ' → #'.join(map(str, pools))
        if path:
            label = ' → '.join(path) + '\n' + label
        embed.add_field(name='Route', value=label, inline=False)
        if fee_tiers and len(fee_tiers) == len(pools):
            fees = ' · '.join(f"#{pool}: {rate}%" for pool, rate in zip(pools, fee_tiers))
            embed.add_field(name='Quoted pool fee tiers', value=fees, inline=False)

    @staticmethod
    def _quote_embed(quote, to_token, *, preview):
        embed = discord.Embed(
            title='🔍 Swap Quote' if preview else '🔄 Confirm Swap',
            description='Use /swap to execute this pair.' if preview else 'Review the exact input and minimum output before confirming.',
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name='You Send', value=quote.quantity)
        embed.add_field(name='Expected Receive', value=f"{quote.expected:f} {to_token}")
        embed.add_field(name='Minimum Receive', value=f"{quote.minimum:f} {to_token}")
        Swap._add_route_fields(embed, quote.pools, quote.path, quote.fee_tiers)
        embed.set_footer(text=f"Slippage tolerance {SLIPPAGE_TOLERANCE * 100:.1f}% • {FOOTER_TEXT}")
        return embed

    @staticmethod
    def status_embed(row):
        state = row['state']
        card = discord.Embed(title='Swap ' + state.replace('_', ' '),
            description=f"Receipt: `{row['_id']}`\nSent: **{row['amount']} {row['from_token']}**",
            color=SUCCESS_COLOR if state == 'completed' else WARNING_COLOR)
        expected = row.get('expected_receive')
        if expected is not None:
            card.add_field(name='Expected at confirmation', value=f"{expected} {row['to_token']}")
            card.add_field(name='Confirmed minimum', value=f"{row['minimum']} {row['to_token']}")
        if state == 'completed':
            card.add_field(name='Received on-chain', value=f"{row['received']} {row['to_token']}")
            if expected is not None:
                difference = Decimal(row['received']) - Decimal(expected)
                card.add_field(name='Difference', value=f"{difference:+f} {row['to_token']}")
            card.add_field(name='Actual monetary fee', value='No separate monetary fee reported by WAX.', inline=False)
        elif state == 'refunded':
            card.add_field(name='Refunded', value=f"{row['amount']} {row['from_token']}")
        else:
            card.add_field(name='Status', value=row.get('note') or 'Your swap is being verified. Its funds remain reserved. Automatic checks continue after restarts.', inline=False)
        if row.get('pool_ids'):
            Swap._add_route_fields(card, row['pool_ids'], row.get('route_path'), row.get('fee_tiers'))
        usage = row.get('network_usage') or {}
        parts = []
        if 'cpu_us' in usage:
            parts.append(f"{usage['cpu_us']} µs CPU")
        if 'net_bytes' in usage:
            parts.append(f"{usage['net_bytes']} bytes NET")
        if parts:
            card.add_field(name='Reported WAX resource usage', value=' · '.join(parts), inline=False)
        if row.get('tx_id'):
            card.add_field(name='WAX transaction', value=f"[Open transaction](https://waxblock.io/transaction/{row['tx_id']})", inline=False)
        card.set_footer(text=FOOTER_TEXT)
        return card

    @staticmethod
    def status_view(row):
        view = discord.ui.View(timeout=None)
        view.add_item(SwapStatus(row['_id']))
        return view

    @tasks.loop(seconds=30)
    async def recover(self):
        if not self.bot.is_ready():
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = await asyncio.to_thread(lambda: list(self.journal.rows.find(
            {'state': {'$in': ['reserved', 'ready', 'confirming', 'review']}, 'next_check': {'$lte': now}}
        ).sort('next_check', 1).limit(20)))
        for row in rows:
            try:
                current = await self.journal.advance(row['_id'], WAX_PRIVATE_KEY)
                if current['state'] in TERMINAL:
                    message = self.bot.get_partial_messageable(current['channel_id']).get_partial_message(current['message_id'])
                    try:
                        await message.edit(content=None, embed=self.status_embed(current), view=self.status_view(current))
                    except discord.HTTPException:
                        pass
            except Exception:
                logger.exception('Swap recovery failed for %s', row['_id'])
        finished = await asyncio.to_thread(lambda: list(self.journal.rows.find(
            {'state': {'$in': list(TERMINAL)}, 'notified': {'$ne': True}}).limit(20)))
        for row in finished:
            try:
                await self.notify_finished(row)
            except Exception:
                logger.exception('Could not deliver the final swap receipt %s', row['_id'])

    async def notify_finished(self, row):
        try:
            message = self.bot.get_partial_messageable(row['channel_id']).get_partial_message(row['message_id'])
            await message.edit(content=None, embed=self.status_embed(row), view=self.status_view(row))
        except discord.HTTPException:
            pass
        if row['state'] == 'completed':
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, 'swap', {
                'operation_id': row['_id'], 'user_id': row['user_id'], 'from_symbol': row['from_token'],
                'from_amount': float(row['amount']), 'to_symbol': row['to_token'], 'to_amount': float(row['received']),
                'tx_id': row['tx_id'], 'amount': float(row['amount']), 'symbol': row['from_token'],
            })
        await asyncio.to_thread(self.journal.rows.update_one, {'_id': row['_id']}, {'$set': {'notified': True}})

    @recover.before_loop
    async def before_recover(self):
        await self.bot.wait_until_ready()

    @staticmethod
    def _usage_embed(command: str) -> discord.Embed:
        embed = discord.Embed(
            title="❌ Invalid or Incomplete Command",
            description=(
                f"**Usage:** `/{command} <from_token> <to_token> <amount>`\n"
                f"**Example:** `/{command} WAX TLM 10`\n\n"
                f"Make sure you give all three: the token you're sending, the token "
                f"you want, and a numeric amount (e.g. `10` or `10.5`, no letters). "
                f"Set `route:direct` to require a single pool."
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
    @discord.app_commands.describe(from_token="Token you'd send", to_token="Token you'd receive",
                                   amount="Amount", route="Best route or direct only")
    async def swap_quote(self, ctx: commands.Context, from_token: str, to_token: str, amount: float,
                         route: Literal["best", "direct"] = "best"):
        if not math.isfinite(amount) or not 0 < amount <= 1_000_000:
            await ctx.send('Use a positive finite amount up to 1,000,000.', ephemeral=True)
            return
        from_token = from_token.strip().upper()
        to_token = to_token.strip().upper()
        from_info = self._get_wax_token(from_token)
        to_info = self._get_wax_token(to_token)
        if not from_info or not to_info:
            missing = from_token if not from_info else to_token
            await ctx.send(f"❌ **{missing}** isn't a supported WAX token.", ephemeral=True)
            return

        if from_token == to_token:
            await ctx.send("Choose two different WAX tokens.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        try:
            value = self._amount_for_token(amount, from_info)
            with interactive_reads():
                quote = await get_swap_quote(from_info, to_info, value, WAX_ACCOUNT, direct=route == 'direct')
        except SwapQuoteError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(embed=self._quote_embed(quote, to_token, preview=True), ephemeral=True)

    @swap_quote.error
    async def swap_quote_error(self, ctx: commands.Context, error):
        await self._handle_command_error(ctx, error, "swap_quote")


class SwapStatus(discord.ui.DynamicItem[discord.ui.Button], template=r"swap:status:(?P<ref>[a-f0-9]{32})"):
    def __init__(self, reference):
        self.reference = reference
        super().__init__(discord.ui.Button(label='View swap status', custom_id='swap:status:' + reference,
                                          style=discord.ButtonStyle.secondary))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['ref'])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog('Swap')
        row = await asyncio.to_thread(cog.journal.rows.find_one, {'_id': self.reference, 'user_id': str(interaction.user.id)})
        if not row:
            await interaction.followup.send('This swap receipt does not belong to you.', ephemeral=True)
            return
        await interaction.followup.send(embed=cog.status_embed(row), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Swap(bot))
