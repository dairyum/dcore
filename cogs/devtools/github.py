import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


class GitHubCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._token = os.getenv("GITHUB_TOKEN", "")

    async def _headers(self):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "DTEMPEST-Bot"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _get(self, path, params=None):
        async with aiohttp.ClientSession() as session:
            async with session.get(
                GITHUB_API + path, params=params, headers=await self._headers(),
                timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                status = resp.status
                try:
                    data = await resp.json()
                except Exception:
                    data = {}
                return status, data

    @commands.hybrid_group(name="github", description="🐙 GitHub tools", fallback="menu")
    async def github(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🐙 GitHub",
            description="• `/github user <name>` — user profile\n• `/github repo <owner/name>` — repo info\n• `/github trending [language]` — trending repos",
            color=discord.Color.from_rgb(47, 129, 247),
        )
        await ctx.send(embed=embed, ephemeral=True)

    @github.command(name="user", description="🐙 GitHub user profile")
    @app_commands.describe(username="GitHub username")
    async def github_user(self, ctx: commands.Context, username: str):
        await ctx.defer()
        status, d = await self._get(f"/users/{username}")
        if status != 200:
            await self._err(ctx, "GitHub user not found.")
            return
        embed = discord.Embed(
            title=d.get("name") or d.get("login"),
            url=d.get("html_url"),
            description=d.get("bio") or "No bio provided.",
            color=discord.Color.from_rgb(47, 129, 247),
        )
        if d.get("avatar_url"):
            embed.set_thumbnail(url=d["avatar_url"])
        embed.add_field(name="📛 Login", value=f"`{d.get('login', '?')}`", inline=True)
        embed.add_field(name="📦 Repos", value=str(d.get("public_repos", 0)), inline=True)
        embed.add_field(name="👥 Followers", value=str(d.get("followers", 0)), inline=True)
        embed.add_field(name="ℹ️ Following", value=str(d.get("following", 0)), inline=True)
        if d.get("location"):
            embed.add_field(name="📍 Location", value=d["location"], inline=True)
        if d.get("blog"):
            embed.add_field(name="🌐 Blog", value=d["blog"], inline=True)
        embed.set_footer(text=f"Created: {d.get('created_at', '?')[:10]} | Member since")
        await ctx.send(embed=embed)

    @github.command(name="repo", description="📚 GitHub repository info")
    @app_commands.describe(repo="Repository as owner/name")
    async def github_repo(self, ctx: commands.Context, repo: str):
        await ctx.defer()
        status, d = await self._get(f"/repos/{repo.strip('/')}")
        if status != 200:
            await self._err(ctx, "Repository not found. Use format `owner/name`.")
            return
        embed = discord.Embed(
            title=d.get("full_name"),
            url=d.get("html_url"),
            description=d.get("description") or "No description.",
            color=discord.Color.from_rgb(47, 129, 247),
        )
        if d.get("owner", {}).get("avatar_url"):
            embed.set_thumbnail(url=d["owner"]["avatar_url"])
        embed.add_field(name="⭐ Stars", value=str(d.get("stargazers_count", 0)), inline=True)
        embed.add_field(name="🍴 Forks", value=str(d.get("forks_count", 0)), inline=True)
        embed.add_field(name="🐛 Open Issues", value=str(d.get("open_issues_count", 0)), inline=True)
        embed.add_field(name="🔤 Language", value=d.get("language") or "N/A", inline=True)
        embed.add_field(name="📜 License", value=(d.get("license") or {}).get("spdx_id") or "None", inline=True)
        embed.add_field(name="🔗 Default Branch", value=d.get("default_branch", "main"), inline=True)
        embed.set_footer(text=f"Updated: {d.get('updated_at', '?')}")
        await ctx.send(embed=embed)

    @github.command(name="trending", description="📈 Trending GitHub repositories")
    @app_commands.describe(language="Optional language filter (e.g. python, rust)")
    async def github_trending(self, ctx: commands.Context, language: str = None):
        await ctx.defer()
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
        q = f"created:>{since}"
        if language:
            q += f" language:{language}"
        status, d = await self._get("/search/repositories", params={"q": q, "sort": "stars", "order": "desc", "per_page": 6})
        if status != 200 or not d.get("items"):
            await self._err(ctx, "No trending repositories found.")
            return
        embed = discord.Embed(
            title="📈 Trending Repositories",
            description=f"Most starred in the last 7 days{f' · {language}' if language else ''}",
            color=discord.Color.from_rgb(47, 129, 247),
        )
        for it in d["items"]:
            embed.add_field(
                name=f"⭐ {it.get('stargazers_count', 0)} {it.get('full_name')}",
                value=f"{it.get('description') or 'No description'} — [Open]({it.get('html_url')})",
                inline=False,
            )
        await ctx.send(embed=embed)

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ GitHub", description=msg, color=discord.Color.red()))


async def setup(bot):
    await bot.add_cog(GitHubCog(bot))
