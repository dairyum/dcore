"""Private, server-scoped feedback and recoverable author notifications."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Literal
from uuid import uuid4

import discord
from discord import app_commands
from discord.ext import commands, tasks

from tools.ratelimit import owner_cooldown


log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()
FEEDBACK_ID = re.compile(r"[a-f0-9]{32}\Z")
HISTORY_PREVIEW = 5
Category = Literal["suggestion", "bug"]
ReviewStatus = Literal["Under review", "Planned", "Shipped"]
QueueStatus = Literal["Received", "Under review", "Planned", "Shipped"]


def utcnow():
    return datetime.now(timezone.utc)


def text_value(value):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(value))


def timestamp(value):
    return int(value.replace(tzinfo=timezone.utc).timestamp())


class FeedbackStore:
    def __init__(self, bot):
        self.bot, self.rows = bot, bot.db["community_feedback"]

    async def index(self):
        await asyncio.to_thread(self.rows.create_index, [("author_id", 1), ("updated_at", -1)])
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("updated_at", -1)])
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("status", 1), ("updated_at", -1)])
        await asyncio.to_thread(self.rows.create_index, [("history.delivery", 1), ("history.notify_at", 1)])

    async def submit(self, guild, author_id, kind, title, details):
        now = utcnow()
        row = {
            "_id": uuid4().hex, "guild_id": str(guild.id), "guild_name": guild.name,
            "author_id": str(author_id), "kind": kind, "title": title, "details": details,
            "status": "Received", "revision": 0, "created_at": now, "updated_at": now,
            "history": [],
        }
        await asyncio.to_thread(self.rows.insert_one, row)
        return row

    async def find(self, scope, feedback_id):
        if not FEEDBACK_ID.fullmatch(feedback_id):
            return None
        return await asyncio.to_thread(self.rows.find_one, {**scope, "_id": feedback_id})

    async def list(self, scope):
        projection = {"_id": 1, "title": 1, "kind": 1, "status": 1, "guild_name": 1, "updated_at": 1}
        return await asyncio.to_thread(lambda: list(
            self.rows.find(scope, projection).sort("updated_at", -1).limit(12)))

    async def update(self, guild_id, reviewer_id, feedback_id, status, note):
        scope = {"guild_id": str(guild_id)}
        # The history row doubles as the outbox entry. A status change and its
        # notification are written together in one atomic document update.
        for _ in range(4):
            row = await self.find(scope, feedback_id)
            if not row:
                return "missing"
            if row["status"] == status:
                return "unchanged"
            now = utcnow()
            event = {"id": uuid4().hex, "status": status, "note": note, "changed_at": now,
                     "reviewer_id": str(reviewer_id), "delivery": "pending", "notify_at": now, "attempts": 0}
            result = await asyncio.to_thread(self.rows.update_one, {
                **scope, "_id": feedback_id, "revision": row["revision"],
            }, {
                "$set": {"status": status, "updated_at": now},
                "$inc": {"revision": 1}, "$push": {"history": event},
            })
            if result.modified_count:
                return "updated"
        return "busy"

    async def notify(self):
        due = {"delivery": "pending", "notify_at": {"$lte": utcnow()}}
        projection = {"_id": 1, "author_id": 1, "title": 1, "guild_name": 1,
                      "history": {"$elemMatch": due}}
        rows = await asyncio.to_thread(lambda: list(self.rows.find(
            {"history": {"$elemMatch": due}}, projection).sort("updated_at", 1).limit(25)))
        for row in rows:
            try:
                await self.deliver(row, row["history"][0], due)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Feedback notification will retry for %s", row["_id"])

    async def deliver(self, row, event, due):
        claim = uuid4().hex
        result = await asyncio.to_thread(self.rows.update_one,
            {"_id": row["_id"], "history": {"$elemMatch": {**due, "id": event["id"]}}},
            {"$set": {"history.$.claim": claim, "history.$.notify_at": utcnow() + timedelta(minutes=2)},
             "$inc": {"history.$.attempts": 1}})
        if not result.modified_count:
            return

        # Finish only the lease this worker holds. Discord uses the stable
        # nonce to suppress a repeat if a retry follows an interrupted send.
        key = {"_id": row["_id"], "history": {"$elemMatch": {"id": event["id"], "claim": claim}}}
        try:
            user_id = int(row["author_id"])
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            active = {"_id": row["_id"], "history": {"$elemMatch": {
                "id": event["id"], "claim": claim, "notify_at": {"$gt": utcnow()},
            }}}
            if not await asyncio.to_thread(self.rows.find_one, active, {"_id": 1}):
                return
            card = discord.Embed(title="DCORE feedback update",
                description=f"**{text_value(row['title'])}** from {text_value(row['guild_name'])}",
                color=discord.Color.blurple())
            card.add_field(name="Status", value=event["status"])
            card.add_field(name="Updated", value=f"<t:{timestamp(event['changed_at'])}:F>")
            if event["note"]:
                card.add_field(name="Message from the team", value=text_value(event["note"]), inline=False)
            card.set_footer(text=f"Feedback ID: {row['_id']} · View history in /feedback mine")
            await user.send(embed=card, nonce=event["id"][:25], allowed_mentions=NO_MENTIONS)
        except discord.NotFound:
            await self.finish_notification(key, "unavailable")
        except discord.Forbidden:
            await self.retry_notification(key, event, timedelta(hours=12))
        except (discord.HTTPException, asyncio.TimeoutError):
            await self.retry_notification(key, event, timedelta(minutes=min(5 * (event["attempts"] + 1), 60)))
        else:
            await self.finish_notification(key, "sent")

    async def finish_notification(self, key, status):
        await asyncio.to_thread(self.rows.update_one, key, {
            "$set": {"history.$.delivery": status},
            "$unset": {"history.$.claim": "", "history.$.notify_at": ""},
        })

    async def retry_notification(self, key, event, delay):
        if event["attempts"] + 1 >= 5:
            await self.finish_notification(key, "unavailable")
            return
        await asyncio.to_thread(self.rows.update_one, key, {
            "$set": {"history.$.notify_at": utcnow() + delay},
            "$unset": {"history.$.claim": ""},
        })


def feedback_card(row, *, staff=False):
    card = discord.Embed(title=row["title"], description=text_value(row["details"]), color=discord.Color.blurple())
    card.add_field(name="Status", value=row["status"])
    card.add_field(name="Type", value=row["kind"].title())
    card.add_field(name="Server", value=text_value(row["guild_name"]))
    if staff:
        card.add_field(name="Submitted by", value=f"<@{row['author_id']}>")
    card.add_field(name="Submitted", value=f"<t:{timestamp(row['created_at'])}:F>")
    for event in row["history"][-HISTORY_PREVIEW:]:
        details = f"<t:{timestamp(event['changed_at'])}:f>"
        if event["note"]:
            details += f"\n{text_value(event['note'])}"
        if event["delivery"] == "unavailable":
            details += "\nDiscord could not deliver the DM."
        card.add_field(name=event["status"], value=details, inline=False)
    if len(row["history"]) > HISTORY_PREVIEW:
        card.add_field(name="History", value=f"Showing the latest {HISTORY_PREVIEW} of {len(row['history'])} updates.", inline=False)
    card.set_footer(text=f"Feedback ID: {row['_id']}")
    return card


class Feedback(commands.Cog):
    def __init__(self, bot):
        self.bot, self.store = bot, FeedbackStore(bot)

    async def cog_load(self):
        await self.store.index()
        self.deliver_updates.start()

    def cog_unload(self):
        self.deliver_updates.cancel()

    @tasks.loop(seconds=15)
    async def deliver_updates(self):
        try:
            await self.store.notify()
        except Exception:
            log.exception("Could not read queued feedback notifications")

    @deliver_updates.before_loop
    async def before_deliver_updates(self):
        await self.bot.wait_until_ready()

    @staticmethod
    async def private(ctx):
        if not ctx.interaction:
            await ctx.send("Use /feedback in Discord to open these controls privately.")
            return False
        await ctx.defer(ephemeral=True)
        return True

    @staticmethod
    async def staff(ctx):
        try:
            member = await ctx.guild.fetch_member(ctx.author.id)
        except discord.HTTPException:
            await ctx.send("Your server permissions could not be verified. Try again shortly.", ephemeral=True)
            return False
        if not member.guild_permissions.manage_guild:
            await ctx.send("You need Manage Server to review feedback.", ephemeral=True)
            return False
        return True

    async def show(self, ctx, scope, feedback_id, *, staff=False):
        if feedback_id:
            row = await self.store.find(scope, feedback_id.strip().lower())
            if row:
                await ctx.send(embed=feedback_card(row, staff=staff), ephemeral=True, allowed_mentions=NO_MENTIONS)
            else:
                await ctx.send("Feedback not found.", ephemeral=True)
            return
        rows = await self.store.list(scope)
        if not rows:
            await ctx.send("No feedback matches this view.", ephemeral=True)
            return
        title = "Server feedback queue" if staff else "Your feedback"
        card = discord.Embed(title=title, color=discord.Color.blurple(),
            description=f"Showing up to 12 items. Open one with /feedback {'queue' if staff else 'mine'} and its feedback ID.")
        for row in rows:
            card.add_field(name=row["title"], value=f"{row['kind'].title()} · **{row['status']}**"
                f" · {text_value(row['guild_name'])}\n`{row['_id']}`", inline=False)
        await ctx.send(embed=card, ephemeral=True, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_group(name="feedback", fallback="mine", description="Send ideas or bug reports and follow their progress")
    @app_commands.describe(feedback_id="Feedback ID, or leave blank to see recent submissions")
    async def feedback(self, ctx, feedback_id: str = None):
        if await self.private(ctx):
            await self.show(ctx, {"author_id": str(ctx.author.id)}, feedback_id)

    @feedback.command(name="submit", description="Send a suggestion or bug report to this server's team")
    @app_commands.rename(kind="type")
    @app_commands.describe(kind="A suggestion or a bug report", title="Short summary", details="What happened or what would help")
    @commands.guild_only()
    @owner_cooldown(3, 60, commands.BucketType.user)
    async def submit(self, ctx, kind: Category, title: str, details: str):
        if not await self.private(ctx):
            return
        title, details = title.strip(), details.strip()
        if not 1 <= len(title) <= 100 or not 1 <= len(details) <= 1200:
            await ctx.send("Enter a title of 1–100 characters and details of 1–1,200 characters.", ephemeral=True)
            return
        row = await self.store.submit(ctx.guild, ctx.author.id, kind, title, details)
        await ctx.send(f"Feedback submitted privately to this server's team. Feedback ID: `{row['_id']}`."
                       "\nUse /feedback mine to follow its progress.", ephemeral=True)

    @feedback.command(name="queue", description="Review feedback submitted to this server")
    @app_commands.describe(status="Filter the queue by status", feedback_id="Open one submission by its feedback ID")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def queue(self, ctx, status: QueueStatus = None, feedback_id: str = None):
        if await self.private(ctx) and await self.staff(ctx):
            scope = {"guild_id": str(ctx.guild.id)}
            if status and not feedback_id:
                scope["status"] = status
            await self.show(ctx, scope, feedback_id, staff=True)

    @feedback.command(name="update", description="Change a feedback status and notify the author")
    @app_commands.describe(feedback_id="Feedback ID from the server queue", status="New status",
                           note="Optional update for the author, included in their DM")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    @owner_cooldown(10, 60, commands.BucketType.user)
    async def update(self, ctx, feedback_id: str, status: ReviewStatus, note: str = ""):
        if not await self.private(ctx) or not await self.staff(ctx):
            return
        note = note.strip()
        if len(note) > 300:
            await ctx.send("Keep the note at 300 characters or fewer.", ephemeral=True)
            return
        result = await self.store.update(ctx.guild.id, ctx.author.id, feedback_id.strip().lower(), status, note)
        messages = {
            "missing": "Feedback not found in this server.",
            "unchanged": f"This feedback is already marked {status}.",
            "updated": f"Status changed to {status}. The author's DM is queued.",
            "busy": "Another reviewer is updating this feedback. Open it again and retry.",
        }
        await ctx.send(messages[result], ephemeral=True)


async def setup(bot):
    await bot.add_cog(Feedback(bot))
