import discord
from discord.ext import commands, tasks
import aiohttp
import asyncio
import os
import logging
from datetime import datetime, timezone
import socket

# ================== CONFIGURATION ==================
SALES_CHANNEL_ID = int(os.getenv("SALES_CHANNEL_ID", "1353171106600845382"))
ERROR_LOG_CHANNEL_ID = int(os.getenv("TIPRAIN_LOG_CHANNEL_ID", "1424262651210367066"))
POOL_ID = 10290
TOKEN_SYMBOL = "DTEM"
BASE_URL = "https://wax.alcor.exchange/api/v2/"
# ===================================================

logger = logging.getLogger("tokensales")

# Force IPv4 to avoid IPv6 connection issues
class IPv4Connector(aiohttp.TCPConnector):
    def __init__(self, *args, **kwargs):
        kwargs['family'] = socket.AF_INET
        super().__init__(*args, **kwargs)

class TokenSales(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.seen_ids = set()
        self.wax_price_usd = 0.0
        self.last_price_update = 0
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

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"{BASE_URL}tokens/wax-eosio.token", timeout=10) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        self.wax_price_usd = float(data.get("usd_price", 0))
                        self.last_price_update = now
                        return self.wax_price_usd
        except Exception as e:
            await self.log_error(f"Error fetching WAX price: {e}")
        return self.wax_price_usd

    def format_timestamp(self, ts_string):
        """Converts ISO timestamp to a more readable format."""
        try:
            dt = datetime.strptime(ts_string.split('.')[0], "%Y-%m-%dT%H:%M:%S")
            return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            return ts_string

    async def create_sale_embed(self, swap):
        """Creates a nice Discord embed for a swap."""
        wax_price = await self.get_wax_price()
        try:
            amount_a = float(swap.get("tokenA", 0))
            amount_b = float(swap.get("tokenB", 0))

            dtem_amount = amount_b
            wax_amount = amount_a

            is_buy = dtem_amount < 0
            dtem_abs = abs(dtem_amount)
            wax_abs = abs(wax_amount)

            total_usd = wax_abs * wax_price
            price_usd_per_dtem = total_usd / dtem_abs if dtem_abs > 0 else 0

            color = discord.Color.green() if is_buy else discord.Color.red()
            title = "🟢 **DTEM BUY**" if is_buy else "🔴 **DTEM SELL**"

            readable_time = self.format_timestamp(swap.get("time", ""))

            embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
            embed.add_field(name="DTEM Amount", value=f"`{dtem_abs:,.4f}`", inline=True)
            embed.add_field(name="WAX Amount", value=f"`{wax_abs:,.6f}`", inline=True)
            embed.add_field(name="Total Value", value=f"`${total_usd:,.2f} USD`", inline=True)
            embed.add_field(name="Price per DTEM", value=f"`${price_usd_per_dtem:,.6f} USD`", inline=True)
            embed.add_field(name="Time", value=f"`{readable_time}`", inline=False)
            embed.add_field(name="Transaction", value=f"[View on Waxblock](https://waxblock.io/transaction/{swap.get('trx_id', '')})", inline=False)
            
            embed.set_footer(text=f"Alcor Pool #{POOL_ID} • DTEM/WAX (WAX @ ${wax_price:,.4f})")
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
            url = f"{BASE_URL}swap/pools/{POOL_ID}/swaps?limit=30"
            # Use IPv4 connector to avoid IPv6 connection issues
            connector = IPv4Connector()
            async with aiohttp.ClientSession(connector=connector) as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        swaps = await resp.json()
                        
                        is_initial = len(self.seen_ids) == 0
                        
                        for swap in reversed(swaps):
                            swap_id = swap.get("_id") or swap.get("id") or swap.get("trx_id")
                            if swap_id and swap_id not in self.seen_ids:
                                self.seen_ids.add(swap_id)
                                
                                if is_initial:
                                    try:
                                        swap_time = datetime.strptime(swap.get("time").split('.')[0], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                                        diff = datetime.now(timezone.utc) - swap_time
                                        if diff.total_seconds() > 600:
                                            continue
                                    except: continue

                                embed = await self.create_sale_embed(swap)
                                if embed:
                                    await channel.send(embed=embed)
                                    await asyncio.sleep(1)
                    else:
                        logger.warning(f"Alcor API status {resp.status} for pool {POOL_ID}")
        except asyncio.TimeoutError:
            # Silently ignore timeout errors to not flood logs
            logger.warning("Alcor API request timed out (check_sales)")
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            await self.log_error(f"Unexpected error in check_sales:\n{error_details}")

    @check_sales.before_loop
    async def before_check_sales(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="sales", description="Check the latest DTEM sales on Alcor")
    async def sales(self, ctx: commands.Context):
        """Manual command to show the last sale."""
        await ctx.defer()
        try:
            url = f"{BASE_URL}swap/pools/{POOL_ID}/swaps?limit=1"
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=15) as resp:
                    if resp.status == 200:
                        swaps = await resp.json()
                        if swaps:
                            embed = await self.create_sale_embed(swaps[0])
                            await ctx.send(embed=embed)
                        else:
                            await ctx.send("No recent sales found.")
                    else:
                        await ctx.send("Error connecting to Alcor API.")
        except Exception as e:
            await ctx.send(f"An error occurred: {e}")

async def setup(bot):
    await bot.add_cog(TokenSales(bot))
