# cogs/health.py - Recordatorios saludables personales.
#
# Cada usuario se suscribe y elige qué recordatorios quiere (descanso,
# hidratación, estiramiento), cada cuánto y por dónde (DM o un canal). Un loop
# revisa las suscripciones y envía los avisos que toquen, respetando las horas
# de silencio. Estado en la colección `health_reminders` (una entrada por usuario).
import asyncio
import logging
import random
import time
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

logger = logging.getLogger("health")

TYPES = ("break", "water", "stretch")
TYPE_LABELS = {"break": "Descanso", "water": "Hidratación", "stretch": "Estiramiento"}

TIPS = {
    "break": [
        "Levántate y camina 2 minutos 🚶",
        "Regla 20-20-20: mira algo a 6 metros durante 20 segundos 👀",
        "Suelta el teclado y respira hondo 5 veces 🌬️",
    ],
    "water": [
        "Bebe un vaso de agua 💧",
        "Hidrátate, llevas un rato frente a la pantalla 🥤",
        "Otro vaso de agua, tu cerebro lo agradece 💦",
    ],
    "stretch": [
        "Estira el cuello y los hombros 30 segundos 🙆",
        "Estira la espalda y las muñecas un momento 🧘",
        "Ponte de pie y estírate de arriba a abajo 🤸",
    ],
}

DEFAULT = {
    "enabled": False,
    "break": True,
    "water": True,
    "stretch": True,
    "interval_minutes": 60,
    "channel_id": None,
    "quiet_start": 23,
    "quiet_end": 7,
    "last_sent": {},
}


def in_quiet(hour, start, end):
    """True si la hora (0-23) cae en la franja de silencio [start, end). Soporta
    franjas que cruzan medianoche (p. ej. 23 -> 7)."""
    start, end = int(start) % 24, int(end) % 24
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def due_types(sub, now):
    """Tipos de recordatorio que ya toca enviar según el intervalo."""
    interval = max(5, int(sub.get("interval_minutes", DEFAULT["interval_minutes"]))) * 60
    last = sub.get("last_sent") or {}
    return [t for t in TYPES if sub.get(t) and now - float(last.get(t, 0)) >= interval]


def reminder_text(kind, rng=None):
    return (rng or random).choice(TIPS.get(kind, ["Cuídate un poco."]))


