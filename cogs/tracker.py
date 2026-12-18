# tracker.py — Price Tracker: Alcor Exchange (WAX) + CoinGecko (WAX nativo + EVM)
import discord
import asyncio
import math
from typing import Literal
from discord.ext import commands, tasks
from discord import app_commands
import aiohttp
import logging
import io
import time
from datetime import datetime, timezone
from tools.embeds import send_loading, error_embed
from tools.token_charts import wax_chart, clean_points
from tools.wax_prices import wax_token_ids, positive_price
from urllib.parse import quote
from tools.price_alerts import PriceAlerts, AlertModal, show_alerts
from tools.alert_digest import deliver_digests
from tools.provider_access import provider_request, interactive_reads
from tools.cache_utils import LRUCache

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

# WAX AMM history is resolved by token contract and verified pool
# relationships in tools/token_charts.py. Spot market IDs are not AMM pool IDs.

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
        async with provider_request(
            session, 'get',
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
        async with provider_request(
            session, 'get',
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
        async with provider_request(session, 'get', url, params={"vs_currency": "usd", "days": str(days)}) as r:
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
        async with provider_request(session, 'get', ALCOR_V2_TOKEN.format(slug=slug)) as r:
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
    """Find a spot market whose base is the exact requested asset and quote is WAX."""
    global _alcor_markets_cache, _alcor_markets_ts

    now = time.time()
    if now - _alcor_markets_ts > ALCOR_MARKETS_TTL or not _alcor_markets_cache:
        try:
            async with provider_request(session, 'get', ALCOR_V1_MARKETS) as r:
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

    # Reverse-oriented pairs are resolved explicitly by the pool history API.
    def identity(token):
        raw = str(token.get('symbol') or token.get('str') or token.get('id') or '')
        name = raw.split('@')[0].split(',')[-1].split('-')[0].upper()
        return name, str(token.get('contract') or '').lower()
    for m in _alcor_markets_cache:
        if (identity(m.get('base_token') or {}) == (sym_up, con_low)
                and identity(m.get('quote_token') or {}) == ('WAX', 'eosio.token')):
            return m

    logger.warning(f"_get_alcor_market: {symbol}/{contract} no encontrado en {len(_alcor_markets_cache)} markets")
    return None


async def alcor_get_market_id(session: aiohttp.ClientSession, symbol: str, contract: str) -> int | None:
    """Numeric spot market ID; it is not an AMM pool address."""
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
        async with provider_request(session, 'get', url, params=params) as r:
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


async def alcor_chart_with_fallback(session: aiohttp.ClientSession, ticker_id: str | None, market_id: int | None, hours: int = 24) -> tuple:
    """Try a verified Alcor spot ticker at several resolutions.

    market_id is retained for callers; it is never reused as an AMM pool ID.
    """
    if ticker_id:
        for resolution in ([1, 5] if hours == 1 else [15, 60] if hours == 24 else [60, 240]):
            ts, prices = await alcor_chart(session, ticker_id, resolution=resolution, hours=hours)
            if ts and len(ts) >= 2:
                return ts, prices, "alcor.exchange"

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
    period_label: str = "24h",
    currency: str = "USD",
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

        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b %H:%M" if period_label == "7d" else "%H:%M", tz=timezone.utc))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=8))
        plt.xticks(rotation=30, ha="right", color=dim, fontsize=8)

        def yfmt(v, _):
            if v <= 0:     return ""
            if currency != "USD": return f"{v:.8g} {currency}"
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
            f"{symbol}  •  {current_price:.8g} {currency}  •  {fmt_change(change_24h)} ({period_label})",
            color=accent, fontsize=13, fontweight="bold", pad=10
        )
        ax.set_ylabel(f"Price ({currency})", color=dim, fontsize=9)
        ax.set_xlabel("Time (UTC)", color=dim, fontsize=9)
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
        self.chart_lock = asyncio.Lock()
        self.last_display_prices = LRUCache(max_size=500)

    async def cog_load(self):
        if hasattr(self.bot, 'db'):
            self.alerts = PriceAlerts(self.bot, self.alert_quote)
            await asyncio.to_thread(self.alerts.collection.create_index, [('active', 1), ('next_check', 1)])
            events = self.bot.db['alert_digest_events']
            await asyncio.to_thread(events.create_index, [('sent', 1), ('check_at', 1)])
            await asyncio.to_thread(events.create_index, [('owner', 1), ('source', 1), ('sent', 1)])
            await asyncio.to_thread(events.create_index, 'expires', expireAfterSeconds=0)
            self.check_price_alerts.start()

    def cog_unload(self):
        self.check_price_alerts.cancel()

    async def alert_quote(self, token):
        symbol = token['symbol'].upper()
        network = token.get('blockchain', 'wax').lower()
        contract = token.get('contract') or token.get('contract_address')
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            if network == 'wax' and not (symbol == 'WAX' and contract in (None, '', 'eosio.token')):
                slug, _ = wax_token_ids(symbol, contract, ALCOR_ONLY_TOKENS)
                if not slug:
                    return None
                data = await alcor_token_info(session, slug)
                price = positive_price((data or {}).get('usd_price'))
                return (price, 'alcor.exchange') if price else None
            coin = (token.get('coingecko_id') or
                    (COINGECKO_WAX_TOKENS if network == 'wax' else COINGECKO_EVM_TOKENS).get(symbol))
            if coin:
                price, _ = await cg_price_and_change(session, coin)
                price = positive_price(price)
                return (price, 'coingecko.com') if price else None
        return None

    @tasks.loop(seconds=60)
    async def check_price_alerts(self):
        try:
            await self.alerts.poll()
        except Exception:
            logger.exception('Price alert check will retry')
        try:
            await deliver_digests(self.bot)
        except Exception:
            logger.exception('Daily alert delivery will retry')

    @check_price_alerts.before_loop
    async def before_price_alerts(self):
        await self.bot.wait_until_ready()

    @property
    def tokens(self) -> list:
        return getattr(self.bot, "tokens", [])

    # ──────────────────────────────────────────────────────────────
    # /price [token]
    # ──────────────────────────────────────────────────────────────
    @commands.hybrid_command(name="price", description="Check token price with 24h chart")
    @app_commands.describe(token="Token symbol  ej: AGAR, WAX, NOVO, ETH, BNB")
    async def price(self, ctx: commands.Context, token: str | None = None, period: Literal["1h", "24h", "7d"] = "24h"):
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

        with interactive_reads():
            await self.render_period(loading, token_info, {'1h': 1, '24h': 24, '7d': 168}[period], ctx.author.id)

    async def render_period(self, loading, token_info, hours, owner_id):
        view = PricePeriodView(self, token_info, owner_id, hours)
        symbol     = token_info["symbol"].upper()
        blockchain = token_info.get("blockchain", "wax").lower()
        emoji      = token_info.get("emoji", "🪙")
        identity = (blockchain, symbol, token_info.get("contract") or token_info.get("contract_address"),
                    token_info.get("coingecko_id"))

        current_price = change_24h = volume_24h = 0.0
        high_24h = low_24h = 0.0
        dex_name = chain = ""
        pair_url = "https://alcor.exchange"
        timestamps = prices_hist = None
        chart_source = None
        chart_currency, market_name, price_time = 'USD', None, None

        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:

            # ── WAX priced on CoinGecko (e.g. native WAX) ────────────────
            if (blockchain == "wax" and symbol in COINGECKO_WAX_TOKENS
                    and (token_info.get("contract") or token_info.get("contract_address")) in (None, "", "eosio.token")):
                cg_id = COINGECKO_WAX_TOKENS[symbol]
                current_price, change_24h = await cg_price_and_change(session, cg_id)
                price_time = int(time.time())
                timestamps, prices_hist   = await cg_chart(session, cg_id, days=7 if hours == 168 else 1)
                dex_name = "COINGECKO"
                chain    = "WAX"
                pair_url = f"https://www.coingecko.com/en/coins/{cg_id}"
                chart_source = "coingecko.com"

            # ── WAX tokens: resolve the actual pool and its token side ───
            elif blockchain == 'wax':
                contract = token_info.get('contract') or token_info.get('contract_address')
                slug, _ = wax_token_ids(symbol, contract, ALCOR_ONLY_TOKENS)
                if not slug:
                    await loading.edit(content=None, embed=error_embed('Token market unavailable',
                        f'No verified market is configured for **{symbol}**. Check /supported.'), attachments=[], view=view)
                    return
                contract = slug.split('-', 1)[1]
                series = await wax_chart(session, symbol, contract, ALCOR_ONLY_TOKENS, hours)
                if series:
                    timestamps, prices_hist = series['timestamps'], series['prices']
                    chart_source, chart_currency = series['source'], series['currency']
                    current_price = series['price'] or prices_hist[-1]
                    change_24h = series['change24']
                    volume_24h = series['volume']
                    pair_url, market_name, price_time = series['url'], series['market'], series['price_time']
                    if not series['price']:
                        price_time = int(timestamps[-1] / 1000)
                    dex_name, chain = 'GeckoTerminal', 'WAX'
                else:
                    tdata = await alcor_token_info(session, slug)
                    if tdata:
                        current_price = positive_price(tdata.get('usd_price'))
                        change_24h = tdata.get('change24')
                        volume_24h = positive_price(tdata.get('volume24'))
                        price_time = int(time.time())
                    market = await _get_alcor_market(session, symbol, contract) if tdata else None
                    ticker_id = market.get('ticker_id') if market else None
                    if ticker_id:
                        timestamps, prices_hist, chart_source = await alcor_chart_with_fallback(session, ticker_id, None, hours=hours)
                        chart_currency = 'WAX'
                        pair_url = 'https://alcor.exchange/v/wax/spot/' + quote(ticker_id, safe='')
                        market_name = symbol + ' / WAX'
                    else:
                        pair_url = 'https://alcor.exchange'
                    dex_name, chain = 'Alcor', 'WAX'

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
                        "Check the token symbol with /supported or contact support."
                    ), attachments=[], view=view)
                    return

                current_price, change_24h = await cg_price_and_change(session, cg_id)
                price_time = int(time.time())
                timestamps, prices_hist   = await cg_chart(session, cg_id, days=7 if hours == 168 else 1)
                dex_name = "COINGECKO"
                chain    = blockchain.upper()
                pair_url = f"https://www.coingecko.com/en/coins/{cg_id}"
                chart_source = "coingecko.com"

        period_label = {1: '1h', 24: '24h', 168: '7d'}[hours]
        timestamps, prices_hist = clean_points(timestamps, prices_hist, hours)
        period_change = (prices_hist[-1] / prices_hist[0] - 1) * 100 if len(prices_hist) >= 2 else 0
        currency = chart_currency
        current_price, volume_24h = positive_price(current_price), positive_price(volume_24h)
        snapshot = self.last_display_prices.get(identity)
        stale = False
        if current_price and price_time is not None:
            if snapshot is None or snapshot[1] <= price_time:
                self.last_display_prices[identity] = (current_price, price_time, dex_name, pair_url)
        else:
            change_24h = None
            price_time = None
            if snapshot and 0 <= time.time() - snapshot[1] <= 6 * 3600:
                current_price, price_time, dex_name, pair_url = snapshot
                stale = True
            elif chart_source is None and blockchain == "wax":
                await loading.edit(content=None, embed=error_embed('Market data unavailable',
                    f'Price history for **{symbol}** is temporarily unavailable. Try again later.'), attachments=[], view=view)
                return
        try:
            change_24h = float(change_24h)
            if not math.isfinite(change_24h):
                change_24h = None
        except (TypeError, ValueError, OverflowError):
            change_24h = None

        # ── Embed ─────────────────────────────────────────────────────────────
        color = COLORS["neutral"] if change_24h is None else COLORS["green"] if change_24h >= 0 else COLORS["red"]
        title = f"{emoji} {symbol}"

        embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
        embed.url = pair_url

        arrow = "▲" if change_24h and change_24h > 0 else ("▼" if change_24h and change_24h < 0 else "—")
        embed.add_field(name="💵 Price",      value=fmt_price(current_price) if current_price > 0 else "Unavailable",          inline=True)
        embed.add_field(name="📊 24h Change", value=f"{arrow} {fmt_change(change_24h)}" if change_24h is not None else "Unavailable", inline=True)
        embed.add_field(name="🔁 Source",     value=dex_name,                          inline=True)
        embed.add_field(name="⛓️ Chain",      value=chain,                             inline=True)
        if volume_24h:
            embed.add_field(name="💹 24h Volume", value=f"${volume_24h:,.4f}", inline=True)
        embed.add_field(name='Selected period', value=period_label, inline=True)
        embed.add_field(name='Chart source', value=chart_source or 'Unavailable', inline=True)
        embed.add_field(name='Price fetched', value=f'<t:{price_time}:R>' if price_time else 'Unavailable', inline=True)
        if stale:
            embed.add_field(name='Market status', value='Live quote unavailable · Showing the last known price.', inline=False)
        if market_name:
            embed.add_field(name='Chart market', value=f'[{discord.utils.escape_markdown(market_name)}]({pair_url})', inline=False)
        if timestamps:
            embed.add_field(name='Chart data through', value=f'<t:{int(timestamps[-1] / 1000)}:f>', inline=False)
        embed.set_footer(text='DCORE · NOVODIGITAL · Historical data may be sparse for low-activity markets')

        # ── Chart PNG ─────────────────────────────────────────────────────────
        chart_buf = None

        if timestamps and prices_hist and len(timestamps) >= 2:
            async with self.chart_lock:
                chart_buf = await asyncio.to_thread(build_chart_png, timestamps, prices_hist, symbol,
                    prices_hist[-1], period_change, chart_source or dex_name, period_label, currency)

        if chart_buf:
            fname = f"{symbol.lower()}_{period_label}_chart.png"
            embed.set_image(url=f"attachment://{fname}")
            try:
                await loading.edit(content=None, embed=embed, attachments=[discord.File(chart_buf, filename=fname,
                    description=f'{symbol} historical price chart · {period_label} · {currency}')], view=view)
            except discord.Forbidden:
                embed.set_image(url=None)
                embed.add_field(name='Chart image could not be attached', value='Ask a server administrator to enable Attach Files and Embed Links for DCORE in this channel.', inline=False)
                await loading.edit(content=None, embed=embed, attachments=[], view=view)
        else:
            embed.add_field(
                name="⚠️ Chart",
                value="The historical data is available, but the chart image could not be generated. Open the market link or try again later." if len(timestamps) >= 2 else "No recorded price history is available for this selected period. Try another period or refresh later.",
                inline=False,
            )
            await loading.edit(content=None, embed=embed, attachments=[], view=view)

    # ──────────────────────────────────────────────────────────────
    # /compare
    # ──────────────────────────────────────────────────────────────
    @commands.command(name="compare", description="Compare prices of all configured tokens")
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
        with interactive_reads():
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


