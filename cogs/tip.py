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
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price
from cogs.mine import create_onchain_tx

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

    async def _resolve_recipients(self, ctx, recipient: str):
        """Resolve recipient string to list of Members. Supports @user, @role, 'active', 'voice', 'random', 'online', 'boosters'."""
        recipients = []
        r = recipient.lower()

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

        user_ids = re.findall(r'<@!?(\d+)>', recipient)
        role_ids = re.findall(r'<@&(\d+)>', recipient)

        if user_ids:
            for uid in user_ids:
                member = ctx.guild.get_member(int(uid))
                if not member:
                    try:
                        member = await ctx.guild.fetch_member(int(uid))
                    except:
                        pass
                if member:
                    recipients.append(member)

        elif role_ids:
            try:
                await asyncio.wait_for(ctx.guild.chunk(), timeout=3.0)
            except asyncio.TimeoutError:
                pass

            for rid in role_ids:
                role = ctx.guild.get_role(int(rid))
                if role:
                    recipients.extend([m for m in ctx.guild.members if role in m.roles])

        if not recipients:
            try:
                member = await commands.MemberConverter().convert(ctx, recipient)
                recipients.append(member)
            except:
                try:
                    role = await commands.RoleConverter().convert(ctx, recipient)
                    recipients.extend([m for m in ctx.guild.members if role in m.roles])
                except:
                    pass

        return list(set([m for m in recipients if m.id != ctx.author.id]))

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

    async def send_dm_notification(self, recipient, sender, amount, token, usd_value, message=None, is_anon=False):
        try:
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

            embed.set_footer(text="DTEMPEST Tip System")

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
        amount="Amount to tip",
        token="Token symbol",
        message="Personal message (optional)"
    )
    async def tip(self, ctx, recipient: str = None,
                  user2: discord.Member = None, user3: discord.Member = None,
                  user4: discord.Member = None, user5: discord.Member = None,
                  amount: float = None, token: str = None,
                  message: str = None):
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
                    "• `/tip @role 100 DTEM`\n"
                    "• `/tip active 5 WAX` — Active chatters\n"
                    "• `/tip voice 10 WAX` — Users in voice channels\n"
                    "• `/tip random 5 WAX` — 1 random member\n"
                    "• `/tip online 10 WAX` — All online members\n"
                    "• `/tip boosters 20 DTEM` — Server boosters\n"
                    "• `/tip @a 30 DTEM user2:@b user3:@c` — Split between exactly those users\n"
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

        if amount <= 0:
            await ctx.send("❌ **Error**: Amount must be positive.", ephemeral=True)
            return

        if amount > MAX_TIP_AMOUNT:
            await ctx.send(f"❌ **Error**: Maximum tip amount is {MAX_TIP_AMOUNT:,.0f}.", ephemeral=True)
            return

        token = token.upper()
        sender_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()

        recipients = await self._resolve_recipients(ctx, recipient) if recipient else []

        # Extra explicit recipients (native Discord member pickers) — lets a
        # single /tip split between several specific people in one call,
        # e.g. /tip @a 30 DTEM user2:@b user3:@c, on top of the existing
        # role/keyword targeting above.
        seen_ids = {m.id for m in recipients}
        for m in (user2, user3, user4, user5):
            if m and m.id != ctx.author.id and not m.bot and m.id not in seen_ids:
                recipients.append(m)
                seen_ids.add(m.id)

        if not recipients:
            await ctx.send("❌ **Error**: No valid recipients found.", ephemeral=True)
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
            token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
            if token_info:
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
            precision=TOKEN_PRECISIONS.get(token, 8),
            description=f"Tip {amount} {token} to {total_recipients} recipient(s)",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id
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

        msg_text += f"\n🔗 [Explorer](https://bot.dtempest.site/explore/tx/{tip_tx_hash})"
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

    @commands.hybrid_command(name="tipa", description="Send an anonymous tip to a user or role", aliases=["tipanon"])
    @app_commands.describe(
        recipient="User, role, or 'active'",
        amount="Amount to tip",
        token="Token symbol",
        message="Anonymous message (optional)"
    )
    async def tipa(self, ctx, recipient: str, amount: float, token: str, message: str = None):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=True)

        if amount <= 0:
            await ctx.send("❌ **Error**: Amount must be positive.", ephemeral=True)
            return

        if amount > MAX_TIP_AMOUNT:
            await ctx.send(f"❌ **Error**: Maximum tip amount is {MAX_TIP_AMOUNT:,.0f}.", ephemeral=True)
            return

        token = token.upper()
        sender_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()

        recipients = await self._resolve_recipients(ctx, recipient)

        if not recipients:
            await ctx.send("❌ **Error**: No valid recipients found.", ephemeral=True)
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
            await ctx.send(
                f"❌ **Insufficient Balance**: You have `{format_quantity(sender_balance, token)}`",
                ephemeral=True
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
            channel_id=ctx.channel.id
        )

        usd_value = None
        usd_per_recipient = None
        try:
            token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
            if token_info:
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

        msg_text = f"<:anony:1500654909840822332> **Anonymous** tipped **{amount_str}** to {mentions_list}. Each received **{each_str}**."
        if message:
            msg_text += f"\n💬 *{message[:200]}*"

        msg_text += f"\n🔗 [Explorer](https://bot.dtempest.site/explore/tx/{tipa_tx_hash})"
        await ctx.send(msg_text)

        # Delete the user's /tipa command message for maximum anonymity
        try:
            if ctx.message:
                await ctx.message.delete()
        except:
            pass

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
