"""NOVO-backed bounty and fundraising commitments with atomic wallet settlement."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from tools.community_budget import move_wallet, prize_amount
from tools.nft_actions import NFTActionError


def create(db, bot, kind, guild, owner, title, raw, session):
    amount = prize_amount(bot, raw)
    reference = uuid4().hex
    row = {"_id": reference, "guild_id": guild, "owner": owner, "title": title,
           "kind": kind, "state": "open", "target": str(amount), "created": datetime.now(timezone.utc),
           "reserved": "0", "contributions": {}}
    if kind == "bounty":
        move_wallet(db["wallets"], owner, -amount, session)
        row["reserved"] = str(amount)
    db["web3_funds"].insert_one(row, session=session)
    return row


def get_open(db, guild, reference, kind, session):
    row = db["web3_funds"].find_one({"_id": reference, "guild_id": guild, "kind": kind, "state": "open"}, session=session)
    if not row:
        raise NFTActionError("No matching open record in this server.")
    return row


def submit(db, guild, reference, member, work, session):
    row = get_open(db, guild, reference, "bounty", session)
    if member == row["owner"]:
        raise NFTActionError("You cannot submit work for your own bounty.")
    if member not in row.get("submissions", {}) and len(row.get("submissions", {})) >= 50:
        raise NFTActionError("The submission limit has been reached.")
    db["web3_funds"].update_one({"_id": reference, "state": "open"},
        {"$set": {f"submissions.{member}": {"work": work, "at": datetime.now(timezone.utc)}}}, session=session)


def withdrawal(db, guild, reference, member, session):
    row = get_open(db, guild, reference, "bounty", session)
    if member not in row.get("submissions", {}):
        raise NFTActionError("You have no active submission.")
    submissions = dict(row["submissions"])
    del submissions[member]
    db["web3_funds"].update_one({"_id": reference, "state": "open"},
                                {"$set": {"submissions": submissions}}, session=session)


def reject(db, guild, reference, owner, member, reason, session):
    row = get_open(db, guild, reference, "bounty", session)
    if row["owner"] != owner or member not in row.get("submissions", {}):
        raise NFTActionError("Only the bounty owner can reject a pending submission.")
    submissions = dict(row["submissions"])
    submission = submissions.pop(member)
    db["web3_funds"].update_one({"_id": reference, "state": "open"},
        {"$set": {"submissions": submissions, f"rejected.{member}": {**submission, "reason": reason}}}, session=session)


def contribute(db, bot, guild, reference, member, raw, operation, session):
    previous = db["web3_fund_receipts"].find_one({"_id": operation}, session=session)
    if previous:
        return previous
    row = get_open(db, guild, reference, "fundraise", session)
    amount = prize_amount(bot, raw)
    raised = Decimal(row["reserved"])
    if raised + amount > Decimal(row["target"]):
        raise NFTActionError("Contribution exceeds the remaining target.")
    contributions = row["contributions"]
    if member not in contributions and len(contributions) >= 100:
        raise NFTActionError("The campaign has reached its contributor limit.")
    move_wallet(db["wallets"], member, -amount, session)
    total = raised + amount
    contributions[member] = str(Decimal(contributions.get(member, "0")) + amount)
    db["web3_funds"].update_one({"_id": reference, "state": "open"},
        {"$set": {"reserved": str(total), "contributions": contributions}}, session=session)
    receipt = {"_id": operation, "reference": reference, "amount": str(amount), "member": member, "total": str(total)}
    db["web3_fund_receipts"].insert_one(receipt, session=session)
    return receipt


def finish(db, guild, reference, kind, owner, action, recipient, session):
    row = db["web3_funds"].find_one({"_id": reference, "guild_id": guild, "kind": kind, "owner": owner}, session=session)
    if not row:
        raise NFTActionError("You do not own this record.")
    if row["state"] != "open":
        return row
    reserved = Decimal(row["reserved"])
    if action == "cancel":
        recipients = {owner: reserved} if kind == "bounty" else row["contributions"]
        if kind == "bounty" and row.get("submissions"):
            raise NFTActionError("A bounty with submissions requires approval of a submission or staff-assisted resolution.")
        state = "cancelled"
    elif kind == "bounty":
        if recipient not in row.get("submissions", {}):
            raise NFTActionError("Choose a member who submitted work.")
        recipients, state = {recipient: reserved}, "paid"
    else:
        if reserved != Decimal(row["target"]):
            raise NFTActionError("The funding goal has not been reached.")
        recipients, state = {owner: reserved}, "funded"
    for user, amount in recipients.items():
        amount = Decimal(amount)
        if amount:
            move_wallet(db["wallets"], user, amount, session)
    db["web3_funds"].update_one({"_id": reference, "state": "open"},
        {"$set": {"state": state, "reserved": "0", "settled": datetime.now(timezone.utc),
                  "recipient": recipient if state == "paid" else owner if state == "funded" else None}}, session=session)
    if state in ("paid", "funded"):
        stamp = datetime.now(timezone.utc)
        db["transactions"].insert_one({"_id": f"web3-{reference}", "tx_hash": f"web3-{reference}",
            "type": "web3_" + kind, "status": "confirmed", "token": "NOVO", "amount": float(reserved),
            "from": owner if kind == "bounty" else None, "to": recipient if kind == "bounty" else owner,
            "user_id": recipient if kind == "bounty" else owner, "timestamp": stamp.isoformat(),
            "timestamp_epoch": int(stamp.timestamp())}, session=session)
    return {**row, "state": state, "reserved": "0"}
