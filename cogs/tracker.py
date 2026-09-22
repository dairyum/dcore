# tracker.py — Price Tracker: Alcor Exchange (WAX) + CoinGecko (WAX nativo + EVM)
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import logging
import io
import time
from datetime import datetime, timezone
from tools.embeds import send_loading, error_embed

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# URLs de API
# ─────────────────────────────────────────────────────────────────────────────

ALCOR_V2_TOKEN   = "https://wax.alcor.exchange/api/v2/tokens/{slug}"
ALCOR_V1_MARKETS = "https://wax.alcor.exchange/api/markets"          # lista con IDs numéricos + ticker_id
# Real spot-orderbook chart endpoint, confirmed by reading Alcor's own
# frontend source (components/trade/Chart.vue, TradingView getBars call) and
# verified live. Keyed by ticker_id ("symbol-contract_basesym-basecontract"),
# NOT the numeric market id — that's a different, incompatible ID space.
ALCOR_V2_TICKER_CHARTS = "https://wax.alcor.exchange/api/v2/tickers/{ticker_id}/charts"

COINGECKO_PRICE  = "https://api.coingecko.com/api/v3/simple/price"
COINGECKO_CHART  = "https://api.coingecko.com/api/v3/coins/{id}/market_chart"

# GeckoTerminal on-chain OHLCV — fallback for when Alcor's own charts
# endpoint above has no data (verified live: it currently 404s for every
# market, not just obscure ones, so this is the source doing the real work
# right now). GeckoTerminal indexes the WAX network directly, and its pool
# address for any Alcor pair is just "swap.alcor:{the same market_id}" —
# confirmed live, no separate lookup needed.
GECKOTERMINAL_OHLCV = "https://api.geckoterminal.com/api/v2/networks/wax/pools/swap.alcor%3A{id}/ohlcv/{timeframe}"

# ─────────────────────────────────────────────────────────────────────────────
# Configuración de tokens
# ─────────────────────────────────────────────────────────────────────────────

# Tokens WAX que tienen precio en CoinGecko directamente
# → para estos: precio Y chart vienen de CoinGecko
COINGECKO_WAX_TOKENS = {
    "WAX": "wax",
}

# Tokens WAX que solo están en Alcor
# slug = "symbol-contract"  (igual que tu price.py)
ALCOR_ONLY_TOKENS = {
    "AGAR":    "agar-token.agar",
    "DTEM":    "dtem-tempestgame1",
    "DTX":     "dtx-tempestgame1",
    "SHIT":    "shit-meta33matrix",
    "HAZE":    "haze-kushkings.gm",
    "BGT":     "bgt-genie.bx",
    "NOVO":    "novo-tokens.novo",
    "CTHULHU": "cthulhu-meta33matrix",
}

# Tokens EVM (Ethereum, BNB, Polygon)
COINGECKO_EVM_TOKENS = {
    "ETH":     "ethereum",
    "MATIC":   "matic-network",
    "POLYGON": "matic-network",
    "BNB":     "binancecoin",
    "BAN": "banano"
}

COLORS = {"green": 0x00C851, "red": 0xFF4444, "neutral": 0x00BFFF}


# ─────────────────────────────────────────────────────────────────────────────
# Formato
# ─────────────────────────────────────────────────────────────────────────────

def fmt_price(v: float) -> str:
    if not v: return "$0.00"
    if v < 0.000001: return f"${v:.10f}".rstrip("0")
    if v < 0.0001:   return f"${v:.8f}"
    if v < 0.01:     return f"${v:.6f}"
    if v < 1:        return f"${v:.4f}"
    return f"${v:,.2f}"

def fmt_change(v: float) -> str:
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.2f}%"


# ─────────────────────────────────────────────────────────────────────────────
# CoinGecko helpers
# ─────────────────────────────────────────────────────────────────────────────

async def cg_price(session: aiohttp.ClientSession, coin_id: str) -> float:
    try:
        async with session.get(
            COINGECKO_PRICE,
            params={"ids": coin_id, "vs_currencies": "usd",
                    "include_24hr_change": "true"}
        ) as r:
            if r.status == 200:
                d = await r.json()
                return float(d.get(coin_id, {}).get("usd", 0) or 0)
    except Exception as e:
        logger.error(f"cg_price({coin_id}): {e}")
    return 0.0

