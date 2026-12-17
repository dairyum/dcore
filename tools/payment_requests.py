"""Private payment requests and atomic DCORE wallet settlement."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import re
from uuid import uuid4

import discord

from cogs.mine import DTEM_CHAIN_ID
from tools.nft_actions import NFTActionError, transaction


REFERENCE = re.compile(r"[a-f0-9]{32}\Z")


def normalize_request(amount, token, precision, concept, expires_in):
    try:
        quantity = Decimal(str(amount))
        unit = Decimal(1).scaleb(-precision)
        if not quantity.is_finite() or not 0 < quantity <= 1_000_000 or quantity != quantity.quantize(unit):
            raise ValueError
    except (InvalidOperation, ValueError, TypeError):
        raise NFTActionError(f"Enter a positive amount up to 1,000,000 with at most {precision} decimal places.") from None
    if not re.fullmatch(r"[A-Z0-9]{1,16}", token):
        raise NFTActionError("Choose a supported token.")
    concept = concept.strip()
    if not 1 <= len(concept) <= 200:
        raise NFTActionError("Enter a payment concept of 1–200 characters.")
    if not 1 <= expires_in <= 10080:
        raise NFTActionError("Expiration must be between 1 and 10,080 minutes.")
    return float(quantity), concept


def utc_now():
    return datetime.now(timezone.utc)


def request_state(row):
    if row["state"] == "pending" and row["expires_at"].replace(tzinfo=timezone.utc) <= utc_now():
        return "expired"
    return row["state"]


def card(row):
    expiry = int(row["expires_at"].replace(tzinfo=timezone.utc).timestamp())
    amount = format(Decimal(str(row["amount"])), "f")
    embed = discord.Embed(title="Payment request", color=0x00C2A8)
    embed.add_field(name="Requested by", value=f"<@{row['requester']}>")
    embed.add_field(name="Requested from", value=f"<@{row['payer']}>")
    embed.add_field(name="Amount", value=f"`{amount} {row['token']}`")
    embed.add_field(name="Concept", value=discord.utils.escape_markdown(row["concept"]), inline=False)
    embed.add_field(name="Status", value=request_state(row).capitalize())
    embed.add_field(name="Expires", value=f"<t:{expiry}:F> · <t:{expiry}:R>")
    if row.get("receipt"):
        embed.add_field(name="DCORE receipt", value=f"`{row['receipt']}`", inline=False)
    embed.set_footer(text=f"Request ID: {row['_id']}")
    return embed


class PaymentRequests:
    def __init__(self, bot):
        self.bot = bot
        self.rows = bot.db["payment_requests"]

    async def indexes(self):
        for field in ("requester", "payer"):
            await asyncio.to_thread(self.rows.create_index, [(field, 1), ("created_at", -1)])

    async def create(self, *, requester, payer, token, amount, precision, concept, expires_in, guild, channel):
        amount, concept = normalize_request(amount, token, precision, concept, expires_in)
        now = utc_now()
        row = {"_id": uuid4().hex, "requester": str(requester), "payer": str(payer), "token": token,
               "amount": amount, "precision": precision, "concept": concept, "guild_id": str(guild) if guild else None,
               "channel_id": str(channel) if channel else None, "state": "pending", "created_at": now,
               "expires_at": now + timedelta(minutes=expires_in)}
        await asyncio.to_thread(self.rows.insert_one, row)
        return row

    async def lookup(self, reference, actor):
        if not REFERENCE.fullmatch(reference):
            return None
        actor = str(actor)
        return await asyncio.to_thread(self.rows.find_one, {"_id": reference,
            "$or": [{"payer": actor}, {"requester": actor}]})

    async def recent(self, actor):
        actor = str(actor)
        return await asyncio.to_thread(lambda: list(self.rows.find(
            {"$or": [{"payer": actor}, {"requester": actor}]}).sort("created_at", -1).limit(10)))

    async def decide(self, reference, payer, approved):
        payer = str(payer)
        if not REFERENCE.fullmatch(reference):
            raise NFTActionError("Payment request not found.")

        def settle(session):
            actor_query = {"_id": reference, "payer": payer}
            row = self.rows.find_one(actor_query, session=session)
            if not row:
                raise NFTActionError("Payment request not found.")
            if request_state(row) != "pending":
                return row, False
            now = utc_now()
            query = {**actor_query, "state": "pending", "expires_at": {"$gt": now}}
            change = {"state": "paid" if approved else "declined", "decided_at": now}
            if approved:
                # Claim the request and both wallet movements in the same
                # transaction, including the durable history/receipt.
                change["receipt"] = hashlib.sha256(f"{DTEM_CHAIN_ID}:pay:request:{reference}".encode()).hexdigest()
            claimed = self.rows.update_one(query, {"$set": change}, session=session)
            if not claimed.modified_count:
                return row, False
            if approved:
                token, amount = row["token"], row["amount"]
                if not re.fullmatch(r"[A-Z0-9]{1,16}", token) or not 0 < amount <= 1_000_000:
                    raise NFTActionError("This request could not be paid because its amount or token is invalid.")
                wallets = self.bot.wallets_collection
                paid = wallets.update_one(
                    {"user_id": payer, token: {"$gte": amount}}, {"$inc": {token: -amount}}, session=session)
                if not paid.modified_count:
                    raise NFTActionError("Your wallet does not have enough balance to pay this request.")
                wallets.update_one({"user_id": row["requester"]}, {"$inc": {token: amount}}, upsert=True, session=session)
                self.bot.transactions_collection.insert_one({
                    "_id": change["receipt"], "tx_hash": change["receipt"], "chain_id": DTEM_CHAIN_ID,
                    "type": "pay", "status": "confirmed", "from": payer, "to": row["requester"], "user_id": payer,
                    "amount": amount, "token": token, "precision": row["precision"], "description": "Payment request",
                    "guild_id": row["guild_id"], "channel_id": row["channel_id"],
                    "timestamp": now.isoformat(), "timestamp_epoch": int(now.timestamp()), "payment_request": reference,
                }, session=session)
            return {**row, **change}, True

        return await transaction(self.bot.db, settle)

    async def send_status(self, send, row, actor):
        view = DecisionView(self, row, actor) if str(actor) == row["payer"] and request_state(row) == "pending" else None
        await send(embed=card(row), view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class DecisionView(discord.ui.View):
    def __init__(self, service, row, owner):
        super().__init__(timeout=180)
        self.service, self.reference, self.owner = service, row["_id"], owner

    async def interaction_check(self, interaction):
        if interaction.user.id == self.owner:
            return True
        await interaction.response.send_message("This request belongs to another payer.", ephemeral=True)
        return False

    async def finish(self, interaction, pay):
        await interaction.response.defer(ephemeral=True)
        try:
            row, changed = await self.service.decide(self.reference, interaction.user.id, pay)
        except NFTActionError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await interaction.edit_original_response(embed=card(row), view=None, allowed_mentions=discord.AllowedMentions.none())
        if changed:
            try:
                requester = await interaction.client.fetch_user(int(row["requester"]))
                await requester.send(embed=card(row), allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Confirm payment", style=discord.ButtonStyle.success)
    async def pay(self, interaction, _button):
        await self.finish(interaction, True)

    @discord.ui.button(label="Decline request", style=discord.ButtonStyle.secondary)
    async def decline(self, interaction, _button):
        await self.finish(interaction, False)


class ReviewRequest(discord.ui.DynamicItem[discord.ui.Button], template=r"payment:review:(?P<id>[a-f0-9]{32})"):
    def __init__(self, identifier):
        super().__init__(discord.ui.Button(label="Review payment request", style=discord.ButtonStyle.primary,
                                           custom_id=f"payment:review:{identifier}"))
        self.identifier = identifier

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = interaction.client.get_cog("PaySystem").requests
        row = await service.lookup(self.identifier, interaction.user.id)
        if not row:
            await interaction.followup.send("Payment request not found.", ephemeral=True)
            return
        await service.send_status(interaction.followup.send, row, interaction.user.id)
