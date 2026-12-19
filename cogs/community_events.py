"""Discord sessions, confirmed waitlist invitations, and blind polls."""
import asyncio
from datetime import datetime, timedelta
import logging
from uuid import uuid4

import discord
from discord.ext import commands, tasks
from pymongo import ReturnDocument

from tools.community_events import change, checkin_action, future_time, poll_action, poll_options, session_action, shorten, tally, utcnow


log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()


def discord_time(value, format="F"):
    return f"<t:{int(datetime.fromisoformat(value).timestamp())}:{format}>"


def announcement(row):
    return f"https://discord.com/channels/{row['guild_id']}/{row['channel_id']}/{row['message_id']}"


def session_card(row):
    status = row["state"].title()
    if row["state"] == "open":
        status = "In progress" if utcnow().isoformat() >= row["starts"] else "Registration open"
    card = discord.Embed(title=row["title"], description=row["description"] or None, color=discord.Color.blurple())
    card.add_field(name="Session time", value=f"{discord_time(row['starts'])} · ends {discord_time(row['ends'], 't')}", inline=False)
    card.add_field(name="Confirmed places", value=f"{len(row['attendees'])}/{row['capacity']}")
    card.add_field(name="Waitlist", value=str(len(row["waiting"])))
    card.add_field(name="Status", value=status)
    if window := row.get("checkin"):
        when = (f"closes {discord_time(window['closes'], 't')}" if row["state"] == "open"
                and utcnow().isoformat() < window["closes"] else "closed")
        card.add_field(name="Attendance", value=f"{len(window['present'])}/{len(window['registered'])} checked in "
                       f"· {when}", inline=False)
    card.set_footer(text=f"Session · {row['_id']}")
    return card


def poll_card(row):
    lines = []
    closed = row["state"] == "closed"
    counts = tally(row) if closed else []
    total = sum(counts)
    for i, option in enumerate(row["options"]):
        result = f" — **{counts[i]}** ({counts[i] / total:.1%})" if total else (" — 0" if closed else "")
        lines.append(f"**{i + 1}.** {discord.utils.escape_markdown(option)}{result}")
    card = discord.Embed(title=row["title"], description="\n".join(lines), color=discord.Color.blurple())
    if row["state"] == "open":
        card.add_field(name="Closes", value=f"{discord_time(row['closes'])} · {discord_time(row['closes'], 'R')}", inline=False)
        card.add_field(name="Voting", value="Choose one answer. You can change it before closing. Results are hidden until the poll closes.", inline=False)
    elif closed:
        card.add_field(name="Total ballots", value=str(total))
        if total:
            winners = [i for i, count in enumerate(counts) if count == max(counts)]
            card.add_field(name="Tied for first" if len(winners) > 1 else "Top answer",
                           value=(", ".join(str(i + 1) for i in winners) if len(winners) > 1
                                  else discord.utils.escape_markdown(row["options"][winners[0]])), inline=False)
    else:
        card.add_field(name="Status", value="Cancelled")
    if row.get("role_id"):
        card.add_field(name="Voting role", value=f"<@&{row['role_id']}>")
    card.set_footer(text=f"Poll · {row['_id']}")
    return card


class EventButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"dcore-event:(?P<kind>session|poll):(?P<reference>[a-f0-9]{32}):(?P<action>join|leave|status|checkin|vote[0-9])"):
    def __init__(self, kind, reference, action):
        self.kind, self.reference, self.action = kind, reference, action
        actions = {"join": ("Join / Join waitlist", discord.ButtonStyle.success),
                   "leave": ("Leave", discord.ButtonStyle.secondary),
                   "status": ("My place", discord.ButtonStyle.secondary),
                   "checkin": ("Check in", discord.ButtonStyle.primary)}
        label, style = (f"Vote {int(action[-1]) + 1}", discord.ButtonStyle.primary) if action.startswith("vote") else actions[action]
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"dcore-event:{kind}:{reference}:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["kind"], match["reference"], match["action"])

    async def callback(self, interaction):
        if cog := interaction.client.get_cog("CommunityEvents"):
            await cog.event_button(interaction, self.kind, self.reference, self.action)


