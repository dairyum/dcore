import asyncio
import logging
import os
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
SEARCH_MODEL = os.getenv("SEARCH_MODEL", "openai/gpt-4o-mini")
OFFICIAL_SITE = os.getenv("SITE_URL", "https://bot.dtempest.site")

# Keyless config
DUCKDUCKGO_URL = "https://api.duckduckgo.com/"

# Google Custom Search JSON API (optional). Fill in .env:
#   GOOGLE_API_KEY=your_key
#   GOOGLE_CX=your_search_engine_id
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
GOOGLE_CX = os.getenv("GOOGLE_CX", "")
GOOGLE_URL = "https://www.googleapis.com/customsearch/v1"


class Search(commands.Cog):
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

    # ---------------- Search providers ----------------
    async def _google_search(self, query: str, num: int):
        if not (GOOGLE_API_KEY and GOOGLE_CX):
            return None
        params = {
            "key": GOOGLE_API_KEY,
            "cx": GOOGLE_CX,
            "q": query,
            "num": min(num, 10),
        }
        provider = "Google"
        try:
            session = await self._get_session()
            async with session.get(GOOGLE_URL, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    logger.error(f"Google search HTTP {resp.status}")
                    return None
                data = await resp.json()
                items = data.get("items") or []
                results = [
                    {
                        "title": it.get("title", "Untitled"),
                        "url": it.get("link", ""),
                        "snippet": (it.get("snippet") or "").strip(),
                        "provider": provider,
                    }
                    for it in items[:num]
                ]
                return results
        except Exception as e:
            logger.error(f"Google search error: {e}")
            return None

    async def _ddg_search(self, query: str, num: int):
        params = {
            "q": query,
            "format": "json",
            "no_html": 1,
            "no_redirect": 1,
            "skip_disambig": 1,
        }
        results = []
        try:
            session = await self._get_session()
            async with session.get(DUCKDUCKGO_URL, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    return results
                data = await resp.json()

            if data.get("AbstractText") and data.get("AbstractURL"):
                results.append({
                    "title": data.get("Heading", query),
                    "url": data.get("AbstractURL", ""),
                    "snippet": data.get("AbstractText", ""),
                    "provider": "DuckDuckGo",
                })

            def walk(topics):
                for topic in topics or []:
                    if "Topics" in topic:
                        walk(topic["Topics"])
                    elif topic.get("Text") and topic.get("FirstURL"):
                        results.append({
                            "title": topic.get("Text").split(" - ")[0][:90],
                            "url": topic.get("FirstURL", ""),
                            "snippet": topic.get("Text", ""),
                            "provider": "DuckDuckGo",
                        })

            walk(data.get("RelatedTopics"))
        except Exception as e:
            logger.error(f"DuckDuckGo search error: {e}")

        seen = set()
        dedup = []
        for r in results:
            if r["url"] and r["url"] not in seen:
                seen.add(r["url"])
                dedup.append(r)
        return dedup[:num]

    async def _search_all(self, query: str, num: int):
        google = await self._google_search(query, num)
        if google:
            return google, "Google"
        ddg = await self._ddg_search(query, num)
        return ddg, "DuckDuckGo"

    # ---------------- OpenRouter summarizer ----------------
    async def _summarize(self, query: str, results) -> Optional[str]:
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key or api_key == "YOUR_OPENROUTER_KEY_HERE":
            return None

        sources = "\n".join(f"- {r['title']}: {r['snippet'][:150]}" for r in results[:6]) or "no sources"
        prompt = (
            f"Write a concise 1-2 sentence overview of the topic: \"{query}\".\n"
            f"Here are recent sources for context:\n{sources}\n"
            f"Reply only with the overview, in {os.getenv('SEARCH_LANG', 'English')}."
        )

        headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": OFFICIAL_SITE,
            "X-Title": "DTEMPEST Search",
            "Content-Type": "application/json",
        }
        payload = {
            "model": SEARCH_MODEL,
            "messages": [
                {"role": "system", "content": "You are a helpful research assistant that writes short, factual topic overviews."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.4,
            "max_tokens": 200,
        }
        try:
            session = await self._get_session()
            async with session.post(
                OPENROUTER_URL, headers=headers, json=payload,
                timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                choices = data.get("choices")
                if not choices:
                    return None
                return (choices[0].get("message", {}).get("content") or "").strip()
        except Exception as e:
            logger.error(f"OpenRouter summarize error: {e}")
            return None

    # ---------------- Command ----------------
    @commands.hybrid_command(
        name="search",
        description="🔎 Search the web for a topic with sources and an AI summary"
    )
    @app_commands.describe(query="What do you want to search?")
    @commands.cooldown(rate=1, per=20, type=commands.BucketType.user)
    async def search(self, ctx: commands.Context, query: str):
        if ctx.interaction:
            await ctx.defer()

        results, provider = await self._search_all(query, 6)

        if not results:
            embed = discord.Embed(
                title="🔎 Search",
                description="No results found. Try a different query.",
                color=discord.Color.red(),
            )
            await ctx.send(embed=embed)
            return

        summary = await self._summarize(query, results)

        embed = discord.Embed(
            title=f"🔎 {query}",
            description=summary or f"Showing results from **{provider}**.",
            color=discord.Color.from_rgb(0, 240, 255),
        )

        for r in results[:6]:
            title = (r["title"] or "Untitled")[:120]
            value = f"{r['snippet'][:150]} …" if r["snippet"] else "No description available."
            embed.add_field(name=f"[{title}]({r['url']})", value=value, inline=False)

        embed.set_footer(
            text=f"Sources: {provider} | AI: {SEARCH_MODEL if os.getenv('OPENROUTER_API_KEY') else 'off'}",
        )
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Search(bot))
    logger.info("Search cog loaded in setup")