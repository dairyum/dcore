import random
import asyncio
import os
import sys
from discord.ext import commands, tasks
import discord
from datetime import datetime, timedelta, timezone
import logging
import re
from collections import defaultdict
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cogs.mine import create_onchain_tx
from tools.help_branding import emoji, prepare_emojis
from tools.tiprain_ui import (setup_embed, rain_embed, drop_embed, reminder_embed,
    summary_embed, send_rain_card, RainActionsView, RainConfirmView, close_rain_status)

# Logging setup
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Configuration
RAIN_BLACKLIST = {"1005571216679112775", "266429934229127178"}  # Users excluded from rain rewards
LOG_SERVER_ID = int(os.getenv("OFFICIAL_GUILD_ID", "1280704703440879687"))  # Log server ID
LOG_CHANNEL_ID = int(os.getenv("TIPRAIN_LOG_CHANNEL_ID", "1424262651210367066"))  # Log channel ID
MAX_PARTICIPANTS_PER_DROP = 1  # Only one winner per drop

class _WebCtx:
    """Minimal stand-in for discord.ext.commands.Context, just enough of
    the surface start_rain() actually touches (.author, .guild, .send) —
    lets a web-dashboard-submitted rain reuse the exact same tested
    start_rain() logic as the live /tiprain command, instead of forking
    a second copy of it. There's no real invoking interaction to reply
    to, so .send() DMs the requester instead."""

    def __init__(self, author, guild):
        self.author = author
        self.guild = guild

    async def send(self, content=None, embed=None, ephemeral=None, **kwargs):
        try:
            if content:
                await self.author.send(content)
            if embed:
                await self.author.send(embed=embed)
        except discord.Forbidden:
            logger.warning(f"Could not DM web-rain requester {self.author.id} (DMs closed)")


