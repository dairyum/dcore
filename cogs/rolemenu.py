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

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.ui import View

from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, FOOTER_TEXT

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
        self.role_id = int(entry["role_id"])

    async def callback(self, interaction: discord.Interaction):
        await self.cog.handle_toggle(interaction, self.role_id)


class RoleMenuButtonView(View):
    def __init__(self, cog, menu_doc: dict):
        super().__init__(timeout=None)
        for entry in menu_doc.get("roles", [])[:MAX_ROLES_PER_MENU]:
            self.add_item(RoleMenuButton(cog, str(menu_doc["_id"]), entry))


class RoleMenuSelect(discord.ui.Select):
    def __init__(self, cog, menu_oid: str, roles: list):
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
            max_values=len(options) or 1,
            options=options,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        menu_role_ids = {int(o.value) for o in self.options}
        selected_ids = {int(v) for v in self.values}
        await self.cog.handle_select(interaction, menu_role_ids, selected_ids)


class RoleMenuSelectView(View):
    def __init__(self, cog, menu_doc: dict):
        super().__init__(timeout=None)
        self.add_item(RoleMenuSelect(cog, str(menu_doc["_id"]), menu_doc.get("roles", [])))


class RoleMenu(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_col = bot.db["rolemenu_config"]
        self.menus_col = bot.db["role_menus"]
        self._registered_menu_ids = set()
        bot.loop.create_task(self._register_existing_views())
        self.sync_dashboard_menus.start()

    def cog_unload(self):
        self.sync_dashboard_menus.cancel()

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

    @tasks.loop(seconds=30)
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
        style_note = (
            "Pick your roles from the dropdown below, then confirm."
            if doc.get("style") == "dropdown"
            else "Click a button below to toggle that role on yourself."
        )
        desc = doc.get("description") or ""
        desc = (desc + "\n\n" if desc else "") + f"-# {style_note}"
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
    async def handle_toggle(self, interaction: discord.Interaction, role_id: int):
        guild = interaction.guild
        if not guild:
            return
        role = guild.get_role(role_id)
        if not role:
            await interaction.response.send_message("❌ That role no longer exists.", ephemeral=True)
            return
        member = guild.get_member(interaction.user.id) or interaction.user
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Role menu toggle")
                await interaction.response.send_message(f"➖ Removed **{role.name}**.", ephemeral=True)
            else:
                await member.add_roles(role, reason="Role menu toggle")
                await interaction.response.send_message(f"➕ Added **{role.name}**.", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don't have permission to manage that role — ask an admin to check my role position.",
                ephemeral=True
            )

    async def handle_select(self, interaction: discord.Interaction, menu_role_ids: set, selected_ids: set):
        guild = interaction.guild
        if not guild:
            return
        member = guild.get_member(interaction.user.id) or interaction.user
        to_add, to_remove = [], []
        for rid in menu_role_ids:
            role = guild.get_role(rid)
            if not role:
                continue
            has = role in member.roles
            wants = rid in selected_ids
            if wants and not has:
                to_add.append(role)
            elif not wants and has:
                to_remove.append(role)

        if not to_add and not to_remove:
            await interaction.response.send_message("No changes to make.", ephemeral=True)
            return

        try:
            if to_add:
                await member.add_roles(*to_add, reason="Role menu selection")
            if to_remove:
                await member.remove_roles(*to_remove, reason="Role menu selection")
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don't have permission to manage one of those roles — ask an admin to check my role position.",
                ephemeral=True
            )
            return

        parts = []
        if to_add:
            parts.append("Added: " + ", ".join(r.name for r in to_add))
        if to_remove:
            parts.append("Removed: " + ", ".join(r.name for r in to_remove))
        await interaction.response.send_message("✅ " + " • ".join(parts), ephemeral=True)

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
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
                "`/rolemenu delete <menu#>` — delete a menu (admin)\n\n"
                "Role menus can also be created and managed from the dashboard's Server Settings page."
            ),
            color=EMBED_COLOR
        )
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
