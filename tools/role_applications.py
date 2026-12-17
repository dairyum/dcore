"""Persistent applications for role menus and reviewer-controlled role grants."""
import asyncio
from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

from bson import ObjectId
import discord
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from tools.embeds import EMBED_COLOR


REFERENCE = re.compile(r"[a-f0-9]{32}\Z")


class ApplicationError(Exception):
    pass


def utc_now():
    return datetime.now(timezone.utc)


def escape(text):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text))


def application_embed(row):
    embed = discord.Embed(title="Role application", color=EMBED_COLOR)
    embed.add_field(name="Member", value=f"<@{row['member_id']}>")
    embed.add_field(name="Requested role", value=escape(row["role_name"]))
    embed.add_field(name="Status", value=row["state"].capitalize())
    embed.add_field(name="Question", value=escape(row["question"]), inline=False)
    embed.add_field(name="Answer", value=escape(row["answer"])[:1024], inline=False)
    embed.set_footer(text=f"Application ID: {row['_id']}")
    return embed


class RoleApplications:
    def __init__(self, cog):
        self.cog = cog
        self.rows = cog.bot.db["role_menu_applications"]

    async def indexes(self):
        await asyncio.to_thread(self.rows.create_index, "pending_key", unique=True, sparse=True)
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("state", 1), ("created_at", -1)])
        await asyncio.to_thread(self.rows.create_index, [("guild_id", 1), ("member_id", 1), ("created_at", -1)])

    async def current_menu(self, guild_id, menu_id, revision):
        doc = await asyncio.to_thread(self.cog.menus_col.find_one, {
            "_id": ObjectId(menu_id), "guild_id": str(guild_id), "posted": True,
            "approval.enabled": True, "approval.revision": revision,
        })
        if not doc:
            raise ApplicationError("This role menu changed. Open its current options.")
        return doc

    def validate_role(self, guild, member, menu, role_id, moderator=None):
        options = {int(entry["role_id"]) for entry in menu.get("roles", ())}
        if role_id not in options:
            raise ApplicationError("This role is no longer available on the menu.")
        required = menu.get("required_role")
        if required and not member.get_role(int(required)):
            raise ApplicationError("The member does not currently have the prerequisite role.")
        if not guild.me or not guild.me.guild_permissions.manage_roles:
            raise ApplicationError("DCORE needs the Manage Roles permission.")
        role = guild.get_role(role_id)
        if not role or self.cog._is_assignable(guild, role):
            raise ApplicationError("This role can no longer be safely assigned.")
        if moderator and moderator.id != guild.owner_id and role >= moderator.top_role:
            raise ApplicationError("You can only grant roles below your highest role.")
        return role, options

    async def submit(self, guild, actor, menu_id, revision, role_id, answer):
        answer = answer.strip()
        if not 1 <= len(answer) <= 500:
            raise ApplicationError("Enter an answer of 1–500 characters.")
        doc = await self.current_menu(guild.id, menu_id, revision)
        member = await guild.fetch_member(actor)
        role, _ = self.validate_role(guild, member, doc, role_id)
        if member.get_role(role_id):
            raise ApplicationError("You already have that role.")
        scope = "exclusive" if doc.get("exclusive") else str(role_id)
        row = {"_id": uuid4().hex, "pending_key": f"{guild.id}:{menu_id}:{revision}:{actor}:{scope}",
               "guild_id": str(guild.id), "member_id": str(actor), "menu_id": menu_id, "revision": revision,
               "role_id": role.id, "role_name": role.name, "question": doc["approval"]["question"],
               "answer": answer, "state": "pending", "created_at": utc_now()}
        try:
            await asyncio.to_thread(self.rows.insert_one, row)
        except DuplicateKeyError:
            raise ApplicationError("You already have an open application for this selection.") from None
        return row

    async def lookup(self, guild_id, identifier, member_id=None):
        if not REFERENCE.fullmatch(identifier):
            return None
        query = {"_id": identifier, "guild_id": str(guild_id)}
        if member_id is not None:
            query["member_id"] = str(member_id)
        return await asyncio.to_thread(self.rows.find_one, query)

    async def recent(self, guild_id, member_id=None):
        query = {"guild_id": str(guild_id)}
        if member_id is None:
            query["state"] = {"$in": ["pending", "processing"]}
        else:
            query["member_id"] = str(member_id)
        return await asyncio.to_thread(lambda: list(self.rows.find(query).sort("created_at", -1).limit(10)))

    async def check_reviewer(self, guild, actor_id):
        moderator = await guild.fetch_member(actor_id)
        if not moderator.guild_permissions.manage_roles:
            raise ApplicationError("You need Manage Roles permission to review applications.")
        return moderator

    async def decide(self, guild, actor_id, identifier, approved):
        moderator = await self.check_reviewer(guild, actor_id)
        row = await self.lookup(guild.id, identifier)
        if not row:
            raise ApplicationError("Application not found in this server.")
        if str(actor_id) == row["member_id"]:
            raise ApplicationError("Ask another moderator to review your own application.")
        if row["state"] not in ("pending", "processing"):
            return row, False
        if not approved:
            if row["state"] == "processing":
                raise ApplicationError("An approval is in progress. Retry approval after the current attempt finishes.")
            rejected = await asyncio.to_thread(self.rows.find_one_and_update, {
                "_id": identifier, "guild_id": str(guild.id), "state": "pending",
            }, {"$set": {"state": "rejected", "reviewer_id": str(actor_id), "decided_at": utc_now()},
                "$unset": {"pending_key": ""}}, return_document=ReturnDocument.AFTER)
            if not rejected:
                raise ApplicationError("This application changed. Open it again.")
            return rejected, True

        key = (guild.id, int(row["member_id"]))
        lock = self.cog._member_locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                return await self._approve(guild, moderator, row)
        finally:
            if not lock.locked() and not getattr(lock, "_waiters", None):
                self.cog._member_locks.pop(key, None)

    async def _approve(self, guild, moderator, row):
        menu = await self.current_menu(guild.id, row["menu_id"], row["revision"])
        member = await guild.fetch_member(int(row["member_id"]))
        if moderator.id != guild.owner_id and (member.id == guild.owner_id or member.top_role >= moderator.top_role):
            raise ApplicationError("The applicant is outside your role hierarchy.")
        role, options = self.validate_role(guild, member, menu, row["role_id"], moderator)
        removing = [entry for entry in member.roles if menu.get("exclusive") and entry.id in options and entry.id != role.id]
        for existing in removing:
            self.validate_role(guild, member, menu, existing.id, moderator)
        claim = uuid4().hex
        now = utc_now()
        active = {"_id": row["_id"], "guild_id": str(guild.id)}
        acquired = await asyncio.to_thread(self.rows.update_one, {**active, "$or": [
            {"state": "pending"}, {"state": "processing", "lease_until": {"$lte": now}},
        ]}, {"$set": {"state": "processing", "lease_id": claim, "lease_until": now + timedelta(minutes=5),
                       "reviewer_id": str(moderator.id)}})
        if not acquired.matched_count:
            raise ApplicationError("Another moderator has already decided or is processing this application.")
        final_filter = {**active, "state": "processing", "lease_id": claim}
        try:
            latest = await self.current_menu(guild.id, row["menu_id"], row["revision"])
            if any(latest.get(key) != menu.get(key) for key in ("roles", "exclusive", "required_role")):
                raise ApplicationError("This role menu changed during review. Open the application again.")
        except ApplicationError:
            if row["state"] == "pending":
                await asyncio.to_thread(self.rows.update_one, final_filter,
                    {"$set": {"state": "pending"}, "$unset": {"reviewer_id": "", "lease_until": "", "lease_id": ""}})
            raise
        try:
            if not member.get_role(role.id):
                await member.add_roles(role, reason="DCORE role application approved")
            if removing:
                await member.remove_roles(*removing, reason="Replace a role in an exclusive DCORE menu")
        except discord.HTTPException as exc:
            await asyncio.to_thread(self.rows.update_one, final_filter,
                {"$set": {"lease_until": utc_now() + timedelta(seconds=30)}})
            raise ApplicationError("Discord could not confirm the role change. Check permissions and retry approval shortly.") from exc
        finished = await asyncio.to_thread(self.rows.find_one_and_update, final_filter,
            {"$set": {"state": "approved", "decided_at": utc_now()},
             "$unset": {"pending_key": "", "lease_until": "", "lease_id": ""}},
            return_document=ReturnDocument.AFTER)
        if not finished:
            raise ApplicationError("The role update needs review. Open the application again before retrying.")
        return finished, True


