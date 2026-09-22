# tools/pagination.py - Vista generica de paginacion con botones ◀ ▶
import discord
from discord.ui import Button, View


class PaginatedEmbedView(View):
    """Vista generica de paginacion con botones ⏪ ◀️ 1/N ▶️ ⏩.

    page_fn(page_index) -> (embed, total_pages)
    """

    def __init__(self, author, page_fn, total_pages=1, timeout=180):
        super().__init__(timeout=timeout)
        self.author = author
        self.page_fn = page_fn
        self.page = 0
        self.total_pages = max(1, total_pages)

        self.first_btn = Button(emoji="⏪", style=discord.ButtonStyle.secondary, disabled=True)
        self.first_btn.callback = self.first_page
        self.prev_btn = Button(emoji="◀️", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.next_btn = Button(emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.last_btn = Button(emoji="⏩", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.last_btn.callback = self.last_page

        for b in (self.first_btn, self.prev_btn, self.page_btn, self.next_btn, self.last_btn):
            self.add_item(b)
        self._update_buttons()

    def _update_buttons(self):
        self.first_btn.disabled = self.page == 0
        self.prev_btn.disabled = self.page == 0
        self.next_btn.disabled = self.page >= self.total_pages - 1
        self.last_btn.disabled = self.page >= self.total_pages - 1
        self.page_btn.label = f"{self.page + 1}/{self.total_pages}"

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("❌ This list is not for you.", ephemeral=True)
            return False
        return True

    async def _render(self, interaction: discord.Interaction, page: int):
        embed, total = self.page_fn(page)
        self.total_pages = max(1, total)
        self._update_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        await self._render(interaction, 0)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        if self.page > 0:
            await self._render(interaction, self.page - 1)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        if self.page < self.total_pages - 1:
            await self._render(interaction, self.page + 1)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        await self._render(interaction, self.total_pages - 1)