class PricePeriodView(discord.ui.View):
    def __init__(self, cog, token_info, owner_id, hours):
        super().__init__(timeout=600)
        self.cog, self.token_info, self.owner_id = cog, token_info, owner_id
        self.busy = False
        for label, period in [('1h', 1), ('24h', 24), ('7d', 168)]:
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if period == hours else discord.ButtonStyle.secondary,
                                       disabled=period == hours)
            async def choose(interaction, selected=period):
                if interaction.user.id != self.owner_id:
                    await interaction.response.send_message('Use /price to open your own chart controls.', ephemeral=True)
                    return
                if self.busy:
                    await interaction.response.send_message('The chart is already loading. Please wait.', ephemeral=True)
                    return
                self.busy = True
                await interaction.response.defer()
                try:
                    with interactive_reads():
                        await self.cog.render_period(interaction.message, self.token_info, selected, self.owner_id)
                finally:
                    self.busy = False
            button.callback = choose
            self.add_item(button)
        if getattr(cog, 'alerts', None):
            create = discord.ui.Button(label='Create alert', row=1, style=discord.ButtonStyle.success)
            async def create_alert(interaction):
                if interaction.user.id != self.owner_id:
                    await interaction.response.send_message('Use /price to create your own alert.', ephemeral=True)
                    return
                if not any(item == self.token_info for item in self.cog.tokens):
                    await interaction.response.send_message('Alerts require a configured token from /supported.', ephemeral=True)
                    return
                await interaction.response.send_modal(AlertModal(self.cog.alerts, self.owner_id, self.token_info))
            create.callback = create_alert
            self.add_item(create)
            manage = discord.ui.Button(label='My alerts', row=1)
            async def manage_alerts(interaction):
                if interaction.user.id != self.owner_id:
                    await interaction.response.send_message('Use /price to manage your own alerts.', ephemeral=True)
                    return
                await show_alerts(self.cog.alerts, interaction)
            manage.callback = manage_alerts
            self.add_item(manage)


async def setup(bot: commands.Bot):
    await bot.add_cog(PriceTracker(bot))
