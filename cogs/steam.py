# cogs/steam.py - Avisos de juegos gratis y ofertas de Steam.
#
# Fuentes (sin API key):
#   * GamerPower  -> giveaways gratis (Steam) para el aviso automático.
#   * Steam Store -> "featuredcategories" (specials) para /steam deals.
#
# Config por servidor en `steam_config`; los giveaways ya avisados se marcan en
# `steam_seen` para no repetir.
import asyncio
import logging
import os
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

logger = logging.getLogger("steam")

STEAM_CC = os.getenv("STEAM_CC", "US")
STEAM_SPECIALS_URL = f"https://store.steampowered.com/api/featuredcategories?cc={STEAM_CC}&l=en"
GAMERPOWER_URL = "https://www.gamerpower.com/api/giveaways?platform=steam&type=game"
STEAM_APP_URL = "https://store.steampowered.com/app/"
HEADERS = {"User-Agent": "DTEMPEST-Bot/1.0"}
TIMEOUT = aiohttp.ClientTimeout(total=20)
DEALS_COOLDOWN_SECONDS = 20 * 3600

DEFAULT_CONFIG = {
    "channel_id": None,
    "min_discount": 50,
    "notify_free": True,
    "notify_deals": False,
    "last_deals_at": 0,
}


def _price(cents):
    try:
        return f"{int(cents) / 100:.2f}"
    except (TypeError, ValueError):
        return "?"