async def cg_price_and_change(session: aiohttp.ClientSession, coin_id: str) -> tuple:
    """Devuelve (precio, cambio_24h)."""
    try:
        async with session.get(
            COINGECKO_PRICE,
            params={"ids": coin_id, "vs_currencies": "usd",
                    "include_24hr_change": "true"}
        ) as r:
            if r.status == 200:
                d    = await r.json()
                data = d.get(coin_id, {})
                return (
                    float(data.get("usd", 0) or 0),
                    float(data.get("usd_24h_change", 0) or 0),
                )
    except Exception as e:
        logger.error(f"cg_price_and_change({coin_id}): {e}")
    return 0.0, 0.0

async def cg_chart(session: aiohttp.ClientSession, coin_id: str, days: int = 1) -> tuple:
    """Devuelve (timestamps_ms, prices) o (None, None)."""
    try:
        url = COINGECKO_CHART.format(id=coin_id)
        async with session.get(url, params={"vs_currency": "usd", "days": str(days)}) as r:
            if r.status == 200:
                pts = (await r.json()).get("prices", [])
                if len(pts) >= 2:
                    return [p[0] for p in pts], [p[1] for p in pts]
            logger.warning(f"cg_chart({coin_id}) HTTP {r.status}")
    except Exception as e:
        logger.error(f"cg_chart({coin_id}): {e}")
    return None, None


# ─────────────────────────────────────────────────────────────────────────────
# Alcor helpers
# ─────────────────────────────────────────────────────────────────────────────

async def alcor_token_info(session: aiohttp.ClientSession, slug: str) -> dict | None:
    """
    GET /api/v2/tokens/{slug}
    Devuelve: usd_price, change24, volume24  (NO tiene market_id numérico).
    """
    try:
        async with session.get(ALCOR_V2_TOKEN.format(slug=slug)) as r:
            if r.status == 200:
                return await r.json()
            logger.warning(f"alcor_token_info({slug}) HTTP {r.status}")
    except Exception as e:
        logger.error(f"alcor_token_info({slug}): {e}")
    return None


# Cache de markets v1 para no repetir la llamada en cada comando
_alcor_markets_cache: list = []
_alcor_markets_ts: float = 0.0
ALCOR_MARKETS_TTL = 300  # 5 minutos


async def _get_alcor_market(session: aiohttp.ClientSession, symbol: str, contract: str) -> dict | None:
    """Loads/caches Alcor's v1 markets list and returns the full market dict
    (has both the numeric `id` and the string `ticker_id`) matching
    base_token.str == SYMBOL and base_token.contract == contract."""
    global _alcor_markets_cache, _alcor_markets_ts

    now = time.time()
    if now - _alcor_markets_ts > ALCOR_MARKETS_TTL or not _alcor_markets_cache:
        try:
            async with session.get(ALCOR_V1_MARKETS) as r:
                if r.status == 200:
                    _alcor_markets_cache = await r.json()
                    _alcor_markets_ts = now
                    logger.info(f"_get_alcor_market: cargados {len(_alcor_markets_cache)} markets v1")
                else:
                    logger.warning(f"_get_alcor_market /api/markets HTTP {r.status}")
                    return None
        except Exception as e:
            logger.error(f"_get_alcor_market fetch: {e}")
            return None

    sym_up  = symbol.upper()
    con_low = contract.lower()

    # The token we want can be listed as either side of the pair (base_token
    # or quote_token) — e.g. SHIT/meta33matrix is the *quote* token against
    # WAX as base in Alcor's own market list, confirmed live.
    for m in _alcor_markets_cache:
        for side in ("base_token", "quote_token"):
            tok = m.get(side) or {}
            t_sym = (tok.get("str") or tok.get("id") or "").split("@")[0].upper()
            t_con = (tok.get("contract") or "").lower()
            if t_sym == sym_up and t_con == con_low:
                return m

    logger.warning(f"_get_alcor_market: {symbol}/{contract} no encontrado en {len(_alcor_markets_cache)} markets")
    return None


