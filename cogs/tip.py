import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta, timezone
from pymongo import UpdateOne
import logging
import re
import sys
import os
import asyncio
import math
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Literal
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price
from cogs.mine import create_onchain_tx
from tools.gift_ui import send_gift_card

logger = logging.getLogger('TipSystem')
logger.setLevel(logging.WARNING)

ACTIVE_TIME_WINDOW = timedelta(hours=1)
LOG_GUILD_ID = int(os.getenv("OFFICIAL_GUILD_ID", "1280704703440879687"))
LOG_CHANNEL_ID = int(os.getenv("TIP_LOG_CHANNEL_ID", "1345175138642956322"))

FEE_RECIPIENT_ID = os.getenv("FEE_RECIPIENT_ID", "1005571216679112775")

MENTION_THRESHOLD = 20
EMBED_DESC_LIMIT = 2048

ANON_FEE = 0.05
MAX_TIP_AMOUNT = 1000000
MIN_TIP_AMOUNT = 0.00000001

TOKEN_PRECISIONS = {
    'WAX': 8, 'SHIT': 6, 'AGAR': 8, 'BGT': 8,
    'DTEM': 8, 'DTX': 8, 'NOVO': 8, 'HAZE': 8, 'CTHULHU': 8
}

# Dollar tips: "$5", "$ 2.50", "5$", "5usd", "5 USD"
USD_AMOUNT_RE = re.compile(r'^\s*(?:\$\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:\$|usd))\s*$', re.IGNORECASE)
MIN_USD_TIP = 0.01
USD_CONFIRM_TIMEOUT = 60


def parse_tip_amount(raw):
    """Return (token_amount, usd_amount); exactly one is set, or both are None if invalid."""
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        return (float(raw), None) if math.isfinite(raw) else (None, None)
    text = str(raw).strip()
    match = USD_AMOUNT_RE.match(text)
    if match:
        return None, float(match.group(1) or match.group(2))
    try:
        value = float(text)
    except ValueError:
        return None, None
    return (value, None) if math.isfinite(value) else (None, None)


def usd_to_token(usd, price, precision):
    """Convert a dollar value to a token amount, rounded down to the token's precision."""
    value = Decimal(str(usd)) / Decimal(str(price))
    return float(value.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_DOWN))


def format_usd_price(price):
    if price >= 1:
        return f"${price:,.2f}"
    return f"${price:.10f}".rstrip('0').rstrip('.')


class UsdTipConfirmView(discord.ui.View):
    """Confirm/Cancel buttons shown before a dollar tip is charged. Only the sender can press them."""

    def __init__(self, author_id):
        super().__init__(timeout=USD_CONFIRM_TIMEOUT)
        self.author_id = author_id
        self.confirmed = False

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the sender can confirm this tip.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction, button):
        self.confirmed = True
        await self._finish(interaction, "✅ Confirmed — sending your tip…")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction, button):
        await self._finish(interaction, "Tip cancelled. Nothing was sent.")

    async def _finish(self, interaction, text):
        self.stop()
        await interaction.response.edit_message(content=text, embed=None, view=None)


def format_quantity(amount, token):
    precision = TOKEN_PRECISIONS.get(token, 8)
    return f"{amount:.{precision}f} {token}"

def build_mentions_text(recipients: list, limit: int) -> str:
    parts = []
    current = 0
    cutoff = None

    for i, m in enumerate(recipients):
        mention = m.mention
        if current + len(mention) + 1 > limit:
            cutoff = len(recipients) - i
            break
        parts.append(mention)
        current += len(mention) + 1

    text = " ".join(parts)
    if cutoff:
        text += f"\n_...and **{cutoff}** more_"
    return text

def format_tip(amount_val, token_val, usd_val=None):
    base = f"{amount_val:.8f} {token_val}".rstrip('0').rstrip('.')
    if usd_val is not None and usd_val > 0:
        if usd_val < 0.01:
            usd_str = f"${usd_val:.6f}"
        elif usd_val < 1:
            usd_str = f"${usd_val:.4f}"
        else:
            usd_str = f"${usd_val:.2f}"
        return f"{base} (≈ {usd_str})"
    return base


