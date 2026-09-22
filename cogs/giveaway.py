import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from cogs.mine import create_onchain_tx
from price import get_token_price

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class Giveaway(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active = {}  # message_id -> giveaway dict

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def get_token_info(self, symbol):
        return next((t for t in self.tokens if t['symbol'].upper() == symbol.upper()), None)

    def format_quantity(self, amount, symbol):
        t = self.get_token_info(symbol)
        prec = t['precision'] if t else 4
        return f"{amount:.{prec}f} {symbol}"

    async def get_user_balance(self, user_id, token):
        try:
            user_wallet = self.bot.wallets_collection.find_one({'user_id': user_id})
            if not user_wallet:
                return 0.0
            return user_wallet.get(token, user_wallet.get('balances', {}).get(token, 0.0))
        except Exception as e:
            logger.error(f"Error fetching balance for user {user_id}, token {token}: {e}")
            return 0.0

    async def update_user_balance(self, user_id, token, amount):
        try:
            if amount < 0:
                result = self.bot.wallets_collection.update_one(
                    {'user_id': user_id, token: {'$gte': abs(amount)}},
                    {'$inc': {token: amount}}
                )
            else:
                result = self.bot.wallets_collection.update_one(
                    {'user_id': user_id},
                    {'$inc': {token: amount}},
                    upsert=True
                )
            return result.modified_count > 0 or result.upserted_id is not None
        except Exception as e:
            logger.error(f"Error updating balance for user {user_id}, token {token}: {e}")
            return False

    async def get_price_usd(self, symbol):
        try:
            token_info = self.get_token_info(symbol)
            return await get_token_price(token_info) if token_info else 0.0
        except Exception as e:
            logger.debug(f"Price lookup failed for {symbol}: {e}")
            return 0.0

    @staticmethod
    def _fmt_usd(value):
        if value >= 1:
            return f"${value:,.2f}"
        return f"${value:,.6f}".rstrip('0').rstrip('.')

    @staticmethod
    def _progress_bar(fraction, length=12):
        filled = max(0, min(length, round(fraction * length)))
        return "▰" * filled + "▱" * (length - filled)

    @staticmethod
    def _fmt_duration(total_seconds):
        total_seconds = max(0, int(total_seconds))
        h, rem = divmod(total_seconds, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}h {m}m"
        if m:
            return f"{m}m {s}s"
        return f"{s}s"

    async def build_embed(self, g, remaining=None):
        if remaining is None:
            remaining = (g['end'] - datetime.now(timezone.utc)).total_seconds()

        # Price is fetched once when the giveaway starts and cached on g —
        # not re-fetched here, so the Join button and countdown ticks never
        # wait on a live price API call.
        price = g.get('price_usd', 0.0)
        prize_line = f"**{self.format_quantity(g['total_amount'], g['token'])}**"
        if price:
            prize_line += f"  ·  {self._fmt_usd(price * g['total_amount'])}"

        embed = discord.Embed(
            title="🎁  Airdrop",
            color=discord.Color.from_rgb(88, 101, 242) if not g['ended'] else discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Prize", value=prize_line, inline=True)
        embed.add_field(name="Winners", value=f"**{g['winners_count']}**", inline=True)
        embed.add_field(name="Entries", value=f"**{len(g['joined'])}**", inline=True)

        if not g['ended']:
            duration_secs = g.get('duration_secs') or 1
            frac_left = max(0.0, min(1.0, remaining / duration_secs))
            bar = self._progress_bar(frac_left)
            embed.add_field(
                name="Time left",
                value=f"`{bar}`  {self._fmt_duration(remaining)}",
                inline=False
            )
            if price:
                embed.set_footer(text=f"{g['token']} @ {self._fmt_usd(price)}  ·  Click 🎁 to enter")
            else:
                embed.set_footer(text="Click 🎁 to enter")

        return embed

    async def build_end_embed(self, g, results, prize_each, participants):
        token = g['token']
        # Fetched fresh here (this only runs once, when the giveaway ends —
        # not on a hot interactive path), falling back to the cached
        # start-of-giveaway price if the live lookup fails.
        price = await self.get_price_usd(token) or g.get('price_usd', 0.0)

        prize_line = f"**{self.format_quantity(g['total_amount'], token)}**"
        if price:
            prize_line += f"  ·  {self._fmt_usd(price * g['total_amount'])}"

        embed = discord.Embed(
            title="🎁  Airdrop Complete",
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Prize", value=prize_line, inline=True)
        embed.add_field(name="Entries", value=f"**{len(participants)}**", inline=True)
        if g.get('start'):
            ran_for = (datetime.now(timezone.utc) - g['start']).total_seconds()
            embed.add_field(name="Ran for", value=f"**{self._fmt_duration(ran_for)}**", inline=True)

        if results:
            each_line = self.format_quantity(prize_each, token)
            if price:
                each_line += f"  ·  {self._fmt_usd(price * prize_each)}"
            winners_text = " ".join(f"<@{uid}>" for uid in results)
            embed.add_field(name=f"Winners  —  {each_line} each", value=winners_text, inline=False)
        else:
            embed.add_field(name="Winners", value="No entries this time 😢", inline=False)

        if price:
            embed.set_footer(text=f"{token} @ {self._fmt_usd(price)}")

        return embed

    @commands.hybrid_command(
        name="giveaway",
        description="🎉 Start a token giveaway with participants, timer and automatic draw"
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        token="Token symbol to give away (e.g., DTEM, WAX, SHIT)",
        amount="Total amount to distribute",
        winners="Number of winners (default 1)",
        duration="Duration in minutes (default 10, max 1440)"
    )
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def giveaway(self, ctx: commands.Context, token: str, amount: float, winners: int = 1, duration: int = 10):
        token = token.upper()
        token_info = self.get_token_info(token)
        if not token_info:
            available = ", ".join(t['symbol'] for t in self.tokens)
            await ctx.send(f"Unsupported token. Available: {available}", ephemeral=True)
            return
        if amount <= 0:
            await ctx.send("Amount must be positive.", ephemeral=True)
            return
        if winners < 1 or winners > 50:
            await ctx.send("Winners must be between 1 and 50.", ephemeral=True)
            return
        if duration < 1 or duration > 1440:
            await ctx.send("Duration must be between 1 and 1440 minutes (24h).", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        balance = await self.get_user_balance(user_id, token)
        if balance < amount:
            await ctx.send(
                f"You don't have enough {token} balance ({self.format_quantity(balance, token)} available) to start this giveaway.",
                ephemeral=True
            )
            return

        confirm_embed = discord.Embed(
            title="🎉 Confirm Giveaway",
            description=(
                f"📍 **Channel**: {ctx.channel.mention}\n"
                f"💰 **Token**: `{token}`\n"
                f"🎁 **Total Prize**: `{self.format_quantity(amount, token)}`\n"
                f"🏆 **Winners**: `{winners}`\n"
                f"⏳ **Duration**: `{duration}` minutes"
            ),
            color=discord.Color.from_rgb(88, 101, 242),
            timestamp=datetime.now(timezone.utc)
        )
        confirm_embed.set_footer(text="Confirm within 30 seconds")

        confirm_view = discord.ui.View(timeout=30)
        confirm_button = discord.ui.Button(label="Confirm", style=discord.ButtonStyle.success, emoji="✅")
        cancel_button = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger, emoji="❌")
        confirm_view.add_item(confirm_button)
        confirm_view.add_item(cancel_button)

        await ctx.send(embed=confirm_embed, view=confirm_view, ephemeral=True)

        async def confirm_callback(interaction):
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your giveaway!", ephemeral=True)
                return
            await interaction.response.edit_message(content="🎉 Starting the giveaway...", view=None, embed=None)
            await self.start_giveaway(ctx, token, amount, winners, duration)

        async def cancel_callback(interaction):
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your giveaway!", ephemeral=True)
                return
            await interaction.response.edit_message(content="❌ Giveaway cancelled.", view=None, embed=None)

        confirm_button.callback = confirm_callback
        cancel_button.callback = cancel_callback

    async def start_giveaway(self, ctx, token, amount, winners, duration):
        user_id = str(ctx.author.id)
        token_info = self.get_token_info(token)

        success = await self.update_user_balance(user_id, token, -amount)
        if not success:
            await ctx.send("Error deducting tokens from your balance. The giveaway couldn't be started.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        try:
            await create_onchain_tx(
                loop, self.bot.transactions_collection,
                tx_type="giveaway", from_addr=user_id, to_addr="GIVEAWAY_POOL",
                token_symbol=token, amount=amount,
                precision=token_info['precision'] if token_info else 8,
                description=f"Giveaway start - {amount} {token} pool",
                guild_id=ctx.guild.id if ctx.guild else None,
                channel_id=ctx.channel.id
            )
        except Exception as e:
            logger.error(f"Giveaway on-chain tx failed: {e}")

        now = datetime.now(timezone.utc)
        g = {
            'organizer': user_id,
            'channel': ctx.channel,
            'token': token,
            'total_amount': amount,
            'winners_count': winners,
            'start': now,
            'end': now + timedelta(minutes=duration),
            'duration_secs': duration * 60,
            'joined': set(),
            'ended': False,
            'message': None,
            # Filled in shortly after by _prefetch_price() in the background —
            # not awaited here, so posting the giveaway (embed + Join button)
            # never waits on a live price API call.
            'price_usd': 0.0,
        }

        view = GiveawayView(self)
        giveaway_msg = await ctx.send(embed=await self.build_embed(g), view=view)
        g['message'] = giveaway_msg
        self.active[giveaway_msg.id] = g
        view.msg_id = giveaway_msg.id

        asyncio.create_task(self._countdown(giveaway_msg.id))
        asyncio.create_task(self._prefetch_price(giveaway_msg.id, token))
        logger.info(f"Giveaway started by {ctx.author} ({user_id}): {amount} {token}, {winners} winner(s), {duration} min")

    async def _prefetch_price(self, msg_id, token):
        """Fetches the token's USD price in the background and stores it on
        the giveaway — the next countdown tick (within 20s) picks it up."""
        price = await self.get_price_usd(token)
        g = self.active.get(msg_id)
        if g and price:
            g['price_usd'] = price

    async def _countdown(self, msg_id):
        g = self.active.get(msg_id)
        while g and not g['ended']:
            remaining = (g['end'] - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                await self.end_giveaway(msg_id)
                return
            try:
                await g['message'].edit(embed=await self.build_embed(g, remaining))
            except Exception:
                pass
            await asyncio.sleep(20)

    async def end_giveaway(self, msg_id):
        g = self.active.get(msg_id)
        if not g or g['ended']:
            return
        g['ended'] = True

        participants = list(g['joined'])
        max_winners = min(len(participants), g['winners_count']) if participants else 0
        winners = random.sample(participants, max_winners) if max_winners else []

        token = g['token']
        token_info = self.get_token_info(token)
        prec = token_info['precision'] if token_info else 8

        prize_each = round(g['total_amount'] / g['winners_count'], prec) if winners else 0.0
        distributed = round(prize_each * len(winners), prec)
        remainder = round(g['total_amount'] - distributed, prec)

        results = []
        loop = asyncio.get_event_loop()
        for uid in winners:
            ok = await self.update_user_balance(uid, token, prize_each)
            if ok:
                results.append(uid)
                try:
                    await create_onchain_tx(
                        loop, self.bot.transactions_collection,
                        tx_type="giveaway", from_addr="GIVEAWAY_POOL", to_addr=uid,
                        token_symbol=token, amount=prize_each,
                        precision=prec,
                        description=f"Giveaway winner - {token}",
                        guild_id=g['channel'].guild.id if g['channel'].guild else None,
                        channel_id=g['channel'].id
                    )
                except Exception as e:
                    logger.error(f"Giveaway payout tx failed: {e}")

        if remainder > 0:
            await self.update_user_balance(g['organizer'], token, remainder)

        embed = await self.build_end_embed(g, results, prize_each, participants)
        if remainder > 0:
            embed.add_field(name="Returned to organizer", value=self.format_quantity(remainder, token), inline=True)

        try:
            await g['message'].edit(embed=embed, view=None)
        except Exception as e:
            logger.error(f"Giveaway end edit failed: {e}")

        # Cleanup after a grace period so late button presses don't error
        async def _cleanup():
            await asyncio.sleep(3600)
            self.active.pop(msg_id, None)
        asyncio.create_task(_cleanup())

        logger.info(f"Giveaway {msg_id} ended. Winners: {results} | Remainder: {remainder} {token}")


class GiveawayView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog
        self.msg_id = None

    @discord.ui.button(label="Join Now", style=discord.ButtonStyle.success, emoji="🎁")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.cog.active.get(self.msg_id)
        if not g or g['ended']:
            await interaction.response.send_message("This giveaway has ended.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        if uid in g['joined']:
            g['joined'].remove(uid)
            reply = "❌ You left the giveaway."
        else:
            g['joined'].add(uid)
            reply = "✅ You joined the giveaway! Good luck!"
        await interaction.response.send_message(reply, ephemeral=True)
        try:
            await interaction.message.edit(embed=await self.cog.build_embed(g))
        except Exception:
            pass

    @discord.ui.button(label="⏹ End Now", style=discord.ButtonStyle.danger, emoji="⏳")
    async def end_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.cog.active.get(self.msg_id)
        if not g or g['ended']:
            await interaction.response.send_message("This giveaway has already ended.", ephemeral=True)
            return
        is_admin = interaction.user.guild_permissions.administrator
        if not is_admin and str(interaction.user.id) != g['organizer']:
            await interaction.response.send_message("Only the organizer or an admin can end this giveaway.", ephemeral=True)
            return
        await interaction.response.defer()
        await self.cog.end_giveaway(self.msg_id)


async def setup(bot):
    await bot.add_cog(Giveaway(bot))
    logger.info("Giveaway cog loaded in setup")