# cogs/tickets.py - Per-server support ticket system.
# Any server admin can run /ticket setup once (category + support role) and
# their members get a full ticket flow: /ticket create (or a clickable panel
# button), private channel per ticket, add/remove participants, and /ticket
# close (or a button) which posts a lightweight transcript to a log channel
# before deleting the channel. Config and open/closed tickets are stored per
# guild_id so every server's setup is independent.
import discord
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View
import asyncio
import io
import logging
import re
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, WARNING_COLOR, FOOTER_TEXT
from tools import ticket_support as support
from tools.ticket_forms import TicketCategoryView

log = logging.getLogger("tickets")

PANEL_OPEN_CUSTOM_ID = "dtempest_ticket_open"
TICKET_CLOSE_CUSTOM_ID = "dtempest_ticket_close"
DEFAULT_SLA_MINUTES = 0  # 0 = SLA alerts disabled until an admin sets one


class TicketPanelView(View):
    """Persistent view posted by /ticket panel — the public 'open a ticket' button."""

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Open Ticket", emoji="🎫", style=discord.ButtonStyle.primary, custom_id=PANEL_OPEN_CUSTOM_ID)
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message('Choose the type of support you need.',
            view=TicketCategoryView(self.cog, interaction.user.id), ephemeral=True)


class TicketControlView(View):
    """Persistent view posted inside every ticket channel — the close button."""

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Close Ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id=TICKET_CLOSE_CUSTOM_ID)
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.close_ticket(interaction, reason="Closed via button")

    @discord.ui.button(label="Take ticket", style=discord.ButtonStyle.primary, custom_id="dcore:ticket:claim")
    async def take_ticket(self, interaction, button):
        await self.cog.assign_ticket(interaction, interaction.user, claim=True)


class CSATButton(discord.ui.Button):
    """One star-rating option in the post-close satisfaction survey DM."""

    def __init__(self, stars: int):
        super().__init__(label="⭐" * stars, style=discord.ButtonStyle.secondary)
        self.stars = stars

    async def callback(self, interaction: discord.Interaction):
        view: "CSATView" = self.view
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: view.cog.tickets_col.update_one(
            {"channel_id": view.channel_id},
            {"$set": {"csat_rating": self.stars, "csat_rated_at": datetime.now(timezone.utc).isoformat()}}
        ))
        for item in view.children:
            item.disabled = True
        await interaction.response.edit_message(
            content=f"Thanks for the feedback! You rated ticket #{view.ticket_number:04d} {'⭐' * self.stars}.",
            view=view
        )
        view.stop()


