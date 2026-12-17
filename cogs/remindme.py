"""Personal, persistent reminders delivered through Discord DMs."""
import asyncio
import hashlib
import logging
import re
from uuid import uuid4
from tools.ratelimit import owner_cooldown
from tools.reminder_recurrence import aware, next_occurrence, parse_schedule, schedule_label
from tools.reminder_ui import RecurrenceButton, ReminderPanel, SnoozeButton, recurring_view, snooze_view
from datetime import UTC, datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks
from pymongo import ReturnDocument


logger = logging.getLogger("remindme")

MIN_DELAY_SECONDS = 10
MAX_DELAY_SECONDS = 365 * 24 * 60 * 60
MAX_PENDING_PER_USER = 25
MAX_REMINDER_TEXT_LENGTH = 500
ACTIVE_STATUSES = ("scheduled", "paused", "processing")
TIME_PART_RE = re.compile(r"(\d+)([smhdw])", re.IGNORECASE)
TIME_MULTIPLIERS = {
    "s": 1,
    "m": 60,
    "h": 60 * 60,
    "d": 24 * 60 * 60,
    "w": 7 * 24 * 60 * 60,
}


def parse_duration(value: str):
    """Parse compact durations such as ``10m``, ``1h30m`` or ``2d``."""
    compact = value.strip().lower().replace(" ", "")
    parts = TIME_PART_RE.findall(compact)
    if not compact or not parts or "".join(f"{n}{unit}" for n, unit in parts) != compact:
        return None
    seconds = sum(int(number) * TIME_MULTIPLIERS[unit] for number, unit in parts)
    if not MIN_DELAY_SECONDS <= seconds <= MAX_DELAY_SECONDS:
        return None
    return seconds


def human_duration(seconds: int) -> str:
    units = (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1))
    parts = []
    remaining = seconds
    for label, size in units:
        amount, remaining = divmod(remaining, size)
        if amount:
            parts.append(f"{amount}{label}")
    return " ".join(parts[:2])


