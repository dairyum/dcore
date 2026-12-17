import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import View, Button
import asyncio
from datetime import datetime, timezone
import logging

logger = logging.getLogger(__name__)


class ChangelogPaginator(View):
    def __init__(self, bot, entries, page=0, author_id=None):
        super().__init__(timeout=120)
        self.bot = bot
        self.entries = entries
        self.page = page
        self.author_id = author_id
        self.max_page = max(0, (len(entries) - 1) // 5)
        self._update_buttons()

    def _update_buttons(self):
        self.clear_items()
        self.add_item(ChangelogNavButton(emoji="◀", page_delta=-1, paginator=self, disabled=self.page == 0))
        self.add_item(ChangelogPageIndicator(paginator=self))
        self.add_item(ChangelogNavButton(emoji="▶", page_delta=1, paginator=self, disabled=self.page >= self.max_page))

    async def interaction_check(self, interaction):
        if self.author_id and interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the command user can navigate.", ephemeral=True)
            return False
        return True

    def get_page_embed(self):
        start = self.page * 5
        end = start + 5
        page_entries = self.entries[start:end]

        embed = discord.Embed(
            title="📝 Changelog",
            description="Recent updates and changes",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        )

        if not page_entries:
            embed.description = "No changelog entries yet."
            return embed

        for entry in page_entries:
            entry_id = entry.get("entry_id", "?")
            title = entry.get("title", "Untitled")
            description = entry.get("description", "No description")
            date = entry.get("date", "Unknown")
            author = entry.get("author_name", "Unknown")
            tag = entry.get("tag", "")

            tag_text = f" [{tag}]" if tag else ""
            field_value = f"{description}\n📅 {date} | By: {author}{tag_text}"
            embed.add_field(
                name=f"#{entry_id} — {title}",
                value=field_value,
                inline=False
            )

        embed.set_footer(text=f"Page {self.page + 1}/{self.max_page + 1} | {len(self.entries)} entries total")
        return embed


class ChangelogNavButton(Button):
    def __init__(self, emoji, page_delta, paginator, disabled=False):
        super().__init__(emoji=emoji, style=discord.ButtonStyle.secondary, disabled=disabled)
        self.page_delta = page_delta
        self.paginator = paginator

    async def callback(self, interaction):
        self.paginator.page += self.page_delta
        self.paginator.page = max(0, min(self.paginator.page, self.paginator.max_page))
        self.paginator._update_buttons()
        embed = self.paginator.get_page_embed()
        await interaction.response.edit_message(embed=embed, view=self.paginator)


class ChangelogPageIndicator(Button):
    def __init__(self, paginator):
        super().__init__(label=f"{paginator.page + 1}/{paginator.max_page + 1}", style=discord.ButtonStyle.primary, disabled=True)
        self.paginator = paginator

    async def callback(self, interaction):
        pass


class ConfirmDeleteView(View):
    def __init__(self, bot, entry_id, author_id):
        super().__init__(timeout=30)
        self.bot = bot
        self.entry_id = entry_id
        self.author_id = author_id

    async def interaction_check(self, interaction):
        return interaction.user.id == self.author_id

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger, emoji="✅")
    async def confirm(self, interaction, button):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.bot.db["changelog"].delete_one({"entry_id": self.entry_id}))
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(title="✅ Entry Deleted", color=0x00FF00),
            view=None
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(title="❌ Deletion Cancelled", color=0xC0C0C0),
            view=None
        )