class SessionInvitation(discord.ui.DynamicItem[discord.ui.Button],
                        template=r"dcore-invite:(?P<reference>[a-f0-9]{32}):(?P<invite>[a-f0-9]{32}):(?P<action>accept|decline)"):
    def __init__(self, reference, invite, action):
        self.reference, self.invite, self.action = reference, invite, action
        style = discord.ButtonStyle.success if action == "accept" else discord.ButtonStyle.secondary
        super().__init__(discord.ui.Button(label=f"{action.title()} place", style=style,
                                           custom_id=f"dcore-invite:{reference}:{invite}:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["reference"], match["invite"], match["action"])

    async def callback(self, interaction):
        if cog := interaction.client.get_cog("CommunityEvents"):
            await cog.answer_invitation(interaction, self.reference, self.invite, self.action)


def invitation_view(reference, invite):
    view = discord.ui.View(timeout=None)
    for action in ("accept", "decline"):
        view.add_item(SessionInvitation(reference, invite["id"], action))
    return view


def public_view(kind, row):
    if row["state"] != "open":
        return None
    view = discord.ui.View(timeout=None)
    if kind == "poll":
        for i in range(len(row["options"])):
            view.add_item(EventButton(kind, row["_id"], f"vote{i}"))
    else:
        actions = ("leave", "status") if row.get("registration_closed") else ("join", "leave", "status")
        for action in actions:
            view.add_item(EventButton(kind, row["_id"], action))
        if row.get("checkin", {}).get("closes", "") > utcnow().isoformat():
            view.add_item(EventButton(kind, row["_id"], "checkin"))
    return view


class CommunityEvents(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.events = {"session": bot.db["community_sessions"], "poll": bot.db["community_polls"]}

    async def cog_load(self):
        for kind, collection in self.events.items():
            timestamp = "next_transition" if kind == "session" else "closes"
            await asyncio.to_thread(collection.create_index, [("state", 1), (timestamp, 1)])
            await asyncio.to_thread(collection.create_index, [("guild_id", 1), ("state", 1), (timestamp, 1)])
            await asyncio.to_thread(collection.create_index, [("needs_refresh", 1), ("refresh_after", 1)])
        await asyncio.to_thread(self.events["session"].create_index, [("state", 1), ("starts", 1)])
        self.bot.add_dynamic_items(EventButton, SessionInvitation)
        self.reconcile.start()

    def cog_unload(self):
        self.reconcile.cancel()
        self.bot.remove_dynamic_items(EventButton, SessionInvitation)

    async def cog_check(self, ctx):
        if ctx.guild is None:
            await ctx.send("Use this command in a server.", ephemeral=True)
            return False
        if ctx.interaction is None:
            await ctx.send(f"Use /{ctx.command.qualified_name} to continue privately.")
            return False
        return True

    @staticmethod
    def access(member, channel):
        return (member is not None and not member.bot and channel is not None
                and channel.permissions_for(member).view_channel)

    def get_channel(self, row):
        guild = self.bot.get_guild(int(row["guild_id"]))
        return guild.get_channel(int(row["channel_id"])) if guild else None

    async def read(self, kind, reference, guild_id=None):
        query = {"_id": reference.strip().lower()}
        if guild_id is not None:
            query["guild_id"] = str(guild_id)
        # Ballots are only needed for counting or saving a vote.
        projection = {"ballots": 0} if kind == "poll" else None
        return await asyncio.to_thread(self.events[kind].find_one, query, projection)

    async def _member(self, user_id, guild):
        try:
            return guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
        except discord.NotFound:
            return None

    @staticmethod
    def editor(member, row):
        return str(member.id) == row["organizer"] or member.guild_permissions.manage_events

    async def _modify(self, kind, row, action, uid="", *, option=None, invitation_id=None):
        query = {"_id": row["_id"], "guild_id": row["guild_id"]}
        def apply(current):
            if kind == "session":
                return session_action(current, action, uid, utcnow(), invitation_id)
            return poll_action(current, action, uid, utcnow(), option)
        return await asyncio.to_thread(change, self.events[kind], query, apply)

    async def _publish(self, kind, ctx, channel, fields):
        if (not isinstance(channel, discord.TextChannel) or channel.guild.id != ctx.guild.id
                or not self.access(ctx.author, channel) or not channel.permissions_for(ctx.author).send_messages):
            await ctx.send("Choose a text channel where you can post.", ephemeral=True)
            return
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            await ctx.send("I need View Channel, Send Messages, and Embed Links in that channel.", ephemeral=True)
            return
        now = utcnow().isoformat()
        row = {"_id": uuid4().hex, "guild_id": str(ctx.guild.id), "channel_id": str(channel.id),
               "organizer": str(ctx.author.id), "state": "open", "revision": 0,
               "created": now, "needs_refresh": True, "refresh_after": now, **fields}
        await asyncio.to_thread(self.events[kind].insert_one, row)
        try:
            message_id = await self.refresh(kind, row["_id"])
        except discord.HTTPException:
            message_id = None
        text = f"{kind.title()} created. [Open announcement]({announcement({**row, 'message_id': message_id})})" if message_id else (
            f"{kind.title()} saved. The bot will retry posting it. Reference: `{row['_id']}`")
        await ctx.send(text, ephemeral=True)

    async def refresh(self, kind, reference):
        collection = self.events[kind]
        now, lease = utcnow(), uuid4().hex
        guard = {"_id": reference, "needs_refresh": True, "refresh_after": {"$lte": now.isoformat()},
                 "$or": [{"refresh_lease_end": {"$exists": False}}, {"refresh_lease_end": {"$lte": now.isoformat()}}]}
        row = await asyncio.to_thread(
            collection.find_one_and_update, guard,
            {"$set": {"refresh_lease_end": (now + timedelta(seconds=75)).isoformat(), "refresh_token": lease}},
            return_document=ReturnDocument.AFTER,
        )
        if not row:
            return None
        selector = {"_id": reference, "refresh_token": lease}
        channel = self.get_channel(row)
        if channel is None:
            return None
        sent = row.get("message_id")
        card = session_card(row) if kind == "session" else poll_card(row)
        view = public_view(kind, row)
        try:
            if sent:
                await channel.get_partial_message(int(sent)).edit(embed=card, view=view, allowed_mentions=NO_MENTIONS)
            else:
                sent = await self._send_message(collection, selector, row, channel, card, view)
        except discord.NotFound:
            if sent and row["state"] == "open":
                await asyncio.to_thread(collection.update_one, selector,
                    {"$unset": {"message_id": "", "publish_attempted": "", "refresh_lease_end": ""},
                     "$inc": {"refresh_generation": 1},
                     "$set": {"refresh_after": (utcnow() + timedelta(seconds=90)).isoformat()}})
                return None
        except discord.HTTPException:
            await asyncio.to_thread(collection.update_one, selector,
                {"$set": {"refresh_after": (utcnow() + timedelta(minutes=2)).isoformat()},
                 "$unset": {"refresh_lease_end": ""}})
            raise
        finally:
            if sent and not row.get("message_id"):
                await asyncio.to_thread(collection.update_one, selector, {"$set": {"message_id": str(sent)}})
        await asyncio.to_thread(collection.update_one, {**selector, "revision": row["revision"]},
            {"$set": {"needs_refresh": False}, "$unset": {"refresh_lease_end": "", "refresh_token": ""}})
        await asyncio.to_thread(collection.update_one, selector, {"$unset": {"refresh_lease_end": "", "refresh_token": ""}})
        return sent

    async def _send_message(self, collection, selector, row, channel, card, view):
        if row.get("publish_attempted") and channel.permissions_for(channel.guild.me).read_message_history:
            async for prior in channel.history(limit=75):
                if prior.author.id == self.bot.user.id and any(embed.footer.text == card.footer.text for embed in prior.embeds):
                    await prior.edit(embed=card, view=view, allowed_mentions=NO_MENTIONS)
                    return str(prior.id)
        if row["state"] == "cancelled":
            return None
        await asyncio.to_thread(collection.update_one, selector, {"$set": {"publish_attempted": True}})
        message = await channel.send(embed=card, view=view, allowed_mentions=NO_MENTIONS,
                                     nonce=f"{row['_id'][:20]}{row.get('refresh_generation', 0):04x}")
        return str(message.id)

    @commands.hybrid_group(name="session", fallback="list", description="List or host server sessions with a waitlist")
    @commands.guild_only()
    async def session(self, ctx):
        await self._list(ctx, "session")

    @session.command(name="create", description="Publish a scheduled session with limited places")
    @commands.has_guild_permissions(manage_events=True)
    async def session_create(self, ctx, title: str, starts: str, capacity: int, duration_minutes: int = 120,
                             description: str = "", channel: discord.TextChannel | None = None):
        try:
            title = shorten(title, 100, "The title", required=True)
            description = shorten(description, 800, "The description")
            begins = future_time(starts, utcnow())
            if not 1 <= capacity <= 500 or not 1 <= duration_minutes <= 1440:
                raise ValueError("Choose 1–500 places and a duration of 1–1440 minutes.")
        except ValueError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        await self._publish("session", ctx, channel or ctx.channel, {
            "title": title, "description": description, "starts": begins.isoformat(),
            "ends": (begins + timedelta(minutes=duration_minutes)).isoformat(),
            "capacity": capacity, "attendees": [], "waiting": [], "invites": {}, "next_transition": begins.isoformat(),
        })

    @session.command(name="join", description="Confirm a place or join a session waitlist")
    async def session_join(self, ctx, reference: str):
        await self._command(ctx, "session", reference, "join")

    @session.command(name="leave", description="Give up your place or leave a session waitlist")
    async def session_leave(self, ctx, reference: str):
        await self._command(ctx, "session", reference, "leave")

    @session.command(name="status", description="Check your place, waitlist position, or invitation")
    async def session_status(self, ctx, reference: str):
        await self._command(ctx, "session", reference, "status")

    @session.command(name="end", description="Close one of your sessions early")
    async def session_end(self, ctx, reference: str):
        await self._command(ctx, "session", reference, "end")

    @session.command(name="cancel", description="Cancel one of your sessions")
    async def session_cancel(self, ctx, reference: str):
        await self._command(ctx, "session", reference, "cancel")

    @commands.hybrid_group(name="poll", fallback="list", description="Run or vote in server polls with private ballots")
    @commands.guild_only()
    async def poll(self, ctx):
        await self._list(ctx, "poll")

    @poll.command(name="create", description="Publish a poll that reveals results when it closes")
    @commands.has_guild_permissions(manage_events=True)
    async def poll_create(self, ctx, question: str, options: str, duration_minutes: int = 60,
                          role: discord.Role | None = None, channel: discord.TextChannel | None = None):
        try:
            title = shorten(question, 200, "The question", required=True)
            answers = poll_options(options)
            if not 1 <= duration_minutes <= 30 * 1440:
                raise ValueError("Choose a duration between 1 minute and 30 days.")
        except ValueError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        await self._publish("poll", ctx, channel or ctx.channel, {
            "title": title, "options": answers, "ballots": {}, "role_id": str(role.id) if role and not role.is_default() else None,
            "closes": (utcnow() + timedelta(minutes=duration_minutes)).isoformat(),
        })

    @poll.command(name="vote", description="Choose or change your vote by option number")
    async def poll_vote(self, ctx, reference: str, option: int):
        await self._command(ctx, "poll", reference, "vote", option=option - 1)

    @poll.command(name="results", description="View a poll and its results after it closes")
    async def poll_results(self, ctx, reference: str):
        await self._command(ctx, "poll", reference, "status")

    @poll.command(name="close", description="Close one of your polls and reveal its results")
    async def poll_close(self, ctx, reference: str):
        await self._command(ctx, "poll", reference, "close")

    @poll.command(name="cancel", description="Cancel a poll without releasing the results")
    async def poll_cancel(self, ctx, reference: str):
        await self._command(ctx, "poll", reference, "cancel")

    async def _list(self, ctx, kind):
        await ctx.defer(ephemeral=True)
        visible_channels = [str(channel.id) for channel in ctx.guild.text_channels if self.access(ctx.author, channel)]
        when = "starts" if kind == "session" else "closes"
        query = {"guild_id": str(ctx.guild.id), "channel_id": {"$in": visible_channels},
                 "state": "open", when: {"$gte": utcnow().isoformat()}}
        rows = await asyncio.to_thread(lambda: list(self.events[kind].find(query, {"ballots": 0, "invites": 0})
                                                   .sort(when, 1).limit(12)))
        card = discord.Embed(title="Upcoming sessions" if kind == "session" else "Open polls", color=discord.Color.blurple())
        for row in rows:
            link = f"[Open in Discord]({announcement(row)})" if row.get("message_id") else "Announcement pending"
            card.add_field(name=row["title"], value=f"{discord_time(row[when])} · {link}\n`{row['_id']}`", inline=False)
        if not rows:
            card.description = "There are no upcoming sessions in channels you can view." if kind == "session" else "There are no open polls in channels you can view."
        await ctx.send(embed=card, ephemeral=True, allowed_mentions=NO_MENTIONS)

    async def _command(self, ctx, kind, reference, action, *, option=None):
        await ctx.defer(ephemeral=True)
        row = await self.read(kind, reference, ctx.guild.id)
        if not row or not self.access(ctx.author, self.get_channel(row)):
            await ctx.send("That event is not available in channels you can view.", ephemeral=True)
            return
        await self.handle(ctx.send, ctx.author, kind, row, action, option=option)

    async def event_button(self, interaction, kind, reference, action):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not interaction.guild_id or not interaction.message:
            await interaction.followup.send("Open the original announcement to use these controls.", ephemeral=True)
            return
        row = await self.read(kind, reference, interaction.guild_id)
        if (not row or row.get("message_id") != str(interaction.message.id)
                or row.get("channel_id") != str(interaction.channel_id)
                or not self.access(interaction.user, self.get_channel(row))):
            await interaction.followup.send("This announcement is no longer available.", ephemeral=True)
            return
        option = None
        if kind == "poll":
            if not action.startswith("vote"):
                return
            option, action = int(action[-1]), "vote"
        elif action == "checkin":
            result = await self.checkin(row, "mark", interaction.user.id)
            await interaction.followup.send(result.message, ephemeral=True, allowed_mentions=NO_MENTIONS)
            return
        elif action not in {"join", "leave", "status"}:
            return
        await self.handle(interaction.followup.send, interaction.user, kind, row, action, option=option)

    async def checkin(self, row, action, user_id, minutes=15):
        return await asyncio.to_thread(change, self.events["session"],
                                       {"_id": row["_id"], "guild_id": row["guild_id"]},
                                       lambda latest: checkin_action(latest, action, str(user_id), utcnow(), minutes))

    async def handle(self, reply, member, kind, row, action, *, option=None):
        if action in {"end", "close", "cancel"} and not self.editor(member, row):
            await reply("Only the organizer or a member with Manage Events can do that.", ephemeral=True)
            return
        if kind == "poll" and action == "vote" and row.get("role_id") and not member.get_role(int(row["role_id"])):
            await reply("You do not currently have the role required to vote.", ephemeral=True)
            return
        uid = str(member.id)
        result = await self._modify(kind, row, action, uid, option=option)
        if action == "status" and result.row:
            if kind == "poll":
                await reply(embed=poll_card(result.row), ephemeral=True, allowed_mentions=NO_MENTIONS)
            else:
                await self.report_place(reply, result.row, uid)
            return
        await reply(result.message or "Your response was saved.", ephemeral=True, allowed_mentions=NO_MENTIONS)

    async def report_place(self, reply, row, uid):
        card = session_card(row)
        invite = row["invites"].get(uid)
        if row["state"] == "open" and invite and utcnow().isoformat() < invite["expires"]:
            value = f"A place is held for you until {discord_time(invite['expires'], 'R')}. Accept to confirm it."
            view = invitation_view(row["_id"], invite)
        elif row["state"] == "cancelled":
            value, view = "The session was cancelled and all places were released.", None
        elif uid in row["attendees"]:
            value, view = ("You have a confirmed place." if row["state"] == "open" else "You had a confirmed place."), None
        elif uid in row["waiting"]:
            value, view = f"You are number {row['waiting'].index(uid) + 1} on the waitlist.", None
        else:
            value, view = "You have no registered place.", None
        card.add_field(name="My place", value=value, inline=False)
        if view:
            await reply(embed=card, view=view, ephemeral=True, allowed_mentions=NO_MENTIONS)
        else:
            await reply(embed=card, ephemeral=True, allowed_mentions=NO_MENTIONS)

    async def answer_invitation(self, interaction, reference, invite, action):
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.read("session", reference)
        uid = str(interaction.user.id)
        if not row or interaction.user.bot or row["invites"].get(uid, {}).get("id") != invite:
            await interaction.followup.send("This invitation has expired or does not belong to you.", ephemeral=True)
            return
        channel = self.get_channel(row)
        try:
            member = await self._member(uid, channel.guild) if channel else None
        except discord.HTTPException:
            await interaction.followup.send("Discord could not verify your membership. Try again before the invitation expires.", ephemeral=True)
            return
        if not self.access(member, channel):
            await interaction.followup.send("You no longer have access to this session.", ephemeral=True)
            return
        result = await self._modify("session", row, action, uid, invitation_id=invite)
        await interaction.followup.send(result.message, ephemeral=True, allowed_mentions=NO_MENTIONS)

    @tasks.loop(seconds=20)
    async def reconcile(self):
        try:
            for kind, collection in self.events.items():
                field = "next_transition" if kind == "session" else "closes"
                now = utcnow().isoformat()
                due = await asyncio.to_thread(lambda: list(collection.find(
                    {"state": "open", field: {"$lte": now}}, {"guild_id": 1}).sort(field, 1).limit(25)))
                for row in due:
                    await self._modify(kind, row, "tick")
                refresh = await asyncio.to_thread(lambda: list(collection.find(
                    {"needs_refresh": True, "refresh_after": {"$lte": now},
                     "$or": [{"refresh_lease_end": {"$exists": False}}, {"refresh_lease_end": {"$lte": now}}]},
                    {"_id": 1}).sort("refresh_after", 1).limit(25)))
                for row in refresh:
                    try:
                        await self.refresh(kind, row["_id"])
                    except discord.HTTPException:
                        log.debug("Discord has not refreshed %s %s yet", kind, row["_id"])
            await self.notify_waitlist()
        except Exception:
            log.exception("Unable to reconcile community events")

    @reconcile.before_loop
    async def before_reconcile(self):
        await self.bot.wait_until_ready()

    async def notify_waitlist(self):
        collection = self.events["session"]
        stamp = utcnow().isoformat()
        pending = [
            {"$match": {"state": "open", "starts": {"$gt": stamp}, "invites": {"$ne": {}}}},
            {"$project": {"guild_id": 1, "channel_id": 1, "title": 1, "message_id": 1,
                          "candidate": {"$objectToArray": "$invites"}}},
            {"$unwind": "$candidate"},
            {"$match": {"candidate.v.notified": False, "candidate.v.expires": {"$gt": stamp},
                        "candidate.v.notify_after": {"$lte": stamp}}},
            {"$sort": {"candidate.v.notify_after": 1, "_id": 1}},
            {"$limit": 25},
        ]
        rows = await asyncio.to_thread(lambda: list(collection.aggregate(pending)))
        for row in rows:
            uid, invite = row["candidate"]["k"], row["candidate"]["v"]
            path = f"invites.{uid}"
            guard = {"_id": row["_id"], "state": "open", "starts": {"$gt": stamp},
                     f"{path}.id": invite["id"], f"{path}.notified": False,
                     f"{path}.notify_after": {"$lte": stamp}, f"{path}.expires": {"$gt": stamp}}
            result = await asyncio.to_thread(collection.update_one, guard,
                {"$set": {f"{path}.notify_after": (utcnow() + timedelta(minutes=2)).isoformat()},
                 "$inc": {"revision": 1}})
            if not result.modified_count:
                continue
            channel = self.get_channel(row)
            if channel is None:
                continue
            try:
                member = await self._member(uid, channel.guild)
            except discord.HTTPException:
                continue
            if not self.access(member, channel):
                await self._modify("session", row, "decline", uid, invitation_id=invite["id"])
                continue
            if utcnow().isoformat() >= invite["expires"]:
                continue
            card = discord.Embed(title=f"Your place is available · {row['title']}",
                description=f"Accept by {discord_time(invite['expires'])}. The place will pass to the next person if you decline or the invitation expires.",
                color=discord.Color.blurple())
            if row.get("message_id"):
                card.url = announcement(row)
            try:
                await member.send(embed=card, view=invitation_view(row["_id"], invite),
                                  nonce=invite["id"][:24], allowed_mentions=NO_MENTIONS)
            except discord.Forbidden:
                # The same pending offer stays accessible via My place.
                pass
            except discord.HTTPException:
                continue
            await asyncio.to_thread(collection.update_one, {"_id": row["_id"], f"{path}.id": invite["id"]},
                {"$set": {f"{path}.notified": True}, "$inc": {"revision": 1}})


async def setup(bot):
    await bot.add_cog(CommunityEvents(bot))
