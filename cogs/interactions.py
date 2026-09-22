import asyncio
import logging
import random
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Keyless GIF providers, tried in order per action
PROVIDERS = {
    "hug": [
        ("nekos.best", "https://nekos.best/api/v2/hug", "results.0.url"),
        ("waifu.pics", "https://api.waifu.pics/sfw/hug", "url"),
        ("some-random-api", "https://some-random-api.com/animu/hug", "link"),
    ],
    "pet": [
        ("nekos.best", "https://nekos.best/api/v2/pat", "results.0.url"),
        ("waifu.pics", "https://api.waifu.pics/sfw/pat", "url"),
    ],
    "kiss": [
        ("nekos.best", "https://nekos.best/api/v2/kiss", "results.0.url"),
        ("waifu.pics", "https://api.waifu.pics/sfw/kiss", "url"),
        ("some-random-api", "https://some-random-api.com/animu/kiss", "link"),
    ],
}
ACTION_VERB = {
    "hug": "hugs",
    "pet": "pets",
    "kiss": "kisses",
}
ACTION_KEY = {
    "hug": "hug",
    "pet": "pet",
    "kiss": "kiss",
}

# Hardcoded fallback GIFs (nekos.best CDN). Discord fetches these from its own
# servers, so they render even if the bot host can't reach the APIs.
FALLBACK_GIFS = {
    "hug": [
        "https://nekos.best/api/v2/hug/b79d54c4-5f10-4ae5-b125-448628c616f8.gif",
        "https://nekos.best/api/v2/hug/b1136a84-2653-4c87-b80f-ea3cc0bf6ab9.gif",
        "https://nekos.best/api/v2/hug/9cdfd425-b05b-472f-90ee-276a512e5097.gif",
    ],
    "pet": [
        "https://nekos.best/api/v2/pat/8d2cc8a6-eff4-4c54-8cc1-e705a1c6e75d.gif",
        "https://nekos.best/api/v2/pat/84e0d8ad-2c80-4f7b-9c58-90f414884d74.gif",
    ],
    "kiss": [
        "https://nekos.best/api/v2/kiss/f221be01-c182-4681-be25-1ecd5fc37ab9.gif",
        "https://nekos.best/api/v2/kiss/8b09794b-2453-4d18-ac99-e1b9e504ede9.gif",
    ],
}


def _dig(data, path):
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif part.isdigit() and isinstance(cur, list):
            idx = int(part)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


class Interactions(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def cog_unload(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _fetch_gif(self, ukey):
        session = await self._get_session()
        for provider, url, path in PROVIDERS[ukey]:
            try:
                async with session.get(
                    url,
                    headers={"User-Agent": "DTEMPEST/2.0 (discord bot)"},
                    timeout=aiohttp.ClientTimeout(total=6),
                ) as resp:
                    if resp.status != 200:
                        logger.warning(f"[interactions] {provider} HTTP {resp.status} for {ukey}")
                        continue
                    data = await resp.json(content_type=None)
                    gif = _dig(data, path)
                    if gif:
                        return str(gif)
            except Exception as e:
                logger.warning(f"[interactions] {provider} failed for {ukey}: {e}")
        fallback = FALLBACK_GIFS.get(ukey) or []
        if fallback:
            logger.warning(f"[interactions] using static fallback for {ukey}")
            return random.choice(fallback)
        logger.error(f"[interactions] all providers failed for {ukey}")
        return None

    async def _interact(self, ctx: commands.Context, action: str, target: Optional[discord.Member]):
        if target is None:
            target = ctx.guild.me if ctx.guild else ctx.author
        verb = ACTION_VERB[action]
        ukey = ACTION_KEY[action]

        gif = await self._fetch_gif(ukey)

        embed = discord.Embed(
            description=f"**{ctx.author.display_name}** {verb} **{target.display_name}**",
            color=discord.Color.from_rgb(255, 0, 170),
        )
        if gif:
            embed.set_image(url=gif)
        embed.set_footer(text=f"Command: /{action}")

        await ctx.send(embed=embed)

    @commands.hybrid_command(name="hug", description="🤗 Give someone a warm hug")
    @app_commands.describe(user="Who do you want to hug?")
    async def hug(self, ctx: commands.Context, user: Optional[discord.Member] = None):
        await self._interact(ctx, "hug", user)

    @commands.hybrid_command(name="pet", description="🐾 Pet someone gently")
    @app_commands.describe(user="Who do you want to pet?")
    async def pet(self, ctx: commands.Context, user: Optional[discord.Member] = None):
        await self._interact(ctx, "pet", user)

    @commands.hybrid_command(name="kiss", description="💋 Send a kiss to someone")
    @app_commands.describe(user="Who do you want to kiss?")
    async def kiss(self, ctx: commands.Context, user: Optional[discord.Member] = None):
        await self._interact(ctx, "kiss", user)


async def setup(bot):
    await bot.add_cog(Interactions(bot))
    logger.info("Interactions cog loaded in setup")