class CSATView(View):
    """Sent via DM to the ticket opener right after their ticket is closed."""

    def __init__(self, cog, channel_id: str, ticket_number: int):
        super().__init__(timeout=600)
        self.cog = cog
        self.channel_id = channel_id
        self.ticket_number = ticket_number
        for i in range(1, 6):
            self.add_item(CSATButton(i))


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_col = bot.db["ticket_config"]
        self.tickets_col = bot.db["tickets"]
        bot.loop.create_task(self._register_persistent_views())
        self.check_sla.start()

    def cog_unload(self):
        self.check_sla.cancel()

    async def _register_persistent_views(self):
        await self.bot.wait_until_ready()
        self.bot.add_view(TicketPanelView(self))
        self.bot.add_view(TicketControlView(self))

    async def _get_config(self, guild_id):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_col.find_one({"guild_id": str(guild_id)}))

    def _is_staff(self, member: discord.Member, support_role_id) -> bool:
        if member.guild_permissions.manage_channels:
            return True
        if support_role_id and any(r.id == support_role_id for r in member.roles):
            return True
        return False

    # ------------------------------------------------------------------
    # Shared logic — called by both the slash/prefix commands and the
    # persistent panel/close buttons, so behavior stays identical either way.
    # ------------------------------------------------------------------
    async def create_ticket(self, ctx_or_interaction, reason: str | None, *, category='general', details=None):
        is_interaction = isinstance(ctx_or_interaction, discord.Interaction)
        guild = ctx_or_interaction.guild
        user = ctx_or_interaction.user if is_interaction else ctx_or_interaction.author

        if is_interaction and not ctx_or_interaction.response.is_done():
            await ctx_or_interaction.response.defer(ephemeral=True)

        async def respond(content):
            if is_interaction:
                await ctx_or_interaction.followup.send(content, ephemeral=True)
            else:
                await ctx_or_interaction.send(content, ephemeral=True)

        if not guild:
            await respond("❌ This only works inside a server.")
            return

        cfg = await self._get_config(guild.id)
        if not cfg or not cfg.get("enabled"):
            await respond("❌ This server hasn't set up a ticket system yet. Ask an admin to run `/ticket setup`.")
            return

        parent = guild.get_channel(cfg["category_id"])
        if not isinstance(parent, discord.CategoryChannel):
            await respond("❌ The configured ticket category no longer exists — ask an admin to run `/ticket setup` again.")
            return
        support_role = guild.get_role(cfg["support_role_id"])

        loop = asyncio.get_event_loop()

        # One open ticket per user per guild
        existing = await loop.run_in_executor(None, lambda: self.tickets_col.find_one(
            {"guild_id": str(guild.id), "user_id": str(user.id), "status": "open"}
        ))
        if existing:
            existing_channel = guild.get_channel(int(existing["channel_id"]))
            if existing_channel:
                await respond(f"⚠️ You already have an open ticket: {existing_channel.mention}")
                return

        # Atomic per-guild ticket numbering
        counter_doc = await loop.run_in_executor(None, lambda: self.config_col.find_one_and_update(
            {"guild_id": str(guild.id)},
            {"$inc": {"ticket_counter": 1}},
            return_document=True
        ))
        ticket_num = counter_doc.get("ticket_counter", 1)

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)

        chan_name = f"ticket-{ticket_num:04d}-{user.name}"[:95].lower().replace(" ", "-")
        try:
            channel = await guild.create_text_channel(
                name=chan_name,
                category=parent,
                overwrites=overwrites,
                topic=f"Ticket #{ticket_num} • Opened by {user} ({user.id})",
                reason=f"Ticket opened by {user}"
            )
        except discord.Forbidden:
            await respond("❌ I don't have permission to create channels here — ask an admin to check my role permissions.")
            return

        created_at = datetime.now(timezone.utc).isoformat()
        await loop.run_in_executor(None, lambda: self.tickets_col.insert_one({
            "guild_id": str(guild.id),
            "channel_id": str(channel.id),
            "user_id": str(user.id),
            "ticket_number": ticket_num,
            "status": "open",
            "created_at": created_at,
            "added_users": [],
            "awaiting_staff_response": True,
            "awaiting_since": created_at,
            "sla_alerted": False,
            "category": category,
            "intake": details or {},
            "reason": reason,
            "assigned_to": None,
        }))

        intro = discord.Embed(
            title=f"🎫 Ticket #{ticket_num:04d} · {category.title()}",
            description=(
                f"Welcome {user.mention}! Support will be with you shortly.\n\n"
                + (f"**Reason:** {reason}\n\n" if reason else "")
                + "Use `/ticket add @user` to bring someone else in, or click **Close Ticket** below when this is resolved."
            ),
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        intro.set_footer(text=FOOTER_TEXT)
        ping = user.mention + (f" {support_role.mention}" if support_role else "")
        await channel.send(content=ping, embed=intro, view=TicketControlView(self),
                           allowed_mentions=discord.AllowedMentions(users=[user], roles=[support_role] if support_role else [], everyone=False))

        await respond(f"✅ Ticket created: {channel.mention}")

    async def close_ticket(self, ctx_or_interaction, reason: str | None):
        is_interaction = isinstance(ctx_or_interaction, discord.Interaction)
        channel = ctx_or_interaction.channel
        user = ctx_or_interaction.user if is_interaction else ctx_or_interaction.author
        guild = ctx_or_interaction.guild

        async def respond(content, ephemeral=True):
            if is_interaction:
                if ctx_or_interaction.response.is_done():
                    await ctx_or_interaction.followup.send(content, ephemeral=ephemeral)
                else:
                    await ctx_or_interaction.response.send_message(content, ephemeral=ephemeral)
            else:
                await ctx_or_interaction.send(content)

        if not guild:
            await respond("❌ This only works inside a server.")
            return

        loop = asyncio.get_event_loop()
        ticket = await loop.run_in_executor(None, lambda: self.tickets_col.find_one({"channel_id": str(channel.id), "status": "open"}))
        if not ticket:
            await respond("❌ This isn't an open ticket channel.")
            return

        cfg = await self._get_config(guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        is_owner_user = str(user.id) == ticket["user_id"]
        if not (is_owner_user or self._is_staff(user, support_role_id)):
            await respond("❌ Only the ticket opener or support staff can close this ticket.")
            return

        await respond(f"🔒 Closing this ticket in 5 seconds... (closed by {user.mention})", ephemeral=False)

        await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
            {"channel_id": str(channel.id)},
            {"$set": {
                "status": "closed",
                "closed_at": datetime.now(timezone.utc).isoformat(),
                "closed_by": str(user.id),
                "close_reason": reason,
            }}
        ))

        # Build the transcript once — always stored on the ticket doc so
        # /ticket search can find it later, and also posted to the log
        # channel as a file if one's configured.
        opener = guild.get_member(int(ticket["user_id"]))
        transcript = "(no messages)"
        try:
            lines = []
            async for msg in channel.history(limit=200, oldest_first=True):
                ts = msg.created_at.strftime("%Y-%m-%d %H:%M")
                content = msg.content or "[embed/attachment]"
                lines.append(f"[{ts}] {msg.author}: {content}")
            transcript = "\n".join(lines) or "(no messages)"
        except Exception as e:
            log.warning(f"Ticket transcript build failed: {e}")

        await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
            {"channel_id": str(channel.id)}, {"$set": {"transcript": transcript}}
        ))

        if cfg and cfg.get("log_channel_id"):
            log_channel = guild.get_channel(cfg["log_channel_id"])
            if log_channel:
                try:
                    buf = io.BytesIO(transcript.encode("utf-8"))
                    log_embed = discord.Embed(
                        title=f"🔒 Ticket #{ticket['ticket_number']:04d} Closed",
                        description=(
                            f"Opened by: {opener.mention if opener else ticket['user_id']}\n"
                            f"Closed by: {user.mention}\n"
                            + (f"Reason: {reason}" if reason else "")
                        ),
                        color=WARNING_COLOR,
                        timestamp=datetime.now(timezone.utc)
                    )
                    await log_channel.send(embed=log_embed, file=discord.File(buf, filename=f"ticket-{ticket['ticket_number']:04d}-transcript.txt"))
                except Exception as e:
                    log.warning(f"Ticket transcript post failed: {e}")

        # Post-close satisfaction survey, DMed to whoever opened the ticket
        if opener and not opener.bot:
            try:
                await opener.send(
                    content=(
                        f"Your ticket **#{ticket['ticket_number']:04d}** in **{guild.name}** was just closed. "
                        "How would you rate the support you received?"
                    ),
                    view=CSATView(self, str(channel.id), ticket["ticket_number"])
                )
            except discord.Forbidden:
                pass
            except Exception as e:
                log.warning(f"CSAT survey DM failed: {e}")

        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket closed by {user}")
        except Exception as e:
            log.warning(f"Failed to delete ticket channel: {e}")

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    @commands.hybrid_group(name="ticket", description="Support ticket system", invoke_without_command=True)
    @commands.guild_only()
    async def ticket_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is not None:
            return
        cfg = await self._get_config(ctx.guild.id)
        embed = discord.Embed(
            title="🎫 Ticket System",
            description=(
                "`/ticket create [reason]` — open a new ticket\n"
                "`/ticket receipts` — review your recent wallet receipts\n"
                "`/ticket operation <reference>` — link a wallet or NFT receipt to support\n"
                "/ticket summary — private handoff and linked operation (staff)\n"
                "/ticket reply — preview or send a response by incident (staff)\n"
                "`/ticket close [reason]` — close the current ticket\n"
                "`/ticket add @user` — add someone to your ticket\n"
                "`/ticket remove @user` — remove someone from your ticket\n"
                "`/ticket assign @member` — assign a support team member (staff)\n"
                "`/ticket tickets` — view your open tickets\n"
                "`/ticket search <query>` — search closed ticket transcripts (staff)\n"
                "`/ticket satisfaction` — view CSAT ratings (staff)\n"
                "`/ticket setup` — configure the system (admin)\n"
                "`/ticket panel` — post the open-ticket button (admin)\n"
                "`/ticket sla <minutes>` — set the unanswered-ticket alert threshold (admin)"
            ),
            color=EMBED_COLOR
        )
        if not cfg or not cfg.get("enabled"):
            embed.add_field(name="⚠️ Not Configured", value="An admin needs to run `/ticket setup` first.", inline=False)
        await ctx.send(embed=embed, ephemeral=True)

    @ticket_group.command(name="setup", description="Configure the ticket system for this server (admin)")
    @app_commands.describe(
        category="Category where ticket channels will be created",
        support_role="Role that can see and manage every ticket",
        log_channel="Optional channel to post close transcripts to"
    )
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def setup(self, ctx: commands.Context, category: discord.CategoryChannel, support_role: discord.Role, log_channel: discord.TextChannel = None):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.config_col.update_one(
            {"guild_id": str(ctx.guild.id)},
            {
                "$set": {
                    "guild_id": str(ctx.guild.id),
                    "category_id": category.id,
                    "support_role_id": support_role.id,
                    "log_channel_id": log_channel.id if log_channel else None,
                    "enabled": True,
                },
                "$setOnInsert": {"ticket_counter": 0, "sla_minutes": DEFAULT_SLA_MINUTES},
            },
            upsert=True
        ))
        embed = discord.Embed(
            title="✅ Ticket System Configured",
            description=(
                f"**Category:** {category.name}\n"
                f"**Support role:** {support_role.mention}\n"
                f"**Log channel:** {log_channel.mention if log_channel else 'None'}"
            ),
            color=SUCCESS_COLOR
        )
        embed.add_field(name="Next step", value="Run `/ticket panel` to post the open-ticket button, or members can just use `/ticket create`.", inline=False)
        await ctx.send(embed=embed, ephemeral=True)

    @ticket_group.command(name="panel", description="Post the ticket-opening panel in a channel (admin)")
    @app_commands.describe(channel="Channel to post the panel in (defaults to this channel)")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def panel(self, ctx: commands.Context, channel: discord.TextChannel = None):
        cfg = await self._get_config(ctx.guild.id)
        if not cfg or not cfg.get("enabled"):
            await ctx.send("❌ Run `/ticket setup` first.", ephemeral=True)
            return
        target = channel or ctx.channel
        embed = discord.Embed(
            title="🎫 Need Help?",
            description="Click the button below to open a private support ticket.",
            color=EMBED_COLOR
        )
        embed.set_footer(text=FOOTER_TEXT)
        await target.send(embed=embed, view=TicketPanelView(self))
        await ctx.send(f"✅ Panel posted in {target.mention}.", ephemeral=True)

    @ticket_group.command(name="create", description="Open a new support ticket")
    @app_commands.describe(reason="Optional reason for the ticket")
    @commands.guild_only()
    async def create(self, ctx: commands.Context, *, reason: str = None):
        if reason:
            await self.create_ticket(ctx, reason)
        else:
            await ctx.send('Choose the type of support you need.', view=TicketCategoryView(self, ctx.author.id), ephemeral=True)

    @ticket_group.command(name="assign", description="Assign this open ticket to a support team member")
    @commands.guild_only()
    async def ticket_assign(self, ctx, member: discord.Member):
        await self.assign_ticket(ctx, member)

    async def assign_ticket(self, source, member, claim=False):
        interaction = isinstance(source, discord.Interaction)
        actor = source.user if interaction else source.author
        guild = source.guild
        async def respond(content):
            if interaction:
                await source.followup.send(content, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            else:
                await source.send(content, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        if interaction:
            await source.response.defer(ephemeral=True)
        else:
            await source.defer(ephemeral=True)
        if not guild:
            await respond('Use this inside an open ticket.')
            return
        cfg = await self._get_config(guild.id)
        support_id = (cfg or {}).get('support_role_id')
        # Refresh both staff memberships at the time of assignment.
        actor = await guild.fetch_member(actor.id)
        member = await guild.fetch_member(member.id)
        if member.bot or not self._is_staff(actor, support_id) or not self._is_staff(member, support_id):
            await respond('Only support staff can assign tickets to another support team member.')
            return
        query = {'guild_id': str(guild.id), 'channel_id': str(source.channel.id), 'status': 'open'}
        if claim:
            query['assigned_to'] = None
        result = await asyncio.to_thread(self.tickets_col.update_one, query, {'$set': {
            'assigned_to': str(member.id), 'assigned_by': str(actor.id), 'assigned_at': datetime.now(timezone.utc).isoformat()}})
        if not result.matched_count:
            await respond('This ticket is closed, missing or already assigned. Staff can use /ticket assign to reassign it.')
            return
        await source.channel.send(f'Ticket assigned to {member.mention}.', allowed_mentions=discord.AllowedMentions.none())
        note = ""
        if interaction or getattr(source, "interaction", None):
            ticket = await asyncio.to_thread(self.tickets_col.find_one, {
                "guild_id": str(guild.id), "channel_id": str(source.channel.id), "status": "open"})
            if ticket:
                note = "\n" + await support.summary(source.channel, ticket)
        await respond(f'Assigned to {member.display_name}.' + note)

    async def _staff_ticket(self, ctx):
        if not ctx.interaction or not ctx.guild:
            await ctx.send("Use the slash command inside an open ticket.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        cfg = await self._get_config(ctx.guild.id)
        if cfg and self._is_staff(ctx.author, cfg.get("support_role_id")):
            row = await asyncio.to_thread(self.tickets_col.find_one, {
                "guild_id": str(ctx.guild.id), "channel_id": str(ctx.channel.id), "status": "open"})
            if row:
                return row
        await ctx.send("Only support staff in an open ticket can use this.", ephemeral=True)

    @ticket_group.command(name="summary", description="Private handoff summary with the current linked operation")
    async def ticket_summary(self, ctx):
        ticket = await self._staff_ticket(ctx)
        if not ticket:
            return
        text = await support.summary(ctx.channel, ticket)
        ref = (ticket.get("intake") or {}).get("operation")
        if ref:
            row = await asyncio.to_thread(support.lookup, self.bot.db, ticket["user_id"], ref)
            text += "\n" + (support.describe(row) if row else "Linked receipt unavailable")
        await ctx.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True)

    @ticket_group.command(name="reply", description="Preview quick replies by incident or post one with publish enabled")
    async def ticket_reply(self, ctx, category: str = None, template: str = None, publish: bool = False):
        ticket = await self._staff_ticket(ctx)
        if not ticket:
            return
        group = category or ticket.get("category") or "general"
        options = support.REPLIES.get(group, {})
        if template not in options:
            listing = "\n".join(f"**{k}** · {v}" for k, v in options.items())
            return await ctx.send("Categories · " + ", ".join(support.REPLIES) + "\n" + listing, ephemeral=True)
        if publish:
            await ctx.channel.send(options[template], allowed_mentions=discord.AllowedMentions.none())
            await asyncio.to_thread(self.tickets_col.update_one, {"_id": ticket["_id"], "status": "open"},
                                    {"$set": {"awaiting_staff_response": False, "sla_alerted": False}})
        await ctx.send("Reply sent." if publish else options[template], ephemeral=True)


    @ticket_group.command(name="receipts", description="View deposit, withdrawal, pending and NFT purchase references")
    async def ticket_receipts(self, ctx):
        if not ctx.interaction:
            return await ctx.send("Use /ticket receipts for private delivery.")
        from tools.operation_receipts import ReceiptButton, operation_details
        await ctx.defer(ephemeral=True)
        rows = await asyncio.to_thread(lambda: list(self.bot.db["wallet_operation_receipts"].find(
            {"user_id": str(ctx.author.id)}).sort("created", -1).limit(5)))
        sales = await asyncio.to_thread(lambda: list(self.bot.db["transactions"].find(
            {"type": "nft_sale", "from": str(ctx.author.id)}).sort("timestamp", -1).limit(5)))
        if not rows and not sales:
            await ctx.send("No wallet receipts have been recorded for your account yet.", ephemeral=True)
            return
        embed = discord.Embed(title="Recent wallet receipts", color=EMBED_COLOR)
        view = View(timeout=300)
        for index, row in enumerate(rows, start=1):
            embed.add_field(name=f"Receipt {index}", value=operation_details(row), inline=False)
            button = ReceiptButton(row["_id"])
            button.item.label = f"View receipt {index}"
            view.add_item(button)
        for sale in sales:
            embed.add_field(name=f"NFT purchase · {sale['amount']} {sale['token']} · {sale['status']}",
                            value="nft-" + sale["tx_hash"], inline=False)
        embed.set_footer(text="Use /ticket operation with a receipt reference to share its details with support.")
        await ctx.send(embed=embed, view=view if rows else None, ephemeral=True)

    @ticket_group.command(name="operation", description="Share your receipt details with support in a new or open ticket")
    @commands.guild_only()
    async def ticket_operation(self, ctx, reference: str):
        if not ctx.interaction:
            return await ctx.send("Use /ticket operation for private delivery.")
        await ctx.defer(ephemeral=True)
        ref = reference.strip()
        row = await asyncio.to_thread(support.lookup, self.bot.db, ctx.author.id, ref)
        if not row:
            return await ctx.send("No matching operation for your account.", ephemeral=True)
        key = {"guild_id": str(ctx.guild.id), "user_id": str(ctx.author.id), "status": "open"}
        existing = await asyncio.to_thread(self.tickets_col.find_one, key)
        if existing and ctx.guild.get_channel(int(existing["channel_id"])):
            if (existing.get("intake") or {}).get("operation") not in (None, ref):
                return await ctx.send("This ticket already has a different operation.", ephemeral=True)
            result = await asyncio.to_thread(self.tickets_col.update_one, {**key, "_id": existing["_id"],
                "$or": [{"intake.operation": None}, {"intake.operation": ref}]}, {"$set": {"intake.operation": ref}})
            return await ctx.send("Linked to your open ticket." if result.matched_count else "Ticket changed.", ephemeral=True)
        category = "withdraw" if row["kind"].startswith("withdraw") else row["kind"]
        await self.create_ticket(ctx, support.describe(row), category=category, details={"operation": ref})

    @ticket_group.command(name="close", description="Close the current ticket")
    @app_commands.describe(reason="Optional close reason")
    @commands.guild_only()
    async def close(self, ctx: commands.Context, *, reason: str = None):
        await self.close_ticket(ctx, reason)

    @ticket_group.command(name="add", description="Add a user to this ticket")
    @app_commands.describe(user="The user to add")
    @commands.guild_only()
    async def add_user(self, ctx: commands.Context, user: discord.Member):
        loop = asyncio.get_event_loop()
        ticket = await loop.run_in_executor(None, lambda: self.tickets_col.find_one({"channel_id": str(ctx.channel.id), "status": "open"}))
        if not ticket:
            await ctx.send("❌ This isn't an open ticket channel.", ephemeral=True)
            return
        cfg = await self._get_config(ctx.guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        if not (str(ctx.author.id) == ticket["user_id"] or self._is_staff(ctx.author, support_role_id)):
            await ctx.send("❌ Only the ticket opener or support staff can add users.", ephemeral=True)
            return
        await ctx.channel.set_permissions(user, view_channel=True, send_messages=True, read_message_history=True)
        await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
            {"channel_id": str(ctx.channel.id)}, {"$addToSet": {"added_users": str(user.id)}}
        ))
        await ctx.send(f"✅ {user.mention} added to the ticket.")

    @ticket_group.command(name="remove", description="Remove a user from this ticket")
    @app_commands.describe(user="The user to remove")
    @commands.guild_only()
    async def remove_user(self, ctx: commands.Context, user: discord.Member):
        loop = asyncio.get_event_loop()
        ticket = await loop.run_in_executor(None, lambda: self.tickets_col.find_one({"channel_id": str(ctx.channel.id), "status": "open"}))
        if not ticket:
            await ctx.send("❌ This isn't an open ticket channel.", ephemeral=True)
            return
        cfg = await self._get_config(ctx.guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        if not (str(ctx.author.id) == ticket["user_id"] or self._is_staff(ctx.author, support_role_id)):
            await ctx.send("❌ Only the ticket opener or support staff can remove users.", ephemeral=True)
            return
        if str(user.id) == ticket["user_id"]:
            await ctx.send("❌ Can't remove the ticket opener.", ephemeral=True)
            return
        await ctx.channel.set_permissions(user, overwrite=None)
        await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
            {"channel_id": str(ctx.channel.id)}, {"$pull": {"added_users": str(user.id)}}
        ))
        await ctx.send(f"✅ {user.mention} removed from the ticket.")

    @ticket_group.command(name="tickets", description="View your open tickets in this server")
    @commands.guild_only()
    async def my_tickets(self, ctx: commands.Context):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(self.tickets_col.find(
            {"guild_id": str(ctx.guild.id), "user_id": str(ctx.author.id), "status": "open"}
        )))
        if not docs:
            await ctx.send("You don't have any open tickets in this server.", ephemeral=True)
            return
        lines = []
        for d in docs:
            ch = ctx.guild.get_channel(int(d["channel_id"]))
            lines.append(f"#{d['ticket_number']:04d} — {ch.mention if ch else '(channel deleted)'}")
        embed = discord.Embed(title="🎫 Your Open Tickets", description="\n".join(lines), color=EMBED_COLOR)
        await ctx.send(embed=embed, ephemeral=True)

    @ticket_group.command(name="sla", description="Set the unanswered-ticket alert threshold (admin)")
    @app_commands.describe(minutes="Ping support if a ticket waits this many minutes for a reply (0 disables it)")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def set_sla(self, ctx: commands.Context, minutes: int):
        if minutes < 0:
            await ctx.send("❌ Minutes can't be negative.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.config_col.update_one(
            {"guild_id": str(ctx.guild.id)},
            {"$set": {"sla_minutes": minutes}, "$setOnInsert": {"ticket_counter": 0}},
            upsert=True
        ))
        if minutes == 0:
            await ctx.send("✅ SLA alerts disabled for this server.", ephemeral=True)
        else:
            await ctx.send(f"✅ Support will be pinged if a ticket goes **{minutes} minute(s)** without a staff reply.", ephemeral=True)

    @ticket_group.command(name="satisfaction", description="View ticket satisfaction (CSAT) stats for this server (staff)")
    @commands.guild_only()
    async def satisfaction(self, ctx: commands.Context):
        cfg = await self._get_config(ctx.guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        if not self._is_staff(ctx.author, support_role_id):
            await ctx.send("❌ Only support staff can view CSAT stats.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        rated = await loop.run_in_executor(None, lambda: list(self.tickets_col.find(
            {"guild_id": str(ctx.guild.id), "csat_rating": {"$exists": True}}
        )))
        total_closed = await loop.run_in_executor(None, lambda: self.tickets_col.count_documents(
            {"guild_id": str(ctx.guild.id), "status": "closed"}
        ))
        if not rated:
            await ctx.send("No CSAT ratings yet for this server.", ephemeral=True)
            return
        avg = sum(d["csat_rating"] for d in rated) / len(rated)
        counts = {i: sum(1 for d in rated if d["csat_rating"] == i) for i in range(1, 6)}
        lines = [f"{'⭐' * i} — {counts[i]}" for i in range(5, 0, -1)]
        embed = discord.Embed(
            title="📊 Ticket Satisfaction (CSAT)",
            description=(
                f"**Average:** {avg:.1f} / 5.0 ⭐ ({len(rated)} of {total_closed} closed tickets rated)\n\n"
                + "\n".join(lines)
            ),
            color=EMBED_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)

    @ticket_group.command(name="search", description="Search closed ticket transcripts (staff)")
    @app_commands.describe(query="Text to search for, or a ticket number like 42")
    @commands.guild_only()
    async def search_transcripts(self, ctx: commands.Context, *, query: str):
        cfg = await self._get_config(ctx.guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        if not self._is_staff(ctx.author, support_role_id):
            await ctx.send("❌ Only support staff can search ticket transcripts.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        mongo_query = {"guild_id": str(ctx.guild.id), "status": "closed"}
        stripped = query.strip().lstrip("#")
        if stripped.isdigit():
            mongo_query["ticket_number"] = int(stripped)
            docs = await loop.run_in_executor(None, lambda: list(self.tickets_col.find(mongo_query).limit(10)))
        else:
            mongo_query["transcript"] = {"$regex": re.escape(query.strip()), "$options": "i"}
            docs = await loop.run_in_executor(None, lambda: list(
                self.tickets_col.find(mongo_query).sort("closed_at", -1).limit(10)
            ))

        if not docs:
            await ctx.send(f"No closed tickets found matching `{query}`.", ephemeral=True)
            return

        lines = []
        for d in docs:
            opener = ctx.guild.get_member(int(d["user_id"]))
            opener_name = opener.mention if opener else f"<@{d['user_id']}>"
            closed_at = (d.get("closed_at") or "")[:10] or "?"
            rating = d.get("csat_rating")
            rating_str = f" • {'⭐' * rating}" if rating else ""
            lines.append(f"**#{d['ticket_number']:04d}** — {opener_name} — closed {closed_at}{rating_str}")
        embed = discord.Embed(
            title=f"🔎 Ticket Search: \"{query}\"",
            description="\n".join(lines),
            color=EMBED_COLOR
        )
        embed.set_footer(text=f"{len(docs)} result(s) • ask a matching ticket number to admins for the full transcript file")
        await ctx.send(embed=embed, ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        loop = asyncio.get_event_loop()
        ticket = await loop.run_in_executor(None, lambda: self.tickets_col.find_one(
            {"channel_id": str(message.channel.id), "status": "open"}
        ))
        if not ticket:
            return

        cfg = await self._get_config(message.guild.id)
        support_role_id = cfg.get("support_role_id") if cfg else None
        member = message.guild.get_member(message.author.id)
        is_staff_msg = member is not None and self._is_staff(member, support_role_id)

        if is_staff_msg:
            await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
                {"channel_id": str(message.channel.id)},
                {"$set": {"awaiting_staff_response": False, "sla_alerted": False}}
            ))
        else:
            now_iso = datetime.now(timezone.utc).isoformat()
            await loop.run_in_executor(None, lambda: self.tickets_col.update_one(
                {"channel_id": str(message.channel.id), "awaiting_staff_response": {"$ne": True}},
                {"$set": {"awaiting_staff_response": True, "awaiting_since": now_iso, "sla_alerted": False}}
            ))

    @tasks.loop(minutes=5)
    async def check_sla(self):
        loop = asyncio.get_event_loop()
        pending = await loop.run_in_executor(None, lambda: list(self.tickets_col.find(
            {"status": "open", "awaiting_staff_response": True, "sla_alerted": {"$ne": True}}
        )))
        for ticket in pending:
            guild = self.bot.get_guild(int(ticket["guild_id"]))
            if not guild:
                continue
            cfg = await self._get_config(guild.id)
            sla_minutes = cfg.get("sla_minutes") if cfg else None
            if not sla_minutes or sla_minutes <= 0:
                continue
            awaiting_since = ticket.get("awaiting_since")
            if not awaiting_since:
                continue
            try:
                since_dt = datetime.fromisoformat(awaiting_since)
            except ValueError:
                continue
            elapsed_minutes = (datetime.now(timezone.utc) - since_dt).total_seconds() / 60
            if elapsed_minutes < sla_minutes:
                continue
            channel = guild.get_channel(int(ticket["channel_id"]))
            if not channel:
                continue
            support_role = guild.get_role(cfg["support_role_id"]) if cfg and cfg.get("support_role_id") else None
            try:
                await channel.send(
                    content=support_role.mention if support_role else None,
                    embed=discord.Embed(
                        title="⏰ SLA Alert",
                        description=f"Ticket #{ticket['ticket_number']:04d} has been waiting **{int(elapsed_minutes)} min** for a staff response.",
                        color=WARNING_COLOR
                    )
                )
            except Exception as e:
                log.warning(f"SLA alert failed for ticket {ticket.get('ticket_number')}: {e}")
            await loop.run_in_executor(None, lambda t=ticket: self.tickets_col.update_one(
                {"_id": t["_id"]}, {"$set": {"sla_alerted": True}}
            ))

    @check_sla.before_loop
    async def before_check_sla(self):
        await self.bot.wait_until_ready()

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
        log.error(f"Ticket command error: {error}")
        try:
            await ctx.send(f"❌ Something went wrong: {error}", ephemeral=True)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(Tickets(bot))
