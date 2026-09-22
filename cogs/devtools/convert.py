import base64
import csv
import html
import io
import json
import logging
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

import discord
from discord import app_commands
from discord.ext import commands

from cogs.devtools.format_utils import json_to_yaml, parse_yaml

logger = logging.getLogger(__name__)


def etree_to_dict(el):
    d = {}
    if el.attrib:
        d["@attributes"] = dict(el.attrib)
    children = list(el)
    text = (el.text or "").strip()
    if children:
        grouped = {}
        for child in children:
            grouped.setdefault(child.tag, []).append(etree_to_dict(child))
        for k, v in grouped.items():
            d[k] = v[0] if len(v) == 1 else v
    elif text:
        d["#text"] = text
    return d


def clamp_u8(x):
    return max(0, min(255, int(round(x))))


def rgb_to_hsl(r, g, b):
    r, g, b = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        return 0, 0, l * 100
    dlt = mx - mn
    s = dlt / (2 - mx - mn) if l > 0.5 else dlt / (mx + mn)
    if mx == r:
        h = (g - b) / dlt + (6 if g < b else 0)
    elif mx == g:
        h = (b - r) / dlt + 2
    else:
        h = (r - g) / dlt + 4
    h /= 6
    return h * 360, s * 100, l * 100


def hsl_to_rgb(h, s, l):
    h = h % 360
    s, l = s / 100, l / 100
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    if h < 60:
        r, g, b = c, x, 0
    elif h < 120:
        r, g, b = x, c, 0
    elif h < 180:
        r, g, b = 0, c, x
    elif h < 240:
        r, g, b = 0, x, c
    elif h < 300:
        r, g, b = x, 0, c
    else:
        r, g, b = c, 0, x
    return clamp_u8((r + m) * 255), clamp_u8((g + m) * 255), clamp_u8((b + m) * 255)


class ConvertCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="convert", description="🔄 Converters (JSON/YAML/XML/CSV, URL, color...)", fallback="menu")
    async def convert(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🔄 Converters",
            description="• `/convert json_yaml <json>` · `/convert yaml_json <yaml>` · `/convert xml_json <xml>` · `/convert csv_json <csv>`\n• `/convert url_encode <text>` · `/convert url_decode <text>` · `/convert html_escape <text>`\n• `/convert jwt_decode <token>` · `/convert color_convert <color>` · `/convert px_rem [px|rem]`",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed, ephemeral=True)

    # ---------- URL ----------
    @convert.command(name="url_encode", description="🔗 URL-encode a string")
    @app_commands.describe(text="Text to encode")
    async def url_encode(self, ctx: commands.Context, text: str):
        await ctx.defer()
        await ctx.send(embed=self._code_embed("🔗 URL Encode", quote(text, safe="")))

    @convert.command(name="url_decode", description="🔗 URL-decode a string")
    @app_commands.describe(text="Text to decode")
    async def url_decode(self, ctx: commands.Context, text: str):
        await ctx.defer()
        await ctx.send(embed=self._code_embed("🔗 URL Decode", unquote(text)))

    # ---------- HTML ----------
    @convert.command(name="html_escape", description="🛡️ Escape a string for HTML")
    @app_commands.describe(text="Text to escape")
    async def html_escape(self, ctx: commands.Context, text: str):
        await ctx.defer()
        await ctx.send(embed=self._code_embed("🛡️ HTML Escape", html.escape(text, quote=True)))

    # ---------- JWT ----------
    @convert.command(name="jwt_decode", description="🔑 Decode a JWT (header + payload, not validated)")
    @app_commands.describe(token="The JWT token")
    async def jwt_decode(self, ctx: commands.Context, token: str):
        await ctx.defer()
        parts = token.split(".")
        if len(parts) < 2:
            await self._err(ctx, "Invalid JWT — expected `header.payload` or `header.payload.signature`.")
            return

        def decode_seg(seg):
            pad = seg + "=" * (-len(seg) % 4)
            try:
                return json.loads(base64.urlsafe_b64decode(pad).decode())
            except Exception as e:
                raise ValueError(str(e))

        try:
            header = decode_seg(parts[0])
            payload = decode_seg(parts[1])
        except Exception as e:
            await self._err(ctx, f"Could not decode JWT: {e}")
            return
        embed = discord.Embed(title="🔑 JWT Decoded", color=discord.Color.from_rgb(0, 240, 255))
        embed.add_field(name="Header", value=f"```json\n{json.dumps(header, indent=2)[:1000]}```", inline=False)
        embed.add_field(name="Payload", value=f"```json\n{json.dumps(payload, indent=2)[:1000]}```", inline=False)
        embed.set_footer(text="⚠️ Decoded only — signature NOT verified")
        await ctx.send(embed=embed)

    # ---------- JSON <-> YAML ----------
    @convert.command(name="json_yaml", description="🔄 Convert JSON to YAML")
    @app_commands.describe(text="JSON text")
    async def json_yaml(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            await self._err(ctx, f"Invalid JSON: {e}")
            return
        await ctx.send(embed=self._code_embed("🔄 JSON → YAML", json_to_yaml(obj), lang="yaml"))

    @convert.command(name="yaml_json", description="🔄 Convert YAML to JSON")
    @app_commands.describe(text="YAML text")
    async def yaml_json(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            obj = parse_yaml(text)
            out = json.dumps(obj, indent=2, ensure_ascii=False)
        except Exception as e:
            await self._err(ctx, f"Could not parse YAML: {e}")
            return
        await ctx.send(embed=self._code_embed("🔄 YAML → JSON", out, lang="json"))

    # ---------- XML ----------
    @convert.command(name="xml_json", description="🔄 Convert XML to JSON")
    @app_commands.describe(text="XML text")
    async def xml_json(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            root = ET.fromstring(text)
            obj = {root.tag: etree_to_dict(root)}
            out = json.dumps(obj, indent=2, ensure_ascii=False)
        except ET.ParseError as e:
            await self._err(ctx, f"XML parse error: {e}")
            return
        await ctx.send(embed=self._code_embed("🔄 XML → JSON", out, lang="json"))

    # ---------- CSV ----------
    @convert.command(name="csv_json", description="🔄 Convert CSV (first row = headers) to JSON")
    @app_commands.describe(text="CSV text with header row")
    async def csv_json(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            reader = list(csv.reader(io.StringIO(text)))
            if len(reader) < 2:
                raise ValueError("Need a header row and at least one data row")
            keys = reader[0]
            if len(set(keys)) != len(keys):
                raise ValueError("Duplicate column names")
            rows = [dict(zip(keys, r)) for r in reader[1:] if any(c.strip() for c in r)]
            out = json.dumps(rows, indent=2, ensure_ascii=False)
        except Exception as e:
            await self._err(ctx, f"CSV error: {e}")
            return
        await ctx.send(embed=self._code_embed("🔄 CSV → JSON", out, lang="json"))

    # ---------- Color ----------
    @convert.command(name="color_convert", description="🎨 Convert a color between HEX / RGB / HSL")
    @app_commands.describe(text="HEX (#ff5733), RGB (255,87,51) or HSL (11,100,60)")
    async def color_convert(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            t = text.strip().strip("#")
            if re.match(r"^[0-9a-fA-F]{3}$", t):
                t = "".join(c * 2 for c in t)
            if re.match(r"^[0-9a-fA-F]{6}$", t):
                r, g, b = (int(t[i:i + 2], 16) for i in (0, 2, 4))
            elif text.strip().lower().startswith(("rgb", "hsl")):
                vals = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+", text.split("(")[1])]
                if len(vals) < 3:
                    raise ValueError("need 3 values")
                if "hsl" in text.lower():
                    h, s, l = vals[0], vals[1], vals[2]
                    r, g, b = hsl_to_rgb(h, s, l)
                else:
                    r, g, b = int(vals[0]), int(vals[1]), int(vals[2])
                    if not all(0 <= x <= 255 for x in (r, g, b)):
                        raise ValueError("RGB out of range")
            elif "," in t:
                vals = [float(x) for x in t.split(",")]
                if len(vals) < 3:
                    raise ValueError("need 3 values")
                r, g, b = int(vals[0]), int(vals[1]), int(vals[2])
            else:
                raise ValueError("unrecognized format")
            r, g, b = clamp_u8(r), clamp_u8(g), clamp_u8(b)
            h, s, l = rgb_to_hsl(r, g, b)
            embed = discord.Embed(color=discord.Color.from_rgb(r, g, b))
            embed.add_field(name="HEX", value=f"`#{r:02X}{g:02X}{b:02X}`", inline=True)
            embed.add_field(name="RGB", value=f"`{r}, {g}, {b}`", inline=True)
            embed.add_field(name="HSL", value=f"`{h:.0f}, {s:.0f}%, {l:.0f}%`", inline=True)
            await ctx.send(embed=embed)
        except Exception as e:
            await self._err(ctx, f"Color parse error: {e}")

    # ---------- px/rem ----------
    @convert.command(name="px_rem", description="📐 Convert between px and rem (base 16)")
    @app_commands.describe(px="Pixels to convert (optional)", rem="Rem to convert (optional)", base="Base font size, default 16")
    async def px_rem(self, ctx: commands.Context, px: float = None, rem: float = None, base: int = 16):
        await ctx.defer()
        if px is None and rem is None:
            await self._err(ctx, "Provide either `px` or `rem`.")
            return
        embed = discord.Embed(title="📐 px ↔ rem", color=discord.Color.from_rgb(0, 240, 255))
        embed.add_field(name="Base", value=f"`{base}px`", inline=True)
        if px is not None:
            embed.add_field(name="→ rem", value=f"`{px}px` = **{px / base:.2f}rem**", inline=True)
        if rem is not None:
            embed.add_field(name="→ px", value=f"`{rem}rem` = **{rem * base:.0f}px**", inline=True)
        await ctx.send(embed=embed)

    def _code_embed(self, title, content, lang=""):
        embed = discord.Embed(title=title, color=discord.Color.from_rgb(0, 240, 255))
        code = f"```{lang}\n{content[:1800]}```"
        embed.description = code
        if len(content) > 1800:
            embed.set_footer(text="Output truncated")
        return embed

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Convert", description=msg, color=discord.Color.red()))
