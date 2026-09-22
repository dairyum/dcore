# cogs/floor.py - DTEMPEST Bot | WAX NFT Collection Floor Price
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import ssl
import certifi
import logging
import re

from tools.embeds import NFT_COLOR, error_embed

log = logging.getLogger("floor")

ssl_context = ssl.create_default_context(cafile=certifi.where())

# Public AtomicAssets/AtomicMarket API mirrors, tried in order until one responds.
ATOMIC_API_HOSTS = [
    "https://wax.api.atomicassets.io",
    "https://aa.neftyblocks.com",
    "https://aa-api-wax-mainnet-1.eu.aws.pink.gg",
]

# WAX account/collection names: 1-12 chars, lowercase a-z and digits 1-5 only.
COLLECTION_NAME_RE = re.compile(r"^[a-z1-5]{1,12}$")


class Floor(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _get_json(self, path, params):
        for host in ATOMIC_API_HOSTS:
            url = f"{host}{path}"
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url, params=params, ssl=ssl_context,
                        timeout=aiohttp.ClientTimeout(total=8)
                    ) as resp:
                        if resp.status != 200:
                            continue
                        data = await resp.json()
                        if data.get("success"):
                            return data
            except Exception as e:
                log.warning(f"AtomicAssets API host {host} failed: {e}")
                continue
        return None

    @commands.hybrid_command(
        name="floor",
        description="Check the floor price of a WAX NFT collection"
    )
    @app_commands.describe(collection="WAX collection name (e.g. kushkingnfts)")
    async def floor(self, ctx: commands.Context, collection: str):
        collection = collection.strip().lower()

        if not COLLECTION_NAME_RE.match(collection):
            await ctx.send(embed=error_embed(
                "Invalid Collection Name",
                "WAX collection names are 1-12 characters, using only lowercase letters `a-z` and digits `1-5`."
            ), ephemeral=True)
            return

        await ctx.defer()

        col_data = await self._get_json(f"/atomicassets/v1/collections/{collection}", {})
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

        sales_data = await self._get_json("/atomicmarket/v2/sales", {
            "collection_name": collection,
            "state": 1,
            "sort": "price",
            "order": "asc",
            "limit": 1,
        })
        sales = sales_data.get("data") if sales_data else None

        embed = discord.Embed(title=f"📊 {display_name} — Floor Price", color=NFT_COLOR)
        if logo_url:
            embed.set_thumbnail(url=logo_url)

        market_url = f"https://wax.atomichub.io/market?collection_name={collection}&order=asc&sort=price&state=1"

        if sales:
            price = sales[0]["price"]
            amount = int(price["amount"]) / (10 ** int(price["token_precision"]))
            symbol = price["token_symbol"]
            embed.add_field(name="💰 Current Floor", value=f"**{amount:,.4f} {symbol}**", inline=False)
            embed.add_field(name="🔗 Collection", value=f"`{collection}`", inline=True)
            embed.add_field(name="🛒 Marketplace", value=f"[View on AtomicHub]({market_url})", inline=True)
        else:
            embed.description = "No active listings found for this collection right now."
            embed.add_field(name="🛒 Marketplace", value=f"[Check AtomicHub]({market_url})", inline=False)

        embed.set_footer(text="Data from AtomicAssets / AtomicMarket API")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Floor(bot))
