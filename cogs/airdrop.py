import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View
import asyncio
import logging
from datetime import datetime, timezone, timedelta
import re
from pymongo import UpdateOne
from tools.balance_helper import get_cached_price_async

log = logging.getLogger("airdrop")


def parse_duration(duration_str):
    pattern = r'^\d+[smh]$'
    if not re.match(pattern, duration_str):
        raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 10s, 5m, 2h).")

    unit = duration_str[-1]
    value = int(duration_str[:-1])

    if unit == 's':
        return value
    elif unit == 'm':
        return value * 60
    elif unit == 'h':
        return value * 3600


class SimpleAirdropView(View):
    def __init__(self, cog, token_info, amount, duration, user_id):
        super().__init__(timeout=None)
        self.cog = cog
        self.token_info = token_info
        self.amount = amount
        self.duration = duration
        self.user_id = user_id
        self.participants = []
        self.message = None

    @discord.ui.button(label="Join", style=discord.ButtonStyle.success, emoji="\U0001F381")
    async def join_airdrop(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = str(interaction.user.id)

        if user_id == self.user_id:
            await interaction.response.send_message("\u274c You can't join your own airdrop!", ephemeral=True)
            return

        if user_id in self.participants:
            await interaction.response.send_message("\u26a0\ufe0f You're already participating!", ephemeral=True)
            return

        self.participants.append(user_id)

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.cog.airdrops_collection.update_one(
                {"message_id": str(self.message.id)},
                {"$push": {"participants": user_id}}
            )
        )

        await interaction.response.send_message("\u2705 You joined the airdrop!", ephemeral=True)