class Steam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._seen_free = None
        self.check_steam.start()

    @property
    def config_coll(self):
        return self.bot.db["steam_config"]

    @property
    def seen_coll(self):
        return self.bot.db["steam_seen"]

    # ------------------------------------------------------------- config
    def _get_config(self, guild_id):
        doc = self.config_coll.find_one({"_id": str(guild_id)}) or {}
        return {**DEFAULT_CONFIG, **{k: v for k, v in doc.items() if k != "_id"}}

    def _save(self, guild_id, values):
        self.config_coll.update_one({"_id": str(guild_id)}, {"$set": values}, upsert=True)

    # --------------------------------------------------------------- fetch
    async def _fetch_free(self):
        async with aiohttp.ClientSession(timeout=TIMEOUT, headers=HEADERS) as session:
            async with session.get(GAMERPOWER_URL) as resp:
                resp.raise_for_status()
                data = await resp.json()
        return [g for g in data if g.get("type", "").lower() in ("game", "early access")]

    async def _fetch_deals(self, min_discount):
        async with aiohttp.ClientSession(timeout=TIMEOUT, headers=HEADERS) as session:
            async with session.get(STEAM_SPECIALS_URL) as resp:
                resp.raise_for_status()
                data = await resp.json()
        items = ((data.get("specials") or {}).get("items")) or []
        deals = [i for i in items if int(i.get("discount_percent", 0)) >= min_discount]
        deals.sort(key=lambda i: int(i.get("discount_percent", 0)), reverse=True)
        return deals[:8]

    async def _load_seen(self):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(self.seen_coll.find({}, {"_id": 1})))
        self._seen_free = {d["_id"] for d in docs}

    # ---------------------------------------------------------------- embeds
    def _free_embed(self, g):
        embed = discord.Embed(
            title=f"🎮 {g.get('title', 'Free game')}",
            url=g.get("open_giveaway_url"),
            description=(g.get("description") or "")[:300],
            color=discord.Color.from_rgb(23, 105, 172),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Valor", value=g.get("worth") or "—", inline=True)
        embed.add_field(name="Termina", value=g.get("end_date") or "—", inline=True)
        image = g.get("image") or g.get("thumbnail")
        if image:
            embed.set_image(url=image)
        embed.set_footer(text="GamerPower · Steam")
        return embed

    def _deals_embed(self, deals):
        lines = []
        for d in deals:
            lines.append(
                f"**-{d.get('discount_percent', 0)}%** [{d.get('name', '?')}]"
                f"({STEAM_APP_URL}{d.get('id')}) — {d.get('currency', '$')}{_price(d.get('final_price'))}"
                f" ~~{_price(d.get('original_price'))}~~"
            )
        embed = discord.Embed(
            title="🔥 Ofertas de Steam",
            description="\n".join(lines) or "Sin ofertas que cumplan el mínimo.",
            color=discord.Color.orange(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Región {STEAM_CC} · Steam Store")
        return embed

    async def _send(self, channel_id, embed):
        if not channel_id:
            return
        channel = self.bot.get_channel(int(channel_id))
        if channel is None:
            return
        try:
            await channel.send(embed=embed)
        except discord.HTTPException as e:
            logger.warning(f"No pude enviar a {channel_id}: {e}")

    # ----------------------------------------------------------------- loop
    @tasks.loop(minutes=60)
    async def check_steam(self):
        if not self.bot.is_ready():
            return
        loop = asyncio.get_event_loop()
        try:
            free = await self._fetch_free()
        except Exception as e:
            logger.warning(f"Steam free fetch failed: {e}")
            free = []
        if self._seen_free is None:
            await self._load_seen()

        new = [g for g in free if f"free:{g.get('id')}" not in self._seen_free]

        configs = await loop.run_in_executor(None, lambda: list(self.config_coll.find({})))
        for g in new:
            sid = f"free:{g.get('id')}"
            self._seen_free.add(sid)
            await loop.run_in_executor(None, lambda sid=sid: self.seen_coll.update_one(
                {"_id": sid}, {"$set": {"added_at": datetime.now(timezone.utc).isoformat()}}, upsert=True
            ))
            embed = self._free_embed(g)
            for cfg in configs:
                if cfg.get("notify_free") and cfg.get("channel_id"):
                    await self._send(cfg["channel_id"], embed)

        await self._maybe_post_deals(configs)

    async def _maybe_post_deals(self, configs):
        import time
        now = time.time()
        for cfg in configs:
            if not cfg.get("notify_deals") or not cfg.get("channel_id"):
                continue
            if now - cfg.get("last_deals_at", 0) < DEALS_COOLDOWN_SECONDS:
                continue
            try:
                deals = await self._fetch_deals(int(cfg.get("min_discount", 50)))
            except Exception as e:
                logger.warning(f"Steam deals fetch failed: {e}")
                continue
            await self._send(cfg["channel_id"], self._deals_embed(deals))
            self._save(cfg["_id"], {"last_deals_at": now})

    @check_steam.before_loop
    async def _before_steam(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------- commands
    @commands.hybrid_group(name="steam", description="🎮 Avisos de juegos gratis y ofertas de Steam",
                           fallback="status")
    async def steam(self, ctx):
        await self.steam_status(ctx)

    async def steam_status(self, ctx):
        await ctx.defer()
        cfg = await asyncio.get_event_loop().run_in_executor(None, lambda: self._get_config(ctx.guild.id))
        embed = discord.Embed(title="🎮 Steam", color=discord.Color.from_rgb(23, 105, 172))
        embed.add_field(name="Canal", value=f"<#{cfg['channel_id']}>" if cfg["channel_id"] else "—", inline=True)
        embed.add_field(name="Avisos gratis", value="ON" if cfg["notify_free"] else "OFF", inline=True)
        embed.add_field(name="Avisos ofertas", value="ON" if cfg["notify_deals"] else "OFF", inline=True)
        embed.add_field(name="Descuento mínimo", value=f"{cfg['min_discount']}%", inline=True)
        embed.set_footer(text="steam free · steam deals · steam channel #canal")
        await ctx.send(embed=embed)

    @steam.command(name="channel", description="Canal donde publicar los avisos")
    @app_commands.checks.has_permissions(administrator=True)
    async def steam_channel(self, ctx, channel: discord.TextChannel):
        self._save(ctx.guild.id, {"channel_id": str(channel.id)})
        await ctx.send(f"Avisos de Steam en {channel.mention}.", ephemeral=True)

    @steam.command(name="free", description="Juegos gratis ahora mismo en Steam")
    async def steam_free(self, ctx):
        await ctx.defer()
        try:
            free = await self._fetch_free()
        except Exception as e:
            await ctx.send(f"⚠️ No pude consultar GamerPower: {e}")
            return
        if not free:
            await ctx.send("Ahora mismo no hay juegos gratis de Steam.")
            return
        for g in free[:5]:
            await ctx.send(embed=self._free_embed(g))

    @steam.command(name="deals", description="Mejores ofertas de Steam")
    @app_commands.describe(min_discount="Descuento mínimo (%)")
    async def steam_deals(self, ctx, min_discount: int = 50):
        await ctx.defer()
        try:
            deals = await self._fetch_deals(max(1, min(99, min_discount)))
        except Exception as e:
            await ctx.send(f"⚠️ No pude consultar Steam: {e}")
            return
        await ctx.send(embed=self._deals_embed(deals))

    @steam.command(name="freealerts", description="Activar avisos de juegos gratis")
    @app_commands.checks.has_permissions(administrator=True)
    async def steam_freealerts(self, ctx, on: bool):
        self._save(ctx.guild.id, {"notify_free": on})
        await ctx.send(f"Avisos de juegos gratis **{'activados' if on else 'desactivados'}**.", ephemeral=True)

    @steam.command(name="dealalerts", description="Activar avisos diarios de ofertas")
    @app_commands.checks.has_permissions(administrator=True)
    async def steam_dealalerts(self, ctx, on: bool):
        self._save(ctx.guild.id, {"notify_deals": on})
        await ctx.send(f"Avisos de ofertas **{'activados' if on else 'desactivados'}**.", ephemeral=True)

    @steam.command(name="discount", description="Descuento mínimo para las ofertas")
    @app_commands.checks.has_permissions(administrator=True)
    async def steam_discount(self, ctx, percent: int):
        self._save(ctx.guild.id, {"min_discount": max(1, min(99, percent))})
        await ctx.send(f"Descuento mínimo: {max(1, min(99, percent))}%.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Steam(bot))
