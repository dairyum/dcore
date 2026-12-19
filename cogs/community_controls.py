"""Text-only community access reports, notification preferences and event check-in."""
import asyncio
from io import BytesIO

import discord
from discord.ext import commands

from tools.access_review import member_grants, role_grants
from tools.community_events import utcnow
from tools.quiet_hours import describe, schedule

NO_MENTIONS = discord.AllowedMentions.none()


async def private(ctx, text, *, file=None):
    send = ctx.author.send if ctx.guild else ctx.send
    kwargs = {"allowed_mentions": NO_MENTIONS}
    if file is not None:
        kwargs["file"] = file
    try:
        await send(text, **kwargs)
    except discord.HTTPException:
        if ctx.guild:
            await ctx.send("I couldn't send a DM. Enable server DMs and try again.", allowed_mentions=NO_MENTIONS)


async def private_report(ctx, title, lines, filename):
    payload = "\n".join([title, "", *lines])
    file = discord.File(BytesIO(payload.encode("utf-8")), filename=filename)
    try:
        await private(ctx, title, file=file)
    finally:
        file.close()


class CommunityControls(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="access")
    @commands.guild_only()
    async def access(self, ctx, member: discord.Member = None):
        """Audit DCORE permissions privately. Optionally mention a member."""
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.send("Manage Server is required.")
        guild = ctx.guild
        cfg = await asyncio.to_thread(self.bot.db["ticket_config"].find_one, {"guild_id": str(guild.id)})
        support_role = (cfg or {}).get("support_role_id")
        if member:
            lines = member_grants(self.bot, member, support_role) or ["No grants found for the covered actions."]
        else:
            lines = [f"Server owner: {guild.owner_id}", "Roles with grants:"]
            for role in guild.roles:
                grants = role_grants(role, support_role)
                if grants:
                    lines.append(f"- {role.name} ({role.id}): {', '.join(grants)}")
            if support_role and not guild.get_role(support_role):
                lines.append(f"Configured support role {support_role} no longer exists.")
            lines += ["", "Members with covered grants (cached members only):"]
            cached = guild.members
            for user in cached[:2000]:
                if not user.bot and (grants := member_grants(self.bot, user, support_role)):
                    lines.append(f"- {user.display_name} ({user.id})")
                    lines.extend(f"  {grant}" for grant in grants)
            if len(cached) > 2000 or not guild.chunked:
                lines.append("This member listing is partial. Use the command with a member mention for an individual review.")
        lines.append("Review roles, channel permissions and role hierarchy before performing a specific action.")
        await private_report(ctx, "DCORE access review", lines, "dcore-access.txt")

    @commands.group(name="quiet", invoke_without_command=True)
    async def quiet(self, ctx):
        """View your quiet hours for price and NFT collection alerts."""
        row = await asyncio.to_thread(self.bot.db["quiet_hours"].find_one, {"_id": str(ctx.author.id)})
        await private(ctx, describe(row))

    @quiet.command(name="set")
    async def quiet_set(self, ctx, start: str, end: str, offset: str = "UTC", category: str = "all"):
        """Set start, end, UTC offset and optionally price, nft or all."""
        try:
            settings = schedule(start, end, offset, category.lower())
        except ValueError as exc:
            return await private(ctx, str(exc))
        await asyncio.to_thread(self.bot.db["quiet_hours"].update_one, {"_id": str(ctx.author.id)},
                                {"$set": settings}, upsert=True)
        await asyncio.to_thread(self.bot.db["alert_digest_events"].update_many,
                                {"owner": str(ctx.author.id), "sent": False, "quiet": True},
                                {"$set": {"check_at": utcnow()}})
        await private(ctx, describe(settings) + " Receipts, security notices and scheduled reminders keep their usual delivery.")

    @quiet.command(name="off")
    async def quiet_off(self, ctx):
        """Disable quiet hours and release any pending quiet-hours alerts."""
        owner = str(ctx.author.id)
        await asyncio.to_thread(self.bot.db["quiet_hours"].delete_one, {"_id": owner})
        await asyncio.to_thread(self.bot.db["alert_digest_events"].update_many,
                                {"owner": owner, "sent": False, "quiet": True},
                                {"$set": {"check_at": utcnow()}})
        await private(ctx, "Quiet hours are off. Saved quiet-hours alerts will be sent in the next delivery run.")

    async def _session(self, ctx, reference):
        if not ctx.guild:
            await ctx.send("Use this command in the server that hosts the session.")
            return None, None
        cog = self.bot.get_cog("CommunityEvents")
        row = await cog.read("session", reference, ctx.guild.id) if cog else None
        if not row or not cog.access(ctx.author, cog.get_channel(row)):
            await ctx.send("That session is not available here.")
            return None, None
        return cog, row

    @commands.group(name="checkin", invoke_without_command=True)
    async def checkin(self, ctx, session_id: str = ""):
        """Record attendance for a confirmed event reservation."""
        if not session_id:
            return await ctx.send(f"Use `{ctx.clean_prefix}checkin SESSION_ID` or the **Check in** button.")
        cog, row = await self._session(ctx, session_id)
        if cog:
            result = await cog.checkin(row, "mark", ctx.author.id)
            await private(ctx, result.message)

    async def _manage_checkin(self, ctx, session_id, action, minutes=15):
        cog, row = await self._session(ctx, session_id)
        if not cog:
            return
        if not cog.editor(ctx.author, row):
            return await ctx.send("Only the organizer or someone with Manage Events can do that.")
        if action == "report":
            window = row.get("checkin")
            if not window:
                return await private(ctx, "This session has not opened check-in.")
            present = set(window["present"])
            registered = set(window["registered"])
            lines = [f"Session: {row['title']}", f"Confirmed at opening: {len(registered)}", f"Present: {len(present)}",
                     "", "PRESENT", *sorted(present), "", "DID NOT CHECK IN", *sorted(registered - present)]
            return await private_report(ctx, "DCORE attendance report · Discord user IDs", lines, "dcore-checkin.txt")
        result = await cog.checkin(row, action, ctx.author.id, minutes)
        if result.row:
            await cog.refresh("session", row["_id"])
        await private(ctx, result.message)

    @checkin.command(name="open")
    async def checkin_open(self, ctx, session_id: str, minutes: int = 15):
        """Open check-in for 1–120 minutes within the session."""
        if not 1 <= minutes <= 120:
            return await ctx.send("Choose between 1 and 120 minutes.")
        await self._manage_checkin(ctx, session_id, "open", minutes)

    @checkin.command(name="close")
    async def checkin_close(self, ctx, session_id: str):
        await self._manage_checkin(ctx, session_id, "close")

    @checkin.command(name="report")
    async def checkin_report(self, ctx, session_id: str):
        await self._manage_checkin(ctx, session_id, "report")


async def setup(bot):
    await bot.add_cog(CommunityControls(bot))