class RemindMe(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.reminders = bot.db["reminders"]
        self.deliver_due_reminders.start()

    async def cog_load(self):
        self.bot.add_dynamic_items(SnoozeButton, RecurrenceButton)
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: self.reminders.create_index([("status", 1), ("due_at", 1)]))
        await loop.run_in_executor(None, lambda: self.reminders.create_index([("user_id", 1), ("status", 1)]))

        # A process can stop after claiming a reminder but before delivery.
        # Put sufficiently old claims back in the queue on startup.
        retry_before = datetime.now(timezone.utc) - timedelta(minutes=5)
        await loop.run_in_executor(
            None,
            lambda: self.reminders.update_many(
                {"status": "processing", "claimed_at": {"$lt": retry_before}},
                {"$set": {"status": "scheduled"}, "$unset": {"claimed_at": ""}},
            ),
        )

    async def cog_unload(self):
        self.deliver_due_reminders.cancel()
        self.bot.remove_dynamic_items(SnoozeButton, RecurrenceButton)

    @commands.hybrid_command(name="remindme", description="Send yourself a personal reminder by DM")
    @app_commands.describe(
        time="Delay such as 30m, or local 24-hour time such as 18:30 for a recurring reminder",
        message="The reminder text",
        days="Recurring weekdays separated by commas, such as Mon,Wed,Fri",
        timezone="Recurring IANA timezone, such as America/Bogota"
    )
    @owner_cooldown(5, 60, commands.BucketType.user)
    async def remindme(self, ctx: commands.Context, time: str = None, *, message: str = None,
                       days: str = None, timezone: str = None):
        """Create a personal reminder. It remains scheduled after bot restarts."""
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=True)

        if not (days or timezone) and (time is None or time.lower() in ("panel", "list")):
            if ctx.interaction is None and ctx.guild:
                await ctx.send("Open /remindme to view your reminders privately, or use this command in my DMs.")
                return
            rows = await asyncio.to_thread(lambda: list(self.reminders.find(
                {"user_id": str(ctx.author.id), "status": {"$in": ["scheduled", "paused"]}}).sort("due_at", 1).limit(25)))
            if not rows:
                await ctx.send("No active reminders. Use `/remindme time:30m message:Your message` to create one.", ephemeral=True)
                return
            await ctx.send("Choose a reminder to manage its schedule.", ephemeral=True,
                           view=ReminderPanel(self, ctx.author.id, rows))
            return

        now = datetime.now(tz=UTC)
        recurrence = None
        if days is not None or timezone is not None:
            try:
                recurrence = parse_schedule(days, time, timezone)
                due_at = next_occurrence(recurrence, now)
            except ValueError as exc:
                await ctx.send(str(exc), ephemeral=True)
                return
        else:
            seconds = parse_duration(time)
            if seconds is None:
                await ctx.send("Invalid time. Use `10m`, `1h30m`, `2d` or `1w` (10s through 365d).",
                               ephemeral=True)
                return
            due_at = now + timedelta(seconds=seconds)

        text = (message or "").strip()
        if not text:
            await ctx.send("❌ Your reminder needs a message.", ephemeral=True)
            return
        if len(text) > MAX_REMINDER_TEXT_LENGTH:
            await ctx.send(f"❌ Keep the reminder under {MAX_REMINDER_TEXT_LENGTH} characters.", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        loop = asyncio.get_running_loop()
        pending = await loop.run_in_executor(
            None,
            lambda: self.reminders.count_documents({"user_id": user_id, "status": {"$in": list(ACTIVE_STATUSES)}}),
        )
        if pending >= MAX_PENDING_PER_USER:
            await ctx.send(
                f"❌ You already have {MAX_PENDING_PER_USER} scheduled reminders. Wait for one to arrive first.",
                ephemeral=True,
            )
            return

        reminder = {
            "user_id": user_id,
            "text": text,
            "status": "scheduled",
            "created_at": now,
            "due_at": due_at,
            "source_guild_id": str(ctx.guild.id) if ctx.guild else None,
            "source_channel_id": str(ctx.channel.id),
        }
        if recurrence:
            reminder.update(recurrence=recurrence, schedule_revision=0)
        result = await loop.run_in_executor(None, lambda: self.reminders.insert_one(reminder))
        timestamp = int(due_at.timestamp())
        logger.info("Reminder %s created for user %s", result.inserted_id, user_id)
        detail = schedule_label(recurrence) if recurrence else human_duration(seconds)
        await ctx.send(f"⏰ Reminder set for <t:{timestamp}:F> (`{detail}`). I'll DM you then.", ephemeral=True)

    async def update_series(self, row, action, *, delivery=None, recurrence=None):
        now = datetime.now(timezone.utc)
        query = {"_id": row["_id"], "user_id": row["user_id"], "status": row["status"],
                 "due_at": row["due_at"], "schedule_revision": row["schedule_revision"]}
        if delivery is not None:
            query["last_delivery_id"] = delivery
            if action == "skip":
                query["skipped_from_delivery"] = {"$ne": delivery}
        if action == "pause":
            update = {"status": "paused", "paused_at": now}
        elif action == "cancel":
            update = {"status": "cancelled"}
        else:
            schedule = recurrence or row["recurrence"]
            after = max(now, aware(row["due_at"])) if action == "skip" else now
            update = {"due_at": next_occurrence(schedule, after), "recurrence": schedule,
                      "status": "scheduled" if action == "resume" else row["status"]}
            if delivery is not None and action == "skip":
                update["skipped_from_delivery"] = delivery
        result = await asyncio.to_thread(self.reminders.update_one, query,
                                         {"$set": update, "$inc": {"schedule_revision": 1},
                                          "$unset": {"retry_at": "", "failure_reason": ""}})
        if result.modified_count == 0:
            return "This reminder changed or the occurrence was already skipped. Open /remindme to refresh."
        if "due_at" in update and update["status"] != "paused":
            return f"Next reminder <t:{int(update['due_at'].timestamp())}:F>."
        messages = {"pause": "Series paused. Open /remindme to resume.", "cancel": "Series cancelled.",
                    "change": "Schedule updated. The series remains paused."}
        return messages[action]

    @tasks.loop(seconds=30)
    async def deliver_due_reminders(self):
        if not self.bot.is_ready():
            return

        # A stale claim can be left by a stalled process or an interrupted write.
        retry_before = datetime.now(timezone.utc) - timedelta(minutes=5)
        await asyncio.to_thread(self.reminders.update_many,
                                {"status": "processing", "claimed_at": {"$lt": retry_before}},
                                {"$set": {"status": "scheduled"}, "$unset": {"claimed_at": ""}})
        # Limit one tick so a long outage cannot monopolize the bot loop.
        for _ in range(50):
            reminder = await self._claim_due_reminder()
            if not reminder:
                break
            await self._deliver(reminder)

    @deliver_due_reminders.before_loop
    async def before_deliver_due_reminders(self):
        await self.bot.wait_until_ready()

    async def _claim_due_reminder(self):
        now = datetime.now(timezone.utc)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None,
            lambda: self.reminders.find_one_and_update(
                {"status": "scheduled", "due_at": {"$lte": now},
                 "$or": [{"retry_at": {"$exists": False}}, {"retry_at": {"$lte": now}}]},
                {"$set": {"status": "processing", "claimed_at": now, "delivery_id": uuid4().hex}},
                sort=[("due_at", 1)],
                return_document=ReturnDocument.AFTER,
            ),
        )

    async def _deliver(self, reminder):
        reminder_id = reminder["_id"]
        recurrence = reminder.get("recurrence")
        occurrence = hashlib.sha256(f"{reminder_id}:{aware(reminder['due_at']).isoformat()}".encode()).hexdigest()[:32]
        delivered_row = {**reminder, "delivery_id": occurrence}
        try:
            user = self.bot.get_user(int(reminder["user_id"]))
            if user is None:
                user = await self.bot.fetch_user(int(reminder["user_id"]))
            embed = discord.Embed(
                title="⏰ Reminder",
                description=reminder["text"],
                color=discord.Color.blurple(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.set_footer(text=f"DCORE · {schedule_label(recurrence) if recurrence else 'Personal reminder'}")
            view = recurring_view(delivered_row) if recurrence else snooze_view(delivered_row)
            # Discord's nonce deduplicates immediate transport retries. The
            # occurrence's controls keep the same identity when retried.
            await user.send(embed=embed, view=view, nonce=occurrence[:24], allowed_mentions=discord.AllowedMentions.none())
            delivered = datetime.now(timezone.utc)
            status = "scheduled" if recurrence else "delivered"
            extra = {"delivered_at": delivered}
            if recurrence:
                extra.update(due_at=next_occurrence(recurrence, max(delivered, aware(reminder["due_at"]))),
                             last_delivery_id=occurrence)
            else:
                extra["delivery_id"] = occurrence
        except (discord.Forbidden, discord.NotFound):
            status = "paused" if recurrence else "undeliverable"
            extra = {"failed_at": datetime.now(timezone.utc), "failure_reason": "DMs are unavailable"}
        except Exception as exc:
            logger.warning("Reminder %s delivery failed: %s", reminder_id, exc)
            # Transient API failures are retried on the next scheduler tick.
            status = "scheduled"
            extra = {"last_error": str(exc)[:200], "retry_at": datetime.now(timezone.utc) + timedelta(minutes=1)}

        loop = asyncio.get_running_loop()
        update = {"$set": {"status": status, **extra}, "$unset": {"claimed_at": ""}}
        if "retry_at" not in extra:
            update["$unset"]["retry_at"] = ""
        await loop.run_in_executor(
            None,
            lambda: self.reminders.update_one({"_id": reminder_id, "status": "processing",
                                               "delivery_id": reminder["delivery_id"]}, update),
        )


async def setup(bot):
    await bot.add_cog(RemindMe(bot))
