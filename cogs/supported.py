import asyncio
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import Button, View
import logging
from datetime import datetime, timezone
from time import monotonic

from tools.deposit_ui import memo_label, network_info, network_key

logger = logging.getLogger(__name__)

# Discord embeds cap at 25 fields; with 61+ tokens registered (and growing)
# a single embed blew past that limit and threw on every /supported call.
# Paginate instead, same pattern as balance.py's wallet dashboard.
TOKENS_PER_PAGE = 12


def asset_matches(tokens, token=None, network=None):
    query = (token or "").strip().casefold()
    selected_network = network_key(network.strip().replace(" ", "_")) if network else None
    rows = [row for row in tokens if (not selected_network or network_key(row.get("blockchain") or "") == selected_network)]
    exact = [row for row in rows if (row.get("symbol") or "").casefold() == query]
    if exact:
        return exact
    return [row for row in rows if query in (row.get("symbol") or "").casefold() or query in (row.get("name") or "").casefold()]


def asset_card(bot, token, command_ids):
    symbol = token["symbol"]
    network = (token.get("blockchain") or "").lower()
    chain, chain_id, _ = network_info(network)
    contract = token.get("contract") or token.get("contract_address")
    if not contract and network == "wax" and symbol == "WAX":
        contract = "eosio.token"
    embed = discord.Embed(title=f"{token.get('name') or symbol} ({symbol})",
                          description=chain, color=0x00BFFF)
    if chain_id:
        embed.add_field(name="Chain ID", value=chain_id)
    embed.add_field(name="Precision", value=f"{token.get('precision', 0)} decimals")
    embed.add_field(name="Contract", value=f"`{contract}`" if contract else "Native asset or no contract configured",
                    inline=False)
    operations = {}
    for command, cog in (("deposit", "Deposit"), ("withdraw", "Withdraw")):
        handler = getattr(bot.get_cog(cog), "handlers", {})
        operations[command] = network in handler
    swap = bot.get_cog("Swap")
    operations["swap"] = bool(network == "wax" and swap and swap._get_wax_token(symbol))
    memo = memo_label(network)
    embed.add_field(name="Deposit memo", value=(f"Required · {memo}. Use the exact value shown by the bot."
                    if memo else "No memo required by the configured network route.")
                    if operations["deposit"] else "Deposits unavailable on this network.", inline=False)
    lines = []
    ambiguous = len({network_key(row.get("blockchain") or "") for row in bot.tokens
                     if row.get("symbol", "").upper() == symbol.upper()}) > 1
    for command, enabled in operations.items():
        mention = f"</{command}:{command_ids[command]}>" if command in command_ids else f"`/{command}`"
        if not enabled:
            lines.append(f"• **{command.capitalize()}** · Unavailable")
        elif ambiguous and command in ("deposit", "withdraw"):
            lines.append(f"• **{command.capitalize()}** · Symbol shared across networks. Verify the network in {mention} before continuing.")
        else:
            option = "token_symbol" if command == "withdraw" else "from_token" if command == "swap" else "token"
            lines.append(f"• **{command.capitalize()}** · {mention} (`{option}:{symbol}`)")
    embed.add_field(name="Available operations", value="\n".join(lines), inline=False)
    embed.set_footer(text="DCORE · Availability reflects configured routes")
    return embed


class SupportedPaginationView(View):
    def __init__(self, ctx, tokens, bot, per_page=TOKENS_PER_PAGE, *, command_ids=None):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.tokens = tokens
        self.bot = bot
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (len(tokens) + per_page - 1) // per_page)
        self.command_ids = command_ids or {}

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

        self.asset_select = discord.ui.Select(placeholder="Open a token and network", row=1)
        self.asset_select.callback = self.open_asset
        self.add_item(self.asset_select)
        self._update_buttons()

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.last_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"
        start = self.current_page * self.per_page
        self.asset_select.options = [
            discord.SelectOption(label=f"{token['symbol']} · {network_info(token.get('blockchain') or '')[0]}"[:100],
                                 value=str(index))
            for index, token in enumerate(self.tokens[start:start + self.per_page], start)
        ]

    async def open_asset(self, interaction):
        if not await self._check_user(interaction):
            return
        token = self.tokens[int(self.asset_select.values[0])]
        await interaction.response.send_message(embed=asset_card(self.bot, token, self.command_ids), ephemeral=True)

    def get_embed_for_page(self, page):
        start = page * self.per_page
        end = start + self.per_page
        page_tokens = self.tokens[start:end]

        embed = discord.Embed(
            title="⚡ DCORE Supported Assets",
            description="Choose a token and network to see its contract, deposit memo and available operations.",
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

        avatar = getattr(self.bot.user, "avatar", None)
        avatar_url = avatar.url if avatar else None
        embed.set_footer(
            text=f"Assets: {len(self.tokens)} · Page {page + 1}/{self.total_pages} · DCORE",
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
        self.command_ids = {}
        self.commands_checked_at = 0

    async def registered_commands(self):
        if monotonic() >= self.commands_checked_at:
            self.commands_checked_at = monotonic() + 300
            try:
                async with asyncio.timeout(5):
                    registered = await self.bot.tree.fetch_commands()
                self.command_ids = {item.name: item.id for item in registered
                                    if item.type is discord.AppCommandType.chat_input}
            except (discord.HTTPException, aiohttp.ClientError, TimeoutError):
                pass
        return self.command_ids

    @commands.hybrid_command(name="supported", description="Browse supported assets and see which operations each network supports")
    @app_commands.describe(token="Token symbol or name, such as NOVO", network="Filter by network, such as wax")
    async def supported(self, ctx: commands.Context, token: str = None, network: str = None):
        """Display supported tokens in a paginated, modern embed."""
        await ctx.defer()
        try:
            if not hasattr(self.bot, 'tokens') or not self.bot.tokens:
                await ctx.send("⚠️ **Error**: No supported tokens found.")
                return

            matches = asset_matches(self.bot.tokens, token, network)
            if not matches:
                await ctx.send("No supported assets match that token and network.", ephemeral=True)
                return
            tokens = sorted(matches, key=lambda t: (t.get('blockchain', ''), t.get('symbol', '')))
            command_ids = await self.registered_commands()
            if len(tokens) == 1 and (token or network):
                await ctx.send(embed=asset_card(self.bot, tokens[0], command_ids))
                return
            view = SupportedPaginationView(ctx, tokens, self.bot, command_ids=command_ids)
            await ctx.send(embed=view.get_embed_for_page(0), view=view)
        except Exception as e:
            logger.error(f"Error in supported command: {e}")
            await ctx.send("⚠️ **Error**: Failed to display tokens.")


async def setup(bot):
    await bot.add_cog(SupportedCog(bot))
