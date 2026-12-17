"""NOVO event funds and commitments, updated in the same transactions as payouts."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from math import isfinite
import re

from bson.decimal128 import Decimal128

from tools.nft_actions import NFTActionError


NOVO = "NOVO"
REFERENCE = re.compile(r"[a-f0-9]{32}\Z")


def amount_decimal(value):
    return value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))


def prize_amount(bot, value):
    token = next((row for row in bot.tokens if row.get("symbol") == NOVO), None)
    if not token:
        raise NFTActionError("NOVO is not configured on DCORE.")
    try:
        amount = amount_decimal(value)
        if not amount.is_finite() or not 0 < amount <= 1_000_000:
            raise ValueError
        precision = min(int(token.get("precision", 8)), max(0, 14 - amount.adjusted()))
        if amount != amount.quantize(Decimal(1).scaleb(-precision)):
            raise ValueError
        return amount
    except (InvalidOperation, TypeError, ValueError):
        raise NFTActionError("Enter a positive NOVO amount up to 1,000,000 within its supported precision.") from None


def organizer_access(row, member):
    return bool(member.guild_permissions.manage_guild or str(member.id) == row["owner"]
                or (row.get("organizer_role") and member.get_role(int(row["organizer_role"]))))


def move_wallet(wallets, user, change, session):
    move_wallet_balance(wallets, {"user_id": str(user)}, change, session)


def move_wallet_balance(wallets, query, change, session):
    wallet = wallets.find_one(query, {NOVO: 1, "balances.NOVO": 1, "balances.NOVO_wax": 1}, session=session)
    if not wallet:
        raise NFTActionError("A DCORE wallet with enough NOVO is required.")
    legacy = wallet.get("balances") or {}
    try:
        before = amount_decimal(wallet.get(NOVO, legacy.get(NOVO, legacy.get("NOVO_wax", 0))) or 0)
        if not before.is_finite() or not change.is_finite() or before + change < 0:
            raise ValueError
    except (AttributeError, InvalidOperation, TypeError, ValueError):
        raise NFTActionError("A DCORE wallet with enough NOVO is required.") from None
    value = float(before + change)
    # A legacy BSON double can lose a small transfer at large balances.
    if not isfinite(value) or abs((amount_decimal(value) - before) - change) > abs(change) * Decimal("1e-9"):
        raise NFTActionError("This amount cannot be represented in the wallet at its current balance.")
    result = wallets.update_one({"_id": wallet["_id"]}, {"$set": {NOVO: value}}, session=session)
    if not result.modified_count:
        raise NFTActionError("The wallet did not change. Try again.")


async def private_interaction(ctx, command):
    if not ctx.interaction:
        await ctx.send(f"Use /{command} in Discord to open these controls privately.")
        return False
    await ctx.defer(ephemeral=True)
    return True


def reserve_budget(db, budget_id, guild_id, member, event, reference, amount, session):
    if not REFERENCE.fullmatch(budget_id):
        raise NFTActionError("Enter a budget ID from /budget list.")
    budgets = db["event_budgets"]
    key = {"_id": budget_id, "guild_id": str(guild_id), "status": "open"}
    row = budgets.find_one(key, session=session)
    if not row or not organizer_access(row, member):
        raise NFTActionError("This NOVO budget is unavailable to you in this server.")
    value = Decimal128(amount)
    result = budgets.update_one({**key, "available": {"$gte": value}},
        {"$inc": {"available": Decimal128(-amount), "committed": value}}, session=session)
    if not result.modified_count:
        raise NFTActionError("The budget does not have enough available NOVO.")
    db["event_budget_commitments"].insert_one({
        "_id": f"{event}:{reference}", "budget_id": budget_id, "event": event, "reference": reference,
        "organizer": str(member.id), "remaining": value, "spent": Decimal128("0"), "status": "open",
        "created": datetime.now(timezone.utc),
    }, session=session)


def settle_budget(db, budget_id, event, reference, spent, session, *, close=False):
    spent = amount_decimal(spent)
    commitments = db["event_budget_commitments"]
    key = {"_id": f"{event}:{reference}", "budget_id": budget_id, "status": "open"}
    row = commitments.find_one(key, session=session)
    if not row:
        raise NFTActionError("This event's budget commitment could not be verified.")
    remaining = amount_decimal(row["remaining"])
    if not 0 <= spent <= remaining:
        raise NFTActionError("The payout exceeds the event's remaining budget.")
    returned = remaining - spent if close else Decimal(0)
    result = db["event_budgets"].update_one(
        {"_id": budget_id, "status": "open", "committed": {"$gte": Decimal128(spent + returned)}},
        {"$inc": {"committed": Decimal128(-(spent + returned)), "available": Decimal128(returned),
                  "spent": Decimal128(spent)}}, session=session)
    if not result.matched_count:
        raise NFTActionError("The NOVO budget could not be reconciled.")
    commitments.update_one(key, {"$inc": {"spent": Decimal128(spent)}, "$set": {
        "remaining": Decimal128(remaining - spent - returned),
        "status": "settled" if close else "open",
    }}, session=session)
