import asyncio
import logging
import ssl
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=10)
MONITOR_INTERVAL = 60  # seconds between checks


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def parse_host(domain: str) -> str:
    p = urlparse(domain if "://" in domain else "http://" + domain)
    return p.hostname or domain


def normalize_url(url: str) -> str:
    if "://" not in url:
        url = "https://" + url
    u = urlparse(url)
    return f"{u.scheme}://{u.netloc}"


async def probe(url: str):
    """Return (status_code, response_ms, server, online_bool, error)."""
    start = time.monotonic()
    status, server, error = 0, "-", None
    online = False
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=DEFAULT_TIMEOUT, allow_redirects=True) as resp:
                status = resp.status
                server = resp.headers.get("Server", "-")
                online = 200 <= status < 400
    except asyncio.TimeoutError:
        error = "Timeout"
    except Exception as e:
        error = str(e)[:60]
        # a 4xx/5xx response still means we got a reply
        if isinstance(e, aiohttp.ClientResponseError):
            status = e.status
            online = False
    ms = (time.monotonic() - start) * 1000
    return status, round(ms, 0), server, online, error


async def ssl_expiry(domain: str):
    host = parse_host(domain)
    try:
        ctx_ssl = ssl.create_default_context()
        reader, writer = await asyncio.open_connection(host, 443, ssl=ctx_ssl, server_hostname=host)
        cert = writer.get_extra_info("peercert")
        writer.close()
        if not cert or not cert.get("notAfter"):
            return None
        expiry_ts = ssl.cert_time_to_seconds(cert["notAfter"])
        days_left = (expiry_ts - time.time()) / 86400
        return {"date": cert["notAfter"], "days_left": round(days_left, 1), "valid": days_left > 0}
    except Exception:
        return None


