"""Internal startup registration and usage tracking; exposes no user commands."""
import asyncio
import logging
import json
from time import monotonic

from discord.ext import commands, tasks
from tools.command_lifecycle import synchronize_commands
from tools.runtime_metrics import runtime_metrics

log = logging.getLogger(__name__)


class CommandLifecycle(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.register_commands.start()
        self.report_metrics.start()

    def cog_unload(self):
        self.register_commands.cancel()
        self.report_metrics.cancel()

    @tasks.loop(minutes=5)
    async def report_metrics(self):
        report = runtime_metrics.flush()
        failed = []
        for name, row in report["work"].items():
            if not row["failures"]:
                continue
            if name.startswith("attempt."):
                log.info("Provider attempts %s: %s/%s failed", name[8:], row["failures"], row["count"])
            else:
                failed.append((name, row))
        if failed:
            summary = ", ".join(f"{name} {row['failures']}/{row['count']}" for name, row in failed[:3])
            if len(failed) > 3:
                summary += f" (+{len(failed) - 3} more)"
            log.warning("DCORE failures in last 5 min: %s", summary)
        if log.isEnabledFor(logging.DEBUG) and (report["work"] or report["queue_depth"]):
            log.debug("DCORE runtime metrics %s", json.dumps(report, sort_keys=True))

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        if ctx.command and not getattr(ctx, "_runtime_measured", False):
            started = getattr(ctx, "_runtime_started", None)
            runtime_metrics.observe(f"command.{ctx.command.qualified_name.replace(' ', '.')}",
                                    monotonic() - started if started is not None else None, failed=True)

    @tasks.loop(minutes=5)
    async def register_commands(self):
        try:
            await synchronize_commands(self.bot)
        except Exception:
            log.exception('Command registration will retry automatically')
        else:
            log.info('Community commands registered; retired tools removed')
            self.register_commands.stop()

    @register_commands.before_loop
    async def before_registration(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_command_completion(self, ctx):
        if ctx.command and getattr(ctx, "guild", None) and not getattr(ctx, "audit_skipped", False) and ctx.command.qualified_name in {
                "kick", "ban", "unban", "warn", "mute", "unmute", "purge", "antiraid lockdown", "antiraid unlock",
                "scamguard enable", "scamguard add", "scamguard remove", "impersonation enable",
                "impersonation channel", "impersonation threshold"}:
            from tools.admin_insights import now
            target = getattr(ctx, "audit_target", None) or getattr(ctx.kwargs.get("member"), "id", None)
            if not target:
                target = next((a.id for a in ctx.args if hasattr(a, "guild_permissions")), "—")
            await asyncio.to_thread(self.bot.db["moderation_events"].insert_one, {
                "guild_id": str(ctx.guild.id), "actor_id": str(ctx.author.id),
                "target": str(target),
                "command": ctx.command.qualified_name, "created": now().isoformat()})
        if ctx.command:
            await self.bot.track_command_usage(ctx.command.name, str(ctx.author.id))

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        # A returning server may still have copies from an older installation.
        self.bot._community_commands_synced = False
        if not self.register_commands.is_running():
            self.register_commands.start()


async def setup(bot):
    await bot.add_cog(CommandLifecycle(bot))
