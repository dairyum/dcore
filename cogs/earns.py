import discord
from discord.ext import commands
from discord.ui import Button, View
from datetime import datetime, timezone
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.embeds import ECONOMY_COLOR, FOOTER_TEXT, FOOTER_ICON, WALLET_URL

SERVERS_PER_PAGE = 5

EARN_SERVERS = [
    {"name": "NOVOPANGEA", "invite": "https://discord.gg/novopangea", "token": "NOVO"},
    {"name": "CHILLNET", "invite": "https://discord.gg/6pnfyK5T22", "token": "SHIT"},
    {"name": "GENIES LOUNGE", "invite": "https://discord.gg/kn2PygXB8T", "token": "BGT"},
    {"name": "GetRight Games", "invite": "https://discord.gg/5FXYddgPpg", "token": "NKFE"},
    {"name": "Vmax Cats", "invite": "https://discord.gg/bd9jBqPhGK", "token": "KIJO"},
    {"name": "AGARWOODS", "invite": "https://discord.gg/zfbRv6u99Z", "token": "AGAR"},
]

TOKEN_DEFAULTS = {
    "NOVO": {"emoji": "🔵", "name": "NovoPangea"},
    "SHIT": {"emoji": "💚", "name": "ShitCoin"},
    "BGT":  {"emoji": "🧞", "name": "BGT Token"},
    "AGAR": {"emoji": "🌿", "name": "Agar"},
    "KIJO": {"emoji": "<:kijo:1564402035833704539>", "name": "KIJO"},
}


class EarnsPaginationView(View):
    def __init__(self, ctx, servers, bot):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.servers = servers
        self.bot = bot
        self.current_page = 0
        self.total_pages = max(1, (len(servers) + SERVERS_PER_PAGE - 1) // SERVERS_PER_PAGE)

        self.first_btn = Button(emoji="\u23EE\uFE0F", style=discord.ButtonStyle.secondary, disabled=True)
        self.first_btn.callback = self.first_page
        self.add_item(self.first_btn)

        self.prev_btn = Button(emoji="\u25C0\uFE0F", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="\u25B6\uFE0F", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.last_btn = Button(emoji="\u23ED\uFE0F", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.last_btn.callback = self.last_page
        self.add_item(self.last_btn)

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.last_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"

    def _get_token_info(self, symbol):
        db_token = next(
            (t for t in self.bot.tokens if t.get('symbol', '').upper() == symbol.upper()),
            None
        )
        default = TOKEN_DEFAULTS.get(symbol.upper(), {})
        emoji = (default.get('emoji') if symbol.upper() == 'KIJO' else None) or (db_token.get('emoji') if db_token else None) or default.get('emoji', '🪙')
        name = (db_token.get('name') if db_token else None) or default.get('name', symbol)
        blockchain = db_token.get('blockchain') if db_token else None
        return emoji, name, blockchain

    def get_embed_for_page(self, page):
        start = page * SERVERS_PER_PAGE
        end = start + SERVERS_PER_PAGE
        page_servers = self.servers[start:end]

        embed = discord.Embed(
            title="💰 Earn Tokens",
            description="Join these communities and start earning tokens!",
            color=ECONOMY_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url=WALLET_URL)

        for server in page_servers:
            emoji, _, blockchain = self._get_token_info(server['token'])
            token_line = f"**{server['token']}** · {blockchain.upper()}" if blockchain else f"**{server['token']}**"

            embed.add_field(
                name=f"{emoji} {server['name']}",
                value=f"{token_line}\n🔗 [Join Server]({server['invite']})",
                inline=True
            )

        embed.set_footer(
            text=f"Page {page + 1}/{self.total_pages} • {len(self.servers)} communities — {FOOTER_TEXT}",
            icon_url=FOOTER_ICON
        )
        return embed

    async def _check_user(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This is not your menu.", ephemeral=True)
            return False
        return True

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.get_embed_for_page(self.current_page), view=self)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.get_embed_for_page(self.current_page), view=self)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.get_embed_for_page(self.current_page), view=self)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = self.total_pages - 1
        self._update_buttons()
        await interaction.response.edit_message(embed=self.get_embed_for_page(self.current_page), view=self)


class Earns(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="earns", description="View servers where you can earn tokens")
    async def earns(self, ctx: commands.Context):
        view = EarnsPaginationView(ctx, EARN_SERVERS, self.bot)
        await ctx.send(embed=view.get_embed_for_page(0), view=view)


async def setup(bot):
    await bot.add_cog(Earns(bot))
