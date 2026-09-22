import base64
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

HASH_ALGOS = ["md5", "sha1", "sha224", "sha256", "sha384", "sha512"]
UUID_MODES = ["1", "4", "4hex", "short"]


class EncodeCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="code", description="🔤 Coding utilities (encode, hash, uuid, cron...)", fallback="menu")
    async def code(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🔤 Code Tools",
            description="• `/code base64 <encode|decode> <text>`\n• `/code hash <algo> <text>`\n• `/code uuid [mode]`\n• `/code timestamp <unix>`\n• `/code cron <schedule>`\n• `/code json_format <json>`",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed, ephemeral=True)

    # ---------- Base64 ----------
    @code.command(name="base64", description="🔤 Encode or decode Base64")
    @app_commands.describe(mode="encode or decode", text="Text to process")
    async def base64_cmd(self, ctx: commands.Context, mode: Literal["encode", "decode"], text: str):
        await ctx.defer()
        try:
            if mode == "encode":
                result = base64.b64encode(text.encode()).decode()
            else:
                result = base64.b64decode(text.encode()).decode()
        except Exception as e:
            await self._err(ctx, f"Could not {mode}: {e}")
            return
        embed = discord.Embed(
            title=f"🔤 Base64 — {mode}",
            description=f"```\n{result[:1900]}```",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- Hash ----------
    @code.command(name="hash", description="🔐 Compute a hash of text")
    @app_commands.describe(algorithm="Hash algorithm", text="Text to hash")
    async def hash_cmd(self, ctx: commands.Context, algorithm: Literal["md5", "sha1", "sha224", "sha256", "sha384", "sha512"], text: str):
        await ctx.defer()
        digest = hashlib.new(algorithm, text.encode()).hexdigest()
        embed = discord.Embed(
            title=f"🔐 {algorithm.upper()}",
            description=f"```\n{digest}```",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- UUID ----------
    @code.command(name="uuid", description="🧩 Generate a random UUID")
    @app_commands.describe(mode="1 = v1, 4 = v4 (default), 4hex = v4 no dashes, short = 8 chars")
    async def uuid_cmd(self, ctx: commands.Context, mode: Literal["1", "4", "4hex", "short"] = "4"):
        await ctx.defer()
        if mode == "1":
            result = str(uuid.uuid1())
        elif mode == "4hex":
            result = uuid.uuid4().hex
        elif mode == "short":
            result = uuid.uuid4().hex[:8]
        else:
            result = str(uuid.uuid4())
        embed = discord.Embed(
            title="🧩 UUID",
            description=f"```\n{result}```",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- Timestamp ----------
    @code.command(name="timestamp", description="⏱️ Convert Unix timestamp to date / Discord format")
    @app_commands.describe(unix="Unix epoch seconds (e.g. 1700000000)")
    async def timestamp_cmd(self, ctx: commands.Context, unix: int):
        await ctx.defer()
        dt = datetime.fromtimestamp(unix, tz=timezone.utc)
        embed = discord.Embed(
            title="⏱️ Unix Timestamp",
            description=(
                f"**Date (UTC):** `{dt.strftime('%Y-%m-%d %H:%M:%S')}`\n"
                f"**Discord relative:** <t:{unix}:R>\n"
                f"**Discord full:** <t:{unix}:F>\n"
                f"**Discord date:** <t:{unix}:D>"
            ),
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- Cron ----------
    @code.command(name="cron", description="🕐 Explain a cron expression and show next run times")
    @app_commands.describe(schedule="5-field cron expression (e.g. */10 * * * *)")
    async def cron_cmd(self, ctx: commands.Context, schedule: str):
        await ctx.defer()
        fields = schedule.strip().split()
        if len(fields) != 5:
            await self._err(
                ctx,
                "Cron must have 5 fields: `minute hour day-of-month month day-of-week`\n"
                "Example: `*/10 * * * *` = every 10 minutes.",
            )
            return
        mins, hours, doms, months, dows = fields
        try:
            m_min, m_hour, m_dom, m_mon, m_dow = self._parse(mins, 0, 59), self._parse(hours, 0, 23), self._parse(doms, 1, 31), self._parse(months, 1, 12), self._parse(dows, 0, 7)
        except ValueError as e:
            await self._err(ctx, f"Invalid cron: {e}")
            return
        if m_dow is not None and 7 in m_dow:
            m_dow.discard(7)
            m_dow.add(0)
        nexts = self._next_runs(m_min, m_hour, m_dom, m_mon, m_dow, n=3)
        lines = [
            "**Format:** `minute hour day-of-month month day-of-week`",
            f"```\n{schedule}```",
            "**Next runs (UTC):**",
            "\n".join(f"- {d.strftime('%Y-%m-%d %H:%M')} UTC (<t:{int(d.timestamp())}:R>)" for d in nexts)
            or "No run within the next year.",
        ]
        embed = discord.Embed(
            title="🕐 Cron",
            description="\n".join(lines),
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- JSON format ----------
    @code.command(name="json_format", description="📋 Format / validate a JSON string")
    @app_commands.describe(text="Raw JSON to format")
    async def json_format(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            obj = json.loads(text)
            pretty = json.dumps(obj, indent=2, ensure_ascii=False)
        except json.JSONDecodeError as e:
            embed = discord.Embed(
                title="❌ Invalid JSON",
                description=f"```\nError at line {e.lineno}, col {e.colno}: {e.msg}\n```",
                color=discord.Color.red(),
            )
            await ctx.send(embed=embed)
            return
        embed = discord.Embed(
            title="📋 JSON",
            description=f"```json\n{pretty[:1900]}```",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # ---------- helpers ----------
    @staticmethod
    def _parse(field, lo, hi):
        field = field.strip()
        if field == "*":
            return None
        values = set()
        for part in field.split(","):
            part = part.strip()
            if "/" in part:
                base, step = part.split("/")
                step = int(step)
                if step <= 0:
                    raise ValueError("step must be positive")
                rng = range(lo, hi + 1) if base == "*" else range(int(base), hi + 1)
                values.update(v for v in rng if (v - lo) % step == 0)
            elif "-" in part:
                a, b = (int(x) for x in part.split("-"))
                values.update(range(a, min(b, hi) + 1))
            else:
                v = int(part)
                if v < lo or v > hi:
                    raise ValueError(f"{v} out of range {lo}-{hi}")
                values.add(v)
        return values

    def _matches(self, dt, m_min, m_hour, m_dom, m_mon, m_dow):
        if m_min is not None and dt.minute not in m_min:
            return False
        if m_hour is not None and dt.hour not in m_hour:
            return False
        if m_mon is not None and dt.month not in m_mon:
            return False
        dom_ok = m_dom is None or dt.day in m_dom
        cron_dow = (dt.weekday() + 1) % 7  # Sunday = 0 (cron convention)
        dow_ok = m_dow is None or cron_dow in m_dow
        if m_dom is not None and m_dow is not None:
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    def _next_runs(self, m_min, m_hour, m_dom, m_mon, m_dow, n=3):
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = now + timedelta(days=366)
        runs = []
        t = now
        while t <= limit and len(runs) < n:
            if self._matches(t, m_min, m_hour, m_dom, m_mon, m_dow):
                runs.append(t)
            t += timedelta(minutes=1)
        return runs

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Utility", description=msg, color=discord.Color.red()))