class ApplicationModal(discord.ui.Modal, title="Role application"):
    answer = discord.ui.TextInput(label="Your answer", style=discord.TextStyle.paragraph, min_length=1, max_length=500)

    def __init__(self, service, applicant, menu, role):
        super().__init__(timeout=300)
        self.service, self.applicant, self.menu, self.role = service, applicant, menu, role
        self.answer.placeholder = menu["approval"]["question"][:100]

    async def on_submit(self, interaction):
        if self.applicant != interaction.user.id:
            await interaction.response.send_message("Open your own role application.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            row = await self.service.submit(interaction.guild, self.applicant, str(self.menu["_id"]),
                self.menu["approval"]["revision"], self.role.id, self.answer.value)
        except (ApplicationError, discord.NotFound) as exc:
            message = str(exc) if isinstance(exc, ApplicationError) else "The application member is no longer in this server."
            await interaction.followup.send(message, ephemeral=True)
            return
        await interaction.followup.send(embed=application_embed(row), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class ApplicationStart(discord.ui.View):
    def __init__(self, service, applicant, menu, role):
        super().__init__(timeout=180)
        self.service, self.applicant, self.menu, self.role = service, applicant, menu, role

    @discord.ui.button(label="Open application", style=discord.ButtonStyle.primary)
    async def start(self, interaction, _button):
        if self.applicant != interaction.user.id:
            await interaction.response.send_message("Open your own role application.", ephemeral=True)
            return
        await interaction.response.send_modal(ApplicationModal(self.service, self.applicant, self.menu, self.role))


class ApplicationDecision(discord.ui.View):
    def __init__(self, service, row, reviewer):
        super().__init__(timeout=300)
        self.service, self.row, self.reviewer = service, row, reviewer
        self.reject.disabled = row["state"] == "processing"

    async def finish(self, interaction, approved):
        if self.reviewer != interaction.user.id:
            await interaction.response.send_message("Open your own review of the application.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            row, changed = await self.service.decide(interaction.guild, interaction.user.id, self.row["_id"], approved)
        except (ApplicationError, discord.HTTPException) as exc:
            message = str(exc) if isinstance(exc, ApplicationError) else "Discord could not validate the member or reviewer."
            await interaction.followup.send(message, ephemeral=True)
            return
        await interaction.edit_original_response(embed=application_embed(row), view=None, allowed_mentions=discord.AllowedMentions.none())
        if changed:
            try:
                member = await interaction.client.fetch_user(int(row["member_id"]))
                await member.send(f"Your application for **{escape(row['role_name'])}** was {row['state']}.",
                                  allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success)
    async def approve(self, interaction, _button):
        await self.finish(interaction, True)

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger)
    async def reject(self, interaction, _button):
        await self.finish(interaction, False)