class TipRain(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.requests = getattr(bot, 'tiprain_requests_collection', None)
        self._emoji_task = None
        if self.requests is not None:
            self.poll_web_requests.start()

    async def cog_load(self):
        if self.bot.is_ready():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._emoji_task is None or self._emoji_task.done():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    async def cog_unload(self):
        if self.requests is not None:
            self.poll_web_requests.cancel()
        if self._emoji_task is not None and not self._emoji_task.done():
            self._emoji_task.cancel()

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def get_token_info(self, symbol):
        return next((t for t in self.tokens if t['symbol'].upper() == symbol.upper()), None)

    def format_quantity(self, amount, symbol):
        t_info = self.get_token_info(symbol)
        prec = t_info['precision'] if t_info else 8
        return f"{amount:.{prec}f} {symbol}"

    @commands.hybrid_command(
        name="tiprain",
        description="Start a token rain in a channel, rewarding the most active user with tokens!"
    )
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def tiprain(self, ctx: commands.Context):
        """Start a token rain with customizable parameters."""
        token_list = ", ".join([t['symbol'] for t in self.tokens])
        questions = [
            "In which channel do you want to start the rain? (Mention the channel, e.g., #general)",
            f"Which token do you want to distribute? (Available: {token_list})",
            "What's the duration of the rain in minutes? (e.g., 5, max 1440 / 24h)",
            "What's the minimum amount per prize? (e.g., 0.1)",
            "What's the maximum amount per prize? (e.g., 1.0)",
            "What's the total amount to distribute in the rain? (e.g., 10)",
            "How often should tokens drop (in seconds, e.g., 10, 30, 60, min 5)?"
        ]
        answers = []

        for step, question in enumerate(questions, 1):
            await ctx.send(embed=setup_embed(self.bot, step, question), ephemeral=True)
            try:
                response = await self.bot.wait_for(
                    'message',
                    timeout=60.0,
                    check=lambda m: m.author == ctx.author and m.channel == ctx.channel
                )
                answers.append(response.content.strip())
            except asyncio.TimeoutError:
                await ctx.send("You took too long to respond. Rain setup cancelled.", ephemeral=True)
                await self.log_to_mongodb(
                    event='tiprain_timeout',
                    error='Timeout during input collection',
                    user_id=str(ctx.author.id),
                    transaction_type='TipRain',
                    timestamp=datetime.now(timezone.utc).isoformat()
                )
                return

        # Parse and validate answers
        try:
            # Extract channel ID from mention (e.g., <#1234567890>)
            channel_match = re.match(r'<#(\d+)>', answers[0])
            if not channel_match:
                await ctx.send("Invalid channel. Please mention a valid channel (e.g., #general).", ephemeral=True)
                return
            channel = ctx.guild.get_channel(int(channel_match.group(1)))
            if not channel:
                await ctx.send("Invalid channel. Please mention a valid channel in this server.", ephemeral=True)
                return

            token = answers[1].upper()
            token_info = self.get_token_info(token)
            if not token_info:
                await ctx.send(f"Unsupported token. Please use one of: {token_list}", ephemeral=True)
                return

            duration = float(answers[2])
            min_amount = float(answers[3])
            max_amount = float(answers[4])
            total_amount = float(answers[5])
            drop_interval = float(answers[6])

            # Validate numeric inputs
            if duration <= 0 or duration > 1440:
                await ctx.send("Duration must be between 1 minute and 1440 minutes (24 hours).", ephemeral=True)
                return
            if min_amount <= 0 or max_amount <= 0 or total_amount <= 0:
                await ctx.send("Amounts must be positive numbers.", ephemeral=True)
                return
            if min_amount > max_amount:
                await ctx.send("Minimum amount must be less than or equal to maximum amount.", ephemeral=True)
                return
            if total_amount < min_amount:
                await ctx.send("Total amount must be at least the minimum amount per prize.", ephemeral=True)
                return
            if drop_interval < 5:
                await ctx.send("Drop interval must be at least 5 seconds.", ephemeral=True)
                return

        except ValueError:
            await ctx.send("Invalid input. Please use numeric values where required.", ephemeral=True)
            await self.log_to_mongodb(
                event='tiprain_input_error',
                error='Invalid numeric input',
                user_id=str(ctx.author.id),
                transaction_type='TipRain',
                inputs=answers,
                timestamp=datetime.now(timezone.utc).isoformat()
            )
            return

        # Check user balance
        user_balance = await self.get_user_balance(str(ctx.author.id), token)
        if user_balance < total_amount:
            await ctx.send(f"You don't have enough {token} balance ({self.format_quantity(user_balance, token)} available) to start the rain.", ephemeral=True)
            await self.log_to_mongodb(
                event='tiprain_insufficient_balance',
                error=f'Insufficient balance: {user_balance} {token}',
                user_id=str(ctx.author.id),
                transaction_type='TipRain',
                total_amount=total_amount,
                token=token,
                timestamp=datetime.now(timezone.utc).isoformat()
            )
            return

        # Review the same parameters with the branded event card.
        embed = rain_embed(self.bot, token_info, ctx.author, channel, duration,
                           min_amount, max_amount, total_amount, drop_interval, confirm=True)

        confirm_button = discord.ui.Button(label="Start rain", style=discord.ButtonStyle.success, emoji=emoji(self.bot, "rain"))
        cancel_button = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger, emoji="❌")
        view = RainConfirmView()
        view.add_item(confirm_button)
        view.add_item(cancel_button)

        confirmation_message = await send_rain_card(ctx, embed, view=view, ephemeral=True,
            artwork=dict(host=ctx.author.display_name, token=token_info, amount=total_amount,
                         duration=duration, interval=drop_interval, confirm=True))

        async def confirm_callback(interaction):
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your rain!", ephemeral=True)
                return
            if view.is_finished():
                await interaction.response.send_message("This rain setup has already been processed.", ephemeral=True)
                return
            view.stop()
            await interaction.response.edit_message(content="Starting your token storm...", view=None, embed=None, attachments=[])
            await self.start_rain(ctx, channel, token, duration, min_amount, max_amount, total_amount, drop_interval)

        async def cancel_callback(interaction):
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your rain!", ephemeral=True)
                return
            if view.is_finished():
                await interaction.response.send_message("This rain setup has already been processed.", ephemeral=True)
                return
            view.stop()
            await interaction.response.edit_message(content="Rain cancelled.", view=None, embed=None, attachments=[])
            await self.log_to_mongodb(
                event='tiprain_cancelled',
                error='User cancelled rain',
                user_id=str(ctx.author.id),
                transaction_type='TipRain',
                inputs=answers,
                timestamp=datetime.now(timezone.utc).isoformat()
            )

        confirm_button.callback = confirm_callback
        cancel_button.callback = cancel_callback

    # ------------------------------------------------------------------
    # Web dashboard: /tiprain configured from the browser instead of the
    # in-Discord interactive wizard. Requests are queued in MongoDB by
    # the dashboard (tiprain_requests, status="pending") and picked up
    # here — same validations as the wizard, then delegates to the exact
    # same start_rain() the live command uses. Funded from the
    # requester's OWN balance, same as /tiprain itself (not the vault).
    # ------------------------------------------------------------------
    @tasks.loop(seconds=30)
    async def poll_web_requests(self):
        if not self.bot.is_ready():
            return
        loop = asyncio.get_event_loop()
        pending = await loop.run_in_executor(
            None, lambda: list(self.requests.find({"status": "pending"}).sort("created_at", 1))
        )
        for req in pending:
            try:
                await self._run_web_request(req)
            except Exception as e:
                logger.error(f"Web tiprain request {req.get('_id')} crashed: {e}")
                await loop.run_in_executor(
                    None,
                    lambda: self.requests.update_one(
                        {"_id": req["_id"]},
                        {"$set": {"status": "failed", "error": str(e), "completed_at": datetime.now(timezone.utc).isoformat()}},
                    ),
                )

    @poll_web_requests.before_loop
    async def _before_poll_web_requests(self):
        await self.bot.wait_until_ready()

    async def _run_web_request(self, req):
        loop = asyncio.get_event_loop()
        rid = req["_id"]

        def fail(msg):
            self.requests.update_one(
                {"_id": rid},
                {"$set": {"status": "failed", "error": msg, "completed_at": datetime.now(timezone.utc).isoformat()}},
            )

        # Claim it first (flip to "running") so a second poll tick can't
        # double-start the same request while this one is mid-flight.
        claimed = await loop.run_in_executor(
            None,
            lambda: self.requests.find_one_and_update(
                {"_id": rid, "status": "pending"},
                {"$set": {"status": "running", "started_at": datetime.now(timezone.utc).isoformat()}},
            ),
        )
        if not claimed:
            return  # already claimed by a previous tick

        guild = self.bot.get_guild(int(req["guild_id"]))
        if not guild:
            await loop.run_in_executor(None, lambda: fail("Bot is not in that server anymore."))
            return

        channel = guild.get_channel(int(req["channel_id"]))
        if not channel:
            await loop.run_in_executor(None, lambda: fail("Channel not found in that server."))
            return

        member = guild.get_member(int(req["requested_by"]))
        if not member:
            try:
                member = await guild.fetch_member(int(req["requested_by"]))
            except discord.NotFound:
                member = None
        if not member:
            await loop.run_in_executor(None, lambda: fail("You must be a member of that server to start a rain there."))
            return

        token = req["token_symbol"]
        token_info = self.get_token_info(token)
        if not token_info:
            await loop.run_in_executor(None, lambda: fail(f"Token {token} is no longer supported."))
            return

        user_balance = await self.get_user_balance(str(member.id), token)
        if user_balance < req["total_amount"]:
            await loop.run_in_executor(
                None,
                lambda: fail(f"Insufficient {token} balance ({self.format_quantity(user_balance, token)} available)."),
            )
            return

        fake_ctx = _WebCtx(author=member, guild=guild)
        await self.start_rain(
            fake_ctx, channel, token,
            req["duration_minutes"], req["min_amount"], req["max_amount"],
            req["total_amount"], req["drop_interval_seconds"],
        )

        await loop.run_in_executor(
            None,
            lambda: self.requests.update_one(
                {"_id": rid},
                {"$set": {"status": "completed", "completed_at": datetime.now(timezone.utc).isoformat()}},
            ),
        )

    async def start_rain(self, ctx, channel, token, duration, min_amount, max_amount, total_amount, drop_interval):
        """Execute the token rain logic, rewarding the most active user until duration ends or tokens are depleted."""
        t_info = self.get_token_info(token)
        # Deduct total amount from user
        success = await self.update_user_balance(str(ctx.author.id), token, -total_amount)
        if not success:
            await ctx.send("Error deducting tokens from your balance. The rain couldn't be started.", ephemeral=True)
            await self.log_to_mongodb(
                event='tiprain_balance_error',
                error='Failed to deduct total amount',
                user_id=str(ctx.author.id),
                transaction_type='TipRain',
                total_amount=total_amount,
                token=token,
                timestamp=datetime.now(timezone.utc).isoformat()
            )
            return

        loop = asyncio.get_event_loop()
        rain_start_tx = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="tiprain", from_addr=str(ctx.author.id), to_addr="TIPRAIN_POOL",
            token_symbol=token, amount=total_amount,
            precision=t_info['precision'] if t_info else 8,
            description=f"TipRain start - {total_amount} {token} pool",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=channel.id
        )

        embed = rain_embed(self.bot, t_info or {'symbol': token, 'precision': 8}, ctx.author,
                           channel, duration, min_amount, max_amount, total_amount, drop_interval)
        rain_view = RainActionsView(self.bot, timeout=duration * 60 + drop_interval + 60)
        try:
            rain_message = await send_rain_card(channel, embed, view=rain_view,
                artwork=dict(host=ctx.author.display_name, token=t_info or {'symbol': token, 'precision': 8},
                             amount=total_amount, duration=duration, interval=drop_interval))
        except discord.errors.Forbidden:
            await ctx.send("Cannot send messages to the specified channel. Please check bot permissions.", ephemeral=True)
            await self.log_to_mongodb(
                event='tiprain_channel_error',
                error='Missing permissions in channel',
                user_id=str(ctx.author.id),
                transaction_type='TipRain',
                channel_id=channel.id,
                timestamp=datetime.now(timezone.utc).isoformat()
            )
            return

        await self.log_transaction(
            transaction_type="TipRainStart",
            user=ctx.author,
            amount=total_amount,
            token=token,
            channel_id=channel.id
        )

        # Start the rain
        end_time = datetime.now(timezone.utc) + timedelta(minutes=duration)
        message_counts = defaultdict(int)  # Track message counts per user in last minute
        message_timestamps = defaultdict(list)  # Track message timestamps for pruning
        last_winner = None  # Track last winner for rotation
        remaining_amount = total_amount
        distributed_amount = 0.0
        successful_drops = 0
        unique_winners = set()
        failed_amount = 0.0
        reminder_interval = duration * 60 / 4  # Send reminders every 25% of duration
        last_reminder = datetime.now(timezone.utc)

        while datetime.now(timezone.utc) < end_time and remaining_amount > 0:
            # Collect messages for the current drop interval
            start_time = datetime.now(timezone.utc)
            deadline = start_time + timedelta(seconds=drop_interval)
            while datetime.now(timezone.utc) < deadline:
                try:
                    message = await self.bot.wait_for(
                        'message',
                        timeout=(deadline - datetime.now(timezone.utc)).total_seconds(),
                        check=lambda m: m.channel == channel and not m.author.bot and str(m.author.id) not in RAIN_BLACKLIST
                    )
                    user_id = str(message.author.id)
                    message_counts[user_id] += 1
                    message_timestamps[user_id].append(datetime.now(timezone.utc))
                except asyncio.TimeoutError:
                    break

            # Prune messages older than 1 minute
            current_time = datetime.now(timezone.utc)
            for user_id in list(message_counts.keys()):
                message_timestamps[user_id] = [
                    ts for ts in message_timestamps[user_id]
                    if (current_time - ts).total_seconds() <= 60
                ]
                message_counts[user_id] = len(message_timestamps[user_id])
                if message_counts[user_id] == 0:
                    del message_counts[user_id]
                    del message_timestamps[user_id]

            # Select the most active user, excluding last winner
            active_participants = [
                user_id for user_id in message_counts.keys()
                if user_id not in RAIN_BLACKLIST
            ]
            if active_participants:
                # Find the user with the highest message count
                max_messages = max(message_counts[user_id] for user_id in active_participants)
                top_participants = [
                    user_id for user_id in active_participants
                    if message_counts[user_id] == max_messages
                ]
                # Exclude last winner if possible
                eligible_participants = [user_id for user_id in top_participants if user_id != last_winner]
                if not eligible_participants:
                    eligible_participants = top_participants  # Fallback if only the last winner is available
                if eligible_participants:
                    winner_id = random.choice(eligible_participants)
                    winner = ctx.guild.get_member(int(winner_id))
                    if winner:
                        user_wallet = self.bot.wallets_collection.find_one({'user_id': winner_id})
                        has_pass = user_wallet.get('nft_verified', False) if user_wallet else False

                        base_amount = round(random.uniform(min_amount, max_amount), t_info['precision'] if t_info else 8)
                        bonus_multiplier = 1.2 if has_pass else 1.0
                        amount = min(base_amount * bonus_multiplier, remaining_amount)
                        remaining_amount -= amount

                        success = await self.update_user_balance(winner_id, token, amount)
                        if success:
                            try:
                                drop_loop = asyncio.get_event_loop()
                                drop_tx = await create_onchain_tx(
                                    drop_loop, self.bot.transactions_collection,
                                    tx_type="tiprain", from_addr="TIPRAIN_POOL", to_addr=winner_id,
                                    token_symbol=token, amount=amount,
                                    precision=t_info['precision'] if t_info else 8,
                                    description=f"TipRain drop - {winner.display_name}",
                                    guild_id=ctx.guild.id if ctx.guild else None,
                                    channel_id=channel.id,
                                    extra={"message_count": message_counts[winner_id], "bonus": bonus_multiplier}
                                )
                            except Exception:
                                drop_tx = None
                            distributed_amount += amount
                            successful_drops += 1
                            unique_winners.add(winner_id)
                            drop_card = drop_embed(self.bot, winner, amount,
                                t_info or {'symbol': token, 'precision': 8}, remaining_amount,
                                total_amount, message_counts[winner_id], has_pass)
                            try:
                                # Keep the winner mention outside the embed so Discord still notifies them.
                                await channel.send(content=winner.mention, embed=drop_card,
                                    allowed_mentions=discord.AllowedMentions(users=[winner]))
                            except discord.errors.Forbidden:
                                await ctx.send(f"Error sending drop message for {winner.name}. Check bot permissions in {channel.mention}.", ephemeral=True)
                            last_winner = winner_id
                        else:
                            failed_amount += amount
                            try:
                                await channel.send(f"Error awarding `{self.format_quantity(amount, token)}` to {winner.mention}. Contact an admin!")
                            except discord.errors.Forbidden:
                                await ctx.send(f"Error sending error message for {winner.name}. Check bot permissions in {channel.mention}.", ephemeral=True)
                            await self.log_to_mongodb(
                                event='tiprain_drop_error',
                                error='Failed to award drop',
                                user_id=winner_id,
                                transaction_type='TipRainDrop',
                                amount=amount,
                                token=token,
                                channel_id=channel.id,
                                timestamp=datetime.now(timezone.utc).isoformat()
                            )
                    if remaining_amount <= 0:
                        break
                else:
                    await self.log_to_mongodb(
                        event='tiprain_no_eligible_users',
                        error='No eligible users after rotation',
                        user_id=str(ctx.author.id),
                        transaction_type='TipRain',
                        channel_id=channel.id,
                        timestamp=datetime.now(timezone.utc).isoformat()
                    )
            else:
                # Log no activity
                await self.log_to_mongodb(
                    event='tiprain_no_activity',
                    error='No active participants in interval',
                    user_id=str(ctx.author.id),
                    transaction_type='TipRain',
                    channel_id=channel.id,
                    timestamp=datetime.now(timezone.utc).isoformat()
                )

            # Send reminder if no activity and reminder interval has passed
            if not active_participants and (datetime.now(timezone.utc) - last_reminder).total_seconds() >= reminder_interval:
                try:
                    await channel.send(embed=reminder_embed(self.bot,
                        t_info or {'symbol': token, 'precision': 8}, remaining_amount, channel))
                except discord.errors.Forbidden:
                    await ctx.send(f"Error sending reminder message. Check bot permissions in {channel.mention}.", ephemeral=True)
                last_reminder = datetime.now(timezone.utc)

            # Wait for the remainder of the drop interval
            time_passed = (datetime.now(timezone.utc) - start_time).total_seconds()
            if time_passed < drop_interval:
                await asyncio.sleep(drop_interval - time_passed)

        # End of rain
        if remaining_amount > 0:
            success = await self.update_user_balance(str(ctx.author.id), token, remaining_amount)
            if success:
                try:
                    final_embed = summary_embed(self.bot, t_info or {'symbol': token, 'precision': 8},
                        ctx.author, distributed_amount, successful_drops, len(unique_winners), remaining_amount,
                        returned=True, failed=failed_amount)
                    await send_rain_card(channel, final_embed, view=RainActionsView(self.bot, active=False),
                        artwork=dict(host=ctx.author.display_name, token=t_info or {'symbol': token, 'precision': 8},
                                     amount=distributed_amount, finished=True, drops=successful_drops, winners=len(unique_winners)))
                    await close_rain_status(rain_message, final_embed, rain_view)
                except discord.errors.Forbidden:
                    await ctx.send(f"Error sending rain end message. Check bot permissions in {channel.mention}.", ephemeral=True)
                await self.log_transaction(
                    transaction_type="TipRainEnd",
                    user=ctx.author,
                    amount=remaining_amount,
                    token=token,
                    channel_id=channel.id,
                    status="returned"
                )
            else:
                try:
                    final_embed = summary_embed(self.bot, t_info or {'symbol': token, 'precision': 8},
                        ctx.author, distributed_amount, successful_drops, len(unique_winners), remaining_amount,
                        returned=False, failed=failed_amount)
                    await channel.send(embed=final_embed)
                    await close_rain_status(rain_message, final_embed, rain_view)
                except discord.errors.Forbidden:
                    await ctx.send(f"Error sending rain end error message. Check bot permissions in {channel.mention}.", ephemeral=True)
                await self.log_to_mongodb(
                    event='tiprain_return_error',
                    error='Failed to return unclaimed amount',
                    user_id=str(ctx.author.id),
                    transaction_type='TipRainEnd',
                    amount=remaining_amount,
                    token=token,
                    channel_id=channel.id,
                    timestamp=datetime.now(timezone.utc).isoformat()
                )
        else:
            try:
                final_embed = summary_embed(self.bot, t_info or {'symbol': token, 'precision': 8},
                    ctx.author, distributed_amount, successful_drops, len(unique_winners), 0, failed=failed_amount)
                await send_rain_card(channel, final_embed, view=RainActionsView(self.bot, active=False),
                    artwork=dict(host=ctx.author.display_name, token=t_info or {'symbol': token, 'precision': 8},
                                 amount=distributed_amount, finished=True, drops=successful_drops, winners=len(unique_winners)))
                await close_rain_status(rain_message, final_embed, rain_view)
            except discord.errors.Forbidden:
                await ctx.send(f"Error sending rain end message. Check bot permissions in {channel.mention}.", ephemeral=True)
            await self.log_transaction(
                transaction_type="TipRainEnd",
                user=ctx.author,
                amount=0,
                token=token,
                channel_id=channel.id,
                status="completed"
            )

    async def get_user_balance(self, user_id, token):
        """Retrieve a user's token balance from MongoDB (Root-level prioritized)."""
        try:
            user_wallet = self.bot.wallets_collection.find_one({'user_id': user_id})
            if not user_wallet: return 0.0
            # Check root, then balances sub-object
            return user_wallet.get(token, user_wallet.get('balances', {}).get(token, 0.0))
        except Exception as e:
            logger.error(f"Error fetching balance for user {user_id}, token {token}: {e}")
            return 0.0

    async def update_user_balance(self, user_id, token, amount):
        """Update a user's token balance in MongoDB (Root-level). Atomic for debits."""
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
            success = result.modified_count > 0 or result.upserted_id is not None
            if success:
                logger.info(f"Updated balance for user {user_id}: {amount} {token}")
            return success
        except Exception as e:
            logger.error(f"Error updating balance for user {user_id}, token {token}: {e}")
            return False

    async def log_transaction(self, transaction_type, user, amount, token, channel_id=None, **kwargs):
        """Log a transaction to the designated Discord channel and MongoDB."""
        log_server = self.bot.get_guild(LOG_SERVER_ID)
        if not log_server:
            logger.error(f"Log server {LOG_SERVER_ID} not found.")
            await self.log_to_mongodb(
                event='log_error',
                error='Log server not found',
                user_id=str(user.id),
                transaction_type=transaction_type,
                token=token,
                amount=amount,
                channel_id=channel_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                **kwargs
            )
            return

        log_channel = log_server.get_channel(LOG_CHANNEL_ID)
        if not log_channel:
            logger.error(f"Log channel {LOG_CHANNEL_ID} not found.")
            await self.log_to_mongodb(
                event='log_error',
                error='Log channel not found',
                user_id=str(user.id),
                transaction_type=transaction_type,
                token=token,
                amount=amount,
                channel_id=channel_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                **kwargs
            )
            return

        embed = discord.Embed(
            title=f"{transaction_type} Transaction",
            color=discord.Color.blue() if transaction_type in ("TipRainStart", "TipRainDrop") else discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="User", value=f"{user.name} ({user.id})", inline=True)
        t_info = self.get_token_info(token)
        prec = t_info['precision'] if t_info else 4
        embed.add_field(name="Amount", value=f"{amount:.{prec}f} {token}" if amount > 0 else "N/A", inline=True)
        embed.add_field(name="Channel", value=f"<#{channel_id}>" if channel_id else "N/A", inline=True)
        for key, value in kwargs.items():
            embed.add_field(name=key.replace('_', ' ').title(), value=str(value), inline=True)
        embed.set_footer(text=f"Bot: {self.bot.user.name}")

        try:
            await log_channel.send(embed=embed)
        except discord.errors.Forbidden:
            logger.error(f"Cannot send to log channel {LOG_CHANNEL_ID}: Missing permissions")
            await self.log_to_mongodb(
                event='log_error',
                error='Missing permissions in log channel',
                user_id=str(user.id),
                transaction_type=transaction_type,
                token=token,
                amount=amount,
                channel_id=channel_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                **kwargs
            )
        except Exception as e:
            logger.error(f"Log error for user {user.id}: {e}")
            await self.log_to_mongodb(
                event='log_error',
                error=str(e),
                user_id=str(user.id),
                transaction_type=transaction_type,
                token=token,
                amount=amount,
                channel_id=channel_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                **kwargs
            )

    async def log_to_mongodb(self, event, error, user_id, transaction_type, **kwargs):
        """Log an event to MongoDB."""
        try:
            log_data = {
                'event': event,
                'error': error,
                'user_id': user_id,
                'transaction_type': transaction_type,
                'timestamp': datetime.now(timezone.utc).isoformat()
            }
            log_data.update(kwargs)
            self.bot.wallets_collection.insert_one(log_data)
            logger.info(f"Logged to MongoDB: {event} for user {user_id}")
        except Exception as e:
            logger.error(f"Failed to log to MongoDB for {event}, user {user_id}: {e}")

async def get_user_balance_standalone(bot, user_id, token):
    cog = bot.get_cog('TipRain')
    if cog:
        return await cog.get_user_balance(user_id, token)
    return 0.0

async def update_user_balance_standalone(bot, user_id, token, amount):
    cog = bot.get_cog('TipRain')
    if cog:
        return await cog.update_user_balance(user_id, token, amount)
    return False

async def setup(bot):
    await bot.add_cog(TipRain(bot))
    logger.info("TipRain cog loaded in setup")
