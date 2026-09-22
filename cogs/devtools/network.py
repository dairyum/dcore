import asyncio
import json
import logging
import ssl
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

VALID_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]

STATUS_TEXT = {
    "100": "Continue", "101": "Switching Protocols", "102": "Processing",
    "200": "OK", "201": "Created", "202": "Accepted", "204": "No Content",
    "206": "Partial Content",
    "300": "Multiple Choices", "301": "Moved Permanently", "302": "Found", "304": "Not Modified",
    "307": "Temporary Redirect", "308": "Permanent Redirect",
    "400": "Bad Request", "401": "Unauthorized", "403": "Forbidden", "404": "Not Found",
    "405": "Method Not Allowed", "408": "Request Timeout", "409": "Conflict",
    "410": "Gone", "413": "Payload Too Large", "415": "Unsupported Media Type",
    "418": "I'm a Teapot", "422": "Unprocessable Entity", "429": "Too Many Requests",
    "500": "Internal Server Error", "501": "Not Implemented", "502": "Bad Gateway",
    "503": "Service Unavailable", "504": "Gateway Timeout", "505": "HTTP Version Not Supported",
}


class NetworkCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="net", description="🌐 Network tools (DNS, WHOIS, SSL, IP...)", fallback="menu")
    async def net(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🌐 Net Tools",
            description="• `/net http [method] <url>` — request\n• `/net headers <url>` — response headers\n• `/net dns <domain>` / `/net whois <domain>` / `/net ssl <domain>` / `/net domain <domain>`\n• `/net ip [ip]` — public IP info\n• `/net statuscode <code>` — HTTP code",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed, ephemeral=True)

    # ---------- HTTP ----------
    @net.command(name="http", description="🌐 Make an HTTP request to an endpoint")
    @app_commands.describe(method="HTTP method", url="Full URL", data="Optional body")
    async def http(self, ctx: commands.Context, method: str = "GET", url: str = "https://example.com", data: str = None):
        await ctx.defer()
        method = method.upper()
        if method not in VALID_METHODS:
            await self._err(ctx, f"Invalid method. Use one of: {', '.join(VALID_METHODS)}")
            return
        try:
            async with aiohttp.ClientSession() as session:
                async with session.request(
                    method, url, data=data, timeout=aiohttp.ClientTimeout(total=15), allow_redirects=True
                ) as resp:
                    status = resp.status
                    final_url = str(resp.url)
                    body = await self._read_body(resp)
        except Exception as e:
            await self._err(ctx, f"Request failed: {e}")
            return
        embed = discord.Embed(
            title=f"🌐 {method} {url}",
            description=f"**Status:** {status} {STATUS_TEXT.get(str(status), '')}\n**Final URL:** `{final_url}`",
            color=discord.Color.green() if status < 400 else discord.Color.red(),
        )
        if body:
            embed.add_field(name="📄 Response", value=f"```\n{body[:1000]}```", inline=False)
        await ctx.send(embed=embed)

    @net.command(name="headers", description="🧾 Inspect HTTP response headers of a URL")
    @app_commands.describe(url="Full URL")
    async def headers(self, ctx: commands.Context, url: str = "https://example.com"):
        await ctx.defer()
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    status = resp.status
                    hdrs = dict(resp.headers)
        except Exception as e:
            await self._err(ctx, f"Request failed: {e}")
            return
        lines = "\n".join(f"**{k}**: `{v[:120]}`" for k, v in list(hdrs.items())[:20]) or "No headers."
        embed = discord.Embed(
            title=f"🧾 Headers — {url}",
            description=f"**Status:** {status} {STATUS_TEXT.get(str(status), '')}\n{lines}",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    # ---------- DNS ----------
    @net.command(name="dns", description="🔎 DNS lookup (A, AAAA, MX, NS, TXT, CNAME)")
    @app_commands.describe(domain="Domain to resolve")
    async def dns(self, ctx: commands.Context, domain: str):
        await ctx.defer()
        lines = []
        for rtype in ("A", "AAAA", "MX", "NS", "TXT", "CNAME"):
            records = await self._dns_query(domain, rtype)
            val = "\n".join(records[:6]) if records else "_"
            lines.append(f"**{rtype}**\n`{val}`")
        embed = discord.Embed(
            title=f"🔎 DNS — {domain}",
            description="\n".join(lines),
            color=discord.Color.from_rgb(0, 240, 255),
        )
        embed.set_footer(text="Source: Cloudflare DNS-over-HTTPS")
        await ctx.send(embed=embed)

    async def _dns_query(self, domain, rtype):
        url = "https://cloudflare-dns.com/dns-query"
        params = {"name": domain, "type": rtype}
        headers = {"Accept": "application/dns-json"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    d = await resp.json()
            return [a.get("data", "") for a in d.get("Answer", [])]
        except Exception:
            return []

    # ---------- WHOIS / DOMAIN ----------
    @net.command(name="whois", description="🕵️ WHOIS / ownership info for a domain (RDAP)")
    @app_commands.describe(domain="Domain to look up")
    async def whois(self, ctx: commands.Context, domain: str):
        await ctx.defer()
        d, err = await self._rdap_lookup(domain)
        if err:
            await self._err(ctx, err)
            return
        events = {e.get("eventAction"): e.get("eventDate", "") for e in d.get("events", [])}

        def _org():
            for ent in d.get("entities", []):
                vcard = ent.get("vcardArray", [None, []])[1]
                for props in vcard:
                    if isinstance(props, (list, tuple)) and len(props) > 1 and props[0] in ("fn", "org"):
                        return str(props[3]) if len(props) > 3 else str(props[1])
            return "n/a"

        embed = discord.Embed(
            title=f"🕵️ WHOIS — {domain}",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        embed.add_field(name="🏛️ Registrant", value=_org(), inline=True)
        embed.add_field(name="📅 Registered", value=events.get("registration") or "n/a", inline=True)
        embed.add_field(name="⌛ Expires", value=events.get("expiration") or "n/a", inline=True)
        statuses = ", ".join(d.get("status", [])[:3]) or "n/a"
        embed.add_field(name="📋 Status", value=statuses, inline=False)
        ns = ", ".join(n.get("ldhName", "") for n in d.get("nameservers", [])[:4]) or "n/a"
        embed.add_field(name="🧭 Name Servers", value=ns, inline=False)
        embed.set_footer(text="Source: RDAP")
        await ctx.send(embed=embed)

    @net.command(name="domain", description="🌍 General domain info (WHOIS + DNS + IP)")
    @app_commands.describe(domain="Domain to inspect")
    async def domain(self, ctx: commands.Context, domain: str):
        await ctx.defer()
        rdap, err = await self._rdap_lookup(domain)
        events = {e.get("eventAction"): e.get("eventDate", "") for e in rdap.get("events", [])} if rdap else {}
        a_records = await self._dns_query(domain, "A")
        mx_records = await self._dns_query(domain, "MX")
        embed = discord.Embed(
            title=f"🌍 Domain — {domain}",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        embed.add_field(name="📅 Registered", value=events.get("registration") or "n/a", inline=True)
        embed.add_field(name="⌛ Expires", value=events.get("expiration") or "n/a", inline=True)
        embed.add_field(name="🖥️ A Records", value="\n".join(a_records[:4]) or "n/a", inline=True)
        embed.add_field(name="📧 MX", value="\n".join(mx_records[:4]) or "n/a", inline=False)
        if rdap and rdap.get("entities"):
            for ent in rdap["entities"][:1]:
                handle = ent.get("handle") or "n/a"
                embed.add_field(name="🏛️ Registrar", value=handle, inline=False)
        if err:
            embed.set_footer(text=err)
        await ctx.send(embed=embed)

    async def _rdap_lookup(self, domain):
        url = f"https://rdap.org/domain/{domain}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status != 200:
                        return None, f"RDAP lookup failed (HTTP {resp.status})."
                    return await resp.json(), None
        except Exception as e:
            return None, f"RDAP error: {e}"

    # ---------- SSL ----------
    @net.command(name="ssl", description="🔐 Inspect the SSL/TLS certificate of a domain")
    @app_commands.describe(domain="Domain (without scheme)")
    async def ssl(self, ctx: commands.Context, domain: str):
        await ctx.defer()
        domain = domain.replace("https://", "").replace("http://", "").split("/")[0]
        try:
            ctx_ssl = ssl.create_default_context()
            reader, writer = await asyncio.open_connection(domain, 443, ssl=ctx_ssl, server_hostname=domain)
            cert = writer.get_extra_info("peercert")
            writer.close()
        except Exception as e:
            await self._err(ctx, f"Could not connect/TLS error: {e}")
            return
        if not cert:
            await self._err(ctx, "No certificate returned.")
            return

        def fmt_name(x):
            return ", ".join(f"{k}={v}" for k, v in x) if x else "n/a"

        san = ", ".join(f"{t}:{v}" for t, v in cert.get("subjectAltName", [])[:4]) or "n/a"
        embed = discord.Embed(
            title=f"🔐 SSL — {domain}",
            description=f"**Subject:** {fmt_name(cert.get('subject'))}\n**Issuer:** {fmt_name(cert.get('issuer'))}",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        embed.add_field(name="📅 Not Before", value=cert.get("notBefore", "n/a"), inline=True)
        embed.add_field(name="📅 Not After", value=cert.get("notAfter", "n/a"), inline=True)
        embed.add_field(name="🏷️ SANs", value=f"```{san}```", inline=False)
        await ctx.send(embed=embed)

    # ---------- IP ----------
    @net.command(name="ip", description="🌐 Public IP / location info. Use `/net ip` for yours, `/net ip <ip>` for another")
    @app_commands.describe(ip="IP address to look up (optional)")
    async def ip(self, ctx: commands.Context, ip: Optional[str] = None):
        await ctx.defer()
        url = "https://ipwho.is/" if not ip else f"https://ipwho.is/{ip}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    d = await resp.json()
        except Exception as e:
            await self._err(ctx, f"IP lookup failed: {e}")
            return
        if not d.get("success", True):
            await self._err(ctx, d.get("message") or "Lookup failed.")
            return
        conn = d.get("connection", {})
        embed = discord.Embed(
            title=f"🌐 {d.get('ip', '?')}",
            description=f"{d.get('flag', {}).get('emoji', '')} {d.get('city', '?')}, {d.get('region', '')}, {d.get('country', '?')} ({d.get('country_code', '')})",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        embed.add_field(name="🧭 Type", value=d.get("type", "n/a"), inline=True)
        embed.add_field(name="📶 ISP", value=conn.get("isp") or "n/a", inline=True)
        embed.add_field(name="🏢 Org", value=conn.get("org") or "n/a", inline=True)
        embed.add_field(name="📍 Coords", value=f"{d.get('latitude')}, {d.get('longitude')}", inline=True)
        embed.add_field(name="🕒 Timezone", value=d.get("timezone", {}).get("id", "n/a"), inline=True)
        embed.add_field(name="💱 Currency", value=d.get("currency", {}).get("code", "n/a"), inline=True)
        await ctx.send(embed=embed)

    # ---------- Status codes ----------
    @net.command(name="statuscode", description="ℹ️ Explain an HTTP status code")
    @app_commands.describe(code="HTTP status code (e.g. 404)")
    async def statuscode(self, ctx: commands.Context, code: str):
        await ctx.defer()
        code = code.strip().lower().lstrip("#")
        if not code.isdigit():
            await self._err(ctx, "Please provide a numeric HTTP status code.")
            return
        label = STATUS_TEXT.get(code)
        if not label:
            await self._err(ctx, f"Unknown status code `{code}`.")
            return
        category, hint = {
            "1": "Informational — request received, continuing process.",
            "2": "Success — the request was successfully received, understood and accepted.",
            "3": "Redirection — further action needed to complete the request.",
            "4": "Client error — the request contains bad syntax or cannot be fulfilled.",
            "5": "Server error — the server failed to fulfil an apparently valid request.",
        }.get(code[0], ("n/a", ""))
        embed = discord.Embed(
            title=f"ℹ️ {code} {label}",
            description=f"**{category}** — {hint}",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed)

    async def _read_body(self, resp):
        try:
            text = await resp.text()
            return text[:2000]
        except Exception:
            return ""

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Network", description=msg, color=discord.Color.red()))
