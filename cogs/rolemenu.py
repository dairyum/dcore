# cogs/rolemenu.py - Self-assignable role menus (buttons or dropdown).
# Admins build a menu (title + style + a list of roles), post it to a
# channel, and members click a button or pick from a dropdown to add/remove
# those roles on themselves. Config lives in Mongo (role_menus /
# rolemenu_config) so the same menus can also be created/edited/posted from
# the dashboard's Server Settings page — the dashboard talks to Discord's
# REST API directly (same pattern as the Embed Builder), and this cog's
# sync_dashboard_menus task notices any newly-posted menu it didn't create
# itself and registers a persistent view for it within ~30s.
import asyncio
import logging
from datetime import datetime, timezone
from uuid import uuid4

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import View
from bson import ObjectId

from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, FOOTER_TEXT
from tools.role_applications import ApplicationDecision, ApplicationError, ApplicationStart, RoleApplications, application_embed, escape

log = logging.getLogger("rolemenu")

MAX_ROLES_PER_MENU = 25


def _parse_emoji(raw):
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return None


class RoleMenuButton(discord.ui.Button):
    def __init__(self, cog, menu_oid: str, entry: dict):
        super().__init__(
            label=(entry.get("label") or entry["role_id"])[:80],
            style=discord.ButtonStyle.secondary,
            custom_id=f"rm:{menu_oid}:{entry['role_id']}",
            emoji=_parse_emoji(entry.get("emoji")),
        )
        self.cog = cog
        self.menu_oid = menu_oid
        self.role_id = int(entry["role_id"])

    async def callback(self, interaction: discord.Interaction):
        await self.cog.handle_toggle(interaction, self.role_id, self.menu_oid)


class RoleMenuButtonView(View):
    def __init__(self, cog, menu_doc: dict):
        super().__init__(timeout=None)
        for entry in menu_doc.get("roles", [])[:MAX_ROLES_PER_MENU]:
            self.add_item(RoleMenuButton(cog, str(menu_doc["_id"]), entry))


class RoleMenuSelect(discord.ui.Select):
    def __init__(self, cog, menu_oid: str, roles: list, exclusive=False):
        options = [
            discord.SelectOption(
                label=(entry.get("label") or entry["role_id"])[:100],
                value=entry["role_id"],
                emoji=_parse_emoji(entry.get("emoji")),
            )
            for entry in roles[:MAX_ROLES_PER_MENU]
        ]
        super().__init__(
            custom_id=f"rms:{menu_oid}",
            placeholder="Select your roles...",
            min_values=0,
            max_values=1 if exclusive else len(options) or 1,
            options=options,
        )
        self.cog = cog
        self.menu_oid = menu_oid

    async def callback(self, interaction: discord.Interaction):
        menu_role_ids = {int(o.value) for o in self.options}
        selected_ids = {int(v) for v in self.values}
        await self.cog.handle_select(interaction, menu_role_ids, selected_ids, self.menu_oid)


class RoleMenuSelectView(View):
    def __init__(self, cog, menu_doc: dict):
        super().__init__(timeout=None)
        self.add_item(RoleMenuSelect(cog, str(menu_doc["_id"]), menu_doc.get("roles", []), menu_doc.get('exclusive', False)))


