"""Community challenges with persistent progress and funded NOVO prizes."""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

import discord
from bson.decimal128 import Decimal128
from discord.ext import commands, tasks
from pymongo.errors import DuplicateKeyError

from tools.community_budget import (
    REFERENCE, amount_decimal, move_wallet, prize_amount, private_interaction, reserve_budget, settle_budget,
)
from tools.nft_actions import NFTActionError, confirm, transaction
from tools.novopangea import COLLECTION, OWNED_STATUSES, template_id


def now():
    return datetime.now(timezone.utc)


def criteria_text(row):
    if row["kind"] == "trivia":
        return f"Answer in **{row['target']}** different completed trivia tournaments in this server."
    return f"Hold one of every template in **{row['album_name']}** in your DCORE NFT inventory."


def progress(db, row, user, when, session=None):
    if row["kind"] == "trivia":
        after = row["created"].replace(tzinfo=timezone.utc).isoformat()
        answered = db["trivia_sessions"].count_documents({
            "guild_id": int(row["guild_id"]), "created": {"$gte": after, "$lte": when.isoformat()},
            "state": {"$in": ["paid", "completed"]}, "cancelled": {"$ne": True},
            f"entrants.{user}": {"$exists": True},
        }, session=session, limit=row["target"])
        return answered, []
    assets = db["user_nfts"].find(
        {"user_id": str(user), "collection": COLLECTION, "status": {"$in": OWNED_STATUSES}},
        {"asset_id": 1, "template_id": 1, "template": 1, "data.template": 1}, session=session)
    grouped = {}
    for nft in assets:
        template = template_id(nft)
        if template in row["templates"] and nft.get("asset_id"):
            grouped.setdefault(template, set()).add(str(nft["asset_id"]))
    candidates = {asset for group in grouped.values() for asset in group}
    if candidates:
        proofs = db["challenge_asset_proofs"].find(
            {"challenge_id": row["_id"], "asset_id": {"$in": list(candidates)}},
            {"asset_id": 1}, session=session)
        candidates.difference_update(mark["asset_id"] for mark in proofs)
    selected = [sorted(group & candidates)[0] for group in grouped.values() if group & candidates]
    return len(selected), selected