class TipSystem(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        logger.info("TipSystem cog loaded successfully.")

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get('balances', {}).get(token, 0.0))

    async def _resolve_amount(self, raw_amount, token, reply):
        """Turn the typed amount into a token amount. Dollar values ("$5") are
        converted at the current price. Returns (amount, usd_quote), where
        usd_quote is (usd, price) for dollar tips; amount is None on error
        (the sender has already been told why)."""
        amount, usd = parse_tip_amount(raw_amount)
        if amount is None and usd is None:
            await reply("❌ **Error**: Invalid amount. Use a number like `10` or a dollar value like `$5`.")
            return None, None
        if usd is not None and usd < MIN_USD_TIP:
            await reply(f"❌ **Error**: Dollar tips must be at least ${MIN_USD_TIP:.2f}.")
            return None, None

        symbol = token.upper()
        token_info = next((t for t in self.tokens if t.get('symbol', '').upper() == symbol), None)
        if token_info is None or not re.fullmatch(r'[A-Z0-9]{1,12}', symbol):
            await reply(f"❌ **Error**: `{symbol}` is not supported. Use /supported to see available tokens.")
            return None, None

        if usd is None:
            return amount, None

        try:
            price = await get_token_price(token_info)
        except Exception:
            logger.warning(f"Price lookup failed for {symbol}", exc_info=True)
            price = 0
        if not price or price <= 0:
            await reply(
                f"❌ **Error**: There is no USD price for {symbol} right now, so I can't convert "
                f"${usd:,.2f}. Tip a token amount instead, e.g. `10 {symbol}`."
            )
            return None, None

        precision = int(token_info.get('precision', TOKEN_PRECISIONS.get(symbol, 8)))
        amount = usd_to_token(usd, price, precision)
        if amount < MIN_TIP_AMOUNT:
            await reply(f"❌ **Error**: ${usd:,.2f} is less than the smallest amount of {symbol} that can be sent.")
            return None, None
        return amount, (usd, price)

    async def _confirm_usd_tip(self, ctx, amount, token, usd_quote, recipients, private=False):
        """Show the conversion and wait for the sender to confirm. The amount is
        locked at the quoted price. Returns True only if the sender confirmed."""
        usd, price = usd_quote
        count = len(recipients)
        embed = discord.Embed(
            title="💵 Confirm dollar tip",
            description=(
                f"**${usd:,.2f}** at **{format_usd_price(price)}** per {token}\n"
                f"= **{format_tip(amount, token)}**"
            ),
            color=0x5865F2
        )
        if count == 1:
            embed.add_field(name="Recipient", value=recipients[0].mention, inline=True)
        else:
            embed.add_field(name="Recipients", value=str(count), inline=True)
            embed.add_field(name="Each receives", value=format_tip(amount / count, token), inline=True)
        embed.set_footer(text=f"The amount is locked at this price. Expires in {USD_CONFIRM_TIMEOUT}s.")

        view = UsdTipConfirmView(ctx.author.id)
        if private and not ctx.interaction:
            # Prefix /tipa: confirm by DM so the channel never sees who is tipping.
            try:
                prompt = await ctx.author.send(embed=embed, view=view)
            except discord.HTTPException:
                prompt = await ctx.send(embed=embed, view=view, delete_after=USD_CONFIRM_TIMEOUT + 5)
        else:
            prompt = await ctx.send(embed=embed, view=view, ephemeral=True)

        timed_out = await view.wait()
        if timed_out:
            try:
                await prompt.edit(content="⌛ Tip expired. Nothing was sent.", embed=None, view=None)
            except (discord.HTTPException, AttributeError):
                pass
        return view.confirmed

    async def _resolve_recipients(self, ctx, recipient: str):
        """Resolve recipient string to list of Members. Supports @user, @role, 'active', 'voice', 'random', 'online', 'boosters'."""
        recipients = []
        recipient = recipient.strip()
        if recipient.startswith("**") and recipient.endswith("**"):
            recipient = recipient[2:-2].strip()
        r = recipient.casefold()

        if ctx.guild is None and r in {"voice", "random", "online", "boosters"}:
            return []

        if r == "active":
            now = datetime.now(timezone.utc)
            async for msg in ctx.channel.history(limit=100):
                if not msg.author.bot and (now - msg.created_at) <= ACTIVE_TIME_WINDOW:
                    if msg.author.id != ctx.author.id:
                        recipients.append(msg.author)
            return list(set(recipients))

        if r == "voice":
            for vc in ctx.guild.voice_channels:
                for m in vc.members:
                    if m.id != ctx.author.id and not m.bot:
                        recipients.append(m)
            return list(set(recipients))

        if r == "random":
            import random as _random
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=3.0)
            except asyncio.TimeoutError:
                pass
            candidates = [m for m in ctx.guild.members if m.id != ctx.author.id and not m.bot]
            if candidates:
                recipients.append(_random.choice(candidates))
            return recipients

        if r == "online":
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=3.0)
            except asyncio.TimeoutError:
                pass
            for m in ctx.guild.members:
                if m.id != ctx.author.id and not m.bot and m.status != discord.Status.offline:
                    recipients.append(m)
            return list(set(recipients))

        if r == "boosters":
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=3.0)
            except asyncio.TimeoutError:
                pass
            for m in ctx.guild.members:
                if m.id != ctx.author.id and not m.bot and m.premium_since is not None:
                    recipients.append(m)
            return list(set(recipients))

        user_ids = re.findall(r'<@!?(\d{15,20})>', recipient)
        if re.fullmatch(r'\d{15,20}', recipient):
            user_ids = [recipient]
        role_ids = re.findall(r'<@&(\d+)>', recipient)

        if user_ids:
            for uid in dict.fromkeys(user_ids):
                member_id = int(uid)
                if member_id == ctx.author.id:
                    continue
                directory = ctx.guild or self.bot
                member = ctx.guild.get_member(member_id) if ctx.guild else self.bot.get_user(member_id)
                if member is None:
                    fetch = directory.fetch_member if ctx.guild else directory.fetch_user
                    try:
                        member = await asyncio.wait_for(fetch(member_id), timeout=3)
                    except (discord.HTTPException, TimeoutError):
                        continue
                recipients.append(member)

        elif role_ids and ctx.guild:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=3.0)
            except asyncio.TimeoutError:
                pass

            for rid in role_ids:
                role = ctx.guild.get_role(int(rid))
                if role:
                    recipients.extend([m for m in ctx.guild.members if role in m.roles])

        elif not role_ids and ctx.guild:
            name = recipient.removeprefix("@").strip()
            if not name or name.startswith("<"):
                return []
            matches = self._members_named(ctx.guild.members, name)
            if len(matches) <= 1 and not ctx.guild.chunked:
                query = name.split("#", 1)[0] or name
                try:
                    members = await asyncio.wait_for(ctx.guild.query_members(query=query, limit=100), timeout=3)
                except (discord.DiscordException, TimeoutError):
                    return []
                matches.update(self._members_named(members, name))
            if len(matches) > 1:
                return []
            if matches:
                recipients.extend(matches.values())
            elif not recipient.startswith("@"):
                try:
                    role = await commands.RoleConverter().convert(ctx, recipient)
                except commands.BadArgument:
                    return []
                recipients.extend(m for m in ctx.guild.members if role in m.roles)

        return list({m.id: m for m in recipients if m.id != ctx.author.id and not m.bot}.values())

    @staticmethod
    def _members_named(members, name):
        name = name.casefold()
        return {
            member.id: member for member in members
            if any(value and value.casefold() == name for value in
                   (member.name, member.display_name, member.global_name, str(member)))
        }

    async def send_log_message(self, sender, recipients, per_recipient_amount, token, total_amount, message=None, is_anon=False):
        try:
            guild = self.bot.get_guild(LOG_GUILD_ID)
            if not guild:
                return
            channel = guild.get_channel(LOG_CHANNEL_ID)
            if not channel:
                return

            embed = discord.Embed(
                title="🎭 Anonymous Tip Log" if is_anon else "💸 Tip Log",
                color=discord.Color.purple() if is_anon else discord.Color.blue(),
                timestamp=datetime.now(timezone.utc)
            )

            if is_anon:
                embed.add_field(name="Sender (Anon)", value=f"<@{sender.id}> (`{sender.id}`)", inline=True)
            else:
                embed.add_field(name="Sender", value=sender.mention, inline=True)

            embed.add_field(name="Recipients", value=str(len(recipients)), inline=True)
            embed.add_field(name="Per User", value=format_quantity(per_recipient_amount, token), inline=True)
            embed.add_field(name="Total Sent", value=format_quantity(total_amount, token), inline=True)

            if message:
                embed.add_field(name="Message", value=f"*{message[:200]}*", inline=False)

            await channel.send(embed=embed)
        except Exception as e:
            logger.error(f"[LOG] Failed to send log: {e}", exc_info=True)

    async def tip_dm_enabled(self, user_id):
        preferences = await asyncio.get_running_loop().run_in_executor(
            None,
            lambda: self.bot.db['notification_preferences'].find_one({'_id': str(user_id)})
        )
        return (preferences or {}).get('tip_dm', True)

    @commands.hybrid_command(name="tipdm", description="Enable or disable DMs when you receive tips or gifts")
    @app_commands.describe(mode="off: disable tip DMs; on: enable; status: show your preference")
    async def tipdm(self, ctx, mode: Literal['on', 'off', 'status'] = 'status'):
        """Global, persistent preference for regular and anonymous incoming tips."""
        try:
            if mode == 'status':
                enabled = await self.tip_dm_enabled(ctx.author.id)
            else:
                enabled = mode == 'on'
                await asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: self.bot.db['notification_preferences'].update_one(
                        {'_id': str(ctx.author.id)},
                        {'$set': {'tip_dm': enabled}},
                        upsert=True
                    )
                )
        except Exception:
            logger.exception("Failed to read or save tip DM preference")
            await ctx.send("❌ Could not read or save your preference. Please try again.", ephemeral=True)
            return

        state = 'enabled' if enabled else 'disabled'
        await ctx.send(
            f"Tip DMs are **{state}** for you across all servers (including anonymous tips and gifts). "
            "Channel notifications and your tips are unaffected. "
            "Use `tipdm off` to disable or `tipdm on` to enable.",
            ephemeral=True
        )

    async def send_dm_notification(self, recipient, sender, amount, token, usd_value, message=None, is_anon=False):
        try:
            if not await self.tip_dm_enabled(recipient.id):
                return
            embed = discord.Embed(
                title="🎭 You received an anonymous tip!" if is_anon else "💸 You received a tip!",
                color=discord.Color.purple() if is_anon else discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )

            if message:
                embed.add_field(
                    name="💬 Message",
                    value=f"*{message[:200]}*",
                    inline=False
                )

            amount_str = format_tip(amount, token, usd_value)
            embed.add_field(name="Amount", value=f"**{amount_str}**", inline=True)

            if not is_anon:
                embed.add_field(name="From", value=sender.mention, inline=True)
            else:
                embed.add_field(name="From", value="🎭 Anonymous", inline=True)

            embed.set_footer(text="DTEMPEST Tip System · Disable tip DMs with /tipdm off")

            await recipient.send(embed=embed)
        except discord.Forbidden:
            logger.debug(f"Cannot send DM to {recipient.id}")
        except Exception as e:
            logger.error(f"Error sending DM: {e}")

    @commands.hybrid_command(name="tip", description="Send tips to a user, role, or group")
    @app_commands.describe(
        recipient="User, role, or keyword (active/voice/random/online/boosters)",
        user2="Extra recipient — splits the same tip between them too (optional)",
        user3="Extra recipient 3 (optional)",
        user4="Extra recipient 4 (optional)",
        user5="Extra recipient 5 (optional)",
        amount="Token amount (10) or a dollar value ($5)",
        token="Token symbol",
        message="Personal message (optional)"
    )
    # Prefix parsing stops at the first keyword-only argument (the message).
    # The remaining member pickers are named slash options only.
    async def tip(self, ctx, recipient: str = None, amount: str = None,
                  token: str = None, *, message: str = None,
                  user2: discord.Member = None, user3: discord.Member = None,
                  user4: discord.Member = None, user5: discord.Member = None):
        await self._execute_tip(ctx, recipient, user2, user3, user4, user5, amount, token, message)

    @commands.hybrid_command(name='gift', description='Send tokens as a gift with a personal card')
    @commands.guild_only()
    @app_commands.describe(user='Who receives your gift', amount='Amount to send',
                           token='Token symbol', message='Personal message (up to 200 characters)')
    async def gift(self, ctx, user: discord.Member, amount: float, token: str, *, message: str = ''):
        if user.bot or user.id == ctx.author.id:
            await ctx.send('Choose another member to receive your gift. Bots cannot receive gifts.', ephemeral=True)
            return
        if not math.isfinite(amount) or not MIN_TIP_AMOUNT <= amount <= MAX_TIP_AMOUNT:
            await ctx.send(f'Amount must be between {MIN_TIP_AMOUNT:.8f} and {MAX_TIP_AMOUNT:,} tokens.', ephemeral=True)
            return
        token = token.strip().upper()
        info = next((item for item in self.tokens if item.get('symbol', '').upper() == token), None)
        if info is None or not re.fullmatch(r'[A-Z0-9]{1,12}', token):
            await ctx.send('This token is not supported. Use /supported to see available tokens.', ephemeral=True)
            return
        precision = int(info.get('precision', 8))
        try:
            value = Decimal(str(amount))
            if value != value.quantize(Decimal(1).scaleb(-precision)):
                raise ValueError('Too many decimal places')
        except (InvalidOperation, ValueError):
            await ctx.send(f'{token} supports up to {precision} decimal places.', ephemeral=True)
            return
        message = message.strip()
        if len(message) > 200:
            await ctx.send('Keep your personal message within 200 characters.', ephemeral=True)
            return
        await self._execute_tip(ctx, user.mention, amount=amount, token=token,
                                message=message, gift_user=user, gift_precision=precision)

    async def _execute_tip(self, ctx, recipient=None, user2=None, user3=None,
                           user4=None, user5=None, amount=None, token=None, message=None,
                           gift_user=None, gift_precision=8):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)

        if not recipient or amount is None or token is None:
            embed = discord.Embed(
                title="💸 Tip Command",
                description="Send tokens to users, roles, or active members.",
                color=0x5865F2
            )
            embed.add_field(
                name="📝 Usage",
                value="`/tip <recipient> <amount> <token> [message]`",
                inline=False
            )
            embed.add_field(
                name="💡 Examples",
                value=(
                    "• `/tip @user 10 WAX`\n"
                    "• `/tip @user $5 BAN` — Tip a dollar value at the current price\n"
                    "• `/tip @role 100 NOVO`\n"
                    "• `.tip active 5 NOVO` — Split 5 NOVO among active chatters\n"
                    "• `/tip voice 10 WAX` — Users in voice channels\n"
                    "• `/tip random 5 WAX` — 1 random member\n"
                    "• `/tip online 10 WAX` — All online members\n"
                    "• `/tip boosters 20 NOVO` — Server boosters\n"
                    "• `/tip @a 30 NOVO user2:@b user3:@c` — Split between exactly those users\n"
                    "• `/tipa @user 10 WAX` — Anonymous tip"
                ),
                inline=False
            )
            embed.add_field(
                name="ℹ️ Recipients",
                value=(
                    "• `@user` — Single user mention\n"
                    "• `@role` — All users with that role\n"
                    "• `active` — Users active in last hour\n"
                    "• `voice` — Users in voice channels\n"
                    "• `random` — 1 random server member\n"
                    "• `online` — All online members\n"
                    "• `boosters` — Server boosters"
                ),
                inline=False
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        amount, usd_quote = await self._resolve_amount(
            amount, token, lambda text: ctx.send(text, ephemeral=True))
        if amount is None:
            return

        if amount <= 0:
            await ctx.send("❌ **Error**: Amount must be positive.", ephemeral=True)
            return

        if amount > MAX_TIP_AMOUNT:
            await ctx.send(f"❌ **Error**: Maximum tip amount is {MAX_TIP_AMOUNT:,.0f}.", ephemeral=True)
            return

        token = token.upper()
        sender_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()

        recipients = [gift_user] if gift_user is not None else (await self._resolve_recipients(ctx, recipient) if recipient else [])

        # Extra explicit recipients (native Discord member pickers) — lets a
        # single /tip split between several specific people in one call,
        # e.g. /tip @a 30 NOVO user2:@b user3:@c, on top of the existing
        # role/keyword targeting above.
        seen_ids = {m.id for m in recipients}
        for m in (user2, user3, user4, user5):
            if m and m.id != ctx.author.id and not m.bot and m.id not in seen_ids:
                recipients.append(m)
                seen_ids.add(m.id)

        if not recipients:
            await ctx.send("❌ **Error**: No valid recipients found. Select the user from Discord's @mention menu or use their user ID.", ephemeral=True)
            return

        if usd_quote and not await self._confirm_usd_tip(ctx, amount, token, usd_quote, recipients):
            return

        total_recipients = len(recipients)
        per_recipient_amount = amount / total_recipients

        # FIX: Atomic deduction — only succeeds if balance >= amount
        deduct_result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
            {'user_id': sender_id, token: {'$gte': amount}},
            {'$inc': {token: -amount}},
            return_document=True
        ))

        if not deduct_result:
            sender_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': sender_id}))
            sender_balance = self._get_balance(sender_wallet, token)
            await ctx.send(
                f"❌ **Insufficient Balance**: You have `{format_quantity(sender_balance, token)}`",
                ephemeral=True
            )
            return

        usd_value = None
        usd_per_recipient = None
        try:
            # Dollar tips reuse the confirmed price so the receipt matches the preview
            price = usd_quote[1] if usd_quote else None
            token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
            if price is None and token_info:
                price = await get_token_price(token_info)
            if price and price > 0:
                usd_value = amount * price
                usd_per_recipient = per_recipient_amount * price
        except:
            pass

        bulk_ops = [
            UpdateOne(
                {'user_id': str(m.id)},
                {'$inc': {token: per_recipient_amount}},
                upsert=True
            )
            for m in recipients
        ]
        await loop.run_in_executor(None, lambda: self.bot.wallets_collection.bulk_write(bulk_ops, ordered=False))

        tip_tx_hash = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="tip", from_addr=sender_id, to_addr=",".join(str(m.id) for m in recipients[:20]),
            token_symbol=token, amount=amount,
            precision=gift_precision if gift_user is not None else TOKEN_PRECISIONS.get(token, 8),
            description=f"Gift: {message or 'A little gift to make your day!'}" if gift_user is not None else f"Tip {amount} {token} to {total_recipients} recipient(s)",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id,
            extra={"recipient_ids": [str(m.id) for m in recipients], "amount_per_recipient": per_recipient_amount,
                   **({"gift": True, "message": message} if gift_user is not None else {})},
        )

        amount_str = format_tip(amount, token, usd_value)

        if total_recipients == 1:
            msg_text = f"{ctx.author.mention} tipped **{amount_str}** to {recipients[0].mention}"
            if message:
                msg_text += f"\n💬 *{message[:200]}*"
        else:
            each_str = format_tip(per_recipient_amount, token, usd_per_recipient)

            if total_recipients <= MENTION_THRESHOLD:
                mentions_list = ", ".join([m.mention for m in recipients])
            else:
                preview = ", ".join([m.mention for m in recipients[:10]])
                remaining = total_recipients - 10
                mentions_list = f"{preview}, _...and **{remaining}** more_"

            msg_text = f"{ctx.author.mention} tipped **{amount_str}** to {mentions_list}. Each received **{each_str}**."
            if message:
                msg_text += f"\n💬 *{message[:200]}*"

        if gift_user is not None:
            dm_embed = await send_gift_card(ctx, gift_user, amount, token, gift_precision, message)
            try:
                if await self.tip_dm_enabled(gift_user.id):
                    dm_embed.set_footer(text='DCORE · Disable gift and tip DMs with /tipdm off')
                    await gift_user.send(embed=dm_embed, allowed_mentions=discord.AllowedMentions.none())
            except Exception:
                logger.warning('Gift delivered; recipient DM unavailable', exc_info=True)
        else:
            await ctx.send(msg_text)
            for user in recipients[:5]:
                await self.send_dm_notification(user, ctx.author, per_recipient_amount, token, usd_per_recipient, message, is_anon=False)

        await self.send_log_message(ctx.author, recipients, per_recipient_amount, token, amount, message, is_anon=False)

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "tip", {
                "sender_id": sender_id,
                "recipient_count": total_recipients,
                "amount": amount,
                "symbol": token,
                "tx_id": tip_tx_hash,
                "anonymous": False,
            })
        except Exception:
            pass

    async def _anon_reply(self, ctx, content=None, embed=None):
        """Reply only the sender can see, so a failed or malformed /tipa never
        outs them in the channel. Slash: ephemeral. Prefix: DM, falling back to
        a short-lived channel message if their DMs are closed."""
        if ctx.interaction:
            await ctx.send(content, embed=embed, ephemeral=True)
            return
        try:
            await ctx.author.send(content, embed=embed)
        except discord.HTTPException:
            await ctx.send(content, embed=embed, delete_after=10)

    @commands.hybrid_command(name="tipa", description="Send an anonymous tip to a user, role, or group", aliases=["tipanon"])
    @app_commands.describe(
        recipient="User, role, or keyword (active/voice/random/online/boosters)",
        user2="Extra recipient — splits the same tip between them too (optional)",
        user3="Extra recipient 3 (optional)",
        user4="Extra recipient 4 (optional)",
        user5="Extra recipient 5 (optional)",
        amount="Token amount (10) or a dollar value ($5)",
        token="Token symbol",
        message="Anonymous message (optional)"
    )
    async def tipa(self, ctx, recipient: str = None, amount: str = None,
                   token: str = None, *, message: str = None,
                   user2: discord.Member = None, user3: discord.Member = None,
                   user4: discord.Member = None, user5: discord.Member = None):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=True)
        else:
            # Prefix command: remove the sender's message right away so the
            # channel never shows who typed it.
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass

        if not recipient or amount is None or token is None:
            embed = discord.Embed(
                title="🎭 Anonymous Tip Command",
                description="Same as `/tip`, but nobody sees who sent it.",
                color=discord.Color.purple()
            )
            embed.add_field(
                name="📝 Usage",
                value="`/tipa <recipient> <amount> <token> [message]`",
                inline=False
            )
            embed.add_field(
                name="💡 Examples",
                value=(
                    "• `/tipa @user 10 WAX`\n"
                    "• `/tipa @user $5 BAN` — Tip a dollar value at the current price\n"
                    "• `/tipa @role 100 NOVO`\n"
                    "• `/tipa active 5 WAX` — Active chatters\n"
                    "• `/tipa voice 10 WAX` — Users in voice channels\n"
                    "• `/tipa random 5 WAX` — 1 random member\n"
                    "• `/tipa online 10 WAX` — All online members\n"
                    "• `/tipa boosters 20 NOVO` — Server boosters\n"
                    "• `/tipa @a 30 NOVO user2:@b user3:@c` — Split between exactly those users"
                ),
                inline=False
            )
            await self._anon_reply(ctx, embed=embed)
            return

        amount, usd_quote = await self._resolve_amount(
            amount, token, lambda text: self._anon_reply(ctx, text))
        if amount is None:
            return

        if amount <= 0:
            await self._anon_reply(ctx, "❌ **Error**: Amount must be positive.")
            return

        if amount > MAX_TIP_AMOUNT:
            await self._anon_reply(ctx, f"❌ **Error**: Maximum tip amount is {MAX_TIP_AMOUNT:,.0f}.")
            return

        token = token.upper()
        sender_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()

        recipients = await self._resolve_recipients(ctx, recipient)

        # Extra explicit recipients, same as /tip
        seen_ids = {m.id for m in recipients}
        for m in (user2, user3, user4, user5):
            if m and m.id != ctx.author.id and not m.bot and m.id not in seen_ids:
                recipients.append(m)
                seen_ids.add(m.id)

        if not recipients:
            await self._anon_reply(ctx, "❌ **Error**: No valid recipients found. Select the user from Discord's @mention menu or use their user ID.")
            return

        if usd_quote and not await self._confirm_usd_tip(ctx, amount, token, usd_quote, recipients, private=True):
            return

        total_recipients = len(recipients)
        per_recipient_amount = amount / total_recipients

        deduct_result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
            {'user_id': sender_id, token: {'$gte': amount}},
            {'$inc': {token: -amount}},
            return_document=True
        ))

        if not deduct_result:
            sender_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': sender_id}))
            sender_balance = self._get_balance(sender_wallet, token)
            await self._anon_reply(
                ctx, f"❌ **Insufficient Balance**: You have `{format_quantity(sender_balance, token)}`"
            )
            return

        bulk_ops = [
            UpdateOne(
                {'user_id': str(m.id)},
                {'$inc': {token: per_recipient_amount}},
                upsert=True
            )
            for m in recipients
        ]
        await loop.run_in_executor(None, lambda: self.bot.wallets_collection.bulk_write(bulk_ops, ordered=False))

        tipa_tx_hash = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="tipa", from_addr=sender_id, to_addr=",".join(str(m.id) for m in recipients[:20]),
            token_symbol=token, amount=amount,
            precision=TOKEN_PRECISIONS.get(token, 8),
            description=f"Anonymous tip {amount} {token} to {total_recipients} recipient(s)",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id,
            extra={"recipient_ids": [str(m.id) for m in recipients], "amount_per_recipient": per_recipient_amount},
        )

        usd_value = None
        usd_per_recipient = None
        try:
            price = usd_quote[1] if usd_quote else None
            token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
            if price is None and token_info:
                price = await get_token_price(token_info)
            if price and price > 0:
                usd_value = amount * price
                usd_per_recipient = per_recipient_amount * price
        except:
            pass

        amount_str = format_tip(amount, token, usd_value)

        # Same plain text format as /tip but with "Anonymous" instead of sender mention
        if total_recipients == 1:
            msg_text = f"<:anony:1500654909840822332> **Anonymous** tipped **{amount_str}** to {recipients[0].mention}"
        else:
            each_str = format_tip(per_recipient_amount, token, usd_per_recipient)
            if total_recipients <= MENTION_THRESHOLD:
                mentions_list = ", ".join([m.mention for m in recipients])
            else:
                preview = ", ".join([m.mention for m in recipients[:10]])
                remaining = total_recipients - 10
                mentions_list = f"{preview}, _...and **{remaining}** more_"

            msg_text = f"<:anony:1500654909840822332> **Anonymous** tipped **{amount_str}** to {mentions_list}. Each received **{each_str}**."
        if message:
            msg_text += f"\n💬 *{message[:200]}*"

        # Announce as a plain channel message, not as the interaction reply: a
        # slash reply would show "<user> used /tipa" above it.
        announced = True
        try:
            await ctx.channel.send(msg_text)
        except discord.HTTPException:
            announced = False

        if ctx.interaction:
            confirm = f"✅ Anonymous tip sent: **{amount_str}** to {total_recipients} recipient(s)."
            if not announced:
                confirm += "\n⚠️ I couldn't post in this channel, but the tip was delivered."
            await ctx.send(confirm, ephemeral=True)
        elif not announced:
            await self._anon_reply(ctx, "⚠️ Your anonymous tip was delivered, but I couldn't post in that channel.")

        for user in recipients[:5]:
            await self.send_dm_notification(user, ctx.author, per_recipient_amount, token, usd_per_recipient, message, is_anon=True)

        await self.send_log_message(ctx.author, recipients, per_recipient_amount, token, amount, message, is_anon=True)

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "tip", {
                "sender_id": sender_id,
                "recipient_count": total_recipients,
                "amount": amount,
                "symbol": token,
                "tx_id": tipa_tx_hash,
                "anonymous": True,
            })
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(TipSystem(bot))