class Airdrop(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.airdrops_collection = self.bot.airdrops_collection
        self.wallets_collection = self.bot.wallets_collection
        self.bot.loop.create_task(self.wait_for_ready())

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    async def wait_for_ready(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(2)
        await self.resume_airdrops()

    def format_amount(self, amount, token):
        precision = token.get('precision', 4)
        emoji = token.get('emoji', '')

        if amount == int(amount):
            formatted = str(int(amount))
        else:
            formatted = f"{amount:.{precision}f}".rstrip('0').rstrip('.')

        return f"{formatted} {emoji}".strip()

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get('balances', {}).get(token, 0.0))

    async def _refund_user(self, user_id, symbol, amount):
        loop = asyncio.get_event_loop()
        refund_result = await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.find_one_and_update(
                {'user_id': user_id},
                {'$inc': {symbol: amount}},
                return_document=True
            )
        )
        if refund_result:
            log.info(f"Refunded {amount} {symbol} to user {user_id}")
            return True
        await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.update_one(
                {'user_id': user_id},
                {'$inc': {symbol: amount}},
                upsert=True
            )
        )
        log.info(f"Refunded {amount} {symbol} to user {user_id} (upsert)")
        return True

    async def _notify_refund(self, user_id, symbol, amount, token_info, reason):
        try:
            user = await self.bot.fetch_user(int(user_id))
            precision = token_info.get('precision', 4)
            if amount == int(amount):
                amount_display = str(int(amount))
            else:
                amount_display = f"{amount:.{precision}f}".rstrip('0').rstrip('.')
            embed = discord.Embed(
                title="\U0001f4b8 Airdrop Refund",
                description=f"Your airdrop was refunded: **{amount_display} {symbol}**\n**Reason:** {reason}",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_footer(text="DTEMPEST Airdrop System")
            await user.send(embed=embed)
        except discord.Forbidden:
            log.debug(f"Cannot DM user {user_id} about refund")
        except Exception as e:
            log.warning(f"Error notifying refund to {user_id}: {e}")

    async def resume_airdrops(self):
        loop = asyncio.get_event_loop()

        # Telegram (tg.py) and Twitch (twitch_bot.py) airdrops share this same
        # collection but use their own id schemes ("chat_id"/"tw:<chan>:<id>")
        # instead of Discord's "channel_id" — each bot resumes its own on startup.
        airdrops = await loop.run_in_executor(
            None,
            lambda: list(self.airdrops_collection.find({"platform": {"$nin": ["telegram", "twitch"]}}))
        )

        if not airdrops:
            log.info("No airdrops to resume")
            return

        log.info(f"Resuming {len(airdrops)} airdrops...")

        for airdrop in airdrops:
            try:
                await self._resume_single_airdrop(airdrop)
            except Exception as e:
                log.error(f"Error resuming airdrop {airdrop.get('message_id')}: {e}")

    async def _resume_single_airdrop(self, airdrop):
        loop = asyncio.get_event_loop()

        message_id = airdrop['message_id']
        channel_id = airdrop['channel_id']
        user_id = airdrop['user_id']
        start_time = datetime.fromisoformat(airdrop['start_time'].replace('Z', '+00:00'))
        duration = airdrop['duration']
        elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
        remaining = max(0, duration - elapsed)

        if remaining <= 0:
            await self._finish_airdrop(airdrop)
            return

        channel = self.bot.get_channel(int(channel_id))
        if not channel:
            return

        try:
            message = await channel.fetch_message(int(message_id))
        except Exception:
            await self._finish_airdrop(airdrop)
            return

        token_info = next((t for t in self.tokens if t['symbol'] == airdrop['token_symbol']), None)
        if not token_info:
            await self._refund_user(user_id, airdrop['token_symbol'], airdrop['amount'])
            await self._notify_refund(user_id, airdrop['token_symbol'], airdrop['amount'],
                                       {'symbol': airdrop['token_symbol'], 'precision': 4},
                                       "Token no longer supported")
            await loop.run_in_executor(
                None,
                lambda: self.airdrops_collection.delete_one({"message_id": message_id})
            )
            return

        view = SimpleAirdropView(self, token_info, airdrop['amount'], duration, user_id)
        view.participants = airdrop.get('participants', [])
        view.message = message

        self.bot.loop.create_task(self._countdown(airdrop, view))

    async def _countdown(self, airdrop, view):
        start_time = datetime.fromisoformat(airdrop['start_time'].replace('Z', '+00:00'))
        duration = airdrop['duration']

        while True:
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            remaining = max(0, duration - elapsed)

            if remaining <= 0:
                break

            await asyncio.sleep(30)

        await self._finish_airdrop(airdrop, view)

    async def _finish_airdrop(self, airdrop, view=None):
        loop = asyncio.get_event_loop()

        message_id = airdrop['message_id']
        user_id = airdrop['user_id']
        amount = airdrop['amount']
        symbol = airdrop['token_symbol']

        airdrop_doc = await loop.run_in_executor(
            None,
            lambda: self.airdrops_collection.find_one({"message_id": message_id})
        )
        participants = airdrop_doc.get('participants', []) if airdrop_doc else []

        token_info = next((t for t in self.tokens if t['symbol'] == symbol), None)

        # If token no longer exists, refund and clean up
        if not token_info:
            await self._refund_user(user_id, symbol, amount)
            await self._notify_refund(user_id, symbol, amount,
                                       {'symbol': symbol, 'precision': 4},
                                       "Token no longer supported")

            if view and view.message:
                embed = discord.Embed(
                    description=f"\U0001f622 **Airdrop cancelled** \u2014 Token {symbol} is no longer supported. Your tokens have been refunded.",
                    color=discord.Color.red()
                )
                try:
                    await view.message.edit(embed=embed, view=None)
                except Exception:
                    pass

            await loop.run_in_executor(
                None,
                lambda: self.airdrops_collection.delete_one({"message_id": message_id})
            )
            log.info(f"Airdrop {message_id} cancelled: token {symbol} no longer supported, refunded to {user_id}")
            return

        # If no participants, refund atomically
        if not participants:
            refund_result = await loop.run_in_executor(
                None,
                lambda: self.wallets_collection.find_one_and_update(
                    {'user_id': user_id},
                    {'$inc': {symbol: amount}},
                    return_document=True
                )
            )

            if not refund_result:
                await loop.run_in_executor(
                    None,
                    lambda: self.wallets_collection.update_one(
                        {'user_id': user_id},
                        {'$inc': {symbol: amount}},
                        upsert=True
                    )
                )

            await self._notify_refund(user_id, symbol, amount, token_info,
                                       "No one joined the airdrop")

            if view and view.message:
                embed = discord.Embed(
                    description="\U0001f622 **Airdrop cancelled** \u2014 No one joined. Your tokens have been refunded.",
                    color=discord.Color.orange()
                )
                try:
                    await view.message.edit(embed=embed, view=None)
                except Exception:
                    pass

            await loop.run_in_executor(
                None,
                lambda: self.airdrops_collection.delete_one({"message_id": message_id})
            )
            log.info(f"Airdrop {message_id} cancelled: no participants, refunded {amount} {symbol} to {user_id}")
            return

        # Distribute tokens to participants using bulk_write for efficiency
        amount_per_user = round(amount / len(participants), token_info.get('precision', 4))

        bulk_ops = [
            UpdateOne(
                {'user_id': pid},
                {'$inc': {symbol: amount_per_user}},
                upsert=True
            )
            for pid in participants
        ]
        await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.bulk_write(bulk_ops, ordered=False)
        )

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "airdrop", {
                "user_id": user_id,
                "amount": amount,
                "symbol": symbol,
                "participant_count": len(participants),
                "message_id": message_id,
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (airdrop): {e}")

        # Build mentions for participants
        mentions = []
        for pid in participants[:15]:
            try:
                user = await self.bot.fetch_user(int(pid))
                mentions.append(user.mention)
            except Exception:
                mentions.append(f"<@{pid}>")

        mentions_text = " ".join(mentions)
        if len(participants) > 15:
            mentions_text += f" _...and **{len(participants) - 15}** more_"

        emoji = token_info.get('emoji', '\U0001f381')

        if amount == int(amount):
            total_display = f"{int(amount)}"
        else:
            precision = token_info.get('precision', 4)
            total_display = f"{amount:.{precision}f}".rstrip('0').rstrip('.')

        if amount_per_user == int(amount_per_user):
            per_user_display = f"{int(amount_per_user)}"
        else:
            precision = token_info.get('precision', 4)
            per_user_display = f"{amount_per_user:.{precision}f}".rstrip('0').rstrip('.')

        total_str = f"{emoji} {total_display} {symbol}"
        per_user_str = f"{emoji} {per_user_display} {symbol}"

        value_str = ""
        per_user_value_str = ""
        try:
            price = await get_cached_price_async(token_info)
            if price:
                total_value = round(amount * price, 6)
                per_user_value = round(amount_per_user * price, 6)
                value_str = f"(\u2248${total_value:.6f})"
                per_user_value_str = f"(\u2248${per_user_value:.6f})"
        except Exception:
            pass

        if view and view.message:
            embed = discord.Embed(
                title=f"{emoji} Airdrop Ended",
                description=(
                    f"<@{user_id}>'s airdrop of **{total_str}** {value_str} has been collected by:\n"
                    f"{mentions_text}\n\n"
                    f"Each claimed **{per_user_str}** {per_user_value_str}"
                ),
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_footer(text=f"{len(participants)} users joined")
            try:
                await view.message.edit(embed=embed, view=None)
            except Exception:
                pass

        await loop.run_in_executor(
            None,
            lambda: self.airdrops_collection.delete_one({"message_id": message_id})
        )

        log.info(f"Airdrop {message_id} finished: {len(participants)} participants")

    @commands.hybrid_command(name="airdrop", description="Start an airdrop")
    @app_commands.describe(
        amount="Token amount",
        token="Token symbol",
        duration="Duration (e.g., 10s, 5m, 2h)"
    )
    async def airdrop(self, ctx: commands.Context, amount: float, token: str, duration: str):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)

        loop = asyncio.get_event_loop()

        # Validate amount
        if amount <= 0:
            await ctx.send("\u274c Amount must be positive.", ephemeral=True)
            return

        # Validate duration
        try:
            duration_seconds = parse_duration(duration)
        except ValueError as e:
            await ctx.send(f"\u274c {e}", ephemeral=True)
            return

        # Validate token
        token = token.upper()
        token_info = next((t for t in self.tokens if t['symbol'] == token), None)

        if not token_info:
            await ctx.send(f"\u274c Token not found. Available: {', '.join([t['symbol'] for t in self.tokens])}", ephemeral=True)
            return

        user_id = str(ctx.author.id)

        # FIX: Atomic deduction - only succeeds if balance >= amount
        # This prevents race conditions where two airdrops could double-spend
        deduct_result = await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.find_one_and_update(
                {'user_id': user_id, token: {'$gte': amount}},
                {'$inc': {token: -amount}},
                return_document=True
            )
        )

        if not deduct_result:
            sender_wallet = await loop.run_in_executor(
                None,
                lambda: self.wallets_collection.find_one({'user_id': user_id})
            )
            sender_balance = self._get_balance(sender_wallet, token)
            precision = token_info.get('precision', 4)
            if sender_balance == int(sender_balance):
                formatted_bal = str(int(sender_balance))
            else:
                formatted_bal = f"{sender_balance:.{precision}f}".rstrip('0').rstrip('.')
            await ctx.send(f"\u274c **Insufficient Balance**: You have {formatted_bal} {token}", ephemeral=True)
            return

        # Calcular valor estimado
        price = await get_cached_price_async(token_info)
        total_value = round(amount * price, 6) if price else None
        value_str = f"(\u2248${total_value:.6f})" if total_value else ""

        # Calcular tiempo de finalizacion
        end_time = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)
        time_str = end_time.strftime("%H:%M")

        # Formatear cantidad
        emoji = token_info.get('emoji', '\U0001f381')
        symbol = token_info['symbol']

        if amount == int(amount):
            amount_display = f"{int(amount)}"
        else:
            precision = token_info.get('precision', 4)
            amount_display = f"{amount:.{precision}f}".rstrip('0').rstrip('.')

        amount_str = f"{emoji} {amount_display} {symbol}"

        embed = discord.Embed(
            title=f"{emoji} An airdrop appears",
            description=f"<@{ctx.author.id}> started an airdrop of **{amount_str}** {value_str}",
            color=0x5865F2
        )
        embed.set_footer(text=f"Ends \u2022 today at {time_str}")

        message = await ctx.send(embed=embed)

        view = SimpleAirdropView(self, token_info, amount, duration_seconds, user_id)
        view.message = message

        await message.edit(view=view)

        airdrop_data = {
            "message_id": str(message.id),
            "channel_id": str(ctx.channel.id),
            "token_symbol": token,
            "amount": amount,
            "duration": duration_seconds,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "participants": [],
            "user_id": user_id
        }

        await loop.run_in_executor(
            None,
            lambda: self.airdrops_collection.insert_one(airdrop_data)
        )

        self.bot.loop.create_task(self._countdown(airdrop_data, view))

        log.info(f"Airdrop started by {user_id}: {amount} {token} for {duration}")


async def setup(bot):
    await bot.add_cog(Airdrop(bot))