class Health(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._network_lock = asyncio.Lock()
        self._network_sample = None
        self.check_health.start()

    @property
    def coll(self):
        return self.bot.db["health_reminders"]

    def _get(self, user_id):
        doc = self.coll.find_one({"_id": str(user_id)}) or {}
        return {**DEFAULT, **{k: v for k, v in doc.items() if k != "_id"}}

    def _save(self, user_id, values):
        self.coll.update_one({"_id": str(user_id)}, {"$set": values}, upsert=True)

    async def _deliver(self, sub, uid, text):
        channel_id = sub.get("channel_id")
        if channel_id:
            channel = self.bot.get_channel(int(channel_id))
            if channel:
                try:
                    await channel.send(f"💚 <@{uid}> {text}")
                    return True
                except discord.HTTPException:
                    pass
        try:
            user = self.bot.get_user(int(uid)) or await self.bot.fetch_user(int(uid))
            await user.send(embed=discord.Embed(
                title="💚 Recordatorio saludable", description=text, color=discord.Color.green()))
            return True
        except discord.Forbidden:
            return False
        except Exception as e:
            logger.debug(f"No pude enviar recordatorio a {uid}: {e}")
            return False

    @tasks.loop(minutes=5)
    async def check_health(self):
        if not self.bot.is_ready():
            return
        loop = asyncio.get_event_loop()
        now = time.time()
        hour = datetime.now(timezone.utc).hour
        subs = await loop.run_in_executor(None, lambda: list(self.coll.find({"enabled": True})))
        for sub in subs:
            if in_quiet(hour, sub.get("quiet_start", DEFAULT["quiet_start"]),
                         sub.get("quiet_end", DEFAULT["quiet_end"])):
                continue
            due = due_types(sub, now)
            if not due:
                continue
            text = " ".join(reminder_text(t) for t in due)
            if await self._deliver(sub, sub["_id"], text):
                last = {**(sub.get("last_sent") or {})}
                for t in due:
                    last[t] = now
                await loop.run_in_executor(
                    None,
                    lambda uid=sub["_id"], last=last: self.coll.update_one(
                        {"_id": uid}, {"$set": {"last_sent": last}}),
                )

    @check_health.before_loop
    async def _before_health(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------- commands
    @commands.hybrid_group(name="health", description="Estado de redes blockchain y recordatorios saludables",
                           fallback="status")
    async def health(self, ctx):
        await self.health_status(ctx)

    async def health_status(self, ctx):
        await ctx.defer()
        sub = await asyncio.get_event_loop().run_in_executor(None, lambda: self._get(ctx.author.id))
        embed = discord.Embed(title="💚 Recordatorios saludables", color=discord.Color.green())
        embed.add_field(name="Estado", value="ON" if sub["enabled"] else "OFF", inline=True)
        embed.add_field(name="Cada", value=f"{sub['interval_minutes']} min", inline=True)
        embed.add_field(name="Entrega", value=f"<#{sub['channel_id']}>" if sub["channel_id"] else "DM", inline=True)
        for t in TYPES:
            embed.add_field(name=TYPE_LABELS[t], value="✅" if sub[t] else "❌", inline=True)
        embed.set_footer(text=f"Silencio {sub['quiet_start']:02d}:00–{sub['quiet_end']:02d}:00 UTC")
        await ctx.send(embed=embed)

    @health.command(name="networks", description="Blockchain RPC response status and latency by network")
    async def networks(self, ctx):
        from tools.network_health import snapshot
        await ctx.defer(ephemeral=True)
        async with self._network_lock:
            if not self._network_sample or time.monotonic() - self._network_sample[0] >= 60:
                lines = await snapshot()
                self._network_sample = time.monotonic(), datetime.now(timezone.utc), lines
            _, stamp, lines = self._network_sample
        embed = discord.Embed(title="Blockchain providers", description="\n".join(lines), timestamp=stamp,
                              color=0x4278D4)
        embed.set_footer(text="Provider reachability · 60 s cache · Slow from 2 s · Does not confirm transfers")
        await ctx.send(embed=embed, ephemeral=True)

    @health.command(name="enable", description="Activar o desactivar tus recordatorios")
    async def health_enable(self, ctx, on: bool):
        self._save(ctx.author.id, {"enabled": on, "last_sent": {}})
        await ctx.send(f"Recordatorios **{'activados' if on else 'desactivados'}**.", ephemeral=True)

    @health.command(name="type", description="Elegir un tipo de recordatorio")
    @app_commands.describe(kind="break, water o stretch", on="true = activar")
    async def health_type(self, ctx, kind: str, on: bool):
        key = kind.strip().lower()
        if key not in TYPES:
            await ctx.send(f"❌ Tipo inválido. Opciones: `{', '.join(TYPES)}`.", ephemeral=True)
            return
        self._save(ctx.author.id, {key: on})
        await ctx.send(f"{TYPE_LABELS[key]}: **{'activado' if on else 'desactivado'}**.", ephemeral=True)

    @health.command(name="interval", description="Cada cuántos minutos avisarte")
    @app_commands.describe(minutes="Entre 5 y 480 minutos")
    async def health_interval(self, ctx, minutes: int):
        minutes = max(5, min(480, minutes))
        self._save(ctx.author.id, {"interval_minutes": minutes, "last_sent": {}})
        await ctx.send(f"Te avisaré cada **{minutes} min**.", ephemeral=True)

    @health.command(name="channel", description="Recibir en un canal en vez de por DM")
    @app_commands.describe(channel="Canal donde quieres los avisos (usa # para elegirlo)")
    async def health_channel(self, ctx, channel: Optional[discord.TextChannel] = None):
        if channel is None:
            self._save(ctx.author.id, {"channel_id": None})
            await ctx.send("Entrega por **DM**.", ephemeral=True)
            return
        self._save(ctx.author.id, {"channel_id": str(channel.id)})
        await ctx.send(f"Entrega en {channel.mention}.", ephemeral=True)

    @health.command(name="quiet", description="Horas de silencio (UTC)")
    @app_commands.describe(start="Hora inicio 0-23", end="Hora fin 0-23")
    async def health_quiet(self, ctx, start: int, end: int):
        start, end = start % 24, end % 24
        self._save(ctx.author.id, {"quiet_start": start, "quiet_end": end})
        await ctx.send(f"Sin avisos entre {start:02d}:00 y {end:02d}:00 UTC.", ephemeral=True)

    @health.command(name="test", description="Enviar un recordatorio de prueba ahora")
    async def health_test(self, ctx):
        sub = self._get(ctx.author.id)
        text = " ".join(reminder_text(t) for t in TYPES)
        ok = await self._deliver(sub, ctx.author.id, text)
        await ctx.send("Enviado. ✅" if ok else "No pude entregarlo (revisa tus DMs).", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Health(bot))
