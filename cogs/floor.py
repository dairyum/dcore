# cogs/floor.py - DTEMPEST Bot | WAX NFT Collection Floor Price
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import ssl
import certifi
import logging
import re
from decimal import Decimal, InvalidOperation

from tools.embeds import NFT_COLOR, error_embed
from tools.provider_access import interactive_reads, provider_request

log = logging.getLogger("floor")

ssl_context = ssl.create_default_context(cafile=certifi.where())

# Public AtomicAssets/AtomicMarket API mirrors, tried in order until one responds.
ATOMIC_API_HOSTS = [
    "https://wax.api.atomicassets.io",
    "https://aa.neftyblocks.com",
    "https://aa-api-wax-mainnet-1.eu.aws.pink.gg",
]

COLLECTION_NAME_RE = re.compile(r"[a-z1-5.]{1,12}")
TOKEN_SYMBOL_RE = re.compile(r"[A-Z]{1,7}")
DEPTH_PERCENT = 10
DEPTH_SCAN_LIMIT = 100


def listing_depth(sales, token):
    prices = []
    seen = set()
    for sale in sales:
        try:
            price = sale["price"]
            raw_amount = str(price["amount"])
            if not re.fullmatch(r"[0-9]{1,20}", raw_amount):
                continue
            amount = int(raw_amount)
            precision = int(price["token_precision"])
            sale_id = str(sale.get("sale_id") or "")
            assets = sale.get("assets")
            if (price["token_symbol"] != token or amount < 0 or not 0 <= precision <= 18
                    or (assets is not None and len(assets) != 1) or (sale_id and sale_id in seen)):
                continue
            prices.append(Decimal(amount).scaleb(-precision))
            if sale_id:
                seen.add(sale_id)
        except (AttributeError, TypeError, KeyError, ValueError, InvalidOperation):
            continue
    if not prices:
        return None
    prices.sort()
    ceiling = prices[0] * (Decimal(100 + DEPTH_PERCENT) / 100)
    near_floor = sum(price <= ceiling for price in prices)
    bounded = near_floor == len(prices) and len(sales) >= DEPTH_SCAN_LIMIT
    return prices[:5], near_floor, ceiling, bounded


def format_market_amount(amount):
    return format(amount.normalize(), ",f")


class Floor(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _get_json(self, path, params):
        missing = 0
        for host in ATOMIC_API_HOSTS:
            url = f"{host}{path}"
            try:
                async with aiohttp.ClientSession() as session:
                    async with provider_request(
                        session, 'get', url, params=params, ssl=ssl_context,
                        timeout=aiohttp.ClientTimeout(total=8)
                    ) as resp:
                        if resp.status == 404:
                            missing += 1
                        if resp.status != 200:
                            continue
                        data = await resp.json()
                        if data.get("success") and "data" in data:
                            return data
            except Exception as e:
                log.warning(f"AtomicAssets API host {host} failed: {e}")
                continue
        if missing == len(ATOMIC_API_HOSTS):
            return None
        raise RuntimeError("AtomicAssets API unavailable")

    @commands.hybrid_command(
        name="floor",
        description="Check the floor price of a WAX NFT collection"
    )
    @app_commands.describe(collection="WAX collection name, such as novopangeaio",
                           token="Listing currency, such as WAX (default)")
    async def floor(self, ctx: commands.Context, collection: str, token: str = "WAX"):
        collection = collection.strip().lower()
        token = token.strip().upper()

        if not COLLECTION_NAME_RE.fullmatch(collection):
            await ctx.send(embed=error_embed(
                "Invalid Collection Name",
                "WAX collection names are 1–12 characters using lowercase letters, digits `1–5`, or periods."
            ), ephemeral=True)
            return
        if not TOKEN_SYMBOL_RE.fullmatch(token):
            await ctx.send(embed=error_embed("Invalid Listing Currency", "Enter a ticker such as WAX."), ephemeral=True)
            return

        await ctx.defer()

        try:
            with interactive_reads():
                col_data = await self._get_json(f"/atomicassets/v1/collections/{collection}", {})
        except RuntimeError:
            await ctx.send(embed=error_embed("Service Unavailable", "Try again in a moment."))
            return
        if not col_data:
            await ctx.send(embed=error_embed(
                "Collection Not Found",
                f"No WAX collection named `{collection}` was found on AtomicAssets."
            ))
            return

        col = col_data["data"]
        display_name = col.get("name") or collection
        img_hash = col.get("img")
        logo_url = f"https://ipfs.io/ipfs/{img_hash}" if img_hash else None

        try:
            with interactive_reads():
                sales_data = await self._get_json("/atomicmarket/v2/sales", {
                    "collection_name": collection, "state": 1, "sort": "price", "order": "asc",
                    "limit": DEPTH_SCAN_LIMIT, "symbol": token, "min_assets": 1, "max_assets": 1,
                })
        except RuntimeError:
            sales_data = None
        if sales_data is None:
            await ctx.send(embed=error_embed("Market Unavailable", "Try again in a moment."))
            return
        sales = sales_data.get("data")
        if not isinstance(sales, list):
            await ctx.send(embed=error_embed("Market Unavailable", "The market returned an invalid response. Try again later."))
            return
        depth = listing_depth(sales, token)

        embed = discord.Embed(title=f"📊 {display_name} — Floor Price", color=NFT_COLOR)
        if logo_url:
            embed.set_thumbnail(url=logo_url)

        market_url = f"https://wax.atomichub.io/market?collection_name={collection}&order=asc&sort=price&state=1"

        if depth:
            prices, count, ceiling, bounded = depth
            embed.add_field(name="💰 Current Floor", value=f"**{format_market_amount(prices[0])} {token}**", inline=False)
            near = f"At least {count}" if bounded else str(count)
            embed.add_field(name="Market depth", value=f"**{near}** single-NFT listing(s) within {DEPTH_PERCENT}% of the floor "
                            f"(up to {format_market_amount(ceiling)} {token}).", inline=False)
            cheapest = " + ".join(format_market_amount(price) for price in prices)
            embed.add_field(name=f"Cheapest {len(prices)} listing(s)",
                            value=f"{cheapest} {token}\n**Total {format_market_amount(sum(prices))} {token}**",
                            inline=False)
            embed.add_field(name="🔗 Collection", value=f"`{collection}`", inline=True)
            embed.add_field(name="🛒 Marketplace", value=f"[View on AtomicHub]({market_url})", inline=True)
        else:
            embed.description = f"No single-NFT listings priced in {token} were returned for this collection."
            embed.add_field(name="🛒 Marketplace", value=f"[Check AtomicHub]({market_url})", inline=False)

        embed.set_footer(text=f"AtomicMarket · Up to {DEPTH_SCAN_LIMIT} cheapest single-NFT listings checked")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Floor(bot))
