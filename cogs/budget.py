"""Fund and inspect NOVO budgets for community activities."""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from bson.decimal128 import Decimal128
import discord
from discord.ext import commands

from tools.community_budget import REFERENCE, amount_decimal, move_wallet, prize_amount, private_interaction
from tools.nft_actions import NFTActionError, confirm, transaction


def quantities(row):
    return "\n".join(f"{label} · **{amount_decimal(row[key]):f} NOVO**" for key, label in (
        ("available", "Available"), ("committed", "Committed"), ("spent", "Paid"),
    ))


class EventBudget(commands.Cog):
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows = self.db["event_budgets"]

    async def cog_load(self):
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("status", 1)])
        await asyncio.to_thread(self.db["event_budget_commitments"].create_index, [("budget_id", 1), ("created", -1)])

    @commands.hybrid_group(name="budget", fallback="list", description="Manage NOVO budgets for community events")
    @commands.guild_only()
    async def budget(self, ctx, budget_id: str = None):
        if not await private_interaction(ctx, "budget list"):
            return
        query = {"guild_id": str(ctx.guild.id)}
        if not ctx.author.guild_permissions.manage_guild:
            query["$or"] = [{"owner": str(ctx.author.id)}, {"organizer_role": {"$in": [str(role.id) for role in ctx.author.roles]}}]
        if budget_id:
            query["_id"] = budget_id
        else:
            query["status"] = "open"
        rows = await asyncio.to_thread(lambda: list(self.rows.find(query).sort("created", -1).limit(10)))
        embed = discord.Embed(title="Community event budgets", color=0x263C50)
        for row in rows:
            role = f"<@&{row['organizer_role']}>" if row.get("organizer_role") else "Server managers"
            embed.add_field(name=row["name"], value=f"`{row['_id']}` · {row['status'].title()}\n"
                            f"{quantities(row)}\nOrganizers · {role}", inline=False)
        if budget_id and rows:
            commitments = await asyncio.to_thread(lambda: list(self.db["event_budget_commitments"].find(
                {"budget_id": budget_id}).sort("created", -1).limit(6)))
            for item in commitments:
                embed.add_field(name=item["event"].title(), value=f"`{item['reference']}` · {item['status'].title()}\n"
                                f"{amount_decimal(item['remaining']):f} committed · {amount_decimal(item['spent']):f} paid",
                                inline=False)
        if not rows:
            embed.description = "No matching budgets are available to you."
        await ctx.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @budget.command(name="create", description="Fund a NOVO budget and choose who can organize events")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def create(self, ctx, name: str, amount: str, organizer_role: discord.Role = None):
        if not await private_interaction(ctx, "budget create"):
            return
        try:
            name = name.strip()
            if not 1 <= len(name) <= 70 or (organizer_role and (organizer_role.is_default() or organizer_role.managed)):
                raise NFTActionError("Enter a name up to 70 characters and select a regular organizer role.")
            value = prize_amount(self.bot, amount)
            role = organizer_role.mention if organizer_role else "server managers"
            if not await confirm(ctx, discord.Embed(title="Fund a community budget",
                description=f"Reserve **{value:f} NOVO** from your wallet for **{name}**. Organizers include {role}.")):
                return
            if not (await ctx.guild.fetch_member(ctx.author.id)).guild_permissions.manage_guild:
                raise NFTActionError("You need Manage Server to fund a community budget.")
            reference = uuid4().hex
            owner = str(ctx.author.id)

            def create(session):
                move_wallet(self.bot.wallets_collection, owner, -value, session)
                self.rows.insert_one({"_id": reference, "guild_id": str(ctx.guild.id), "owner": owner,
                    "name": name, "organizer_role": str(organizer_role.id) if organizer_role else None,
                    "status": "open", "available": Decimal128(value), "committed": Decimal128("0"),
                    "spent": Decimal128("0"), "created": datetime.now(timezone.utc)}, session=session)

            await transaction(self.db, create)
            await ctx.send(f"Budget funded. ID `{reference}`\nUse it with /challenge create or /triviadrop.", ephemeral=True)
        except (NFTActionError, discord.HTTPException) as exc:
            await ctx.send(str(exc) if isinstance(exc, NFTActionError) else "Your server permissions could not be verified.", ephemeral=True)

    @budget.command(name="add", description="Add NOVO to a budget you funded")
    @commands.guild_only()
    async def add(self, ctx, budget_id: str, amount: str):
        if not await private_interaction(ctx, "budget add"):
            return
        try:
            value = prize_amount(self.bot, amount)
            key = self.owner_query(ctx, budget_id)
            if not await asyncio.to_thread(self.rows.find_one, key, {"_id": 1}):
                raise NFTActionError("This open budget was not funded by you.")
            if not await confirm(ctx, discord.Embed(title="Add funds", description=f"Reserve **{value:f} NOVO** from your wallet.")):
                return

            def add(session):
                move_wallet(self.bot.wallets_collection, ctx.author.id, -value, session)
                changed = self.rows.update_one(key, {"$inc": {"available": Decimal128(value)}}, session=session)
                if not changed.modified_count:
                    raise NFTActionError("The budget is no longer open.")

            await transaction(self.db, add)
            await ctx.send(f"Added **{value:f} NOVO** to the budget.", ephemeral=True)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)

    @budget.command(name="close", description="Close a settled budget and reclaim its unused NOVO")
    @commands.guild_only()
    async def close(self, ctx, budget_id: str):
        if not await private_interaction(ctx, "budget close"):
            return
        try:
            key = {**self.owner_query(ctx, budget_id), "committed": Decimal128("0")}
            row = await asyncio.to_thread(self.rows.find_one, key)
            if not row:
                raise NFTActionError("Only the original funder can close an open budget with no pending commitments.")
            quoted = row["available"]
            if not await confirm(ctx, discord.Embed(title="Close event budget",
                description=f"Return **{amount_decimal(quoted):f} NOVO** to your wallet and close the budget.")):
                return

            def close(session):
                changed = self.rows.update_one({**key, "available": quoted}, {"$set": {
                    "status": "closed", "available": Decimal128("0"), "closed": datetime.now(timezone.utc),
                }}, session=session)
                if not changed.modified_count:
                    raise NFTActionError("The available or committed balance changed. Review the budget and try again.")
                if amount_decimal(quoted):
                    move_wallet(self.bot.wallets_collection, ctx.author.id, amount_decimal(quoted), session)

            await transaction(self.db, close)
            await ctx.send("Budget closed. Remaining funds were returned.", ephemeral=True)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)

    @staticmethod
    def owner_query(ctx, budget_id):
        if not REFERENCE.fullmatch(budget_id):
            raise NFTActionError("Enter a budget ID from /budget list.")
        return {"_id": budget_id, "guild_id": str(ctx.guild.id), "owner": str(ctx.author.id), "status": "open"}


async def setup(bot):
    await bot.add_cog(EventBudget(bot))
