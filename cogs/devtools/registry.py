import logging

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)


class RegistryCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="registry", description="📦 Package registries", fallback="menu")
    async def registry(self, ctx: commands.Context):
        embed = discord.Embed(
            title="📦 Registry",
            description="• `/registry npm <pkg>` — npm package\n• `/registry pypi <pkg>` — Python package\n• `/registry docker <image>` — Docker Hub image",
            color=discord.Color.from_rgb(0, 150, 199),
        )
        await ctx.send(embed=embed, ephemeral=True)

    @registry.command(name="npm", description="📦 Search an npm package")
    @app_commands.describe(package="npm package name")
    async def npm(self, ctx: commands.Context, package: str):
        await ctx.defer()
        url = f"https://registry.npmjs.org/{package}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    await self._err(ctx, f"npm package `{package}` not found.")
                    return
                d = await resp.json()
        latest = d.get("dist-tags", {}).get("latest", "?")
        versions = d.get("versions", {})
        meta = versions.get(latest, {}) if versions else {}
        embed = discord.Embed(
            title=d.get("name"),
            url=f"https://www.npmjs.com/package/{package}",
            description=(meta.get("description") or "No description.")[:1024],
            color=discord.Color.from_rgb(203, 56, 55),
        )
        embed.add_field(name="🔖 Latest", value=f"`{latest}`", inline=True)
        embed.add_field(name="📅 Published", value=(meta.get("gitHead") and "recent") or "n/a", inline=False)
        if meta.get("repository"):
            repo = meta["repository"]
            embed.add_field(name="🗂️ Repository", value=repo.get("url", "n/a"), inline=False)
        if meta.get("license"):
            licence = meta["license"]
            embed.add_field(name="📜 License", value=str(licence) if not isinstance(licence, dict) else licence.get("type", "n/a"), inline=True)
        await ctx.send(embed=embed)

    @registry.command(name="pypi", description="🐍 Search a Python package on PyPI")
    @app_commands.describe(package="PyPI package name")
    async def pypi(self, ctx: commands.Context, package: str):
        await ctx.defer()
        url = f"https://pypi.org/pypi/{package}/json"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    await self._err(ctx, f"PyPI package `{package}` not found.")
                    return
                d = await resp.json()
        info = d.get("info", {})
        urls = d.get("urls", [])
        embed = discord.Embed(
            title=info.get("name"),
            url=f"https://pypi.org/project/{package}/",
            description=(info.get("summary") or "No description.")[:1024],
            color=discord.Color.from_rgb(0, 112, 193),
        )
        embed.add_field(name="🔖 Latest", value=f"`{info.get('version', '?')}`", inline=True)
        embed.add_field(name="🐍 Requires", value=info.get("requires_python") or "any", inline=True)
        embed.add_field(name="📜 License", value=(info.get("license") or "None")[:100], inline=True)
        if info.get("project_urls"):
            for k, v in list(info["project_urls"].items())[:3]:
                embed.add_field(name=f"🔗 {k}", value=v, inline=False)
        if urls:
            embed.add_field(name="📦 Latest File", value=urls[0].get("filename", "n/a"), inline=False)
        await ctx.send(embed=embed)

    @registry.command(name="docker", description="🐳 Search Docker Hub images")
    @app_commands.describe(image="Image name or search term")
    async def docker(self, ctx: commands.Context, image: str):
        await ctx.defer()
        url = "https://hub.docker.com/v2/search/repositories/"
        params = {"query": image, "page_size": 6}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    d = await resp.json()
        except Exception as e:
            await self._err(ctx, f"Docker Hub request failed: {e}")
            return
        results = d.get("results") or []
        if not results:
            await self._err(ctx, f"No Docker images found for `{image}`.")
            return
        embed = discord.Embed(
            title=f"🐳 Docker Hub: {image}",
            color=discord.Color.from_rgb(0, 151, 214),
        )
        for r in results[:6]:
            name = r.get("repo_name", "?")
            embed.add_field(
                name=f"{name} ⭐{r.get('star_count', 0)}",
                value=f"{r.get('short_description') or 'No description'} · 🏷️ pulls `{r.get('pull_count', 0)}`",
                inline=False,
            )
        embed.set_footer(text="Source: Docker Hub API")
        await ctx.send(embed=embed)

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Registry", description=msg, color=discord.Color.red()))
