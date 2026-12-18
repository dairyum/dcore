import discord
from discord.ext import commands, tasks
import aiohttp
import asyncio
import os
import logging
from datetime import datetime, timezone
from tools.wax_reads import alcor_read
from tools.wax_prices import positive_price
from tools.wax_swap import ALCOR_ROUTE_API

# ================== CONFIGURATION ==================
SALES_CHANNEL_ID = int(os.getenv("SALES_CHANNEL_ID", "1353171106600845382"))
ERROR_LOG_CHANNEL_ID = int(os.getenv("TIPRAIN_LOG_CHANNEL_ID", "1424262651210367066"))
BASE_URL = "https://wax.alcor.exchange/api/v2/"
# ===================================================

logger = logging.getLogger("tokensales")

def _pool_symbol(token):
    symbol = token.get("symbol")
    contract = {"NOVO": "tokens.novo", "WAX": "eosio.token"}.get(symbol)
    if not contract or not ("id" in token or "contract" in token):
        raise ValueError("Missing NOVO/WAX token identity")
    # Alcor's router encodes the contract in the token ID. If both
    # representations are supplied, they must agree.
    expected_id = f"{symbol.lower()}-{contract}"
    if token.get("contract", contract) != contract or token.get("id", expected_id) != expected_id:
        raise ValueError("Unexpected NOVO/WAX pool contracts")
    return symbol


def novo_pool(data):
    try:
        route = data["swaps"][0]["route"]
        if not isinstance(route, list) or len(route) != 1 or not str(route[0]).isdigit():
            raise ValueError("No direct NOVO/WAX pool")
        pool_id = int(route[0])
        pool = data["pools"][str(pool_id)]
        pair = [_pool_symbol(pool[key]) for key in ("tokenA", "tokenB")]
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Incomplete Alcor pool response") from exc
    if set(pair) != {"NOVO", "WAX"}:
        raise ValueError("Unexpected NOVO/WAX pair")
    return pool_id, pair[0] == "NOVO"


