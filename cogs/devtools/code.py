import difflib
import json
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from cogs.devtools.format_utils import beautify_json, minify_css, minify_json, sql_format_basic

logger = logging.getLogger(__name__)


class CodeToolsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="format", description="✨ Code formatting & review tools", fallback="menu")
    async def format(self, ctx: commands.Context):
        embed = discord.Embed(
            title="✨ Format Tools",
            description="• `/format minify <text>` · `/format beautify <text>`\n• `/format diff <before> <after>` · `/format regex_test <pattern> <text>`\n• `/format sql_format <sql>` · `/format markdown_preview <text>`\n• `/format dockerfile_check <text>` · `/format env_check <text>`",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed, ephemeral=True)

    # ---------- minify ----------
    @format.command(name="minify", description="🗜️ Minify JSON or CSS")
    @app_commands.describe(text="JSON or CSS to minify")
    async def minify(self, ctx: commands.Context, text: str):
        await ctx.defer()
        original = len(text)
        try:
            if text.lstrip().startswith("{"):
                out = minify_json(text)
            else:
                out = minify_css(text)
        except json.JSONDecodeError:
            await self._err(ctx, "Invalid JSON. For CSS-only minify, be sure input is not JSON.")
            return
        except Exception as e:
            await self._err(ctx, f"Minify error: {e}")
            return
        embed = self._code_embed("🗜️ Minified", out)
        embed.add_field(name="Before / After", value=f"`{original}` → `{len(out)}` chars", inline=False)
        await ctx.send(embed=embed)

    # ---------- beautify ----------
    @format.command(name="beautify", description="✨ Prettify / format code (JSON supported)")
    @app_commands.describe(text="Code to format")
    async def beautify(self, ctx: commands.Context, text: str):
        await ctx.defer()
        try:
            out = beautify_json(text)
        except json.JSONDecodeError:
            await self._err(ctx, "Invalid or non-JSON input. Currently only JSON formatting is supported.")
            return
        await ctx.send(embed=self._code_embed("✨ Beautified", out, lang="json"))

    # ---------- diff ----------
    @format.command(name="diff", description="🔁 Show differences between two texts")
    @app_commands.describe(before="Original text", after="New text")
    async def diff(self, ctx: commands.Context, before: str, after: str):
        await ctx.defer()
        d = list(difflib.unified_diff(
            before.splitlines(), after.splitlines(), fromfile="before", tofile="after", lineterm=""
        ))
        if not d:
            await ctx.send(embed=discord.Embed(title="🔁 Diff", description="No differences found.", color=discord.Color.green()))
            return
        await ctx.send(embed=self._code_embed("🔁 Diff", "\n".join(d)[:1800], lang="diff"))

    # ---------- regex_test ----------
    @format.command(name="regex_test", description="🧪 Test a regular expression against text")
    @app_commands.describe(pattern="Regex pattern", text="Text to test against")
    async def regex_test(self, ctx: commands.Context, pattern: str, text: str):
        await ctx.defer()
        try:
            m = re.search(pattern, text)
        except re.error as e:
            await self._err(ctx, f"Invalid regex: {e}")
            return
        if not m:
            await self._err(ctx, "No match found.")
            return
        embed = discord.Embed(title="🧪 Regex Match", color=discord.Color.green())
        embed.add_field(name="Pattern", value=f"`{pattern}`", inline=False)
        embed.add_field(name="Match", value=f"`{m.group(0)}`", inline=True)
        if m.groups():
            embed.add_field(name="Groups", value=f"`{m.groups()}`", inline=True)
        span = m.span()
        snippet = text[max(0, span[0] - 20):span[1] + 20]
        embed.add_field(name="Context", value=f"```\n{snippet}```", inline=False)
        await ctx.send(embed=embed)

    # ---------- sql_format ----------
    @format.command(name="sql_format", description="🗄️ Format / indent a SQL query")
    @app_commands.describe(text="SQL query")
    async def sql_format(self, ctx: commands.Context, text: str):
        await ctx.defer()
        out = sql_format_basic(text)
        await ctx.send(embed=self._code_embed("🗄️ SQL Formatted", out, lang="sql"))

    # ---------- markdown_preview ----------
    @format.command(name="markdown_preview", description="📝 Live Markdown preview (Discord renders it)")
    @app_commands.describe(text="Markdown content to preview")
    async def markdown_preview(self, ctx: commands.Context, text: str):
        await ctx.defer()
        embed = discord.Embed(
            title="📝 Markdown Preview",
            description=text[:4000],
            color=discord.Color.from_rgb(0, 240, 255),
        )
        if len(text) > 4000:
            embed.set_footer(text="Preview truncated to 4000 chars")
        await ctx.send(embed=embed)

    # ---------- dockerfile_check ----------
    @format.command(name="dockerfile_check", description="🐳 Review a Dockerfile for common issues")
    @app_commands.describe(text="Dockerfile content")
    async def dockerfile_check(self, ctx: commands.Context, text: str):
        await ctx.defer()
        known = {
            "FROM", "RUN", "CMD", "LABEL", "MAINTAINER", "EXPOSE", "ENV", "ADD", "COPY",
            "ENTRYPOINT", "VOLUME", "USER", "WORKDIR", "ARG", "ONBUILD", "STOPSIGNAL",
            "HEALTHCHECK", "SHELL",
        }
        findings = []
        first_instr = None
        line_no = 0
        for raw in text.splitlines():
            line_no += 1
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = stripped.split(None, 1)
            instr = parts[0].upper()
            rest = parts[1] if len(parts) > 1 else ""
            if first_instr is None:
                first_instr = instr
            if instr not in known:
                findings.append(f"`{line_no}` ⚠️ Unknown instruction `{instr}`")
            if instr == "EXPOSE" and not re.match(r"^\d+(/\w+)?$", rest.strip()):
                findings.append(f"`{line_no}` ⚠️ EXPOSE should be numeric like `80` or `443/tcp`")
            if instr == "WORKDIR" and not rest.strip():
                findings.append(f"`{line_no}` ⚠️ WORKDIR needs a path")
            if instr == "ENV" and "=" not in rest:
                findings.append(f"`{line_no}` ℹ️ Prefer `ENV KEY=value` (missing `=`)")
        if not first_instr:
            findings.append("❌ No instructions found")
        elif first_instr != "FROM":
            findings.append(f"❌ First instruction is `{first_instr}` — should be `FROM`")
        if not findings:
            findings.append("✅ No obvious issues found")
        embed = discord.Embed(title="🐳 Dockerfile Check", color=discord.Color.green())
        embed.description = "```\n" + "\n".join(findings) + "```"
        await ctx.send(embed=embed)

    # ---------- env_check ----------
    @format.command(name="env_check", description="🔒 Validate a .env file's format (values never shown)")
    @app_commands.describe(text=".env content")
    async def env_check(self, ctx: commands.Context, text: str):
        await ctx.defer()
        issues = []
        seen = set()
        exports = 0
        bare = 0
        line_no = 0
        for raw in text.splitlines():
            line_no += 1
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[len("export "):].strip()
                exports += 1
            if "=" not in stripped:
                issues.append(f"`{line_no}` ⚠️ No `=` — expected `KEY=value`")
                bare += 1
                continue
            key, value = stripped.split("=", 1)
            key = key.strip()
            if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                issues.append(f"`{line_no}` ⚠️ Invalid key `{key or '(empty)'}`")
            if key in seen:
                issues.append(f"`{line_no}` ⚠️ Duplicate key `{key}`")
            seen.add(key)
            if value == "":
                issues.append(f"`{line_no}` ℹ️ Empty value for `{key}`")
            elif (value.startswith('"') ^ value.endswith('"')) or (value.startswith("'") ^ value.endswith("'")):
                issues.append(f"`{line_no}` ⚠️ Unbalanced quotes on `{key}`")
            elif value.startswith(("'", '"')) and value.endswith(("'", '"')) and len(value) > 1:
                if "#" in value[1:-1] and not value.startswith('"'):
                    issues.append(f"`{line_no}` ⚠️ `#` inside single-quoted value for `{key}`")
        if not text.strip():
            issues.append("❌ Empty input")
        elif exports:
            issues.append(f"ℹ️ `{exports}` lines use `export` (fine for shells)")
        if not issues:
            issues.append("✅ Format looks good")
        issues.insert(0, f"🔑 Found {len(seen)} unique keys, {bare} malformed line(s)")
        embed = discord.Embed(title="🔒 .env Check", color=discord.Color.green())
        embed.description = "```\n" + "\n".join(issues) + "```"
        embed.set_footer(text="Values are never displayed — only keys and issues.")
        await ctx.send(embed=embed)

    def _code_embed(self, title, content, lang=""):
        embed = discord.Embed(title=title, color=discord.Color.from_rgb(0, 240, 255))
        embed.description = f"```{lang}\n{content[:1800]}```"
        if len(content) > 1800:
            embed.set_footer(text="Output truncated")
        return embed

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Code Tools", description=msg, color=discord.Color.red()))