class RoleMenu(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_col = bot.db["rolemenu_config"]
        self.menus_col = bot.db["role_menus"]
        self._registered_menu_ids = set()
        self._member_locks = {}
        self.applications = RoleApplications(self)
        bot.loop.create_task(self._register_existing_views())
        self.sync_dashboard_menus.start()

    def cog_unload(self):
        self.sync_dashboard_menus.cancel()

    async def cog_load(self):
        await self.applications.indexes()

    # ------------------------------------------------------------------
    # Persistent view (re)registration — covers bot restarts AND menus
    # posted straight from the dashboard, which this process never sent
    # itself and so never built a view object for.
    # ------------------------------------------------------------------
    async def _register_existing_views(self):
        await self.bot.wait_until_ready()
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(
            self.menus_col.find({"posted": True, "message_id": {"$ne": None}})
        ))
        for doc in docs:
            self._register_view(doc)

    def _register_view(self, doc: dict):
        mid = str(doc["_id"])
        if mid in self._registered_menu_ids or not doc.get("message_id"):
            return
        try:
            view = self._build_view(doc)
            self.bot.add_view(view, message_id=int(doc["message_id"]))
            self._registered_menu_ids.add(mid)
        except Exception as e:
            log.warning(f"Failed to register role menu view {mid}: {e}")

    @tasks.loop(seconds=60)
    async def sync_dashboard_menus(self):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(
            self.menus_col.find({"posted": True, "message_id": {"$ne": None}})
        ))
        for doc in docs:
            self._register_view(doc)

    @sync_dashboard_menus.before_loop
    async def before_sync(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------
    def _is_assignable(self, guild: discord.Guild, role: discord.Role):
        """Returns an error string, or None if the role is safe to hand out via a menu."""
        if role.is_default():
            return "Can't use @everyone in a role menu."
        if role.managed:
            return "That role is managed by an integration/bot and can't be manually assigned."
        if role >= guild.me.top_role:
            return "I can't assign that role — it's positioned above or equal to my own top role. Move my role higher in Server Settings > Roles."
        if any(getattr(role.permissions, key, False) for key in ('administrator', 'manage_guild', 'manage_roles', 'manage_channels', 'manage_webhooks', 'ban_members', 'kick_members', 'moderate_members')):
            return 'Privileged staff roles cannot be self-assigned.'
        return None

    async def _get_config(self, guild_id):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_col.find_one({"guild_id": str(guild_id)}))

    async def _get_menu(self, guild_id, menu_number):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.menus_col.find_one(
            {"guild_id": str(guild_id), "menu_number": int(menu_number)}
        ))

    def _build_embed(self, doc: dict) -> discord.Embed:
        style_note = "Choose a role to apply. A moderator will review your answer." if (doc.get("approval") or {}).get("enabled") else (
            "Pick your roles from the dropdown below, then confirm."
            if doc.get("style") == "dropdown"
            else "Click a button below to toggle that role on yourself."
        )
        desc = doc.get("description") or ""
        desc = (desc + "\n\n" if desc else "") + f"-# {style_note}"
        if doc.get('exclusive'):
            desc += '\nChoose only one role from this menu.'
        if doc.get('required_role'):
            desc += f"\nRequires <@&{doc['required_role']}>."
        if doc.get("menu_number"):
            desc += f"\nReview permissions first with /rolemenu preview menu_number:{doc['menu_number']}."
        embed = discord.Embed(title=doc.get("title", "Role Menu"), description=desc, color=EMBED_COLOR)
        embed.set_footer(text=FOOTER_TEXT)
        return embed

    def _build_view(self, doc: dict) -> View:
        return RoleMenuSelectView(self, doc) if doc.get("style") == "dropdown" else RoleMenuButtonView(self, doc)

    async def _sync_posted_message(self, guild: discord.Guild, doc: dict):
        """Re-renders the live message after /rolemenu addrole or removerole."""
        if not doc.get("posted") or not doc.get("message_id") or not doc.get("channel_id"):
            return
        channel = guild.get_channel(int(doc["channel_id"]))
        if not channel:
            return
        try:
            message = await channel.fetch_message(int(doc["message_id"]))
            await message.edit(embed=self._build_embed(doc), view=self._build_view(doc))
        except (discord.NotFound, discord.Forbidden):
            pass

    # ------------------------------------------------------------------
    # Interaction handlers — shared by both view styles
    # ------------------------------------------------------------------
    async def _apply_menu(self, interaction, menu_oid, selected_ids=None, toggle=None):
        if not interaction.guild:
            await interaction.response.send_message('Use this menu inside its server.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        key = (interaction.guild.id, interaction.user.id)
        lock = self._member_locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                doc = await asyncio.to_thread(self.menus_col.find_one,
                    {'_id': ObjectId(menu_oid), 'guild_id': str(interaction.guild.id), 'posted': True,
                     'message_id': str(interaction.message.id), 'channel_id': str(interaction.channel_id)})
                if not doc:
                    await interaction.followup.send('This menu is no longer active. Ask an admin to post it again.', ephemeral=True)
                    return
                member = await interaction.guild.fetch_member(interaction.user.id)
                allowed = {int(entry['role_id']) for entry in doc.get('roles', [])}
                held = {role.id for role in member.roles} & allowed
                selected = set(selected_ids or [])
                if toggle is not None:
                    selected = held - {toggle} if toggle in held else ({toggle} if doc.get('exclusive') else held | {toggle})
                if not selected <= allowed or (doc.get('exclusive') and len(selected) > 1):
                    await interaction.followup.send('Choose only one current option from this menu.' if doc.get('exclusive') else 'This menu changed. Open its current options.', ephemeral=True)
                    return
                adding, removing = selected - held, held - selected
                required = doc.get('required_role')
                if adding and required and not member.get_role(int(required)):
                    await interaction.followup.send(f'You need <@&{required}> before choosing a role.', ephemeral=True,
                                                    allowed_mentions=discord.AllowedMentions.none())
                    return
                roles = {rid: interaction.guild.get_role(rid) for rid in adding | removing}
                if any(role is None or self._is_assignable(interaction.guild, role) for role in roles.values()):
                    await interaction.followup.send('A menu role is missing, privileged or above my role. Ask an admin to review it.', ephemeral=True)
                    return
                approval = doc.get("approval") or {}
                if adding and approval.get("enabled"):
                    if len(adding) != 1:
                        await interaction.followup.send("Choose one new role at a time when applying for approval.", ephemeral=True)
                        return
                    role = roles[next(iter(adding))]
                    prompt = discord.Embed(title=f"Apply for {role.name}", description=escape(approval["question"]), color=EMBED_COLOR)
                    await interaction.followup.send(embed=prompt, view=ApplicationStart(self.applications, member.id, doc, role),
                                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
                    return
                # Remove conflicting roles first; restore them if assigning the new role fails.
                if removing:
                    await member.remove_roles(*(roles[rid] for rid in removing), reason='DCORE role menu')
                try:
                    if adding:
                        await member.add_roles(*(roles[rid] for rid in adding), reason='DCORE role menu')
                except discord.HTTPException:
                    if removing:
                        await member.add_roles(*(roles[rid] for rid in removing), reason='Restore role menu selection')
                    raise
                await interaction.followup.send('Roles updated.' if adding or removing else 'No changes to make.', ephemeral=True)
        except (discord.HTTPException, ValueError):
            await interaction.followup.send('Unable to update roles. Check permissions and try again.', ephemeral=True)
        finally:
            # Keep a lock while other clicks are queued, then release its registry entry.
            if not lock.locked() and not getattr(lock, '_waiters', None):
                self._member_locks.pop(key, None)

    async def handle_toggle(self, interaction, role_id, menu_oid):
        await self._apply_menu(interaction, menu_oid, toggle=role_id)

    async def handle_select(self, interaction, menu_role_ids, selected_ids, menu_oid):
        await self._apply_menu(interaction, menu_oid, selected_ids=selected_ids)

    @commands.hybrid_group(name="rolemenu", description="Self-assignable role menus", invoke_without_command=True)
    @commands.guild_only()
    async def rolemenu_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is not None:
            return
        embed = discord.Embed(
            title="🎭 Role Menus",
            description=(
                "`/rolemenu create <title> <style>` — create a menu (buttons/dropdown) (admin)\n"
                "`/rolemenu addrole <menu#> <role> [label] [emoji]` — add a role option (admin)\n"
                "`/rolemenu removerole <menu#> <role>` — remove a role option (admin)\n"
                "`/rolemenu post <menu#> [channel]` — post the menu (admin)\n"
                "`/rolemenu list` — list this server's menus (admin)\n"
                "`/rolemenu approval` — configure applications for a menu\n"
                "`/rolemenu review` — review applications (moderator)\n"
                "`/rolemenu applications` — view your own applications\n"
                "`/rolemenu delete <menu#>` — delete a menu (admin)\n\n"
                "Role menus can also be created and managed from the dashboard's Server Settings page."
            ),
            color=EMBED_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)

    @rolemenu_group.command(name="preview", description="Review role permissions, prerequisites and approval before joining")
    @commands.guild_only()
    async def preview(self, ctx, menu_number: int, page: int = 1):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        channel = ctx.guild.get_channel(int(doc.get("channel_id") or 0)) if doc else None
        if not doc or not doc.get("posted") or not channel or not channel.permissions_for(ctx.author).view_channel:
            return await ctx.send("No accessible posted menu.", ephemeral=True)
        roles = doc.get("roles", [])
        pages = max(1, (len(roles)+3)//4)
        if not 1 <= page <= pages:
            return await ctx.send(f"Choose a page from 1 to {pages}.", ephemeral=True)
        required = doc.get("required_role")
        held = {str(role.id) for role in ctx.author.roles}
        rules = ["Exclusive selection" if doc.get("exclusive") else "Multiple selections",
                 "Staff approval required" if (doc.get("approval") or {}).get("enabled") else "No approval required"]
        if required:
            rules.append(f"Requires <@&{required}> · " + ("met" if str(required) in held else "missing"))
        embed = discord.Embed(title=doc["title"], description="\n".join(rules), color=EMBED_COLOR)
        for entry in roles[(page-1)*4:page*4]:
            role = ctx.guild.get_role(int(entry["role_id"]))
            if not role:
                embed.add_field(name="Deleted role", value="Unavailable")
                continue
            flags = [key.replace("_", " ") for key, enabled in role.permissions if enabled]
            state = self._is_assignable(ctx.guild, role) or ("Already held" if str(role.id) in held else "Assignable under menu rules")
            embed.add_field(name=role.name, value=(state + "\n" + (", ".join(flags) or "No base permissions"))[:1024], inline=False)
        embed.set_footer(text=f"Page {page}/{pages} · Base permissions only. Channel overrides can change access.")
        await ctx.send(embed=embed, ephemeral=True)

    @rolemenu_group.command(name="create", description="Create a new self-assignable role menu (admin)")
    @app_commands.describe(title="Menu title", style="How members pick their roles", description="Optional extra text shown above the roles")
    @app_commands.choices(style=[
        app_commands.Choice(name="Buttons", value="buttons"),
        app_commands.Choice(name="Dropdown", value="dropdown"),
    ])
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def create(self, ctx: commands.Context, title: str, style: str, *, description: str = None):
        style = (style or "buttons").lower()
        if style not in ("buttons", "dropdown"):
            await ctx.send("❌ Style must be `buttons` or `dropdown`.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        counter_doc = await loop.run_in_executor(None, lambda: self.config_col.find_one_and_update(
            {"guild_id": str(ctx.guild.id)},
            {"$inc": {"menu_counter": 1}, "$setOnInsert": {"guild_id": str(ctx.guild.id)}},
            upsert=True,
            return_document=True
        ))
        menu_number = counter_doc.get("menu_counter", 1)

        doc = {
            "guild_id": str(ctx.guild.id),
            "menu_number": menu_number,
            "title": title[:256],
            "description": (description or "")[:1000] or None,
            "style": style,
            "roles": [],
            "channel_id": None,
            "message_id": None,
            "posted": False,
            "created_by": str(ctx.author.id),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await loop.run_in_executor(None, lambda: self.menus_col.insert_one(doc))

        embed = discord.Embed(
            title="✅ Role Menu Created",
            description=(
                f"**#{menu_number}** — {title} ({style})\n\n"
                f"Next: `/rolemenu addrole {menu_number} @Role` to add options, then "
                f"`/rolemenu post {menu_number} #channel` to publish it."
            ),
            color=SUCCESS_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)

    @rolemenu_group.command(name="rules", description="Set exclusive selection and an optional prerequisite role for a menu")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def menu_rules(self, ctx, menu_number: int, exclusive: bool = False,
                         required_role: discord.Role = None, clear_required: bool = False):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send('Menu not found in this server.', ephemeral=True)
            return
        required = None if clear_required else (str(required_role.id) if required_role else doc.get('required_role'))
        if required and required in {entry['role_id'] for entry in doc.get('roles', [])}:
            await ctx.send('The prerequisite must be a role outside this menu.', ephemeral=True)
            return
        changes = {'exclusive': exclusive, 'required_role': required}
        await asyncio.to_thread(self.menus_col.update_one, {'_id': doc['_id']}, {'$set': changes})
        doc.update(changes)
        await self._sync_posted_message(ctx.guild, doc)
        await ctx.send('Menu rules updated. Existing selections are reconciled on the next use.', ephemeral=True)

    @rolemenu_group.command(name="approval", description="Require moderator approval for new roles from this menu")
    @app_commands.describe(menu_number="Role menu number", enabled="Require members to apply before a role is granted",
                           question="Question members must answer (up to 100 characters)")
    @commands.has_guild_permissions(manage_guild=True, manage_roles=True)
    @commands.guild_only()
    async def menu_approval(self, ctx, menu_number: int, enabled: bool, question: str = None):
        await ctx.defer(ephemeral=True)
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send("Menu not found in this server.", ephemeral=True)
            return
        previous = doc.get("approval") or {}
        question = question.strip() if question is not None else previous.get("question", "")
        if (enabled and not question) or len(question) > 100:
            await ctx.send("Set an application question of 1–100 characters.", ephemeral=True)
            return
        if previous.get("enabled") is enabled and previous.get("question") == question:
            await ctx.send("This menu already uses those approval settings.", ephemeral=True)
            return
        approval = {"enabled": enabled, "question": question, "revision": uuid4().hex}
        await asyncio.to_thread(self.menus_col.update_one,
                                {"_id": doc["_id"], "guild_id": str(ctx.guild.id)}, {"$set": {"approval": approval}})
        doc["approval"] = approval
        await self._sync_posted_message(ctx.guild, doc)
        await ctx.send("Applications are now required for new selections from this menu." if enabled
                       else "New selections from this menu no longer require approval.", ephemeral=True)

    @rolemenu_group.command(name="review", description="Privately review pending role applications in this server")
    @commands.has_guild_permissions(manage_roles=True)
    @commands.guild_only()
    async def review_applications(self, ctx, application_id: str = None):
        await self._applications_panel(ctx, application_id, reviewer=True)

    @rolemenu_group.command(name="applications", description="Privately view the status of your role applications")
    @commands.guild_only()
    async def my_applications(self, ctx, application_id: str = None):
        await self._applications_panel(ctx, application_id, reviewer=False)

    async def _applications_panel(self, ctx, application_id, reviewer):
        if not ctx.interaction:
            command = "review" if reviewer else "applications"
            await ctx.send(f"Open /rolemenu {command} in Discord to view applications privately.")
            return
        await ctx.defer(ephemeral=True)
        member_scope = None if reviewer else ctx.author.id

        async def authorized(guild, user_id, send):
            if reviewer:
                try:
                    await self.applications.check_reviewer(guild, user_id)
                except (ApplicationError, discord.HTTPException):
                    await send("You need Manage Roles permission to review applications.", ephemeral=True)
                    return False
            return True

        async def detail(send, guild, actor, identifier):
            row = await self.applications.lookup(guild.id, identifier, member_scope)
            if not row:
                await send("Application not found.", ephemeral=True)
                return
            view = ApplicationDecision(self.applications, row, actor) if reviewer and row["state"] in ("pending", "processing") else None
            await send(embed=application_embed(row), view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

        if not await authorized(ctx.guild, ctx.author.id, ctx.send):
            return
        if application_id:
            await detail(ctx.send, ctx.guild, ctx.author.id, application_id.strip().lower())
            return
        rows = await self.applications.recent(ctx.guild.id, member_scope)
        if not rows:
            await ctx.send("There are no applications to show.", ephemeral=True)
            return
        picker = discord.ui.Select(placeholder="Open an application", options=[
            discord.SelectOption(label=f"{row['role_name'][:70]} · {row['state']}", value=row["_id"],
                                 description=f"Member {row['member_id']}") for row in rows])

        async def show(interaction):
            if interaction.user.id != ctx.author.id or interaction.guild_id != ctx.guild.id:
                await interaction.response.send_message("Open your own application list.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            if await authorized(interaction.guild, interaction.user.id, interaction.followup.send):
                await detail(interaction.followup.send, interaction.guild, interaction.user.id, picker.values[0])

        picker.callback = show
        view = discord.ui.View(timeout=300)
        view.add_item(picker)
        await ctx.send("Showing up to ten applications. Choose one to see its answer and status.", view=view, ephemeral=True)

    @rolemenu_group.command(name="addrole", description="Add a role option to a menu (admin)")
    @app_commands.describe(
        menu_number="The menu's number (see /rolemenu list)",
        role="Role to add",
        label="Optional button/option label (defaults to the role name)",
        emoji="Optional emoji shown next to the role",
    )
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def addrole(self, ctx: commands.Context, menu_number: int, role: discord.Role, label: str = None, emoji: str = None):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send(f"❌ No role menu #{menu_number} found. Use `/rolemenu list` to see your menus.", ephemeral=True)
            return
        if len(doc.get("roles", [])) >= MAX_ROLES_PER_MENU:
            await ctx.send(f"❌ This menu already has the maximum of {MAX_ROLES_PER_MENU} roles.", ephemeral=True)
            return
        if any(r["role_id"] == str(role.id) for r in doc.get("roles", [])):
            await ctx.send(f"❌ {role.mention} is already on this menu.", ephemeral=True)
            return
        if str(role.id) == doc.get('required_role'):
            await ctx.send('The prerequisite must stay outside this menu.', ephemeral=True)
            return
        err = self._is_assignable(ctx.guild, role)
        if err:
            await ctx.send(f"❌ {err}", ephemeral=True)
            return
        if emoji and not _parse_emoji(emoji):
            await ctx.send("❌ That doesn't look like a valid emoji.", ephemeral=True)
            return

        entry = {"role_id": str(role.id), "label": (label or role.name)[:80], "emoji": emoji or None}
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.menus_col.update_one(
            {"_id": doc["_id"]}, {"$push": {"roles": entry}}
        ))
        doc["roles"] = doc.get("roles", []) + [entry]
        await self._sync_posted_message(ctx.guild, doc)
        await ctx.send(f"✅ Added {role.mention} to menu **#{menu_number}** ({len(doc['roles'])}/{MAX_ROLES_PER_MENU} roles).", ephemeral=True)

    @rolemenu_group.command(name="removerole", description="Remove a role option from a menu (admin)")
    @app_commands.describe(menu_number="The menu's number", role="Role to remove")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def removerole(self, ctx: commands.Context, menu_number: int, role: discord.Role):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send(f"❌ No role menu #{menu_number} found.", ephemeral=True)
            return
        if not any(r["role_id"] == str(role.id) for r in doc.get("roles", [])):
            await ctx.send(f"❌ {role.mention} isn't on this menu.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.menus_col.update_one(
            {"_id": doc["_id"]}, {"$pull": {"roles": {"role_id": str(role.id)}}}
        ))
        doc["roles"] = [r for r in doc.get("roles", []) if r["role_id"] != str(role.id)]
        await self._sync_posted_message(ctx.guild, doc)
        await ctx.send(f"✅ Removed {role.mention} from menu **#{menu_number}**.", ephemeral=True)

    @rolemenu_group.command(name="post", description="Post a role menu to a channel (admin)")
    @app_commands.describe(menu_number="The menu's number", channel="Channel to post in (defaults to this channel)")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def post(self, ctx: commands.Context, menu_number: int, channel: discord.TextChannel = None):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send(f"❌ No role menu #{menu_number} found.", ephemeral=True)
            return
        if not doc.get("roles"):
            await ctx.send("❌ Add at least one role first with `/rolemenu addrole`.", ephemeral=True)
            return

        target = channel or ctx.channel

        # Re-posting an already-live menu — clean up the old message so it
        # doesn't linger as a stale, disconnected duplicate.
        if doc.get("posted") and doc.get("channel_id") and doc.get("message_id"):
            old_channel = ctx.guild.get_channel(int(doc["channel_id"]))
            if old_channel:
                try:
                    old_msg = await old_channel.fetch_message(int(doc["message_id"]))
                    await old_msg.delete()
                except (discord.NotFound, discord.Forbidden):
                    pass
            self._registered_menu_ids.discard(str(doc["_id"]))

        view = self._build_view(doc)
        try:
            message = await target.send(embed=self._build_embed(doc), view=view)
        except discord.Forbidden:
            await ctx.send(f"❌ I don't have permission to post in {target.mention}.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.menus_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {"channel_id": str(target.id), "message_id": str(message.id), "posted": True}}
        ))
        self.bot.add_view(view, message_id=message.id)
        self._registered_menu_ids.add(str(doc["_id"]))
        await ctx.send(f"✅ Role menu **#{menu_number}** posted in {target.mention}.", ephemeral=True)

    @rolemenu_group.command(name="list", description="List this server's role menus (admin)")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def list_menus(self, ctx: commands.Context):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(
            self.menus_col.find({"guild_id": str(ctx.guild.id)}).sort("menu_number", 1)
        ))
        if not docs:
            await ctx.send("No role menus yet — create one with `/rolemenu create`.", ephemeral=True)
            return
        lines = []
        for d in docs:
            status = "posted" if d.get("posted") else "draft"
            lines.append(f"**#{d['menu_number']}** — {d['title']} ({d['style']}, {len(d.get('roles', []))} roles, {status})")
        embed = discord.Embed(title="🎭 Role Menus", description="\n".join(lines), color=EMBED_COLOR)
        await ctx.send(embed=embed, ephemeral=True)

    @rolemenu_group.command(name="delete", description="Delete a role menu (admin)")
    @app_commands.describe(menu_number="The menu's number")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def delete(self, ctx: commands.Context, menu_number: int):
        doc = await self._get_menu(ctx.guild.id, menu_number)
        if not doc:
            await ctx.send(f"❌ No role menu #{menu_number} found.", ephemeral=True)
            return

        if doc.get("posted") and doc.get("channel_id") and doc.get("message_id"):
            channel = ctx.guild.get_channel(int(doc["channel_id"]))
            if channel:
                try:
                    msg = await channel.fetch_message(int(doc["message_id"]))
                    await msg.delete()
                except (discord.NotFound, discord.Forbidden):
                    pass

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.menus_col.delete_one({"_id": doc["_id"]}))
        self._registered_menu_ids.discard(str(doc["_id"]))
        await ctx.send(f"✅ Role menu #{menu_number} deleted.", ephemeral=True)

    async def cog_command_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ You need **Manage Server** permission to do that.", ephemeral=True)
            return
        if isinstance(error, commands.NoPrivateMessage):
            await ctx.send("❌ This only works inside a server.", ephemeral=True)
            return
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(f"❌ {error}", ephemeral=True)
            return
        log.error(f"Role menu command error: {error}")
        try:
            await ctx.send(f"❌ Something went wrong: {error}", ephemeral=True)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(RoleMenu(bot))