class TokenSales(commands.Cog):
    async def sales_pool(self, session):
        now = asyncio.get_running_loop().time()
        if self.pool and now < self.pool_expiry:
            return self.pool
        params = {"input": "wax-eosio.token", "output": "novo-tokens.novo",
                  # Read-only quote for pool discovery. Never submit its memo.
                  "amount": "1.00000000", "maxHops": 1, "includePoolDetails": "true",
                  "trade_type": "EXACT_INPUT", "receiver": "eosio.token", "slippage": "1.5"}
        try:
            data = await alcor_read(session, ALCOR_ROUTE_API, params=params)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            if self.pool and now < self.pool_expiry + 3600:
                return self.pool
            raise
        self.pool = novo_pool(data)
        self.pool_expiry = now + 900
        return self.pool

    async def recent_swaps(self, limit):
        async with aiohttp.ClientSession() as session:
            pool_id, novo_first = await self.sales_pool(session)
            swaps = await alcor_read(session, f"{BASE_URL}swap/pools/{pool_id}/swaps?limit={limit}")
        if not isinstance(swaps, list) or any(
                not isinstance(row, dict) or str(row.get("pool")) != str(pool_id) for row in swaps):
            raise ValueError("Unexpected NOVO/WAX sales response")
        return pool_id, novo_first, swaps

    def __init__(self, bot):
        self.bot = bot
        self.pool = None
        self.seen_ids = set()
        self.wax_price_usd = 0.0
        self.last_price_update = 0
        self.price_retry_at = 0
        self.check_sales.start()

    def cog_unload(self):
        self.check_sales.cancel()

    async def log_error(self, error_msg):
        """Envía errores al canal de logs solicitado"""
        logger.error(error_msg)
        try:
            channel = self.bot.get_channel(ERROR_LOG_CHANNEL_ID)
            if channel:
                embed = discord.Embed(
                    title="🚨 TokenSales Error",
                    description=f"```py\n{error_msg[:1900]}\n```",
                    color=discord.Color.red(),
                    timestamp=datetime.now(timezone.utc)
                )
                await channel.send(embed=embed)
        except: pass

    async def get_wax_price(self):
        """Fetches current WAX price in USD from Alcor."""
        now = datetime.now(timezone.utc).timestamp()
        if now - self.last_price_update < 300 and self.wax_price_usd > 0:
            return self.wax_price_usd

        if now < self.price_retry_at:
            return None
        try:
            async with aiohttp.ClientSession() as session:
                data = await alcor_read(session, f"{BASE_URL}tokens/wax-eosio.token")
            price = positive_price(data.get("usd_price")) if isinstance(data, dict) else 0
            if not price:
                raise ValueError("Invalid WAX price")
            self.wax_price_usd = price
            self.last_price_update = now
            return price
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            self.price_retry_at = now + 60
            logger.info("WAX price unavailable (%s), reporting token amounts only", type(exc).__name__)
            return None

    def format_timestamp(self, ts_string):
        """Converts ISO timestamp to a more readable format."""
        try:
            dt = datetime.strptime(ts_string.split('.')[0], "%Y-%m-%dT%H:%M:%S")
            return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            return ts_string

    async def create_sale_embed(self, swap, pool_id, novo_first):
        """Creates a nice Discord embed for a swap."""
        wax_price = await self.get_wax_price()
        try:
            amount_a = float(swap.get("tokenA", 0))
            amount_b = float(swap.get("tokenB", 0))

            novo_amount = amount_a if novo_first else amount_b
            wax_amount = amount_b if novo_first else amount_a

            is_buy = novo_amount < 0
            novo_abs = abs(novo_amount)
            wax_abs = abs(wax_amount)

            total_usd = wax_abs * (wax_price or 0)
            price_usd_per_novo = total_usd / novo_abs if novo_abs > 0 else 0

            color = discord.Color.green() if is_buy else discord.Color.red()
            title = "🟢 **NOVO BUY**" if is_buy else "🔴 **NOVO SELL**"

            readable_time = self.format_timestamp(swap.get("time", ""))

            embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
            embed.add_field(name="NOVO Amount", value=f"`{novo_abs:,.4f}`", inline=True)
            embed.add_field(name="WAX Amount", value=f"`{wax_abs:,.6f}`", inline=True)
            if wax_price:
                embed.add_field(name="Total Value", value=f"`${total_usd:,.2f} USD`", inline=True)
                embed.add_field(name="Price per NOVO", value=f"`${price_usd_per_novo:,.6f} USD`", inline=True)
            embed.add_field(name="Time", value=f"`{readable_time}`", inline=False)
            embed.add_field(name="Transaction", value=f"[View on Waxblock](https://waxblock.io/transaction/{swap.get('trx_id', '')})", inline=False)
            
            quote = f" (WAX @ ${wax_price:,.4f})" if wax_price else ""
            embed.set_footer(text=f"Alcor Pool #{pool_id} • NOVO/WAX{quote}")
            return embed
        except Exception as e:
            await self.log_error(f"Error creating sale embed: {e}")
            return None

    @tasks.loop(seconds=60) # Revisar cada minuto
    async def check_sales(self):
        """Task to check for new swaps every 60 seconds."""
        if not self.bot.is_ready():
            return

        channel = self.bot.get_channel(SALES_CHANNEL_ID)
        if not channel:
            return

        try:
            pool_id, novo_first, swaps = await self.recent_swaps(30)
            initial = not self.seen_ids
            for swap in reversed(swaps):
                swap_id = swap.get("_id") or swap.get("id") or swap.get("trx_id")
                if not swap_id or swap_id in self.seen_ids:
                    continue
                if initial:
                    try:
                        stamp = datetime.fromisoformat(swap["time"].replace("Z", "+00:00"))
                        if not stamp.tzinfo:
                            stamp = stamp.replace(tzinfo=timezone.utc)
                        if (datetime.now(timezone.utc) - stamp).total_seconds() > 600:
                            self.seen_ids.add(swap_id)
                            continue
                    except (KeyError, ValueError, AttributeError):
                        continue
                embed = await self.create_sale_embed(swap, pool_id, novo_first)
                if embed:
                    await channel.send(embed=embed)
                    self.seen_ids.add(swap_id)
                    await asyncio.sleep(1)
        except (asyncio.TimeoutError, ValueError, aiohttp.ClientError) as exc:
            logger.warning("NOVO sales unavailable (%s). Retrying next cycle.", type(exc).__name__)
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            await self.log_error(f"Unexpected error in check_sales:\n{error_details}")

    @check_sales.before_loop
    async def before_check_sales(self):
        await self.bot.wait_until_ready()

    @commands.command(name="sales", description="Check the latest NOVO sales on Alcor")
    async def sales(self, ctx: commands.Context):
        """Manual command to show the last sale."""
        await ctx.defer()
        try:
            pool_id, novo_first, swaps = await self.recent_swaps(1)
        except (asyncio.TimeoutError, ValueError, aiohttp.ClientError):
            await ctx.send("Alcor is temporarily unavailable. Please try again shortly.")
            return
        if not swaps:
            await ctx.send("No recent sales found.")
            return
        embed = await self.create_sale_embed(swaps[0], pool_id, novo_first)
        if embed:
            await ctx.send(embed=embed)
        else:
            await ctx.send("Unable to display this sale.")


async def setup(bot):
    await bot.add_cog(TokenSales(bot))
