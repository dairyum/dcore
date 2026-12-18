# cogs/floor.py - DTEMPEST Bot | WAX NFT Collection Floor Price
import discord
import asyncio
from datetime import datetime, timezone
from pymongo.errors import PyMongoError
from tools.nft_marketplace import graph
from discord.ext import commands
from discord import app_commands
import aiohttp
import ssl
import certifi
import logging
import re
from decimal import Decimal, InvalidOperation

from tools.embeds import NFT_COLOR, error_embed
from tools.provider_access import interactive_reads, ProviderUnavailable
from tools.wax_reads import AtomicMirrors

log = logging.getLogger("floor")

ssl_context = ssl.create_default_context(cafile=certifi.where())

# Public AtomicAssets/AtomicMarket API mirrors, tried in order until one responds.
ATOMIC_API_HOSTS = [
    "https://wax.api.atomicassets.io",
    "https://wax-atomic-api.eosphere.io",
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

        self.mirrors = AtomicMirrors()

    async def _get_json(self, path, params):
        async with aiohttp.ClientSession() as session:
            try:
                return await self.mirrors.read(session, ATOMIC_API_HOSTS, path, params, ssl=ssl_context)
            except ProviderUnavailable as exc:
                raise RuntimeError("AtomicAssets API unavailable") from exc

    def history(self, collection, token, price):
        col = self.bot.db["nft_floor_samples"]
        day = datetime.now(timezone.utc).date().isoformat()
        key = f"{collection}:{token}"
        col.update_one({"_id": f"{key}:{day}"}, {"$set": {"market": key, "day": day, "floor": str(price)}}, upsert=True)
        samples = list(col.find({"market": key}).sort("day", -1).limit(30))[::-1]
        if len(samples) < 2:
            return "First observation · revisit on another UTC day"
        values = [Decimal(r["floor"]) for r in samples]
        change = f"{(values[-1]/values[0] - 1):+.1%}" if values[0] else "n/a"
        return f"{samples[0]['day']} → {day} · {change}\n" + chr(96) + graph(values) + chr(96)

    async def trend(self, collection, token, price):
        try:
            return await asyncio.to_thread(self.history, collection, token, price)
        except PyMongoError:
            log.exception("Floor history unavailable")
            return "Price history unavailable"

    async def depth(self, collection, token):
        try:
            with interactive_reads():
                data = await self._get_json("/atomicmarket/v2/sales", {
                    "collection_name": collection, "state": 1, "sort": "price", "order": "asc",
                    "limit": DEPTH_SCAN_LIMIT, "symbol": token, "min_assets": 1, "max_assets": 1,
                })
        except RuntimeError:
            data = None
        if not data or not isinstance(data.get("data"), list):
            raise RuntimeError("Market unavailable")
        return listing_depth(data["data"], token)

    async def compare(self, ctx, names, token):
        async def read(name):
            try:
                depth = await self.depth(name, token)
            except RuntimeError:
                return name, None, "Market unavailable"
            if not depth:
                return name, None, "No single-asset listings in this currency"
            floor = depth[0][0]
            return name, floor, await self.trend(name, token, floor)

        rows = await asyncio.gather(*(read(name) for name in names))
        embed = discord.Embed(title=f"Collection floors · {token}", color=NFT_COLOR)
        for name, price, history in sorted(rows, key=lambda r: (r[1] is None, r[1] or 0)):
            label = name if price is None else f"{name} · {format_market_amount(price)} {token}"
            embed.add_field(name=label, value=history, inline=False)
        embed.set_footer(text="AtomicMarket · Last observed floor on up to 30 sampled UTC days per collection")
        await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="floor",
        description="Check the floor price of a WAX NFT collection"
    )
    @app_commands.describe(collection="One to five comma-separated WAX collection names",
                           token="Listing currency, such as WAX (default)")
    async def floor(self, ctx: commands.Context, collection: str, token: str = "WAX"):
        collection = collection.strip().lower()
        token = token.strip().upper()

        names = list(dict.fromkeys(part.strip() for part in collection.split(",")))
        if len(names) > 5 or not all(COLLECTION_NAME_RE.fullmatch(name) for name in names):
            await ctx.send(embed=error_embed(
                "Invalid Collection Name",
                "WAX collection names are 1–12 characters using lowercase letters, digits `1–5`, or periods."
            ), ephemeral=True)
            return
        if not TOKEN_SYMBOL_RE.fullmatch(token):
            await ctx.send(embed=error_embed("Invalid Listing Currency", "Enter a ticker such as WAX."), ephemeral=True)
            return

        await ctx.defer()
        if len(names) > 1:
            return await self.compare(ctx, names, token)
        collection = names[0]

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
            depth = await self.depth(collection, token)
        except RuntimeError:
            return await ctx.send(embed=error_embed("Market Unavailable", "Try again in a moment."))

        embed = discord.Embed(title=f"📊 {display_name} — Floor Price", color=NFT_COLOR)
        if logo_url:
            embed.set_thumbnail(url=logo_url)

        market_url = f"https://wax.atomichub.io/market?collection_name={collection}&order=asc&sort=price&state=1"

        if depth:
            prices, count, ceiling, bounded = depth
            embed.add_field(name="💰 Current Floor", value=f"**{format_market_amount(prices[0])} {token}**", inline=False)
            embed.add_field(name="Floor trend · up to 30 sampled UTC days",
                            value=await self.trend(collection, token, prices[0]), inline=False)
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