async def alcor_get_market_id(session: aiohttp.ClientSession, symbol: str, contract: str) -> int | None:
    """Numeric market id (used for GeckoTerminal's swap.alcor:{id} pool lookup)."""
    m = await _get_alcor_market(session, symbol, contract)
    mid = m.get("id") if m else None
    return mid if isinstance(mid, int) and mid > 0 else None


async def alcor_get_ticker_id(session: aiohttp.ClientSession, symbol: str, contract: str) -> str | None:
    """String ticker_id (e.g. 'shit-meta33matrix_wax-eosio.token'), the key
    Alcor's real spot-orderbook chart endpoint actually uses."""
    m = await _get_alcor_market(session, symbol, contract)
    return m.get("ticker_id") if m else None


async def alcor_chart(
    session: aiohttp.ClientSession,
    ticker_id: str,
    resolution: int = 60,
    hours: int = 24,
) -> tuple:
    """
    GET /api/v2/tickers/{ticker_id}/charts?resolution={m}&from={ms}&to={ms}
    resolution en minutos: 1 | 5 | 15 | 30 | 60 | 240 | 1440
    from/to van en MILISEGUNDOS (confirmado leyendo el frontend real de
    Alcor: components/trade/Chart.vue hace `from: from * 1000` sobre
    segundos que le pasa TradingView).
    Devuelve (timestamps_ms, close_prices) o (None, None).
    """
    now_ms  = int(time.time() * 1000)
    from_ms = now_ms - hours * 3600 * 1000
    url     = ALCOR_V2_TICKER_CHARTS.format(ticker_id=ticker_id)
    params  = {"resolution": resolution, "from": from_ms, "to": now_ms}
    try:
        async with session.get(url, params=params) as r:
            if r.status == 200:
                candles = await r.json()
                if candles and len(candles) >= 2:
                    ts  = [int(c["time"])     for c in candles]
                    cls = [float(c["close"])  for c in candles]
                    logger.info(f"alcor_chart ticker={ticker_id} res={resolution}m: {len(ts)} velas")
                    return ts, cls
                logger.warning(f"alcor_chart ticker={ticker_id}: {len(candles or [])} velas insuficientes")
            else:
                logger.warning(f"alcor_chart ticker={ticker_id} HTTP {r.status}")
    except Exception as e:
        logger.error(f"alcor_chart(ticker_id={ticker_id}): {e}")
    return None, None


async def geckoterminal_chart(session: aiohttp.ClientSession, market_id: int, timeframe: str = "hour", limit: int = 100) -> tuple:
    """GeckoTerminal OHLCV for the same Alcor pool. Returns (timestamps_ms,
    close_prices) or (None, None). Their list comes newest-first; we
    reverse it to match alcor_chart's oldest-first order."""
    url = GECKOTERMINAL_OHLCV.format(id=market_id, timeframe=timeframe)
    try:
        async with session.get(url, params={"limit": limit}) as r:
            if r.status == 200:
                data = await r.json()
                candles = (data.get("data", {}).get("attributes", {}) or {}).get("ohlcv_list") or []
                if len(candles) >= 2:
                    candles = list(reversed(candles))  # oldest first
                    ts  = [int(c[0]) * 1000 for c in candles]
                    cls = [float(c[4]) for c in candles]  # close
                    logger.info(f"geckoterminal_chart market={market_id} {timeframe}: {len(ts)} candles")
                    return ts, cls
                logger.warning(f"geckoterminal_chart market={market_id}: no candles")
            else:
                logger.warning(f"geckoterminal_chart market={market_id} HTTP {r.status}")
    except Exception as e:
        logger.error(f"geckoterminal_chart(market_id={market_id}): {e}")
    return None, None


async def alcor_chart_with_fallback(session: aiohttp.ClientSession, ticker_id: str | None, market_id: int | None) -> tuple:
    """Tries Alcor's real spot-orderbook chart endpoint (keyed by ticker_id)
    first, then falls back to GeckoTerminal's on-chain OHLCV for the same
    pool's swap-AMM pool id if the pair has no spot-orderbook history."""
    if ticker_id:
        for resolution, hours in [(60, 24), (15, 24), (240, 120), (1440, 720)]:
            ts, prices = await alcor_chart(session, ticker_id, resolution=resolution, hours=hours)
            if ts and len(ts) >= 6:
                return ts, prices, "alcor.exchange"

    if market_id:
        for timeframe in ["hour", "day"]:
            ts, prices = await geckoterminal_chart(session, market_id, timeframe=timeframe)
            if ts and len(ts) >= 6:
                return ts, prices, "geckoterminal.com"

    return None, None, None


