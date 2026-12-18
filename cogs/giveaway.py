import asyncio
import logging
import random
import math
import re
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.mine import create_onchain_tx
from price import get_token_price
from tools.giveaway_rules import validate_rules, rules_text, check_rules
from tools.nft_actions import NFTActionError, transaction
from pymongo.errors import AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class Giveaway(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.records = bot.db["token_giveaways"]

    async def cog_load(self):
        self.bot.add_dynamic_items(GiveawayAction)
        self.reconcile.add_exception_type(AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError)
        self.reconcile.start()

    async def cog_unload(self):
        self.reconcile.cancel()
        self.bot.remove_dynamic_items(GiveawayAction)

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
        embed.add_field(name="Participation requirements", value=rules_text(g.get('requirements') or {}), inline=False)
        if g.get('verification_pending'):
            embed.add_field(name='Verification pending', value='The draw is waiting for membership or WAX data. Funded prizes remain reserved.', inline=False)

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
            embed.add_field(name="Winners", value="No eligible winners this time.", inline=False)

        if price:
            embed.set_footer(text=f"{token} @ {self._fmt_usd(price)}")

        return embed

    @commands.hybrid_command(
        name="giveaway",
        description="🎉 Start a token giveaway with participants, timer and automatic draw"
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        token="Token symbol to give away (e.g., NOVO, WAX, SHIT)",
        amount="Total amount to distribute",
        winners="Number of winners (default 1)",
        duration="Duration in minutes (default 10, max 1440)",
        required_role="Optional role required at entry and before awarding",
        min_days="Minimum number of days in this server",
        holder_collection="Optional WAX collection required in the verified external wallet",
        min_nfts="Minimum NFTs from that collection"
    )
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def giveaway(self, ctx: commands.Context, token: str, amount: float, winners: int = 1, duration: int = 10,
                       required_role: discord.Role = None, min_days: int = 0, holder_collection: str = None, min_nfts: int = 1):
        await ctx.defer(ephemeral=True)
        token = token.upper()
        try:
            requirements = await self.validate_draft(token, amount, winners, duration, required_role,
                                                     min_days, holder_collection, min_nfts)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        balance = await self.get_user_balance(str(ctx.author.id), token)
        if balance < amount:
            await ctx.send(
                f"You don't have enough {token} balance ({self.format_quantity(balance, token)} available) to start this giveaway.",
                ephemeral=True,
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
        confirm_embed.add_field(name='Participation requirements', value=rules_text(requirements), inline=False)

        confirm_view = discord.ui.View(timeout=30)
        confirm_button = discord.ui.Button(label="Confirm", style=discord.ButtonStyle.success, emoji="✅")
        cancel_button = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger, emoji="❌")
        confirm_view.add_item(confirm_button)
        confirm_view.add_item(cancel_button)

        await ctx.send(embed=confirm_embed, view=confirm_view, ephemeral=True)

        started = False
        giveaway_id = uuid4().hex

        async def confirm_callback(interaction):
            nonlocal started
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your giveaway!", ephemeral=True)
                return
            if started:
                await interaction.response.send_message("This giveaway was already confirmed.", ephemeral=True)
                return
            started = True
            await interaction.response.edit_message(content="🎉 Starting the giveaway...", view=None, embed=None)
            await self.start_giveaway(ctx, token, amount, winners, duration, giveaway_id, requirements)

        async def cancel_callback(interaction):
            nonlocal started
            if interaction.user != ctx.author:
                await interaction.response.send_message("Not your giveaway!", ephemeral=True)
                return
            started = True
            await interaction.response.edit_message(content="❌ Giveaway cancelled.", view=None, embed=None)

        confirm_button.callback = confirm_callback
        cancel_button.callback = cancel_callback

    async def validate_draft(self, token, amount, winners, duration, required_role=None,
                             min_days=0, holder_collection=None, min_nfts=1):
        token_info = self.get_token_info(token)
        if not token_info or not re.fullmatch(r"[A-Z0-9]{1,12}", token):
            raise NFTActionError("Unsupported giveaway token.")
        precision = int(token_info.get("precision", 8))
        if (not math.isfinite(amount) or not 0 < amount <= 1_000_000
                or Decimal(str(amount)) != Decimal(str(amount)).quantize(Decimal(1).scaleb(-precision))):
            raise NFTActionError("Use a positive amount up to 1,000,000 within the token's decimal precision.")
        if not 1 <= winners <= 50:
            raise NFTActionError("Winners must be between 1 and 50.")
        if Decimal(str(amount)) * (10 ** precision) < winners:
            raise NFTActionError("The pool must contain at least one smallest token unit per winner.")
        if not 1 <= duration <= 1440:
            raise NFTActionError("Duration must be between 1 and 1440 minutes (24h).")
        return await validate_rules(self.bot, required_role, min_days, holder_collection, min_nfts)

    @staticmethod
    def _display(row):
        return {**row, "joined": row.get("joined", []), "ended": row["state"] == "completed",
                "start": datetime.fromisoformat(row["start"]),
                "end": datetime.fromisoformat(row["end"])}

    async def start_giveaway(self, ctx, token, amount, winners, duration, giveaway_id=None, requirements=None):
        giveaway_id = giveaway_id or uuid4().hex
        if requirements:
            try:
                await transaction(self.bot.db, lambda session: self.records.find_one({'_id': giveaway_id}, session=session))
            except NFTActionError as exc:
                await ctx.send(str(exc), ephemeral=True)
                return
        organizer = str(ctx.author.id)
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": organizer}, {"_id": 1})
        if not wallet:
            await ctx.send("Create a wallet before starting a giveaway.", ephemeral=True)
            return
        now = datetime.now(timezone.utc)
        await asyncio.to_thread(self.records.update_one, {"_id": giveaway_id}, {"$setOnInsert": {
            "organizer": organizer, "wallet_id": wallet["_id"], "channel_id": ctx.channel.id,
            "guild_id": ctx.guild.id, "token": token, "total_amount": amount, "winners_count": winners,
            "precision": self.get_token_info(token).get("precision", 8),
            "start": now.isoformat(), "end": (now + timedelta(minutes=duration)).isoformat(),
            "duration_secs": duration * 60, "joined": [], "entrants": {}, "state": "funding", "entry_version": 0,
            "requirements": requirements or {},
        }}, upsert=True)
        await self._fund(giveaway_id)
        row = await asyncio.to_thread(self.records.find_one, {"_id": giveaway_id})
        if row["state"] == "rejected":
            await ctx.send("Insufficient balance. The giveaway was not funded.", ephemeral=True)
            return
        try:
            await self._publish(row)
        except discord.HTTPException:
            logger.exception("Giveaway %s will be published or refunded by recovery", giveaway_id)

    async def _fund(self, giveaway_id):
        row = await asyncio.to_thread(self.records.find_one, {"_id": giveaway_id, "state": "funding"})
        if not row:
            return
        token, amount = row["token"], row["total_amount"]
        marker = f"_giveaway_funding.{giveaway_id}"
        balance = {"$ifNull": ["$" + token, 0]}
        decision = {"$gte": [balance, amount]}
        await asyncio.to_thread(self.bot.wallets_collection.update_one,
            {"_id": row["wallet_id"], marker: {"$exists": False}},
            [{"$set": {token: {"$cond": [decision, {"$subtract": [balance, amount]}, balance]}, marker: decision}}])
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"_id": row["wallet_id"]}, {marker: 1})
        if not wallet or giveaway_id not in wallet.get("_giveaway_funding", {}):
            raise RuntimeError("Giveaway funding wallet is missing")
        funded = wallet["_giveaway_funding"][giveaway_id]
        if funded:
            await self._receipt(row, "fund", row["organizer"], "GIVEAWAY_POOL", amount)
        await asyncio.to_thread(self.records.update_one, {"_id": giveaway_id, "state": "funding"},
                                {"$set": {"state": "open" if funded else "rejected"}})

    async def _receipt(self, row, operation, sender, receiver, amount):
        await create_onchain_tx(asyncio.get_running_loop(), self.bot.transactions_collection,
            tx_type="giveaway", from_addr=sender, to_addr=receiver, token_symbol=row["token"], amount=amount,
            precision=row["precision"], guild_id=row["guild_id"], channel_id=row["channel_id"],
            description=f"Giveaway {operation}", operation_id=f"{row['_id']}:{operation}")

    async def _publish(self, row):
        if row.get("message_id") or row["state"] != "open":
            return
        channel = self.bot.get_channel(row["channel_id"])
        if not channel:
            await self._begin_settlement(row, refund=True)
            return
        if datetime.fromisoformat(row["end"]) <= datetime.now(timezone.utc):
            await self._begin_settlement(row, refund=True)
            return
        now = datetime.now(timezone.utc).isoformat()
        lease = await asyncio.to_thread(self.records.update_one,
            {"_id": row["_id"], "state": "open", "message_id": {"$exists": False},
             "$or": [{"publish_until": {"$exists": False}}, {"publish_until": {"$lt": now}}]},
            {"$set": {"publish_until": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()}})
        if not lease.modified_count:
            return
        try:
            message = await channel.send(embed=await self.build_embed(self._display(row)),
                                         view=giveaway_view(row["_id"]))
        except (discord.Forbidden, discord.NotFound):
            await self._begin_settlement(row, refund=True)
            return
        await asyncio.to_thread(self.records.update_one,
            {"_id": row["_id"], "state": "open", "message_id": {"$exists": False}},
            {"$set": {"message_id": message.id}})

    async def _begin_settlement(self, row, *, refund=False):
        entrants = row.get("joined", [])
        eligible, excluded = list(entrants), []
        if row.get('requirements') and not refund:
            eligible = []
            try:
                for uid in entrants:
                    passed, reason = await check_rules(self.bot, row['guild_id'], uid, row['requirements'])
                    if passed:
                        eligible.append(uid)
                    else:
                        excluded.append({'user': uid, 'reason': reason})
            except NFTActionError:
                await asyncio.to_thread(self.records.update_one, {'_id': row['_id'], 'state': 'open'}, {'$set': {'verification_pending': True}})
                return 0
        winners = random.SystemRandom().sample(eligible, min(len(eligible), row["winners_count"])) if not refund else []
        unit = Decimal(1).scaleb(-row["precision"])
        each = (Decimal(str(row["total_amount"])) / row["winners_count"]).quantize(unit, rounding=ROUND_DOWN) if winners else Decimal(0)
        remainder = Decimal(str(row["total_amount"])) - each * len(winners)
        payouts = [{"user": uid, "wallet_id": row["entrants"][uid], "amount": float(each), "operation": uid}
                   for uid in winners if each > 0]
        if remainder > 0:
            payouts.append({"user": row["organizer"], "wallet_id": row["wallet_id"],
                            "amount": float(remainder), "operation": "refund"})
        # Entry changes and closure must race on the same document.
        result = await asyncio.to_thread(self.records.update_one,
            {"_id": row["_id"], "state": "open", "joined": entrants, "entry_version": row.get("entry_version", 0)},
            {"$set": {"state": "settling", "payouts": payouts, "winners": winners,
                      "prize_each": float(each), "remainder": float(remainder), 'excluded': excluded,
                      'verification_pending': False}})
        return result.modified_count

    async def _settle_with_requirements(self, row):
        fresh = await asyncio.to_thread(self.records.find_one, {'_id': row['_id']})
        checks = {}
        try:
            for payout in fresh['payouts']:
                if payout['operation'] != 'refund' and payout['operation'] not in fresh.get('settled_payouts', {}):
                    checks[payout['operation']] = await check_rules(self.bot, fresh['guild_id'], payout['user'], fresh['requirements'])
        except NFTActionError:
            await asyncio.to_thread(self.records.update_one, {'_id': row['_id']}, {'$set': {'verification_pending': True}})
            return

        def pay(session):
            current = self.records.find_one({'_id': row['_id'], 'state': 'settling'}, session=session)
            if not current:
                return None
            settled = current.get('settled_payouts', {})
            for payout in current['payouts']:
                operation = payout['operation']
                if operation in settled:
                    continue
                passed, reason = checks.get(operation, (True, 'Organizer refund'))
                receiver = payout['user'] if passed else current['organizer']
                wallet_id = payout['wallet_id'] if passed else current['wallet_id']
                updated = self.bot.wallets_collection.update_one({'_id': wallet_id},
                    {'$inc': {current['token']: payout['amount']}}, session=session)
                if not updated.matched_count:
                    raise NFTActionError('A giveaway wallet could not be found for settlement.')
                settled[operation] = {**payout, 'receiver': receiver, 'eligible': passed, 'reason': reason}
            self.records.update_one({'_id': row['_id']}, {'$set': {'settled_payouts': settled, 'verification_pending': False}}, session=session)
            return settled
        settled = await transaction(self.bot.db, pay)
        if settled is None:
            return
        for operation, payout in settled.items():
            await self._receipt(row, operation, 'GIVEAWAY_POOL', payout['receiver'], payout['amount'])
        paid_winners = [payout['user'] for op, payout in settled.items() if op != 'refund' and payout['eligible']]
        returned = sum(Decimal(str(payout['amount'])) for op, payout in settled.items() if op == 'refund' or not payout['eligible'])
        await asyncio.to_thread(self.records.update_one, {'_id': row['_id'], 'state': 'settling'},
            {'$set': {'state': 'completed', 'winners': paid_winners, 'remainder': float(returned)}})

    async def _settle(self, row):
        if row.get('requirements'):
            return await self._settle_with_requirements(row)
        for payout in row["payouts"]:
            marker = f"_giveaway_paid.{row['_id']}_{payout['operation']}"
            token = row["token"]
            result = await asyncio.to_thread(self.bot.wallets_collection.update_one,
                {"_id": payout["wallet_id"]}, [{"$set": {
                    token: {"$cond": [{"$eq": ["$" + marker, True]}, {"$ifNull": ["$" + token, 0]},
                                     {"$add": [{"$ifNull": ["$" + token, 0]}, payout["amount"]]}]},
                    marker: True,
                }}])
            if not result.matched_count:
                raise RuntimeError("Giveaway recipient wallet is missing")
            await self._receipt(row, payout["operation"], "GIVEAWAY_POOL", payout["user"], payout["amount"])
        await asyncio.to_thread(self.records.update_one, {"_id": row["_id"], "state": "settling"},
                                {"$set": {"state": "completed"}})

    @tasks.loop(seconds=20)
    async def reconcile(self):
        if not self.bot.is_ready():
            return
        rows = await asyncio.to_thread(lambda: list(self.records.find(
            {"state": {"$in": ["funding", "open", "settling"]}}).sort("next_check", 1).limit(100)))
        for row in rows:
            try:
                await asyncio.to_thread(self.records.update_one, {"_id": row["_id"]},
                    {"$set": {"next_check": datetime.now(timezone.utc).isoformat()}})
                if row["state"] == "funding":
                    await self._fund(row["_id"])
                elif row["state"] == "settling":
                    await self._settle(row)
                elif datetime.fromisoformat(row["end"]) <= datetime.now(timezone.utc):
                    changed = await self._begin_settlement(row, refund=not row.get("message_id"))
                    if not changed and row.get('requirements'):
                        current = await asyncio.to_thread(self.records.find_one, {'_id': row['_id']})
                        await self._refresh_message(current)
                elif not row.get("message_id"):
                    await self._publish(row)
                else:
                    await self._refresh_message(row)
            except Exception:
                logger.exception("Could not recover giveaway %s", row["_id"])
        completed = await asyncio.to_thread(lambda: list(self.records.find(
            {"state": "completed", "announced": {"$ne": True}}).limit(25)))
        for row in completed:
            try:
                await self._refresh_message(row)
                await asyncio.to_thread(self.records.update_one, {"_id": row["_id"]}, {"$set": {"announced": True}})
            except discord.HTTPException:
                logger.warning("Could not refresh completed giveaway %s", row["_id"])

    async def _refresh_message(self, row):
        if not row.get("message_id"):
            return
        channel = self.bot.get_partial_messageable(row["channel_id"])
        message = channel.get_partial_message(row["message_id"])
        g = self._display(row)
        embed = await self.build_end_embed(g, row["winners"], row["prize_each"], row["joined"]) if g["ended"] else await self.build_embed(g)
        if g["ended"] and row["remainder"]:
            embed.add_field(name="Returned to organizer", value=self.format_quantity(row["remainder"], row["token"]))
        try:
            await message.edit(embed=embed, view=None if g["ended"] else giveaway_view(row["_id"]))
        except (discord.Forbidden, discord.NotFound):
            pass

    async def action(self, interaction, giveaway_id, action):
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await asyncio.to_thread(self.records.find_one, {"_id": giveaway_id, "state": "open"})
        if not row or datetime.fromisoformat(row["end"]) <= datetime.now(timezone.utc):
            await interaction.followup.send("This giveaway is closed.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        if action == "end":
            if uid != row["organizer"] and not interaction.user.guild_permissions.administrator:
                await interaction.followup.send("Only the organizer or an administrator can end it.", ephemeral=True)
                return
            # Persist an early close. The worker draws from the latest entries.
            await asyncio.to_thread(self.records.update_one, {"_id": giveaway_id, "state": "open"},
                                    {"$set": {"end": datetime.now(timezone.utc).isoformat()}})
            await interaction.followup.send("The giveaway is closing. Rewards will be processed shortly.", ephemeral=True)
            return
        if interaction.user.bot:
            await interaction.followup.send("Bots cannot enter.", ephemeral=True)
            return
        if uid not in row.get('joined', []) and row.get('requirements'):
            try:
                passed, reason = await check_rules(self.bot, row['guild_id'], uid, row['requirements'])
            except NFTActionError as exc:
                await interaction.followup.send(str(exc) + ' Your entry was not added; try again shortly.', ephemeral=True)
                return
            if not passed:
                await interaction.followup.send(reason, ephemeral=True)
                return
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": uid}, {"_id": 1})
        if not wallet:
            await interaction.followup.send("Create your DCORE wallet before joining.", ephemeral=True)
            return
        result = await asyncio.to_thread(self.records.update_one,
            {"_id": giveaway_id, "state": "open", "end": {"$gt": datetime.now(timezone.utc).isoformat()}},
            [{"$set": {
                "joined": {"$cond": [{"$in": [uid, "$joined"]}, {"$setDifference": ["$joined", [uid]]},
                                     {"$setUnion": ["$joined", [uid]]}]},
                f"entrants.{uid}": {"$literal": wallet["_id"]},
                "entry_version": {"$add": [{"$ifNull": ["$entry_version", 0]}, 1]},
            }}])
        await interaction.followup.send("Your entry was toggled." if result.modified_count else "This giveaway is closed.", ephemeral=True)


class GiveawayAction(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"giveaway:(?P<ref>[a-f0-9]{32}):(?P<action>join|end)"):
    def __init__(self, reference, action):
        self.reference, self.action = reference, action
        super().__init__(discord.ui.Button(label="Join / Leave" if action == "join" else "End now",
            custom_id=f"giveaway:{reference}:{action}",
            style=discord.ButtonStyle.success if action == "join" else discord.ButtonStyle.secondary))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["ref"], match["action"])

    async def callback(self, interaction):
        cog = interaction.client.get_cog("Giveaway")
        if cog:
            await cog.action(interaction, self.reference, self.action)


def giveaway_view(reference):
    view = discord.ui.View(timeout=None)
    view.add_item(GiveawayAction(reference, "join"))
    view.add_item(GiveawayAction(reference, "end"))
    return view


async def setup(bot):
    await bot.add_cog(Giveaway(bot))