class CommunityChallenge(commands.Cog):
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows = self.db["community_challenges"]

    async def cog_load(self):
        await asyncio.to_thread(self.rows.create_index, [("state", 1), ("ends", 1)])
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("state", 1), ("ends", 1)])
        await asyncio.to_thread(self.db["challenge_asset_proofs"].create_index, [("challenge_id", 1), ("asset_id", 1)])
        self.expire.start()

    def cog_unload(self):
        self.expire.cancel()

    @commands.hybrid_group(name="challenge", fallback="list", description="Browse funded community challenges and claim rewards")
    @commands.guild_only()
    async def challenge(self, ctx):
        await ctx.defer(ephemeral=True)
        rows = await asyncio.to_thread(lambda: list(self.rows.find(
            {"guild_id": str(ctx.guild.id), "state": "open", "ends": {"$gt": now()}}).sort("ends", 1).limit(15)))
        embed = discord.Embed(title="Community challenges", color=0x263C50)
        for row in rows:
            embed.add_field(name=row["title"], inline=False,
                value=f"{criteria_text(row)}\n**{amount_decimal(row['reward']):f} NOVO** · "
                      f"{row['slots']} rewards left · <t:{int(row['ends'].replace(tzinfo=timezone.utc).timestamp())}:R>\n`{row['_id']}`")
        if not rows:
            embed.description = "There are no active challenges in this server."
        await ctx.send(embed=embed, ephemeral=True)

    @challenge.command(name="create", description="Fund a trivia or NFT album challenge in this server")
    @commands.guild_only()
    async def create(self, ctx, title: str, kind: Literal["trivia", "album"], reward: str, slots: int,
                     days: int = 7, trivia_count: int = 3, album_id: str = None, budget_id: str = None):
        await ctx.defer(ephemeral=True)
        try:
            title = title.strip()
            if not 1 <= len(title) <= 70 or not 1 <= slots <= 100 or not 1 <= days <= 90:
                raise NFTActionError("Use a title of 1–70 characters, 1–100 rewards and a duration of 1–90 days.")
            if not budget_id and not ctx.author.guild_permissions.manage_guild:
                raise NFTActionError("You need Manage Server or an organizer role on a NOVO event budget.")
            if budget_id and not REFERENCE.fullmatch(budget_id):
                raise NFTActionError("Enter a NOVO budget ID from /budget list.")
            amount = prize_amount(self.bot, reward)
            total = prize_amount(self.bot, amount * slots)
            rule = {"kind": kind}
            if kind == "trivia":
                if not 1 <= trivia_count <= 50:
                    raise NFTActionError("Require between 1 and 50 completed trivia tournaments.")
                rule["target"] = trivia_count
            else:
                album = await asyncio.to_thread(self.db["novo_album_sets"].find_one, {"_id": album_id}) if album_id else None
                if not album or not album.get("templates"):
                    raise NFTActionError("Choose an existing album from /nft album sets.")
                templates = sorted({str(item["id"]) for item in album["templates"]})
                rule.update(album_name=album["name"], templates=templates, target=len(templates))
            source = f"event budget `{budget_id}`" if budget_id else "your wallet"
            if not await confirm(ctx, discord.Embed(title="Fund challenge",
                description=f"**{title}**\n{criteria_text(rule)}\n"
                            f"Reserve **{total:f} NOVO** from {source} for {slots} rewards over {days} days.")):
                return
            author = await ctx.guild.fetch_member(ctx.author.id)
            if not budget_id and not author.guild_permissions.manage_guild:
                raise NFTActionError("You need Manage Server to fund a challenge from your wallet.")
            created = now()
            row = {**rule, "_id": uuid4().hex, "guild_id": str(ctx.guild.id), "owner": str(author.id),
                   "state": "open", "title": title, "budget_id": budget_id, "reward": Decimal128(amount),
                   "remaining": Decimal128(total), "slots": slots, "created": created,
                   "ends": created + timedelta(days=days)}

            def fund(session):
                if budget_id:
                    reserve_budget(self.db, budget_id, ctx.guild.id, author, "challenge", row["_id"], total, session)
                else:
                    move_wallet(self.bot.wallets_collection, author.id, -total, session)
                self.rows.insert_one(row, session=session)

            await transaction(self.db, fund)
            notice = discord.Embed(title=title, description=f"{criteria_text(row)}\n"
                f"**{amount:f} NOVO** per eligible member · {slots} rewards.\n"
                f"Use `/challenge progress challenge_id:{row['_id']}`.", color=0x263C50)
            try:
                await ctx.channel.send(embed=notice, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                await ctx.send(f"Challenge created. Discord could not post the card here. List it with /challenge list. ID `{row['_id']}`.", ephemeral=True)
                return
            await ctx.send(f"Challenge published. ID `{row['_id']}`.", ephemeral=True)
        except (NFTActionError, discord.HTTPException) as exc:
            await ctx.send(str(exc) if isinstance(exc, NFTActionError) else "Your organizer access could not be verified.", ephemeral=True)

    @challenge.command(name="progress", description="Check your progress and whether you can claim a NOVO reward")
    @commands.guild_only()
    async def show_progress(self, ctx, challenge_id: str):
        if not await private_interaction(ctx, "challenge progress"):
            return
        row = await asyncio.to_thread(self.rows.find_one, {"_id": challenge_id, "guild_id": str(ctx.guild.id)})
        if not row:
            await ctx.send("Challenge not found in this server.", ephemeral=True)
            return
        claim = await asyncio.to_thread(self.db["challenge_claims"].find_one, {"_id": f"{challenge_id}:{ctx.author.id}"})
        if claim:
            message = f"You already claimed **{amount_decimal(claim['reward']):f} NOVO** from this challenge."
        elif row["state"] != "open" or row["ends"].replace(tzinfo=timezone.utc) <= now():
            message = "This challenge has closed."
        else:
            count, _ = await asyncio.to_thread(progress, self.db, row, str(ctx.author.id), now())
            message = f"**{count}/{row['target']}** completed.\n{criteria_text(row)}"
            if count >= row["target"]:
                message += (f"\nUse `/challenge claim challenge_id:{challenge_id}` to claim your reward."
                            if row["owner"] != str(ctx.author.id) else "\nThe organizer cannot claim this reward.")
        await ctx.send(embed=discord.Embed(title=row["title"], description=message), ephemeral=True)

    @challenge.command(name="claim", description="Claim one reward after completing a challenge")
    @commands.guild_only()
    async def claim(self, ctx, challenge_id: str):
        if not await private_interaction(ctx, "challenge claim"):
            return
        user = str(ctx.author.id)

        def award(session):
            when = now()
            claims = self.db["challenge_claims"]
            reference = f"{challenge_id}:{user}"
            existing = claims.find_one({"_id": reference, "guild_id": str(ctx.guild.id)}, session=session)
            if existing:
                return existing, False
            key = {"_id": challenge_id, "guild_id": str(ctx.guild.id), "state": "open",
                   "ends": {"$gt": when}, "slots": {"$gt": 0}}
            row = self.rows.find_one(key, session=session)
            if not row or row["owner"] == user or ctx.author.bot:
                raise NFTActionError("This challenge is closed, has no rewards left or is unavailable to you.")
            count, assets = progress(self.db, row, user, when, session=session)
            if count < row["target"]:
                raise NFTActionError(f"Complete the challenge before claiming. Your progress is {count}/{row['target']}.")
            reward = amount_decimal(row["reward"])
            remaining = amount_decimal(row["remaining"])
            if reward > remaining:
                raise NFTActionError("This reward is no longer funded.")
            finished = row["slots"] == 1
            if row.get("budget_id"):
                settle_budget(self.db, row["budget_id"], "challenge", challenge_id, reward, session, close=finished)
            for asset in assets:
                self.db["challenge_asset_proofs"].insert_one({
                    "_id": f"{challenge_id}:{asset}", "challenge_id": challenge_id, "asset_id": asset,
                }, session=session)
            move_wallet(self.bot.wallets_collection, user, reward, session)
            updated = {"remaining": Decimal128(remaining - reward)}
            if finished:
                updated.update(state="closed", closed=when)
            if not self.rows.update_one(key, {"$set": updated, "$inc": {"slots": -1}}, session=session).modified_count:
                raise NFTActionError("The challenge changed. Try again.")
            receipt = {"_id": reference, "challenge_id": challenge_id, "guild_id": row["guild_id"], "user_id": user,
                       "reward": row["reward"], "created": when, "title": row["title"]}
            claims.insert_one(receipt, session=session)
            return receipt, True

        try:
            receipt, paid = await transaction(self.db, award)
        except (NFTActionError, DuplicateKeyError) as exc:
            await ctx.send(str(exc) if isinstance(exc, NFTActionError) else
                           "An NFT or reward was just claimed. Open /challenge progress and try again.", ephemeral=True)
            return
        verb = "Received" if paid else "Already received"
        await ctx.send(f"{verb} **{amount_decimal(receipt['reward']):f} NOVO** from **{receipt['title']}**."
                       f" Receipt `{receipt['_id']}`.", ephemeral=True)

    async def finish(self, challenge_id, guild_id=None, member=None):
        def close(session):
            key = {"_id": challenge_id, "state": "open"}
            if member is None:
                key["ends"] = {"$lte": now()}
            else:
                key["guild_id"] = str(guild_id)
                if not member.guild_permissions.manage_guild:
                    key["owner"] = str(member.id)
            row = self.rows.find_one(key, session=session)
            if not row:
                return False
            remaining = amount_decimal(row["remaining"])
            self.rows.update_one(key, {"$set": {
                "state": "closed", "closed": now(), "remaining": Decimal128("0"),
            }}, session=session)
            if row.get("budget_id"):
                settle_budget(self.db, row["budget_id"], "challenge", challenge_id, amount_decimal(0), session, close=True)
            elif remaining:
                move_wallet(self.bot.wallets_collection, row["owner"], remaining, session)
            return True
        return await transaction(self.db, close)

    @challenge.command(name="close", description="Close a challenge and return unused prize funds")
    @commands.guild_only()
    async def close(self, ctx, challenge_id: str):
        await ctx.defer(ephemeral=True)
        try:
            closed = await self.finish(challenge_id, ctx.guild.id, ctx.author)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send("Challenge closed and unused funds returned." if closed else
                       "No matching open challenge that you can close.", ephemeral=True)

    @tasks.loop(seconds=60)
    async def expire(self):
        import logging
        try:
            rows = await asyncio.to_thread(lambda: list(self.rows.find(
                {"state": "open", "ends": {"$lte": now()}}, {"_id": 1}).sort("ends", 1).limit(25)))
            for row in rows:
                try:
                    await self.finish(row["_id"])
                except Exception:
                    logging.getLogger(__name__).exception("Challenge %s could not be closed", row["_id"])
        except Exception:
            logging.getLogger(__name__).exception("Could not load expired challenges")

    @expire.before_loop
    async def before_expire(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(CommunityChallenge(bot))