class Changelog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.changelog_col = bot.db["changelog"]
        self.owner_id = getattr(bot, "admin_id", None)

    async def _get_next_id(self):
        loop = asyncio.get_event_loop()
        counter = await loop.run_in_executor(None, lambda: self.bot.db["counters"].find_one_and_update(
            {"_id": "changelog"},
            {"$inc": {"seq": 1}},
            upsert=True,
            return_document=True
        ))
        return counter.get("seq", 1)

    @commands.group(invoke_without_command=True, name="changelog")
    async def changelog(self, ctx: commands.Context):
        """View the changelog with pagination"""
        loop = asyncio.get_event_loop()
        entries = await loop.run_in_executor(None, lambda: list(
            self.changelog_col.find().sort("entry_id", -1)
        ))

        if not entries:
            embed = discord.Embed(
                title="📝 Changelog",
                description="No changelog entries yet. Use `changelog add` to create one.",
                color=0x00BFFF
            )
            await ctx.send(embed=embed)
            return

        paginator = ChangelogPaginator(self.bot, entries, page=0, author_id=ctx.author.id)
        embed = paginator.get_page_embed()
        await ctx.send(embed=embed, view=paginator)

    @changelog.command(name="add")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(title="Entry title", description="Entry description", tag="Optional tag (Bugfix, Feature, Update, etc.)")
    async def changelog_add(self, ctx: commands.Context, title: str, description: str, tag: str = None):
        """Add a new changelog entry (Owner only)"""
        if ctx.author.id != self.owner_id:
            await ctx.send("❌ Only the bot owner can manage changelogs.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        entry_id = await self._get_next_id()
        now = datetime.now(timezone.utc)

        doc = {
            "entry_id": entry_id,
            "title": title,
            "description": description,
            "tag": tag,
            "date": now.strftime("%Y-%m-%d %H:%M UTC"),
            "author_id": str(ctx.author.id),
            "author_name": ctx.author.display_name,
            "created_at": now.isoformat()
        }

        await loop.run_in_executor(None, lambda: self.changelog_col.insert_one(doc))

        embed = discord.Embed(
            title="✅ Changelog Entry Added",
            color=0x00FF00,
            timestamp=now
        )
        embed.add_field(name="ID", value=f"#{entry_id}", inline=True)
        embed.add_field(name="Title", value=title, inline=True)
        embed.add_field(name="Description", value=description[:200], inline=False)
        if tag:
            embed.add_field(name="Tag", value=tag, inline=True)

        await ctx.send(embed=embed)

    @changelog.command(name="edit")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(entry_id="Entry ID number", title="New title (optional)", description="New description (optional)", tag="New tag (optional)")
    async def changelog_edit(self, ctx: commands.Context, entry_id: int, title: str = None, description: str = None, tag: str = None):
        """Edit an existing changelog entry (Owner only)"""
        if ctx.author.id != self.owner_id:
            await ctx.send("❌ Only the bot owner can manage changelogs.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        existing = await loop.run_in_executor(None, lambda: self.changelog_col.find_one({"entry_id": entry_id}))

        if not existing:
            await ctx.send(f"❌ Entry #{entry_id} not found.")
            return

        updates = {}
        if title is not None:
            updates["title"] = title
        if description is not None:
            updates["description"] = description
        if tag is not None:
            updates["tag"] = tag
        updates["edited_at"] = datetime.now(timezone.utc).isoformat()
        updates["edited_by"] = ctx.author.display_name

        if len(updates) <= 2:
            await ctx.send("❌ Provide at least one field to change (title, description, or tag).")
            return

        await loop.run_in_executor(None, lambda: self.changelog_col.update_one(
            {"entry_id": entry_id},
            {"$set": updates}
        ))

        updated_doc = await loop.run_in_executor(None, lambda: self.changelog_col.find_one({"entry_id": entry_id}))

        embed = discord.Embed(
            title="✅ Changelog Entry Updated",
            description=f"Entry #{entry_id} has been updated.",
            color=0x00FF00,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Title", value=updated_doc.get("title", ""), inline=True)
        embed.add_field(name="Description", value=updated_doc.get("description", "")[:200], inline=False)
        embed.add_field(name="Tag", value=updated_doc.get("tag", "None"), inline=True)

        await ctx.send(embed=embed)

    @changelog.command(name="delete")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(entry_id="Entry ID number to delete")
    async def changelog_delete(self, ctx: commands.Context, entry_id: int):
        """Delete a changelog entry (Owner only)"""
        if ctx.author.id != self.owner_id:
            await ctx.send("❌ Only the bot owner can manage changelogs.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        existing = await loop.run_in_executor(None, lambda: self.changelog_col.find_one({"entry_id": entry_id}))

        if not existing:
            await ctx.send(f"❌ Entry #{entry_id} not found.")
            return

        embed = discord.Embed(
            title="⚠️ Confirm Deletion",
            description=f"Are you sure you want to delete **#{entry_id} — {existing.get('title', 'Untitled')}**?",
            color=0xFF0000
        )
        embed.add_field(name="ID", value=f"#{entry_id}", inline=True)
        embed.add_field(name="Date", value=existing.get("date", "Unknown"), inline=True)

        view = ConfirmDeleteView(self.bot, entry_id, ctx.author.id)
        await ctx.send(embed=embed, view=view)


async def setup(bot):
    await bot.add_cog(Changelog(bot))