class WebsiteMonitor(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._monitor_task = None

    @property
    def coll(self):
        return self.bot.db["monitors"]

    async def cog_load(self):
        self._monitor_task = asyncio.create_task(self._monitor_loop())

    async def cog_unload(self):
        if self._monitor_task:
            self._monitor_task.cancel()

    # ---------------- /site ----------------
    @commands.hybrid_command(name="site", description="🌐 Website info (online, response time, HTTPS, SSL)")
    @app_commands.describe(domain="Domain or URL (e.g. github.com)")
    async def site(self, ctx: commands.Context, domain: str):
        await ctx.defer()
        url = normalize_url(domain)
        status, ms, server, online, error = await probe(url)

        ssl_info = await ssl_expiry(url) if url.startswith("https://") else None

        status_emoji = "🟢" if online else "🔴"
        embed = discord.Embed(
            title="🌐 WEBSITE INFO",
            description=f"`{url}`",
            color=discord.Color.green() if online else discord.Color.red(),
        )
        embed.add_field(name="Status", value=f"{status_emoji} {'Online' if online else 'Offline'}", inline=False)
        embed.add_field(name="⚡ Response", value=f"{ms}ms", inline=True)
        if ssl_info:
            embed.add_field(
                name="🔐 HTTPS",
                value="Valid" if ssl_info["valid"] else f"Expired ({ssl_info['days_left']}d)",
                inline=True,
            )
        embed.add_field(name="📜 HTTP", value=str(status) if status else error or "Unreachable", inline=True)
        embed.add_field(name="🌎 Server", value=server, inline=True)
        if ssl_info:
            embed.add_field(name="📅 SSL expires", value=f"{ssl_info['date']} ({ssl_info['days_left']}d)", inline=True)
        embed.add_field(name="🔗 Open Website", value=f"[Click here]({url})", inline=False)
        embed.set_footer(text="📡 Monitoring | Add it with /monitor add")
        await ctx.send(embed=embed)

    # ---------------- /monitor group ----------------
    @commands.hybrid_group(name="monitor", description="📡 Monitor websites for downtime", fallback="status")
    async def monitor(self, ctx: commands.Context):
        await self.monitor_status(ctx)

    @monitor.command(name="add", description="Start monitoring a website")
    @app_commands.describe(url="Domain or URL to monitor (e.g. https://example.com)")
    async def monitor_add(self, ctx: commands.Context, url: str):
        await ctx.defer()
        url = normalize_url(url)
        now = datetime.now(timezone.utc)
        existing = self.coll.find_one({"url": url})
        if existing:
            await ctx.send(embed=discord.Embed(
                title="📡 Already Monitoring",
                description=f"`{url}` is already in your monitor list.",
                color=discord.Color.blue(),
            ))
            return
        self.coll.insert_one({
            "url": url,
            "guild_id": str(ctx.guild.id) if ctx.guild else "0",
            "added_by": str(ctx.author.id),
            "added_at": now.isoformat(),
            "alert_channel_id": str(ctx.channel.id),
            "last_status": "up",
            "down_since": None,
            "checks": 0,
            "up_checks": 0,
            "total_ms": 0,
            "last_check": None,
            "last_downtime": None,
        })
        embed = discord.Embed(
            title="✅ Monitoring Started",
            description=f"📡 Now monitoring `{url}` every {MONITOR_INTERVAL}s.\nAlerts will be sent to {ctx.channel.mention}.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @monitor.command(name="remove", description="Stop monitoring a website")
    @app_commands.describe(url="Domain or URL to stop monitoring")
    async def monitor_remove(self, ctx: commands.Context, url: str):
        await ctx.defer()
        url = normalize_url(url)
        res = self.coll.delete_one({"url": url})
        if res.deleted_count == 0:
            await ctx.send(embed=discord.Embed(title="❌ Not Found", description=f"`{url}` is not monitored.", color=discord.Color.red()))
            return
        await ctx.send(embed=discord.Embed(title="🗑️ Removed", description=f"Stopped monitoring `{url}`.", color=discord.Color.red()))

    @monitor.command(name="list", description="List all monitored websites")
    async def monitor_list(self, ctx: commands.Context):
        await ctx.defer()
        docs = list(self.coll.find({"guild_id": str(ctx.guild.id) if ctx.guild else "0"}))
        if not docs:
            await ctx.send(embed=discord.Embed(title="📡 No Monitors", description="Nothing is being monitored. Use `/monitor add <url>`.", color=discord.Color.blue()))
            return
        embed = discord.Embed(title="📡 Monitored Websites", color=discord.Color.blue())
        for d in docs:
            emoji = "🟢" if d.get("last_status") == "up" else "🔴"
            embed.add_field(name=f"{emoji} {d['url']}", value=f"Added {d.get('added_at', '?')[:10]} · Checks: `{d.get('checks', 0)}`", inline=False)
        await ctx.send(embed=embed)

    @monitor.command(name="stats", description="Show uptime statistics for a monitored website")
    @app_commands.describe(url="Domain or URL")
    async def monitor_stats(self, ctx: commands.Context, url: str):
        await ctx.defer()
        url = normalize_url(url)
        d = self.coll.find_one({"url": url})
        if not d:
            await ctx.send(embed=discord.Embed(title="❌ Not Found", description=f"`{url}` is not monitored.", color=discord.Color.red()))
            return
        checks = d.get("checks", 0)
        up = d.get("up_checks", 0)
        uptime = (up / checks * 100) if checks else 100.0
        avg_ms = (d.get("total_ms", 0) / checks) if checks else 0
        embed = discord.Embed(title=f"📊 Uptime Stats — {url}", color=discord.Color.green())
        embed.add_field(name="📈 Uptime", value=f"{uptime:.2f}%", inline=True)
        embed.add_field(name="🖥️ Checks", value=str(checks), inline=True)
        embed.add_field(name="⚡ Avg Response", value=f"{avg_ms:.0f}ms", inline=True)
        embed.add_field(name="🔴 Last Downtime", value=fmt_duration(d.get("last_downtime", 0)) if d.get("last_downtime") else "None", inline=False)
        embed.add_field(name="📡 Status", value="🟢 Up" if d.get("last_status") == "up" else "🔴 Down", inline=True)
        await ctx.send(embed=embed)

    async def monitor_status(self, ctx: commands.Context):
        await ctx.defer()
        docs = list(self.coll.find({"guild_id": str(ctx.guild.id) if ctx.guild else "0"}))
        if not docs:
            await ctx.send(embed=discord.Embed(title="📡 No Monitors", description="Nothing is being monitored.", color=discord.Color.blue()))
            return
        embed = discord.Embed(title="📡 Monitor Status", color=discord.Color.blue())
        up_count = sum(1 for d in docs if d.get("last_status") == "up")
        embed.description = f"**{up_count}/{len(docs)}** sites online"
        for d in docs:
            emoji = "🟢" if d.get("last_status") == "up" else "🔴"
            embed.add_field(name=f"{emoji} {d['url']}", value=("Online" if d["last_status"] == "up" else "Offline"), inline=False)
        await ctx.send(embed=embed)

    # ---------------- Background monitor loop ----------------
    async def _monitor_loop(self):
        await self.bot.wait_until_ready()
        logger.info("Website monitor loop started")
        while True:
            try:
                await self._check_all()
            except Exception as e:
                logger.error(f"Monitor loop error: {e}")
            await asyncio.sleep(MONITOR_INTERVAL)

    async def _check_all(self):
        docs = list(self.coll.find({}))
        now = datetime.now(timezone.utc)
        for d in docs:
            url = d["url"]
            status, ms, server, online, error = await probe(url)
            checks = d.get("checks", 0) + 1
            up_checks = d.get("up_checks", 0) + (1 if online else 0)
            total_ms = d.get("total_ms", 0) + ms
            last_status = d.get("last_status", "up")
            down_since = d.get("down_since")
            last_downtime = d.get("last_downtime")

            new_status = "up" if online else "down"
            transition = None
            if new_status != last_status:
                if new_status == "down" and last_status == "up":
                    down_since = now.isoformat()
                    transition = "down"
                elif new_status == "up" and last_status == "down" and down_since:
                    try:
                        start = datetime.fromisoformat(down_since)
                        last_downtime = (now - start).total_seconds()
                    except Exception:
                        last_downtime = 0
                    down_since = None
                    transition = "up"

            self.coll.update_one(
                {"url": url},
                {"$set": {
                    "last_status": new_status,
                    "down_since": down_since,
                    "checks": checks,
                    "up_checks": up_checks,
                    "total_ms": total_ms,
                    "last_downtime": last_downtime,
                    "last_check": now.isoformat(),
                }}
            )

            if transition == "down":
                await self._send_alert(d, online=False, status=status, ms=ms, error=error, down_since=down_since)
            elif transition == "up":
                await self._send_alert(d, online=True, status=status, ms=ms, error=error, downtime=last_downtime)

    async def _send_alert(self, doc, online, status, ms, error, down_since=None, downtime=None):
        channel = self.bot.get_channel(int(doc["alert_channel_id"])) if doc.get("alert_channel_id") else None
        if not channel:
            return
        if online:
            embed = discord.Embed(
                title="🟢 WEBSITE RECOVERED",
                description=f"`{doc['url']}`\nDowntime: **{fmt_duration(downtime)}**",
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="🔴 WEBSITE DOWN",
                description=f"`{doc['url']}`\nStatus: **{status or error or 'Unreachable'}**\nResponse: **{ms}ms**",
                color=discord.Color.red(),
            )
            if down_since:
                try:
                    t = datetime.fromisoformat(down_since)
                    embed.add_field(name="⏱️ Downtime started", value=f"<t:{int(t.timestamp())}:T>", inline=False)
                except Exception:
                    pass
        try:
            await channel.send(embed=embed)
        except Exception as e:
            logger.error(f"Monitor alert send failed: {e}")