# ─────────────────────────────────────────────────────────────────────────────
# Generación del chart PNG
# ─────────────────────────────────────────────────────────────────────────────

def build_chart_png(
    timestamps_ms: list,
    prices: list,
    symbol: str,
    current_price: float,
    change_24h: float,
    source: str = "alcor.exchange",
) -> io.BytesIO | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
        from matplotlib.ticker import FuncFormatter

        pairs = [(ts, p) for ts, p in zip(timestamps_ms, prices) if p and p > 0]
        if len(pairs) < 2:
            logger.warning(f"build_chart_png [{symbol}]: solo {len(pairs)} puntos válidos")
            return None

        times_raw, vals = zip(*pairs)
        times = [datetime.fromtimestamp(ts / 1000, tz=timezone.utc) for ts in times_raw]

        bg     = "#0d1117"
        panel  = "#161b22"
        accent = "#00cc66" if change_24h >= 0 else "#ff4444"
        dim    = "#8b949e"

        fig, ax = plt.subplots(figsize=(12, 5))
        fig.patch.set_facecolor(bg)
        ax.set_facecolor(panel)

        ax.plot(times, vals, color=accent, linewidth=2.2, alpha=0.95, zorder=3)
        ax.fill_between(times, vals, min(vals) * 0.998, alpha=0.18, color=accent, zorder=2)
        ax.plot(times[-1], vals[-1], "o", color=accent, markersize=5, zorder=4)

        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=timezone.utc))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=8))
        plt.xticks(rotation=30, ha="right", color=dim, fontsize=8)

        def yfmt(v, _):
            if v <= 0:     return ""
            if v < 0.0001: return f"${v:.7f}"
            if v < 0.01:   return f"${v:.5f}"
            if v < 1:      return f"${v:.4f}"
            return         f"${v:,.2f}"

        ax.yaxis.set_major_formatter(FuncFormatter(yfmt))
        plt.yticks(color=dim, fontsize=8)

        for spine in ax.spines.values():
            spine.set_color("#30363d")
        ax.tick_params(axis="both", length=0)
        ax.grid(True, alpha=0.5, color="#21262d", linestyle="-", linewidth=0.4)

        ax.set_title(
            f"{symbol}  •  {fmt_price(current_price)}  •  {fmt_change(change_24h)} (24h)",
            color=accent, fontsize=13, fontweight="bold", pad=10
        )
        ax.set_ylabel("Price (USD)", color=dim, fontsize=9)
        fig.text(0.99, 0.01, source, ha="right", va="bottom", fontsize=7, color="#444c56")

        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor=bg)
        buf.seek(0)
        plt.close(fig)
        return buf

    except ImportError:
        logger.error("matplotlib no instalado — pip install matplotlib")
    except Exception as e:
        logger.error(f"build_chart_png [{symbol}]: {e}", exc_info=True)
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Cog
# ─────────────────────────────────────────────────────────────────────────────

