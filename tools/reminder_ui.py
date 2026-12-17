"""Owner-scoped reminder controls and restart-safe snoozing."""
import asyncio
from datetime import datetime, timedelta, timezone

import discord
from bson import ObjectId
from tools.reminder_recurrence import aware, parse_schedule, schedule_label, WEEKDAYS


class ReminderDateModal(discord.ui.Modal, title="Reschedule reminder"):
    delay = discord.ui.TextInput(label="Remind me in", placeholder="30m, 2h, 1d", max_length=30)

    def __init__(self, reminder_id, due):
        super().__init__()
        self.reminder_id = reminder_id
        self.due = due

    async def on_submit(self, interaction):
        from cogs.remindme import parse_duration
        seconds = parse_duration(str(self.delay))
        if seconds is None:
            await interaction.response.send_message("Use 10s–365d, for example 30m or 2h.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog("RemindMe")
        due = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        result = await asyncio.to_thread(cog.reminders.update_one, {
            "_id": self.reminder_id, "user_id": str(interaction.user.id),
            "status": "scheduled", "due_at": self.due,
        }, {"$set": {"due_at": due}})
        await interaction.followup.send(f"Rescheduled for <t:{int(due.timestamp())}:F>." if result.modified_count
                                        else "That reminder changed or is already being delivered.", ephemeral=True)


class ReminderControls(discord.ui.View):
    def __init__(self, row):
        super().__init__(timeout=300)
        self.row = row

    async def interaction_check(self, interaction):
        if str(interaction.user.id) == self.row["user_id"]:
            return True
        await interaction.response.send_message("This reminder belongs to another user.", ephemeral=True)
        return False

    @discord.ui.button(label="Change time")
    async def edit(self, interaction, button):
        await interaction.response.send_modal(ReminderDateModal(self.row["_id"], self.row["due_at"]))

    @discord.ui.button(label="Cancel reminder", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await asyncio.to_thread(interaction.client.get_cog("RemindMe").reminders.update_one, {
            "_id": self.row["_id"], "user_id": str(interaction.user.id), "status": "scheduled",
        }, {"$set": {"status": "cancelled"}})
        await interaction.followup.send("Reminder cancelled." if result.modified_count else
                                        "That reminder is no longer scheduled.", ephemeral=True)


class ReminderPanel(discord.ui.View):
    def __init__(self, cog, user_id, rows):
        super().__init__(timeout=300)
        self.user_id = user_id
        select = discord.ui.Select(placeholder="Choose a reminder to manage", options=[
            discord.SelectOption(label=row["text"][:100], value=str(row["_id"]),
                                 description=("Paused · " + schedule_label(row["recurrence"])
                                              if row["status"] == "paused" else
                                              schedule_label(row["recurrence"]) if row.get("recurrence") else
                                              str(row["due_at"]))[:100]) for row in rows
        ])
        async def pick(interaction):
            if interaction.user.id != user_id:
                await interaction.response.send_message("Open your own reminder panel.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            row = await asyncio.to_thread(cog.reminders.find_one, {
                "_id": ObjectId(select.values[0]), "user_id": str(user_id), "status": {"$in": ["scheduled", "paused"]},
            })
            if not row:
                await interaction.followup.send("That reminder is no longer scheduled.", ephemeral=True)
                return
            due = aware(row["due_at"])
            timing = "Paused" if row["status"] == "paused" else f"<t:{int(due.timestamp())}:F>"
            recurrence = row.get("recurrence")
            detail = timing + (f" · {schedule_label(recurrence)}" if recurrence else "")
            await interaction.followup.send(f"{row['text']}\n{detail}",
                                            view=SeriesControls(row) if recurrence else ReminderControls(row), ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())
        select.callback = pick
        self.add_item(select)


class SnoozeButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"reminder:snooze:(?P<id>[a-f0-9]{24}):(?P<delivery>[a-f0-9]{32}):(?P<minutes>10|60)"):
    def __init__(self, reminder_id, delivery_id, minutes):
        self.reminder_id, self.delivery_id, self.minutes = str(reminder_id), delivery_id, int(minutes)
        super().__init__(discord.ui.Button(label=f"Snooze {minutes}m",
            custom_id=f"reminder:snooze:{self.reminder_id}:{delivery_id}:{minutes}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"], match["delivery"], match["minutes"])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        from cogs.remindme import ACTIVE_STATUSES, MAX_PENDING_PER_USER
        reminders = interaction.client.get_cog("RemindMe").reminders
        count = await asyncio.to_thread(reminders.count_documents,
                                       {"user_id": str(interaction.user.id), "status": {"$in": list(ACTIVE_STATUSES)}})
        if count >= MAX_PENDING_PER_USER:
            await interaction.followup.send("Your reminder queue is full. Cancel a pending reminder before snoozing this one.", ephemeral=True)
            return
        due = datetime.now(timezone.utc) + timedelta(minutes=self.minutes)
        result = await asyncio.to_thread(reminders.update_one, {
            "_id": ObjectId(self.reminder_id), "user_id": str(interaction.user.id),
            "status": "delivered", "delivery_id": self.delivery_id,
        }, {"$set": {"status": "scheduled", "due_at": due}, "$unset": {"delivery_id": ""}})
        await interaction.followup.send(f"Reminder snoozed until <t:{int(due.timestamp())}:t>." if result.modified_count
                                        else "This reminder has already been changed. Open /remindme to manage it.",
                                        ephemeral=True)


