import logging
import re
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

LICENSES = {
    "mit": {
        "name": "MIT License", "id": "MIT", "category": "Permissive",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": ["License and copyright notice"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Extremely permissive. Do almost anything you want, just keep the copyright notice. Ideal default for most projects.",
    },
    "apache-2.0": {
        "name": "Apache License 2.0", "id": "Apache-2.0", "category": "Permissive",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent use", "Private use"],
        "conditions": ["License and copyright notice", "State changes to the code"],
        "limitations": ["Liability", "Trademark use", "Warranty"],
        "summary": "Permissive like MIT but adds an explicit patent grant, so contributors cannot sue you for patent infringement.",
    },
    "gpl-3.0": {
        "name": "GNU General Public License 3.0", "id": "GPL-3.0", "category": "Copyleft (strong)",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent grant", "Private use"],
        "conditions": ["Disclose source", "License and copyright notice", "Same license", "State changes"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Strong copyleft. Derivatives must also be GPL and source must be disclosed. Good for protecting user freedoms.",
    },
    "agpl-3.0": {
        "name": "GNU Affero General Public License 3.0", "id": "AGPL-3.0", "category": "Copyleft (strong)",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent grant", "Private use"],
        "conditions": ["Disclose source (even over network)", "License and copyright notice", "Same license", "State changes"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Like GPL-3.0 but also applies to software used over a network (SaaS), closing the 'application service provider' loophole.",
    },
    "lgpl-3.0": {
        "name": "GNU Lesser General Public License 3.0", "id": "LGPL-3.0", "category": "Copyleft (weak)",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent grant", "Private use"],
        "conditions": ["Disclose source (library only)", "License and copyright notice", "Same license (library)", "State changes"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Weak copyleft for libraries. You can link it into proprietary software, but changes to the library itself stay LGPL.",
    },
    "bsd-3-clause": {
        "name": "BSD 3-Clause License", "id": "BSD-3-Clause", "category": "Permissive",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": ["License and copyright notice"],
        "limitations": ["Liability", "Warranty", "Endorsement"],
        "summary": "Permissive with a no-endorsement clause: you can't use the authors' names to promote derivatives.",
    },
    "bsd-2-clause": {
        "name": "BSD 2-Clause License", "id": "BSD-2-Clause", "category": "Permissive",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": ["License and copyright notice"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Simpler BSD without the endorsement clause. Very permissive, close to MIT.",
    },
    "mpl-2.0": {
        "name": "Mozilla Public License 2.0", "id": "MPL-2.0", "category": "Copyleft (weak)",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent use", "Private use"],
        "conditions": ["Disclose source (file-level)", "License and copyright notice", "Same license (file)", "State changes"],
        "limitations": ["Liability", "Trademark use", "Warranty"],
        "summary": "File-level MPL. Changes to MPL files stay MPL, but you can combine with proprietary code in other files.",
    },
    "isc": {
        "name": "ISC License", "id": "ISC", "category": "Permissive",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": ["License and copyright notice"],
        "limitations": ["Liability", "Warranty"],
        "summary": "Functionally equivalent to MIT but with shorter text. Very permissive.",
    },
    "unlicense": {
        "name": "The Unlicense", "id": "Unlicense", "category": "Public domain",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": [],
        "limitations": ["Liability", "Warranty"],
        "summary": "Dedicates the work to the public domain with a warranty disclaimer. No conditions at all.",
    },
    "cc0-1.0": {
        "name": "Creative Commons Zero 1.0", "id": "CC0-1.0", "category": "Public domain",
        "permissions": ["Commercial use", "Distribution", "Modification", "Private use"],
        "conditions": [],
        "limitations": ["Liability", "Warranty"],
        "summary": "Waives all copyright to the extent possible, dedicating the work to the public domain.",
    },
    "epl-2.0": {
        "name": "Eclipse Public License 2.0", "id": "EPL-2.0", "category": "Copyleft (weak)",
        "permissions": ["Commercial use", "Distribution", "Modification", "Patent use", "Private use"],
        "conditions": ["Disclose source (file-level)", "License and copyright notice", "Same license (file)", "State changes"],
        "limitations": ["Liability", "Trademark use", "Warranty"],
        "summary": "File-level copyleft popular for Java/Eclipse. Business-friendly with explicit patent retaliation.",
    },
}

PROTECTIONS = {
    "phishing": ("🔗", "Phishing links"),
    "domains": ("🌐", "Suspicious domains"),
    "giveaways": ("🎁", "Fake giveaways"),
    "impersonation": ("👤", "Impersonation"),
    "mentions": ("📣", "Mass mentions"),
    "invite": ("✉️", "Invite spam"),
    "scams": ("🪙", "Crypto scams"),
    "redirects": ("↩️", "Malicious redirects"),
}

BAD_TLDS = {".xyz", ".top", ".click", ".bid", ".loan", ".gq", ".ml", ".tk", ".cf", ".ga", ".party", ".icu", ".site", ".work", ".review"}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "rebrand.ly", "cutt.ly", "is.gd", "1pt.co", "rb.gy", "ow.ly"}
SCAM_WORDS = ["seed phrase", "private key", "double your", "send me", "get rich", "verify wallet", "claim now", "free 2x", "2x your", "smart contract exploit", "deposit to receive", "dm me", "wallet link needed"]
GIVEAWAY_WORDS = ["giveaway", "airdrop", "free", "claim", "win"]
URL_RE = re.compile(r"https?://[^\s<>\"']+|(?:www\.)[^\s<>\"']+|discord\.(?:gg|com/invite)/[A-Za-z0-9]+")


class SecurityCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def config_coll(self):
        return self.bot.db["protect_config"]

    @property
    def logs_coll(self):
        return self.bot.db["protect_logs"]

    # ---------------- /license ----------------
    @commands.hybrid_command(name="license", description="📜 Explain an open-source license")
    @app_commands.describe(name="License name/key (e.g. MIT, Apache-2.0, GPL-3.0)")
    async def license(self, ctx: commands.Context, name: str):
        await ctx.defer()
        key = name.strip().lower()
        lic = LICENSES.get(key)
        if not lic:
            available = ", ".join(k for k in LICENSES)
            await ctx.send(embed=discord.Embed(
                title="❌ License", description=f"Unknown license `{name}`.\nKnown: `{available}`",
                color=discord.Color.red(),
            ))
            return
        embed = discord.Embed(
            title=f"📜 {lic['name']}",
            description=f"**SPDX ID:** `{lic['id']}` · **Category:** {lic['category']}\n\n{lic['summary']}",
            color=discord.Color.green() if "Permissive" in lic["category"] else discord.Color.from_rgb(240, 160, 0),
        )
        embed.add_field(name="✅ Permissions", value="• " + "\n• ".join(lic["permissions"]) or "None", inline=True)
        embed.add_field(name="📋 Conditions", value="• " + "\n• ".join(lic["conditions"]) or "None", inline=True)
        embed.add_field(name="⛔ Limitations", value="• " + "\n• ".join(lic["limitations"]) or "None", inline=True)
        embed.set_footer(text="Not legal advice — review the full license text before using it.")
        await ctx.send(embed=embed)

    # ---------------- /protect group ----------------
    @commands.hybrid_group(name="protect", description="🛡️ Anti-scam protections (crypto communities)", fallback="status")
    async def protect(self, ctx: commands.Context):
        await self.protect_status(ctx)

    def _get_config(self, guild_id):
        return self.config_coll.find_one({"guild_id": str(guild_id)}) or {"guild_id": str(guild_id), "protections": {}}

    def _protections_state(self, cfg):
        state = dict.fromkeys(PROTECTIONS.keys(), False)
        state.update({k: bool(v) for k, v in cfg.get("protections", {}).items() if k in PROTECTIONS})
        return state

    async def protect_status(self, ctx: commands.Context):
        await ctx.defer()
        cfg = self._get_config(ctx.guild.id if ctx.guild else 0)
        state = self._protections_state(cfg)
        on_count = sum(1 for v in state.values() if v)
        embed = discord.Embed(
            title="🛡️ DTEMPEST PROTECTION",
            description=f"**{on_count}/{len(PROTECTIONS)}** protections active",
            color=discord.Color.green() if on_count else discord.Color.dark_grey(),
        )
        for key, (emoji, label) in PROTECTIONS.items():
            on = state[key]
            embed.add_field(name=f"{'✅' if on else '❌'} {emoji} {label}", value="ON" if on else "OFF", inline=True)
        embed.set_footer(text="Use /protect toggle <name> · /protect all on|off")
        await ctx.send(embed=embed)

    @protect.command(name="toggle", description="Enable/disable a protection")
    @app_commands.describe(protection="Protection name", on="true = enable, false = disable")
    @app_commands.checks.has_permissions(administrator=True)
    async def protect_toggle(self, ctx: commands.Context, protection: str, on: bool):
        await ctx.defer()
        key = protection.strip().lower()
        if key not in PROTECTIONS:
            await ctx.send(embed=discord.Embed(
                title="❌ Protect", description=f"Unknown protection `{protection}`. Options: `{', '.join(PROTECTIONS)}`",
                color=discord.Color.red(),
            ))
            return
        cfg = self._get_config(ctx.guild.id if ctx.guild else 0)
        cfg.setdefault("protections", {})[key] = on
        self.config_coll.update_one(
            {"guild_id": cfg["guild_id"]},
            {"$set": {"protections": cfg["protections"]}},
            upsert=True,
        )
        emoji, label = PROTECTIONS[key]
        await ctx.send(embed=discord.Embed(
            title=f"{'✅' if on else '❌'} {emoji} {label}",
            description=f"Protection **{'enabled' if on else 'disabled'}**.",
            color=discord.Color.green() if on else discord.Color.red(),
        ))

    @protect.command(name="all", description="Enable or disable all protections")
    @app_commands.describe(on="true = enable all, false = disable all")
    @app_commands.checks.has_permissions(administrator=True)
    async def protect_all(self, ctx: commands.Context, on: bool):
        await ctx.defer()
        cfg = self._get_config(ctx.guild.id if ctx.guild else 0)
        cfg["protections"] = {k: on for k in PROTECTIONS}
        self.config_coll.update_one({"guild_id": cfg["guild_id"]}, {"$set": {"protections": cfg["protections"]}}, upsert=True)
        await ctx.send(embed=discord.Embed(
            title="🛡️ DTEMPEST PROTECTION",
            description=f"All protections **{'ENABLED' if on else 'DISABLED'}**.",
            color=discord.Color.green() if on else discord.Color.red(),
        ))

    # ---------------- /protect_stats ----------------
    @commands.hybrid_command(name="protect_stats", description="📊 Threats blocked in the last 30 days")
    async def protect_stats(self, ctx: commands.Context):
        await ctx.defer()
        since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        total = 0
        counts = {}
        for key in PROTECTIONS:
            n = self.logs_coll.count_documents({"guild_id": str(ctx.guild.id) if ctx.guild else "0", "type": key, "at": {"$gte": since}})
            counts[key] = n
            total += n
        embed = discord.Embed(
            title="🛡️ DTEMPEST PROTECTION STATS",
            description=f"**LAST 30 DAYS**\nTotal threats blocked: **{total}**",
            color=discord.Color.green(),
        )
        lines = {
            "phishing": ("Suspicious links", "🔗"),
            "domains": ("Suspicious domains", "🌐"),
            "giveaways": ("Fake giveaways", "🎁"),
            "impersonation": ("Impersonation attempts", "👤"),
            "mentions": ("Mass mentions", "📣"),
            "invite": ("Invite spam", "✉️"),
            "scams": ("Crypto scams", "🪙"),
            "redirects": ("Malicious redirects", "↩️"),
        }
        for key, (label, emoji) in lines.items():
            embed.add_field(name=f"{emoji} {label}", value=str(counts[key]), inline=True)
        await ctx.send(embed=embed)

    # ---------------- Enforcement ----------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        cfg = self._get_config(message.guild.id)
        state = self._protections_state(cfg)
        if not any(state.values()):
            return

        content = message.content.lower()
        urls = URL_RE.findall(content)
        hits = []

        # Phishing links / suspicious domains
        suspicious_tld = any(f".{u.split('.')[-1].lower()}" in BAD_TLDS and "." in u.split("/")[0] if "/" in u else False for u in urls)
        scam_domain = any(("airdrop" in u.split("/")[2].lower() or "dtem" in u.split("/")[2].lower() or "free" in u.split("/")[2].lower() or "-claim" in u.split("/")[2].lower()) for u in urls if "://" in u or u.startswith("www."))

        if state["phishing"] and (suspicious_tld or scam_domain):
            hits.append("phishing")
        if state["domains"] and suspicious_tld:
            if "domains" not in hits:
                hits.append("domains")

        # Fake giveaways
        if state["giveaways"] and urls and any(w in content for w in GIVEAWAY_WORDS):
            hits.append("giveaways")

        # Crypto scams
        if state["scams"] and any(w in content for w in SCAM_WORDS):
            hits.append("scams")

        # Mass mentions
        if state["mentions"] and message.mentions:
            distinct = len({m.id for m in message.mentions})
            if distinct > 8:
                hits.append("mentions")

        # Invite spam
        if state["invite"]:
            invites = len(re.findall(r"discord\.(?:gg/|com/invite/)", content))
            if invites >= 2 or (invites >= 1 and len(urls) >= 3):
                hits.append("invite")

        # Malicious redirects
        if state["redirects"]:
            has_short = any(("//" in u and u.split("/")[2].lower() in SHORTENERS) for u in urls)
            if has_short and (state["phishing"] and hits) or (has_short and any(w in content for w in SCAM_WORDS)):
                if "redirects" not in hits:
                    hits.append("redirects")

        # Impersonation (light heuristic)
        if state["impersonation"]:
            author = message.author
            bot_name = (message.guild.me.name if message.guild and message.guild.me else "").lower()
            looks_like_bot = bot_name and bot_name in author.display_name.lower() and author.id != message.guild.me.id
            official_claim = any(p in content for p in ["i am the owner", "i am an admin", "official dtempest", "official giveaways from"]) and len(urls) >= 1
            if looks_like_bot or official_claim:
                hits.append("impersonation")

        if not hits:
            return

        # Take action for the first (strongest) hit
        try:
            await message.delete()
        except Exception as e:
            logger.error(f"Protect: could not delete message: {e}")
            return

        for h in set(hits):
            self.logs_coll.insert_one({
                "guild_id": str(message.guild.id),
                "type": h,
                "user_id": str(message.author.id),
                "at": datetime.now(timezone.utc).isoformat(),
                "excerpt": message.content[:80],
                "channel_id": str(message.channel.id),
            })

        try:
            emoji, label = PROTECTIONS[hits[0]]
            await message.channel.send(
                embed=discord.Embed(
                    title=f"{emoji} Threat blocked",
                    description=f"Removed a **{label.lower()}** from {message.author.mention}.",
                    color=discord.Color.red(),
                ),
                delete_after=10,
            )
        except discord.HTTPException:
            pass

        logger.info(f"Protect [{message.guild.id}] blocked {','.join(set(hits))} from {message.author}")


async def setup(bot):
    await bot.add_cog(SecurityCog(bot))