class PriceTracker(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def tokens(self) -> list:
        return getattr(self.bot, "tokens", [])

    # ──────────────────────────────────────────────────────────────
    # /price [token]
    # ──────────────────────────────────────────────────────────────
    @commands.hybrid_command(name="price", description="Check token price with 24h chart")
    @app_commands.describe(token="Token symbol  ej: AGAR, WAX, DTEM, ETH, BNB")
    async def price(self, ctx: commands.Context, token: str | None = None):
        await ctx.defer()
        loading = await send_loading(ctx, "Fetching price...", "Pulling live price + chart data from Alcor / CoinGecko / GeckoTerminal.")

        # Resolver token_info
        if token:
            token = token.upper()
            token_info = next(
                (t for t in self.tokens if t["symbol"].upper() == token),
                {"symbol": token, "name": token, "blockchain": "wax", "emoji": "🪙"},
            )
        else:
            token_info = (
                next((t for t in self.tokens if t.get("is_reward_eligible")), None)
                or (self.tokens[0] if self.tokens else None)
            )

        if not token_info:
            await loading.edit(content=None, embed=error_embed("No Tokens Configured", "Use `/supported` to see available tokens."))
            return

        symbol     = token_info["symbol"].upper()
        blockchain = token_info.get("blockchain", "wax").lower()
        emoji      = token_info.get("emoji", "🪙")

        current_price = change_24h = volume_24h = 0.0
        high_24h = low_24h = 0.0
        dex_name = chain = ""
        pair_url = "https://alcor.exchange"
        timestamps = prices_hist = None
        chart_source = None

        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:

            # ── WAX priced on CoinGecko (e.g. native WAX) ────────────────
            if blockchain == "wax" and symbol in COINGECKO_WAX_TOKENS:
                cg_id = COINGECKO_WAX_TOKENS[symbol]
                current_price, change_24h = await cg_price_and_change(session, cg_id)
                timestamps, prices_hist   = await cg_chart(session, cg_id)
                dex_name = "COINGECKO"
                chain    = "WAX"
                pair_url = f"https://www.coingecko.com/en/coins/{cg_id}"
                chart_source = "coingecko.com"

            # ── Tokens WAX solo en Alcor (AGAR, DTEM, etc.) ─────────────────
            elif blockchain == "wax":
                slug = (
                    ALCOR_ONLY_TOKENS.get(symbol)
                    or token_info.get("contract")
                    or token_info.get("contract_address")
                )
                if not slug:
                    await loading.edit(content=None, embed=error_embed(
                        "Alcor Slug Not Found",
                        f"⚠️ Couldn't find the Alcor slug for **{symbol}**.\n"
                        f"Add `'{symbol}': 'symbol-contract'` to `ALCOR_ONLY_TOKENS`."
                    ))
                    return

                # Price from /api/v2/tokens/{slug}
                tdata = await alcor_token_info(session, slug)
                if not tdata:
                    await loading.edit(content=None, embed=error_embed("No Alcor Data", f"❌ No Alcor data for **{symbol}** (`{slug}`)."))
                    return

                current_price = float(tdata.get("usd_price") or 0)
                change_24h    = float(tdata.get("change24")  or 0)
                volume_24h    = float(tdata.get("volume24")  or 0)

                # ticker_id + numeric market ID from /api/markets (v1)
                contract_name = slug.split("-", 1)[1] if "-" in slug else ""
                alcor_market = await _get_alcor_market(session, symbol, contract_name)
                ticker_id = alcor_market.get("ticker_id") if alcor_market else None
                market_id = alcor_market.get("id") if alcor_market else None

                # Chart: Alcor's real spot-orderbook endpoint first, GeckoTerminal fallback
                if ticker_id or market_id:
                    timestamps, prices_hist, chart_source = await alcor_chart_with_fallback(session, ticker_id, market_id)
                else:
                    logger.warning(f"[{symbol}] market not found in Alcor v1")

                dex_name = "ALCOR"
                chain    = "WAX"
                if ticker_id:
                    pair_url = f"https://alcor.exchange/v/wax/spot/{ticker_id}"
                else:
                    sym_part = slug.split("-")[0].upper()
                    pair_url = f"https://alcor.exchange/trade/{sym_part}_WAX"

            # ── EVM (ETH / BNB / MATIC) ──────────────────────────────────────
            else:
                cg_id = (
                    COINGECKO_EVM_TOKENS.get(symbol)
                    or token_info.get("coingecko_id")
                )
                if not cg_id:
                    await loading.edit(content=None, embed=error_embed(
                        "CoinGecko ID Not Found",
                        f"⚠️ Couldn't find a CoinGecko ID for **{symbol}**.\n"
                        f"Add `'{symbol}': 'coingecko-id'` to `COINGECKO_EVM_TOKENS`."
                    ))
                    return

                current_price, change_24h = await cg_price_and_change(session, cg_id)
                timestamps, prices_hist   = await cg_chart(session, cg_id)
                dex_name = "COINGECKO"
                chain    = blockchain.upper()
                pair_url = f"https://www.coingecko.com/en/coins/{cg_id}"
                chart_source = "coingecko.com"

        # ── Embed ─────────────────────────────────────────────────────────────
        color = COLORS["green"] if change_24h >= 0 else COLORS["red"]
        title = f"{emoji} {symbol} / WAX" if (blockchain == "wax" and symbol not in COINGECKO_WAX_TOKENS) else f"{emoji} {symbol}"

        embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
        embed.url = pair_url

        arrow = "▲" if change_24h > 0 else ("▼" if change_24h < 0 else "—")
        embed.add_field(name="💵 Price",      value=fmt_price(current_price),          inline=True)
        embed.add_field(name="📊 24h Change", value=f"{arrow} {fmt_change(change_24h)}", inline=True)
        embed.add_field(name="🔁 Source",     value=dex_name,                          inline=True)
        embed.add_field(name="⛓️ Chain",      value=chain,                             inline=True)
        if volume_24h:
            embed.add_field(name="💹 24h Volume", value=f"${volume_24h:,.4f}", inline=True)
        embed.set_footer(text="DTEMPEST Price Tracker  •  Alcor Exchange + CoinGecko + GeckoTerminal")

        # ── Chart PNG ─────────────────────────────────────────────────────────
        chart_buf = None

        if timestamps and prices_hist and len(timestamps) >= 2:
            chart_buf = build_chart_png(timestamps, prices_hist, symbol, current_price, change_24h, chart_source or "alcor.exchange")

        if chart_buf:
            fname = f"{symbol.lower()}_chart.png"
            embed.set_image(url=f"attachment://{fname}")
            await loading.edit(content=None, embed=embed, attachments=[discord.File(chart_buf, filename=fname)])
        else:
            embed.add_field(
                name="⚠️ Chart",
                value="No historical data available for this pair on Alcor or GeckoTerminal." if dex_name == "ALCOR"
                      else "No CoinGecko chart data available for this token.",
                inline=False,
            )
            await loading.edit(content=None, embed=embed, attachments=[])

    # ──────────────────────────────────────────────────────────────
    # /compare
    # ──────────────────────────────────────────────────────────────
    @commands.hybrid_command(name="compare", description="Compare prices of all configured tokens")
    async def compare_prices(self, ctx: commands.Context):
        await ctx.defer()

        if not self.tokens:
            await ctx.send("No tokens configured.")
            return

        loading = await send_loading(ctx, "Comparing prices...", f"Pulling live prices for {len(self.tokens)} tokens, one moment.")

        embed = discord.Embed(
            title       = "📊 Token Price Overview",
            description = "Current prices — Alcor Exchange + CoinGecko",
            color       = COLORS["neutral"],
            timestamp   = datetime.now(timezone.utc),
        )

        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for tok in self.tokens:
                sym        = tok["symbol"].upper()
                tok_emoji  = tok.get("emoji", "🪙")
                blockchain = tok.get("blockchain", "wax").lower()
                price = change_24h = 0.0

                if blockchain == "wax" and sym in COINGECKO_WAX_TOKENS:
                    price, change_24h = await cg_price_and_change(session, COINGECKO_WAX_TOKENS[sym])

                elif blockchain == "wax":
                    slug = ALCOR_ONLY_TOKENS.get(sym) or tok.get("contract") or tok.get("contract_address")
                    if slug:
                        tdata = await alcor_token_info(session, slug)
                        if tdata:
                            price      = float(tdata.get("usd_price") or 0)
                            change_24h = float(tdata.get("change24")  or 0)

                else:
                    cg_id = COINGECKO_EVM_TOKENS.get(sym) or tok.get("coingecko_id")
                    if cg_id:
                        price, change_24h = await cg_price_and_change(session, cg_id)

                arrow = "🟢" if change_24h > 0 else ("🔴" if change_24h < 0 else "⚪")
                embed.add_field(
                    name  = f"{tok_emoji} {sym}",
                    value = f"`{fmt_price(price) if price else 'N/A'}`\n{arrow} `{fmt_change(change_24h)}`",
                    inline= True,
                )

        embed.set_footer(text=f"Total: {len(self.tokens)} tokens  •  Alcor + CoinGecko")
        await loading.edit(content=None, embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(PriceTracker(bot))