def snooze_view(row):
    view = discord.ui.View(timeout=None)
    for minutes in (10, 60):
        view.add_item(SnoozeButton(row["_id"], row["delivery_id"], minutes))
    return view


class SeriesScheduleModal(discord.ui.Modal, title="Edit recurring reminder"):
    days = discord.ui.TextInput(label="Weekdays", placeholder="Mon,Wed,Fri", max_length=70)
    clock = discord.ui.TextInput(label="Local time (HH:MM)", placeholder="18:30", max_length=5)
    zone = discord.ui.TextInput(label="IANA timezone", placeholder="America/Bogota", max_length=64)

    def __init__(self, row, delivery=None):
        super().__init__()
        self.row, self.delivery = row, delivery
        schedule = row["recurrence"]
        self.days.default = ",".join(WEEKDAYS[day][:3] for day in schedule["days"])
        self.clock.default = schedule["clock"]
        self.zone.default = schedule["timezone"]

    async def on_submit(self, interaction):
        if str(interaction.user.id) != self.row["user_id"]:
            await interaction.response.send_message("Open your own reminder to edit it.", ephemeral=True)
            return
        try:
            schedule = parse_schedule(str(self.days), str(self.clock), str(self.zone))
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog("RemindMe")
        result = await cog.update_series(self.row, "change", delivery=self.delivery, recurrence=schedule)
        await interaction.followup.send(result, ephemeral=True)


class SeriesControls(discord.ui.View):
    def __init__(self, row):
        super().__init__(timeout=300)
        self.row = row
        buttons = [("Edit schedule", "change"), ("Cancel series", "cancel")]
        if row["status"] == "paused":
            buttons.insert(0, ("Resume series", "resume"))
        else:
            buttons[:0] = [("Skip next", "skip"), ("Pause series", "pause")]
        for label, action in buttons:
            button = discord.ui.Button(label=label)

            async def choose(interaction, choice=action):
                if choice == "change":
                    await interaction.response.send_modal(SeriesScheduleModal(row))
                    return
                await interaction.response.defer(ephemeral=True, thinking=True)
                cog = interaction.client.get_cog("RemindMe")
                result = await cog.update_series(row, choice)
                await interaction.followup.send(result, ephemeral=True)

            button.callback = choose
            self.add_item(button)

    async def interaction_check(self, interaction):
        if str(interaction.user.id) != self.row["user_id"]:
            await interaction.response.send_message("This reminder belongs to another user.", ephemeral=True)
            return False
        return True


class RecurrenceButton(discord.ui.DynamicItem[discord.ui.Button],
                       template=r"reminder:series:(?P<id>[a-f0-9]{24}):(?P<delivery>[a-f0-9]{32}):(?P<action>skip|pause|change)"):
    LABELS = {"skip": "Skip next", "pause": "Pause series", "change": "Edit schedule"}

    def __init__(self, identifier, delivery, action):
        self.identifier, self.delivery, self.action = str(identifier), delivery, action
        super().__init__(discord.ui.Button(label=self.LABELS[action],
            custom_id=f"reminder:series:{self.identifier}:{delivery}:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"], match["delivery"], match["action"])

    async def callback(self, interaction):
        cog = interaction.client.get_cog("RemindMe")
        query = {"_id": ObjectId(self.identifier), "user_id": str(interaction.user.id),
                 "last_delivery_id": self.delivery, "status": "scheduled", "recurrence": {"$exists": True}}
        if self.action != "change":
            await interaction.response.defer(ephemeral=True, thinking=True)
        row = await asyncio.to_thread(cog.reminders.find_one, query)
        if not row:
            send = interaction.response.send_message if self.action == "change" else interaction.followup.send
            await send("This occurrence is no longer current. Open /remindme to manage the series.", ephemeral=True)
            return
        if self.action == "change":
            await interaction.response.send_modal(SeriesScheduleModal(row, self.delivery))
            return
        result = await cog.update_series(row, self.action, delivery=self.delivery)
        await interaction.followup.send(result, ephemeral=True)


def recurring_view(row):
    view = discord.ui.View(timeout=None)
    for action in ("skip", "pause", "change"):
        view.add_item(RecurrenceButton(row["_id"], row["delivery_id"], action))
    return view
