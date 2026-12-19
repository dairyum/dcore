"""Private incident rooms with explicitly published updates."""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import discord
from discord.ext import commands

from cogs.community_controls import NO_MENTIONS, private


def room_permissions(guild, author, support_role):
    staff = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    result = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: staff, author: staff}
    if support_role and support_role != guild.default_role:
        result[support_role] = staff
    return result


def body(value, maximum):
    value = value.strip()
    if not 1 <= len(value) <= maximum:
        raise ValueError(f"Use 1–{maximum} characters.")
    return value


class IncidentRooms(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.rooms = bot.db["incident_rooms"]

    async def _room(self, ctx, *, admin=False, active=False):
        if not ctx.guild or not isinstance(ctx.channel, discord.TextChannel):
            await ctx.send("Use this command inside an incident room.", allowed_mentions=NO_MENTIONS)
            return None
        row = await asyncio.to_thread(self.rooms.find_one, {"_id": str(ctx.channel.id), "guild_id": str(ctx.guild.id)})
        if not row:
            await ctx.send("This is not a DCORE incident room.", allowed_mentions=NO_MENTIONS)
            return None
        perms = ctx.channel.permissions_for(ctx.author)
        staff = row.get("support_role_id") and ctx.author.get_role(row["support_role_id"])
        if not perms.view_channel or not (
            ctx.author.guild_permissions.manage_guild or (not admin and staff)
        ):
            await ctx.send("You don't have permission to manage this incident.", allowed_mentions=NO_MENTIONS)
            return None
        if active and row["status"] != "open":
            await ctx.send("This incident is closed.", allowed_mentions=NO_MENTIONS)
            return None
        return row

    @commands.group(name="incident", invoke_without_command=True)
    async def incident(self, ctx):
        """View the timeline in the current private incident room."""
        row = await self._room(ctx)
        if not row:
            return
        lines = [f"{str(item['at'])[:16]} UTC · {item['text'][:140]}" for item in row["timeline"][-8:]]
        await private(ctx, f"**{row['title']}** · {row['status'].title()}\n" + "\n".join(lines))

    @incident.command(name="open")
    @commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
    async def incident_open(self, ctx, *, title: str):
        """Create a private incident room with the server's support role."""
        if not ctx.guild or not ctx.author.guild_permissions.manage_guild:
            return await ctx.send("Manage Server is required to open an incident.", allowed_mentions=NO_MENTIONS)
        try:
            title = body(title, 85)
        except ValueError as exc:
            return await private(ctx, str(exc))
        guild = ctx.guild
        if not guild.me or not guild.me.guild_permissions.manage_channels:
            return await private(ctx, "DCORE needs Manage Channels to create the room.")
        config = await asyncio.to_thread(self.bot.db["ticket_config"].find_one, {"guild_id": str(guild.id)})
        support = guild.get_role((config or {}).get("support_role_id") or 0)
        if support == guild.default_role:
            support = None
        channel = await guild.create_text_channel(f"incident-{uuid4().hex[:8]}",
                                                  overwrites=room_permissions(guild, ctx.author, support),
                                                  reason="DCORE incident room")
        try:
            await asyncio.to_thread(self.rooms.insert_one, {
                "_id": str(channel.id), "guild_id": str(guild.id), "title": title, "status": "open",
                "support_role_id": support.id if support else None,
                "timeline": [self._entry(ctx, "Incident opened.")],
            })
        except Exception:
            await channel.delete(reason="Incident could not be saved")
            raise
        command = ctx.clean_prefix + "incident"
        await channel.send(f"**{title}**\nUse `{command} note …` to record updates and "
                           f"`{command} draft …` to prepare a public notice. Server administrators can access this room.",
                           allowed_mentions=NO_MENTIONS)
        await private(ctx, f"Incident opened in {channel.mention}.")

    @staticmethod
    def _entry(ctx, text):
        return {"at": datetime.now(timezone.utc).isoformat(), "actor": str(ctx.author.id), "text": text}

    async def _append(self, ctx, row, text, **changes):
        result = await asyncio.to_thread(self.rooms.update_one, {"_id": row["_id"], "status": "open"}, {
            "$set": changes,
            "$push": {"timeline": {"$each": [self._entry(ctx, text)], "$slice": -100}},
        })
        return bool(result.modified_count)

    @incident.command(name="note")
    async def incident_note(self, ctx, *, text: str):
        """Add a staff-only timeline entry."""
        row = await self._room(ctx, active=True)
        if not row:
            return
        try:
            text = body(text, 500)
        except ValueError as exc:
            return await private(ctx, str(exc))
        saved = await self._append(ctx, row, text)
        await ctx.send("Note saved." if saved else "This incident is closed.", allowed_mentions=NO_MENTIONS)

    @incident.command(name="draft")
    async def incident_draft(self, ctx, *, text: str):
        """Review a proposed public notice inside the private room."""
        row = await self._room(ctx, active=True)
        if not row:
            return
        try:
            text = body(text, 900)
        except ValueError as exc:
            return await private(ctx, str(exc))
        draft = {"id": str(ctx.message.id), "state": "ready", "text": text}
        edited = await asyncio.to_thread(self.rooms.update_one, {
            "_id": row["_id"], "status": "open", "draft.state": {"$ne": "sending"},
        }, {"$set": {"draft": draft}})
        if not edited.modified_count:
            return await ctx.send("Check the status of the previous notice before drafting again.", allowed_mentions=NO_MENTIONS)
        await ctx.send(embed=discord.Embed(title="Public notice preview", description=text),
                       allowed_mentions=NO_MENTIONS)
        await ctx.send(f"Review this preview. To publish it, an admin uses "
                       f"`{ctx.clean_prefix}incident publish #channel {draft['id']}`.", allowed_mentions=NO_MENTIONS)

    @incident.command(name="publish")
    async def incident_publish(self, ctx, channel: discord.TextChannel, draft_id: str):
        """Publish the specific preview you reviewed to the selected channel."""
        row = await self._room(ctx, admin=True, active=True)
        if not row:
            return
        draft = row.get("draft") or {}
        if draft.get("id") != draft_id or draft.get("state") != "ready":
            return await ctx.send("That draft changed or is no longer available to publish.", allowed_mentions=NO_MENTIONS)
        actor_perms, bot_perms = channel.permissions_for(ctx.author), channel.permissions_for(ctx.guild.me)
        if (channel.guild.id != ctx.guild.id or channel.id == ctx.channel.id
                or not (actor_perms.view_channel and actor_perms.send_messages
                        and bot_perms.view_channel and bot_perms.send_messages and bot_perms.embed_links)):
            return await ctx.send("Choose another channel where you and DCORE can post.", allowed_mentions=NO_MENTIONS)
        claim = {"_id": row["_id"], "status": "open", "draft.id": draft_id, "draft.state": "ready"}
        locked = await asyncio.to_thread(self.rooms.update_one, claim, {"$set": {"draft.state": "sending"}})
        if not locked.modified_count:
            return await ctx.send("This notice was already claimed or changed.", allowed_mentions=NO_MENTIONS)
        claim["draft.state"] = "sending"
        try:
            post = await channel.send(embed=discord.Embed(title="DCORE · Service update", description=draft["text"]),
                                      allowed_mentions=NO_MENTIONS)
        except (discord.Forbidden, discord.NotFound):
            await asyncio.to_thread(self.rooms.update_one, claim, {"$set": {"draft.state": "ready"}})
            return await ctx.send("Discord rejected the notice. Review channel access.", allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            return await ctx.send("Delivery could not be confirmed. Check the destination before posting manually.",
                                  allowed_mentions=NO_MENTIONS)
        claim.pop("status")
        await asyncio.to_thread(self.rooms.update_one, claim, {
            "$set": {"draft.state": "published", "draft.message_id": str(post.id)},
            "$push": {"timeline": {"$each": [self._entry(ctx, f"Public notice sent to channel {channel.id}.")],
                                   "$slice": -100}},
        })
        await ctx.send("Notice published.", allowed_mentions=NO_MENTIONS)

    @incident.command(name="close")
    async def incident_close(self, ctx):
        """Close the incident while keeping its private timeline."""
        row = await self._room(ctx, admin=True, active=True)
        if row:
            saved = await self._append(ctx, row, "Incident closed.", status="closed")
            await ctx.send("Incident closed." if saved else "This incident is already closed.", allowed_mentions=NO_MENTIONS)


async def setup(bot):
    await bot.add_cog(IncidentRooms(bot))
