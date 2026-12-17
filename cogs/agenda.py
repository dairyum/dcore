"""One server agenda and private, permission-checked event reminders."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Literal
from uuid import uuid4

import discord
from discord.ext import commands, tasks
from pymongo import ReturnDocument


KINDS = ("giveaways", "rain", "trivia", "launches", "sessions")
SOURCE = dict(zip(KINDS, ("token_giveaways", "rain_schedules", "trivia_sessions", "novo_launches", "community_sessions")))
log = logging.getLogger(__name__)


def utc():
    return datetime.now(timezone.utc)


def date(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def event_from(kind, row, now):
    prefix, title = "Starts", None
    if kind == "launches":
        if row.get("cancelled"):
            return None
        guild, channel, when, title = row["guild"], row.get("channel"), row.get("starts"), row.get("name")
    else:
        guild, channel = row.get("guild_id"), row.get("channel_id")
        if kind == "giveaways":
            if row.get("state") != "open":
                return None
            when, title, prefix = row.get("end"), f"{row.get('token', '')} giveaway", "Closes"
        elif kind == "rain":
            if not row.get("active") or (row.get("paused") and not row.get("current_window_end")):
                return None
            when = row.get("current_window_end") or row.get("next_run")
            prefix = "Closes" if row.get("current_window_end") else "Starts"
            title = f"{row.get('token_symbol', '')} activity rain"
        elif kind == "trivia":
            if row.get("state") != "open":
                return None
            when, title, prefix = row.get("ends"), f"Trivia · round {row.get('round', 0) + 1}", "Closes"
        else:
            if row.get("state") != "open":
                return None
            when, title = row.get("starts"), row.get("title")
    at = date(when)
    if at is None or at <= now or not guild or not channel:
        return None
    message_id = row.get("message_id") or (row.get("message") if kind == "launches" else None)
    url = f"https://discord.com/channels/{guild}/{channel}" + (f"/{message_id}" if message_id else "")
    return {"kind": kind, "source_id": row["_id"], "title": str(title or "Event")[:90], "at": at, "phase": prefix,
            "guild_id": str(guild), "channel_id": str(channel), "url": url}


def list_events(db, guild, channels, kind, now):
    iso = now.isoformat()
    sources = {
        "giveaways": ({"guild_id": guild, "channel_id": {"$in": channels}, "state": "open", "end": {"$gt": iso}}, "end"),
        "rain": ({"guild_id": str(guild), "channel_id": {"$in": [*channels, *(str(cid) for cid in channels)]},
                  "active": True, "$or": [{"current_window_end": {"$gt": iso}},
                                          {"paused": {"$ne": True}, "next_run": {"$gt": iso}}]}, "next_run"),
        "trivia": ({"guild_id": guild, "channel_id": {"$in": channels}, "state": "open", "ends": {"$gt": iso}}, "ends"),
        "launches": ({"guild": guild, "channel": {"$in": channels}, "cancelled": {"$ne": True}, "starts": {"$gt": iso}}, "starts"),
        "sessions": ({"guild_id": str(guild), "channel_id": {"$in": [str(cid) for cid in channels]},
                      "state": "open", "starts": {"$gt": iso}}, "starts"),
    }
    events = []
    for key in ((kind,) if kind != "all" else KINDS):
        query, order = sources[key]
        for row in db[SOURCE[key]].find(query).sort(order, 1).limit(25):
            event = event_from(key, row, now)
            if event:
                events.append(event)
    return sorted(events, key=lambda event: event["at"])[:25]


def accessible(guild, member, channel_id):
    channel = guild.get_channel_or_thread(int(channel_id))
    if not channel:
        return False
    permissions = channel.permissions_for(member)
    if isinstance(channel, discord.Thread) and channel.is_private():
        return permissions.view_channel and (permissions.manage_threads or channel.get_member(member.id) is not None)
    return permissions.view_channel


class AgendaMenu(discord.ui.View):
    def __init__(self, cog, owner, events, lead):
        super().__init__(timeout=300)
        self.cog, self.owner, self.events, self.lead = cog, owner, events, lead
        picker = discord.ui.Select(placeholder="Choose an event to open its card", options=[
            discord.SelectOption(label=event["title"], value=str(index),
                                 description=f"{event['phase']} {event['at'].strftime('%d %b %H:%M UTC')}")
            for index, event in enumerate(events)])
        picker.callback = self.pick
        self.add_item(picker)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.owner:
            return True
        await interaction.response.send_message("Open your own /agenda.", ephemeral=True)
        return False

    async def pick(self, interaction):
        event = self.events[int(interaction.data["values"][0])]
        if not accessible(interaction.guild, interaction.user, event["channel_id"]):
            await interaction.response.send_message("That event is unavailable to you.", ephemeral=True)
            return
        view = discord.ui.View(timeout=300)
        view.add_item(discord.ui.Button(label="Open event", url=event["url"]))
        for label, method in (("Remind me", self.cog.subscribe), ("Cancel reminder", self.cog.unsubscribe)):
            button = discord.ui.Button(label=label)

            async def update(click, action=method):
                if click.user.id != self.owner:
                    await click.response.send_message("Open your own /agenda.", ephemeral=True)
                    return
                await action(click, event, self.lead)

            button.callback = update
            view.add_item(button)
        await interaction.response.send_message(embed=discord.Embed(title=event["title"],
            description=f"{event['phase']} <t:{int(event['at'].timestamp())}:F>\n"
                        f"Reminder · {self.lead} minutes before the event time."), view=view, ephemeral=True)


class CommunityAgenda(commands.Cog):
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows = self.db["agenda_reminders"]

    async def cog_load(self):
        await asyncio.to_thread(self.rows.create_index, [("status", 1), ("due", 1)])
        await asyncio.to_thread(self.rows.create_index, "expires", expireAfterSeconds=0)
        self.deliver.start()

    def cog_unload(self):
        self.deliver.cancel()

    @commands.hybrid_command(name="agenda", description="Browse this server's events and set private reminders")
    @commands.guild_only()
    async def agenda(self, ctx, event_type: Literal["all", "giveaways", "rain", "trivia", "launches", "sessions"] = "all",
                     remind_before: Literal[5, 15, 60] = 15):
        if not ctx.interaction:
            await ctx.send("Use /agenda to browse your events privately.")
            return
        await ctx.defer(ephemeral=True)
        channel_ids = [channel.id for channel in [*ctx.guild.text_channels, *ctx.guild.threads]
                       if accessible(ctx.guild, ctx.author, channel.id)]
        events = await asyncio.to_thread(list_events, self.db, ctx.guild.id, channel_ids, event_type, utc())
        embed = discord.Embed(title=f"{ctx.guild.name[:220]} · Agenda", color=0x263C50)
        embed.description = "\n".join(f"**{event['title'][:55]}** · {event['phase'].lower()} "
            f"<t:{int(event['at'].timestamp())}:R>" for event in events) or "No upcoming or active events match this filter."
        if events:
            await ctx.send(embed=embed, view=AgendaMenu(self, ctx.author.id, events, remind_before), ephemeral=True)
        else:
            await ctx.send(embed=embed, ephemeral=True)

    @staticmethod
    def key(event, user):
        at = int(event["at"].timestamp()) if event["kind"] in ("rain", "trivia") else 0
        return f"{user}:{event['kind']}:{event['source_id']}:{at}"

    async def current(self, event, now):
        row = await asyncio.to_thread(self.db[SOURCE[event["kind"]]].find_one, {"_id": event["source_id"]})
        updated = event_from(event["kind"], row, now) if row else None
        if updated and (updated["guild_id"] != event["guild_id"] or (
            event["kind"] in ("rain", "trivia") and updated["at"] != date(event["at"])
        )):
            return None
        return updated

    async def subscribe(self, interaction, event, lead):
        await interaction.response.defer(ephemeral=True)
        current = utc()
        event = await self.current(event, current)
        if not event or not accessible(interaction.guild, interaction.user, event["channel_id"]):
            await interaction.followup.send("That event ended or is unavailable to you.", ephemeral=True)
            return
        due = max(current, event["at"] - timedelta(minutes=lead))
        await asyncio.to_thread(self.rows.update_one, {"_id": self.key(event, interaction.user.id)}, {"$set": {
            **event, "user_id": str(interaction.user.id), "lead": lead, "due": due, "status": "waiting",
            "version": uuid4().hex, "expires": event["at"] + timedelta(days=2),
        }, "$unset": {"lease_until": ""}}, upsert=True)
        await interaction.followup.send(f"Reminder set for <t:{int(due.timestamp())}:R>. Keep your Discord DMs open.", ephemeral=True)

    async def unsubscribe(self, interaction, event, lead):
        await interaction.response.defer(ephemeral=True)
        await asyncio.to_thread(self.rows.delete_one, {"_id": self.key(event, interaction.user.id)})
        await interaction.followup.send("Reminder cancelled.", ephemeral=True)

    @tasks.loop(seconds=15)
    async def deliver(self):
        now = utc()
        due = {"status": "waiting", "due": {"$lte": now}, "expires": {"$gt": now},
               "$or": [{"lease_until": {"$exists": False}}, {"lease_until": {"$lte": now}}]}
        try:
            candidates = await asyncio.to_thread(lambda: list(self.rows.find(due, {"_id": 1}).sort("due", 1).limit(20)))
            for item in candidates:
                lease = now + timedelta(minutes=2)
                row = await asyncio.to_thread(self.rows.find_one_and_update, {"_id": item["_id"], **due},
                    {"$set": {"lease_until": lease}}, return_document=ReturnDocument.AFTER)
                if row:
                    await self.deliver_one(row, now)
        except Exception:
            log.exception("Agenda reminders will retry")

    async def deliver_one(self, row, now):
        key = {"_id": row["_id"], "version": row["version"], "lease_until": row["lease_until"]}
        event = await self.current(row, now)
        guild = self.bot.get_guild(int(row["guild_id"]))
        if not event or guild is None:
            await asyncio.to_thread(self.rows.update_one, key, {"$set": {"status": "skipped"}})
            return
        due = event["at"] - timedelta(minutes=row["lead"])
        if due > now:
            await asyncio.to_thread(self.rows.update_one, key, {"$set": {"due": due, "at": event["at"],
                "expires": event["at"] + timedelta(days=2)}, "$unset": {"lease_until": ""}})
            return
        try:
            member = guild.get_member(int(row["user_id"])) or await guild.fetch_member(int(row["user_id"]))
            if await asyncio.to_thread(self.rows.find_one, key, {"_id": 1}) and accessible(guild, member, event["channel_id"]):
                await member.send(embed=discord.Embed(title=f"Agenda reminder · {event['title']}", url=event["url"],
                    description=f"**{guild.name}** · {event['phase'].lower()} <t:{int(event['at'].timestamp())}:R>"),
                    allowed_mentions=discord.AllowedMentions.none(), nonce=row["version"][:25])
                status = "sent"
            else:
                status = "skipped"
        except (discord.Forbidden, discord.NotFound):
            status = "skipped"
        except discord.HTTPException:
            return
        await asyncio.to_thread(self.rows.update_one, key, {"$set": {"status": status}})

    @deliver.before_loop
    async def before_deliver(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(CommunityAgenda(bot))
