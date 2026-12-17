"""Execute the dashboard's fixed server-management actions using live Discord permissions."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

import discord
from bson import ObjectId
from discord.ext import commands, tasks
from pymongo import ReturnDocument
from pymongo.errors import AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError

from tools.server_control_specs import ACTIONS, validate_payload
from tools.nft_actions import NFTActionError
from tools.server_audit import kind_for, begin_change, end_change, restore_configuration
from tools.runtime_metrics import runtime_metrics

log = logging.getLogger(__name__)


class CapturedMessage:
    def __init__(self, context, index):
        self.context, self.index = context, index

    async def edit(self, content=None, embed=None, **kwargs):
        self.context.results[self.index] = self.context.result(content, embed)
        return self


class ControlContext:
    def __init__(self, bot, guild, member, channel):
        self.bot, self.guild, self.author, self.channel = bot, guild, member, channel
        self.interaction, self.command, self.invoked_subcommand = None, None, None
        self.prefix = self.clean_prefix = getattr(bot, "_prefix_cache", {}).get(str(guild.id), ".")
        self.permissions = channel.permissions_for(member) if channel else member.guild_permissions
        self.bot_permissions = channel.permissions_for(guild.me) if channel else guild.me.guild_permissions
        self.results = []
        self.message = SimpleNamespace(guild=guild, author=member, channel=channel,
                                       created_at=datetime.now(timezone.utc), edited_at=None, content="")

    @staticmethod
    def result(content=None, embed=None):
        data = {"content": str(content or "")[:4000]}
        if embed:
            data["embed"] = embed.to_dict()
        return data

    async def defer(self, **kwargs):
        pass

    async def send(self, content=None, embed=None, **kwargs):
        if len(self.results) >= 10:
            raise ValueError("The action returned too many responses.")
        self.results.append(self.result(content, embed))
        return CapturedMessage(self, len(self.results) - 1)


class ServerControl(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.jobs = bot.db["server_control_jobs"]

    async def cog_load(self):
        for collection, field in (("server_config_history", "created"), ("holder_verifications", "checked_at"),
                                  ("holder_verification_events", "checked_at")):
            await asyncio.to_thread(self.bot.db[collection].create_index, [("guild_id", 1), (field, -1)])
        self._old_before = self.bot._before_invoke
        self._old_after = self.bot._after_invoke
        self._installed_before, self._installed_after = self.before_audit, self.after_audit
        self.bot.before_invoke(self._installed_before)
        self.bot.after_invoke(self._installed_after)
        self.process.add_exception_type(AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError)
        self.process.start()

    async def cog_unload(self):
        self.process.cancel()
        if self.bot._before_invoke is self._installed_before:
            self.bot._before_invoke = self._old_before
        if self.bot._after_invoke is self._installed_after:
            self.bot._after_invoke = self._old_after

    async def before_audit(self, ctx):
        if not hasattr(ctx, "_runtime_started"):
            ctx._runtime_started = monotonic()
        if self._old_before:
            await self._old_before(ctx)
        kind = kind_for(ctx.command.qualified_name) if ctx.guild else None
        if kind:
            # Parent and child hooks share one context and one audit lease.
            if not getattr(ctx, "_server_config_before", None):
                ctx._server_config_before = await asyncio.to_thread(begin_change, self.bot.db, kind, ctx.guild.id)

    async def after_audit(self, ctx):
        try:
            saved = getattr(ctx, "_server_config_before", None)
            if saved:
                del ctx._server_config_before
                await asyncio.to_thread(end_change, self.bot.db, saved, ctx.author.id,
                    ctx.author.display_name, ctx.command.qualified_name, "discord")
        finally:
            try:
                if self._old_after:
                    await self._old_after(ctx)
            finally:
                if hasattr(ctx, "_runtime_started") and not getattr(ctx, "_runtime_measured", False):
                    ctx._runtime_measured = True
                    runtime_metrics.observe(f"command.{ctx.command.qualified_name.replace(' ', '.')}",
                                            monotonic() - ctx._runtime_started, getattr(ctx, "command_failed", False))

    async def execute(self, job):
        spec = ACTIONS.get(job["action"])
        kind = kind_for(spec["command"] or "") if spec else None
        if job["action"] == "security.save":
            kind = "security"
        change = await asyncio.to_thread(begin_change, self.bot.db, kind, job["guild_id"]) if kind else None
        try:
            return await self._execute(job)
        finally:
            if kind:
                await asyncio.to_thread(end_change, self.bot.db, change,
                    job["actor_id"], job.get("actor_name", job["actor_id"]), job["action"], "dashboard", job.get("_id"))

    async def _execute(self, job):
        spec = ACTIONS.get(job["action"])
        if not spec:
            raise ValueError("Unknown server action.")
        payload = validate_payload(job["action"], job["payload"])
        guild = self.bot.get_guild(int(job["guild_id"]))
        if not guild or not guild.me:
            raise ValueError("DCORE is no longer present in that server.")
        member = await guild.fetch_member(int(job["actor_id"]))
        job["actor_name"] = getattr(member, "display_name", job.get("actor_name", job["actor_id"]))
        if member.bot or any(not getattr(member.guild_permissions, permission) for permission in spec["permissions"]):
            raise commands.CheckFailure("Your server permissions no longer allow this action.")
        if job["action"] == "config.restore":
            message = await restore_configuration(self.bot, guild, member, payload["history_id"])
            return [{"content": message}]
        if job["action"] == "verification.run":
            cog = self.bot.get_cog("NFTWallet")
            if not cog:
                raise ValueError("The holder verification feature is not loaded.")
            count = await cog.holder_roles.request_guild_check(guild.id)
            return [{"content": f"Holder verification queued: {count} member checks. Progress appears in Verifications."}]
        if job["action"] == "permissions.scan":
            from tools.server_permissions import scan_permissions
            report = await scan_permissions(self.bot, guild)
            return [{"content": f"Permission check completed: {len(report['issues'])} issue(s). Open Bot permissions for instructions."}]
        if job["action"].startswith("preview."):
            reason = await self.preview(guild, member, job["action"], payload)
            return [{"content": reason}]
        fields = {field["name"]: field for field in spec["fields"]}
        for name, value in list(payload.items()):
            kind = fields[name]["type"]
            if kind == "role":
                role = guild.get_role(int(value))
                if not role or role.is_default() or role.managed:
                    raise ValueError("Choose an existing server role that is not managed by an integration.")
                payload[name] = role
            elif kind in ("channel", "category"):
                channel = guild.get_channel(int(value))
                cls = discord.CategoryChannel if kind == "category" else discord.TextChannel
                if not isinstance(channel, cls) or channel.guild.id != guild.id:
                    raise ValueError("Choose an existing channel from this server.")
                if not channel.permissions_for(member).view_channel:
                    raise commands.CheckFailure("You cannot access the selected channel.")
                payload[name] = channel
        # Commands that publish content must be able to send in the requested channel.
        publishing = {"tickets.panel": "channel", "store.setup": "channel", "launch.create": "post_channel",
                      "giveaway.publish": "post_channel"}
        if job["action"] in publishing:
            target = payload[publishing[job["action"]]]
            actor, bot = target.permissions_for(member), target.permissions_for(guild.me)
            if not actor.send_messages or not (bot.view_channel and bot.send_messages and bot.embed_links):
                raise commands.CheckFailure("You and DCORE need permission to send messages in the selected channel.")
        channel = payload.pop("post_channel", None)
        if not channel:
            channel = next((ch for ch in guild.text_channels
                            if ch.permissions_for(member).view_channel and ch.permissions_for(guild.me).view_channel), None)
        ctx = ControlContext(self.bot, guild, member, channel)
        if job["action"] == "giveaway.publish":
            cog = self.bot.get_cog("Giveaway")
            if not cog:
                raise ValueError("Giveaways are not loaded.")
            requirements = await cog.validate_draft(**payload)
            args = [payload[name] for name in ("token", "amount", "winners", "duration")]
            giveaway_id = uuid5(NAMESPACE_URL, f"dcore:giveaway:{job['_id']}").hex
            await cog.start_giveaway(ctx, *args, giveaway_id, requirements)
            row = await asyncio.to_thread(cog.records.find_one, {"_id": giveaway_id}, {"message_id": 1, "state": 1})
            if row and row.get("message_id"):
                await ctx.send(f"Giveaway posted: https://discord.com/channels/{guild.id}/{channel.id}/{row['message_id']}")
            elif row and row.get("state") == "open":
                await ctx.send("Giveaway funded. The bot will retry publishing it if Discord is unavailable.")
            elif not ctx.results:
                await ctx.send("The giveaway could not be published. Check the channel permissions and giveaway state.")
        elif job["action"] == "security.save":
            from tools.antiraid_setup import validation_issues
            guardian = self.bot.get_cog("Guardian")
            if guardian is None:
                raise ValueError("Anti-raid is not currently loaded by DCORE.")
            cfg = (await guardian._get_config_async(guild.id))["antiraid"]
            updated = {**cfg, "enabled": payload["enabled"], "threshold": payload["threshold"],
                       "window_seconds": payload["window"], "lockdown_seconds": payload["duration"],
                       "alert_channel_id": str(payload["alerts"].id) if payload.get("alerts") else None,
                       "quarantine_role_id": str(payload["quarantine"].id) if payload.get("quarantine") else None}
            if updated["enabled"]:
                issues = validation_issues(guild, updated)
                if issues:
                    raise ValueError(" ".join(issues))
            await asyncio.to_thread(guardian._save, guild.id, "antiraid", updated)
            await ctx.send("Anti-raid configuration saved.")
        else:
            command = self.bot.get_command(spec["command"])
            if command is None:
                raise ValueError("This feature is not currently loaded by DCORE.")
            # Reuse the command and its cog/parent permission checks.
            for checked in [*reversed(command.parents), command]:
                if not await checked.can_run(ctx):
                    raise commands.CheckFailure("This command's checks rejected the action.")
            await command.callback(command.cog, ctx, **payload)
        return ctx.results

    async def preview(self, guild, actor, action, payload):
        try:
            member = await guild.fetch_member(int(payload["member_id"]))
        except discord.NotFound:
            return "That member is not in this server."
        if member.bot:
            return "Bots cannot participate."
        roles = lambda key: guild.get_role(int(payload[key])) if payload.get(key) else None
        if payload.get("required_role") and not roles("required_role"):
            return "The required role no longer exists."
        if action == "preview.giveaway":
            from tools.giveaway_rules import check_rules
            cog = self.bot.get_cog("Giveaway")
            if not cog:
                raise ValueError("Giveaways are not loaded.")
            draft = {key: value for key, value in payload.items() if key not in {"member_id", "post_channel"}}
            draft["required_role"] = roles("required_role")
            rules = await cog.validate_draft(**draft)
            eligible, reason = await check_rules(self.bot, guild.id, member.id, rules)
            if eligible and not await asyncio.to_thread(self.bot.wallets_collection.find_one,
                    {"user_id": str(member.id)}, {"_id": 1}):
                return "Not eligible · The member needs a DCORE wallet."
            return ("Eligible · " if eligible else "Not eligible · ") + reason
        if action == "preview.shop":
            cog = self.bot.get_cog("CommunityShop")
            if not cog:
                raise ValueError("The community shop is not loaded.")
            cog.price(payload["price"], payload["token"])
            required = roles("required_role")
            if required and not member.get_role(required.id):
                return f"Not eligible · The member needs the {required.name} role."
            role = roles("role")
            if payload["kind"] in ("role", "event") and role is None:
                return "Choose a reward role for the draft."
            if role and actor.id != guild.owner_id and role >= actor.top_role:
                return "Choose a reward role below your highest role."
            if payload["kind"] == "nft":
                asset = await asyncio.to_thread(cog.assets.find_one,
                    {"asset_id": payload.get("asset_id"), "user_id": str(actor.id), "status": "deposited"}, {"_id": 1})
                if not asset:
                    return "The seller must deposit the selected NFT before publishing."
            issue = await cog.member_issue(member, {"seller": str(actor.id),
                "role": role.id if role else None, "required_role": int(payload["required_role"]) if payload.get("required_role") else None})
            return f"Not eligible · {issue}" if issue else "Eligible · The member meets the redemption requirements."
        menu = await asyncio.to_thread(self.bot.db["role_menus"].find_one,
            {"_id": ObjectId(payload["menu_id"]), "guild_id": str(guild.id)})
        if not menu:
            return "That role menu is no longer available in this server."
        cog = self.bot.get_cog("RoleMenu")
        if cog is None:
            raise ValueError("Role menus are not loaded.")
        if not guild.me.guild_permissions.manage_roles:
            return "DCORE needs Manage Roles before members can use this menu."
        held = {role.id for role in member.roles}
        options = {int(entry["role_id"]) for entry in menu.get("roles", [])}
        conflicting = bool(menu.get("exclusive") and (held & options))
        if payload.get("option_id"):
            options &= {int(payload["option_id"])}
        if not options:
            return "This menu has no matching saved role options."
        required = menu.get("required_role")
        has_required = not required or member.get_role(int(required)) is not None
        result = []
        for option in sorted(options):
            role = guild.get_role(option)
            if role is None or cog._is_assignable(guild, role):
                result.append(f"Role {option} · DCORE cannot manage this role.")
            elif member.get_role(option):
                result.append(f"{role.name} · The member can remove this role.")
            elif not has_required:
                needed = guild.get_role(int(required))
                result.append(f"{role.name} · Missing {needed.name if needed else 'the prerequisite role'}.")
            else:
                result.append(f"{role.name} · Eligible" + (" (replaces another menu choice)" if conflicting else ""))
        return "\n".join(result)[:3900]

    @tasks.loop(seconds=3)
    async def process(self):
        if not self.bot.is_ready():
            return
        now = datetime.now(timezone.utc)
        await asyncio.to_thread(self.bot.db["server_control_health"].update_one, {"_id": "worker"},
                                {"$set": {"last_seen": now}}, upsert=True)
        await asyncio.to_thread(self.jobs.update_many,
            {"status": "processing", "started": {"$lt": now - timedelta(minutes=3)}},
            {"$set": {"status": "needs_review", "error": "DCORE was interrupted. Review the server state before submitting again."}})
        await asyncio.to_thread(self.jobs.update_many, {"status": "queued", "expires": {"$lte": now}},
                                {"$set": {"status": "failed", "error": "This action expired before DCORE could execute it."}})
        job = await asyncio.to_thread(self.jobs.find_one_and_update,
            {"status": "queued", "expires": {"$gt": now}},
            {"$set": {"status": "processing", "started": now}},
            sort=[("created", 1)], return_document=ReturnDocument.AFTER)
        if not job:
            return
        created = job["created"].replace(tzinfo=timezone.utc)
        runtime_metrics.observe("server_control.queue_wait", (now - created).total_seconds())
        started = monotonic()
        try:
            results = await asyncio.wait_for(self.execute(job), timeout=90)
        except (commands.CheckFailure, NFTActionError, ValueError, discord.Forbidden, discord.NotFound) as exc:
            update = {"status": "failed", "error": str(exc)[:1000]}
        except asyncio.TimeoutError:
            update = {"status": "needs_review", "error": "DCORE could not confirm completion. Review the server before repeating this action."}
        except Exception:
            log.exception("Server control action %s interrupted", job["_id"])
            update = {"status": "needs_review", "error": "DCORE could not confirm completion. Review the server before repeating this action."}
        else:
            update = {"status": "done", "results": results}
        runtime_metrics.observe("server_control.job", monotonic() - started, update["status"] != "done")
        await asyncio.to_thread(self.jobs.update_one, {"_id": job["_id"], "status": "processing"},
                                {"$set": {**update, "finished": datetime.now(timezone.utc)}})

    @process.before_loop
    async def before_process(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(ServerControl(bot))
