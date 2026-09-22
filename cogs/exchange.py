# cogs/exchange.py - Quick token<->token and token<->fiat calculator.
# Token prices come from the bot's existing price.py (same source /price and
# /tip use). Fiat rates come from a free, keyless forex API — no API key to
# configure, covers 160+ currencies including every major Latin American one.
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import asyncio
import time
import sys
import os
from tools.embeds import EMBED_COLOR, ERROR_COLOR, FOOTER_TEXT

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price

FOREX_URL = "https://open.er-api.com/v6/latest/USD"
FOREX_TTL_SECONDS = 3600  # rates don't move fast enough to justify fetching every call

_forex_cache = {"rates": None, "fetched_at": 0.0}


async def _get_forex_rates() -> dict:
    """Units of each currency per 1 USD, e.g. {"EUR": 0.86, "COP": 3078.9, ...}."""
    now = time.time()
    if _forex_cache["rates"] and (now - _forex_cache["fetched_at"]) < FOREX_TTL_SECONDS:
        return _forex_cache["rates"]
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(FOREX_URL) as r:
                if r.status == 200:
                    data = await r.json()
                    rates = data.get("rates") or {}
                    if rates:
                        _forex_cache["rates"] = rates
                        _forex_cache["fetched_at"] = now
                        return rates
    except Exception:
        pass
    # Serve a stale cache over a hard failure if we have one, even past TTL
    return _forex_cache["rates"] or {}


class Exchange(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _find_token(self, symbol: str):
        symbol = symbol.upper()
        return next((t for t in self.tokens if t['symbol'].upper() == symbol), None)

    # Named /exchange, not /convert — cogs/devtools/convert.py already owns
    # /convert for data-format conversions (JSON/YAML/color/etc), and Discord
    # won't allow two top-level commands with the same name.
    @commands.hybrid_command(name="exchange", description="Convert between tokens and/or real-world currencies (USD, EUR, local currencies...)")
    @app_commands.describe(
        amount="Amount to convert",
        from_unit="Token symbol or currency code (e.g. WAX, USD, EUR, MXN, COP)",
        to_unit="Token symbol or currency code to convert to"
    )
    async def exchange(self, ctx: commands.Context, amount: float, from_unit: str, to_unit: str):
        if amount <= 0:
            await ctx.send(embed=discord.Embed(title="❌ Invalid Amount", description="Amount must be positive.", color=ERROR_COLOR), ephemeral=True)
            return

        await ctx.defer()

        from_token = self._find_token(from_unit)
        to_token = self._find_token(to_unit)

        # Only fetch forex rates if at least one side actually needs them —
        # two configured tokens never touch the forex API at all.
        rates = {}
        if not from_token or not to_token:
            rates = await _get_forex_rates()

        async def resolve_usd_rate(unit_str, token_info):
            """Returns (usd_per_unit, display_label) or (None, error_message)."""
            if token_info:
                price = await get_token_price(token_info)
                if not price or price <= 0:
                    return None, f"No live price available for **{token_info['symbol']}** right now."
                return price, token_info['symbol']
            code = unit_str.upper()
            if code == "USD":
                return 1.0, "USD"
            rate = rates.get(code)
            if rate is None:
                return None, f"**{unit_str}** isn't a configured token or a recognized currency code."
            return 1.0 / rate, code  # usd_per_unit = 1 / (units of currency per 1 USD)

        from_usd_rate, from_label = await resolve_usd_rate(from_unit, from_token)
        if from_usd_rate is None:
            await ctx.send(embed=discord.Embed(title="❌ Conversion Error", description=from_label, color=ERROR_COLOR))
            return

        to_usd_rate, to_label = await resolve_usd_rate(to_unit, to_token)
        if to_usd_rate is None:
            await ctx.send(embed=discord.Embed(title="❌ Conversion Error", description=to_label, color=ERROR_COLOR))
            return

        usd_value = amount * from_usd_rate
        result = usd_value / to_usd_rate

        def fmt(value, is_token, token_info=None):
            if is_token:
                precision = (token_info or {}).get('precision', 6)
                precision = min(precision, 8)
                s = f"{value:.{precision}f}".rstrip('0').rstrip('.')
                return s if s else "0"
            # Fiat — 2 decimals is standard, more for sub-cent values
            if value != 0 and abs(value) < 0.01:
                return f"{value:.6f}".rstrip('0').rstrip('.')
            return f"{value:,.2f}"

        amount_str = fmt(amount, bool(from_token), from_token)
        result_str = fmt(result, bool(to_token), to_token)

        emoji_from = from_token.get('emoji', '') if from_token else ""
        emoji_to = to_token.get('emoji', '') if to_token else ""

        embed = discord.Embed(
            title="🔄 Conversion",
            description=f"**{amount_str} {from_label}** {emoji_from} = **{result_str} {to_label}** {emoji_to}",
            color=EMBED_COLOR
        )
        embed.add_field(name="Rate", value=f"1 {from_label} ≈ {fmt(from_usd_rate / to_usd_rate, bool(to_token), to_token)} {to_label}", inline=False)
        embed.set_footer(text=f"{FOOTER_TEXT} • Token prices live • FX rates ~hourly")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Exchange(bot))
