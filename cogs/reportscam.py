from tools.ratelimit import owner_cooldown
# cogs/reportscam.py - Community scam reports, reviewed before anything goes
# public. /report_scam just queues a report; nothing is visible on the
# website's public scammer list (or anywhere else) until the bot owner
# approves it. Approval is deliberately bot-owner-only rather than
# per-server-admin — this list is global and cross-server, so letting any
# one server's admin publish a permanent public accusation about a Discord
# user is too easy to abuse or get wrong by mistake.
import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import View
import asyncio
import logging
import re
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, WARNING_COLOR, FOOTER_TEXT

logger = logging.getLogger("reportscam")

REPORT_COOLDOWN_SECONDS = 120
MIN_REASON_LENGTH = 15
MAX_REASON_LENGTH = 1000
OWNER_HARDCODED_ID = "1336351686167629967"

MENTION_RE = re.compile(r'^<@!?(\d+)>$')


def _parse_user_id(raw: str):
    raw = raw.strip()
    m = MENTION_RE.match(raw)
    if m:
        return int(m.group(1))
    if raw.isdigit():
        return int(raw)
    return None


class ScamReportReviewView(View):
    """Sent via DM to the bot owner right after a report comes in."""

    def __init__(self, cog, report_id: int):
        super().__init__(timeout=3600)
        self.cog = cog
        self.report_id = report_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.cog._is_bot_owner(interaction.user.id):
            await interaction.response.send_message("❌ Only the bot owner can review scam reports.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Approve — publish", style=discord.ButtonStyle.danger, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        result = await self.cog.set_status(self.report_id, "approved", interaction.user.id)
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content=result, embed=None, view=self)
        self.stop()

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.secondary, emoji="❌")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        result = await self.cog.set_status(self.report_id, "rejected", interaction.user.id)
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(content=result, embed=None, view=self)
        self.stop()


