import discord
from discord.ext import commands
from discord.ui import Button, View
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# Discord embeds cap at 25 fields; with 61+ tokens registered (and growing)
# a single embed blew past that limit and threw on every /supported call.
# Paginate instead, same pattern as balance.py's wallet dashboard.
TOKENS_PER_PAGE = 12


class SupportedPaginationView(View):
    def __init__(self, ctx, tokens, bot, per_page=TOKENS_PER_PAGE):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.tokens = tokens
        self.bot = bot
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (len(tokens) + per_page - 1) // per_page)

        self.first_btn = Button(emoji="⏮️", style=discord.ButtonStyle.secondary, disabled=True)
        self.first_btn.callback = self.first_page
        self.add_item(self.first_btn)

        self.prev_btn = Button(emoji="◀️", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.last_btn = Button(emoji="⏭️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.last_btn.callback = self.last_page
        self.add_item(self.last_btn)

        self._update_buttons()

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.last_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"

    def get_embed_for_page(self, page):
        start = page * self.per_page
        end = start + self.per_page
        page_tokens = self.tokens[start:end]

        embed = discord.Embed(
            title="⚡ DTEMPEST Supported Assets",
            description="List of all cryptocurrencies currently integrated into the core ecosystem.",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        )

        for t in page_tokens:
            contract_str = f"\n`Contract: {t.get('contract', 'None')}`" if t.get('contract') else ""
            embed.add_field(
                name=f"{t.get('emoji', '🪙')} {t.get('name', t['symbol'])} ({t['symbol']})",
                value=f"> **Network:** {t.get('blockchain', 'unknown').capitalize()}\n"
                      f"> **Precision:** {t.get('precision', 0)} decimals{contract_str}",
                inline=True
            )

        avatar_url = self.bot.user.avatar.url if self.bot.user.avatar else None
        embed.set_footer(
            text=f"Total Assets: {len(self.tokens)} | Page {page + 1}/{self.total_pages} | DTEMPEST Protocol",
            icon_url=avatar_url
        )
        return embed

    async def _check_user(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This is not your command.", ephemeral=True)
            return False
        return True

    async def _safe_edit(self, interaction: discord.Interaction):
        """Discord invalidates an interaction token if the response isn't
        sent within ~3s (slow event loop, network hiccup) — that shows up as
        a NotFound/"Unknown interaction" 404. It's a lost button click, not a
        bug worth an unhandled-exception log, so swallow it quietly."""
        embed = self.get_embed_for_page(self.current_page)
        try:
            await interaction.response.edit_message(embed=embed, view=self)
        except discord.InteractionResponded:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.NotFound:
            pass

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = 0
        self._update_buttons()
        await self._safe_edit(interaction)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = self.total_pages - 1
        self._update_buttons()
        await self._safe_edit(interaction)


class SupportedCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="supported", description="Display all supported tokens")
    async def supported(self, ctx: commands.Context):
        """Display supported tokens in a paginated, modern embed."""
        await ctx.defer()
        try:
            if not hasattr(self.bot, 'tokens') or not self.bot.tokens:
                await ctx.send("⚠️ **Error**: No supported tokens found.")
                return

            tokens = sorted(self.bot.tokens, key=lambda t: (t.get('blockchain', ''), t.get('symbol', '')))
            view = SupportedPaginationView(ctx, tokens, self.bot)
            await ctx.send(embed=view.get_embed_for_page(0), view=view)
        except Exception as e:
            logger.error(f"Error in supported command: {e}")
            await ctx.send("⚠️ **Error**: Failed to display tokens.")


async def setup(bot):
    await bot.add_cog(SupportedCog(bot))