class ReportScam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.reports_col = bot.db["scam_reports"]

    def _is_bot_owner(self, user_id) -> bool:
        return str(user_id) == str(getattr(self.bot, "admin_id", "")) or str(user_id) == OWNER_HARDCODED_ID

    async def _next_report_id(self):
        loop = asyncio.get_event_loop()
        counter = await loop.run_in_executor(None, lambda: self.bot.db["counters"].find_one_and_update(
            {"_id": "scam_reports"}, {"$inc": {"seq": 1}}, upsert=True, return_document=True
        ))
        return counter.get("seq", 1)

    async def set_status(self, report_id: int, status: str, reviewer_id, blocked_domains=None) -> str:
        if not self._is_bot_owner(reviewer_id):
            return "❌ Only the bot owner can review scam reports."
        if status not in {"approved", "rejected"}:
            return "❌ Invalid review status."
        from cogs.guardian import extract_domains
        domains = sorted(set().union(*(extract_domains(d) for d in (blocked_domains or []))))
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(None, lambda: self.reports_col.find_one({"report_id": report_id}))
        if not doc:
            return f"❌ Report #{report_id} not found."
        if doc.get("status") != "pending":
            return f"⚠️ Report #{report_id} was already **{doc.get('status')}**."
        result = await loop.run_in_executor(None, lambda: self.reports_col.update_one(
            {"report_id": report_id, "status": "pending"},
            {"$set": {
                "status": status,
                "reviewed_at": datetime.now(timezone.utc).isoformat(),
                "reviewed_by": str(reviewer_id),
                "blocked_domains": domains,
            }}
        ))

        if not result.modified_count:
            return f"⚠️ Report #{report_id} was already reviewed."
        doc["blocked_domains"] = domains
        # Only explicitly reviewed malicious domains feed the shared blacklist.
        if status == "approved":
            guardian = self.bot.get_cog("Guardian")
            if guardian:
                try:
                    await guardian.publish_scam_report(doc)
                    await loop.run_in_executor(None, lambda: self.reports_col.update_one(
                        {"report_id": report_id}, {"$set": {"blacklist_synced": True}}))
                except Exception as e:
                    logger.warning(f"Guardian publish failed: {e}")

        verb = "approved and published on the site" if status == "approved" else "rejected"
        return f"{'✅' if status == 'approved' else '🚫'} Report #{report_id} ({doc.get('target_name', doc['target_id'])}) {verb}."

    # ------------------------------------------------------------------
    # Public submission command
    # ------------------------------------------------------------------
    @commands.hybrid_command(name="report_scam", description="Report a user for scamming — reviewed by an admin before anything is published")
    @app_commands.describe(user="The user to report (mention or ID)", reason="What happened — include any proof/links here")
    @owner_cooldown(1, REPORT_COOLDOWN_SECONDS, commands.BucketType.user)
    async def report_scam(self, ctx: commands.Context, user: str, *, reason: str):
        target_id = _parse_user_id(user)
        if not target_id:
            await ctx.send("❌ Couldn't parse that user — mention them or paste their user ID.", ephemeral=True)
            return
        if target_id == ctx.author.id:
            await ctx.send("❌ You can't report yourself.", ephemeral=True)
            return
        if target_id == self.bot.user.id:
            await ctx.send("❌ Nice try.", ephemeral=True)
            return

        reason = reason.strip()
        if len(reason) < MIN_REASON_LENGTH:
            await ctx.send(f"❌ Please describe what happened in more detail (at least {MIN_REASON_LENGTH} characters).", ephemeral=True)
            return
        reason = reason[:MAX_REASON_LENGTH]

        loop = asyncio.get_event_loop()
        existing = await loop.run_in_executor(None, lambda: self.reports_col.find_one({
            "reporter_id": str(ctx.author.id), "target_id": str(target_id), "status": "pending"
        }))
        if existing:
            await ctx.send(
                f"⚠️ You already have a pending report against that user (#{existing['report_id']}) — an admin will review it soon.",
                ephemeral=True
            )
            return

        try:
            target_user = await self.bot.fetch_user(target_id)
            target_name = str(target_user)
            target_avatar = target_user.display_avatar.url
        except discord.NotFound:
            await ctx.send("❌ That doesn't look like a real Discord user.", ephemeral=True)
            return
        except discord.HTTPException:
            target_name = f"User {target_id}"
            target_avatar = None

        report_id = await self._next_report_id()
        doc = {
            "report_id": report_id,
            "target_id": str(target_id),
            "target_name": target_name,
            "target_avatar": target_avatar,
            "reporter_id": str(ctx.author.id),
            "reporter_name": str(ctx.author),
            "reason": reason,
            "guild_id": str(ctx.guild.id) if ctx.guild else None,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_at": None,
            "reviewed_by": None,
        }
        await loop.run_in_executor(None, lambda: self.reports_col.insert_one(doc))

        embed = discord.Embed(
            title="🚩 Report Submitted",
            description=f"Your report against **{target_name}** has been sent for review.\n\nNothing is published until an admin approves it.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text=f"Report #{report_id} • {FOOTER_TEXT}")
        await ctx.send(embed=embed, ephemeral=True)

        await self._notify_owner(doc)

    @report_scam.error
    async def report_scam_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("❌ Please provide a user and a reason.", ephemeral=True)
            return
        raise error

    async def _notify_owner(self, doc: dict):
        owner_id = getattr(self.bot, "admin_id", None)
        if not owner_id:
            return
        try:
            owner = self.bot.get_user(int(owner_id)) or await self.bot.fetch_user(int(owner_id))
        except Exception:
            return
        if not owner:
            return

        embed = discord.Embed(
            title=f"🚩 New Scam Report — #{doc['report_id']}",
            description=doc["reason"],
            color=WARNING_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Reported user", value=f"{doc['target_name']} (`{doc['target_id']}`)", inline=False)
        embed.add_field(name="Reported by", value=f"{doc['reporter_name']} (`{doc['reporter_id']}`)", inline=False)
        if doc.get("target_avatar"):
            embed.set_thumbnail(url=doc["target_avatar"])
        embed.set_footer(text="Approve publishes on the site only. To block reviewed domains: scamreports approve <id> <domain...>. Buttons expire in 1h.")

        try:
            await owner.send(embed=embed, view=ScamReportReviewView(self, doc["report_id"]))
        except discord.Forbidden:
            pass

    # ------------------------------------------------------------------
    # Owner-only review queue (prefix-only, no slash command — same reasoning
    # as other bot-owner-only tools in this codebase: it's for exactly one
    # person, so it doesn't need to eat into Discord's 100-global-slash-
    # command cap or show up anywhere public).
    # ------------------------------------------------------------------
    @commands.group(name="scamreports", invoke_without_command=True)
    async def scamreports_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is not None:
            return
        await self.pending(ctx)

    @scamreports_group.command(name="pending")
    async def pending(self, ctx: commands.Context):
        if not self._is_bot_owner(ctx.author.id):
            return
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(
            self.reports_col.find({"status": "pending"}).sort("report_id", 1).limit(10)
        ))
        if not docs:
            await ctx.send("No pending reports.")
            return
        embed = discord.Embed(title="🚩 Pending Scam Reports", color=WARNING_COLOR)
        for d in docs:
            embed.add_field(
                name=f"#{d['report_id']} — {d['target_name']}",
                value=f"By {d['reporter_name']}: {d['reason'][:150]}",
                inline=False
            )
        embed.set_footer(text="scamreports approve <id> or scamreports reject <id>")
        await ctx.send(embed=embed)

    @scamreports_group.command(name="approve")
    async def approve_cmd(self, ctx: commands.Context, report_id: int, *, domains: str = ""):
        """Optional space-separated malicious domains, explicitly reviewed by owner."""
        if not self._is_bot_owner(ctx.author.id):
            return
        result = await self.set_status(report_id, "approved", ctx.author.id, domains.split())
        await ctx.send(result)

    @scamreports_group.command(name="reject")
    async def reject_cmd(self, ctx: commands.Context, report_id: int):
        if not self._is_bot_owner(ctx.author.id):
            return
        result = await self.set_status(report_id, "rejected", ctx.author.id)
        await ctx.send(result)


async def setup(bot):
    await bot.add_cog(ReportScam(bot))
