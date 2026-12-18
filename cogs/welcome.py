from typing import Literal
# cogs/welcome.py - Per-server welcome messages for new members. Config is
# stored in the shared `welcome_config` collection so both this cog and the
# dashboard's self-service "Server Settings" page (any manage_guild admin,
# not just the bot owner) read/write the exact same source of truth.
import discord
from discord.ext import commands
from discord import app_commands
import asyncio
import logging
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, FOOTER_TEXT

log = logging.getLogger("welcome")

DEFAULT_MESSAGE = "Welcome to **{server}**, {mention}! You're member #{membercount}."


def _fill_placeholders(text: str, member: discord.Member) -> str:
    return (
        text.replace("{user}", member.display_name)
            .replace("{mention}", member.mention)
            .replace("{server}", member.guild.name)
            .replace("{membercount}", str(member.guild.member_count))
    )


def personalized(cfg, member, preferences):
    language = preferences.get("language") or str(getattr(member.guild, "preferred_locale", "en"))[:2]
    spanish = language == "es"
    interests = {
        "mining": ("Explora la minería con /minedash.", "Explore mining with /minedash."),
        "nft": ("Descubre colecciones en /nft market.", "Discover collections with /nft market."),
        "wallet": ("Consulta tus fondos con /balance.", "Check your funds with /balance."),
        "community": ("Consulta las actividades con /agenda.", "Find community events with /agenda."),
    }
    profiles = {
        "new": ("¿Primera vez? Empieza con /help.", "New here? Start with /help."),
        "creator": ("Como creador, explora /nft store browse.", "As a creator, explore /nft store browse."),
        "collector": ("Consulta tu vitrina en /nft profile.", "See your showcase with /nft profile."),
        "returning": ("¡Qué bueno tenerte de vuelta!", "Glad to have you back!"),
    }
    i = 0 if spanish else 1
    intro = cfg.get("message_" + language) or cfg.get("message") or (
        "¡Bienvenido a **{server}**, {mention}! Eres el miembro #{membercount}." if spanish else DEFAULT_MESSAGE)
    interest = interests[preferences.get("interest", "community")][i]
    profile = profiles[preferences.get("profile", "new")][i]
    extra = [text for key, text in (("{profile}", profile), ("{interest}", interest)) if key not in intro]
    body = intro.replace("{profile}", profile).replace("{interest}", interest)
    hint = "Personaliza tu saludo con /welcome preferences." if spanish else "Tailor your greeting with /welcome preferences."
    return "\n".join([body, *extra, hint]), ("Bienvenido a" if spanish else "Welcome to")


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_col = bot.db["welcome_config"]

    async def _get_config(self, guild_id):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_col.find_one({"guild_id": str(guild_id)}))

    async def _greeting(self, cfg, member):
        prefs = await asyncio.to_thread(self.bot.db["welcome_preferences"].find_one,
                                        {"_id": f"{member.guild.id}:{member.id}"})
        return self._build_embed(cfg, member, prefs)

    def _build_embed(self, cfg: dict, member: discord.Member, prefs=None) -> discord.Embed:
        template, heading = personalized(cfg, member, prefs or {})
        message = _fill_placeholders(template, member)[:4096]
        embed = discord.Embed(description=message, color=EMBED_COLOR, timestamp=datetime.now(timezone.utc))
        embed.set_author(name=f"{heading} {member.guild.name}!", icon_url=member.guild.icon.url if member.guild.icon else None)
        embed.set_thumbnail(url=member.display_avatar.url)
        image_url = cfg.get("image_url")
        if image_url:
            embed.set_image(url=image_url)
        embed.set_footer(text=FOOTER_TEXT)
        return embed

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        cfg = await self._get_config(member.guild.id)
        if not cfg or not cfg.get("enabled") or not cfg.get("channel_id"):
            return
        channel = member.guild.get_channel(cfg["channel_id"])
        if not channel:
            return
        try:
            embed = await self._greeting(cfg, member)
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception as e:
            log.warning(f"Welcome message failed in guild {member.guild.id}: {e}")

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    @commands.hybrid_group(name="welcome", description="Welcome messages for new members", invoke_without_command=True)
    @commands.guild_only()
    async def welcome_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is not None:
            return
        cfg = await self._get_config(ctx.guild.id)
        embed = discord.Embed(
            title="👋 Welcome Messages",
            description=(
                "`/welcome setup <channel> [message] [image]` — configure (admin)\n"
                "`/welcome toggle` — enable/disable without losing your config (admin)\n"
                "`/welcome test` — preview the current welcome message\n\n"
                "Placeholders for the message: `{user}` `{mention}` `{server}` `{membercount}`"
            ),
            color=EMBED_COLOR
        )
        if cfg and cfg.get("channel_id"):
            channel = ctx.guild.get_channel(cfg["channel_id"])
            status = "✅ Enabled" if cfg.get("enabled") else "⏸️ Disabled"
            embed.add_field(name="Current Setup", value=f"{status} — posting in {channel.mention if channel else '(deleted channel)'}", inline=False)
        else:
            embed.add_field(name="Current Setup", value="⚠️ Not configured yet", inline=False)
        await ctx.send(embed=embed, ephemeral=True)

    @welcome_group.command(name="setup", description="Configure welcome messages for this server (admin)")
    @app_commands.describe(
        channel="Channel to post welcome messages in",
        message="Custom message — use {user} {mention} {server} {membercount} (optional)",
        image="Image URL to show in the welcome embed (optional)"
    )
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_setup(self, ctx: commands.Context, channel: discord.TextChannel, message: str = None, image: str = None):
        loop = asyncio.get_event_loop()
        update = {
            "guild_id": str(ctx.guild.id),
            "channel_id": channel.id,
            "enabled": True,
        }
        if message:
            update["message"] = message
        if image:
            update["image_url"] = image

        await loop.run_in_executor(
            None,
            lambda: self.config_col.update_one({"guild_id": str(ctx.guild.id)}, {"$set": update}, upsert=True)
        )

        embed = discord.Embed(
            title="✅ Welcome System Configured",
            description=f"New members will be greeted in {channel.mention}.",
            color=SUCCESS_COLOR
        )
        embed.add_field(name="Message", value=message or DEFAULT_MESSAGE, inline=False)
        embed.set_footer(text="Preview it anytime with /welcome test")
        await ctx.send(embed=embed, ephemeral=True)

    @welcome_group.command(name="toggle", description="Enable or disable welcome messages without losing your config (admin)")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def welcome_toggle(self, ctx: commands.Context):
        cfg = await self._get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            await ctx.send("❌ Run `/welcome setup` first.", ephemeral=True)
            return
        new_state = not cfg.get("enabled", False)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.config_col.update_one({"guild_id": str(ctx.guild.id)}, {"$set": {"enabled": new_state}})
        )
        await ctx.send(f"{'✅ Enabled' if new_state else '⏸️ Disabled'} welcome messages.", ephemeral=True)

    @welcome_group.command(name="preferences", description="Personalize future public welcomes and see your private greeting now")
    @commands.guild_only()
    async def preferences(self, ctx, language: Literal["es", "en"] = None,
                          interest: Literal["mining", "nft", "wallet", "community"] = None,
                          profile: Literal["new", "returning", "creator", "collector"] = None, clear: bool = False):
        if not ctx.interaction:
            return await ctx.send("Use /welcome preferences privately.")
        await ctx.defer(ephemeral=True)
        col = self.bot.db["welcome_preferences"]
        key = {"_id": f"{ctx.guild.id}:{ctx.author.id}"}
        values = {k: v for k, v in dict(language=language, interest=interest, profile=profile).items() if v}
        if clear:
            await asyncio.to_thread(col.delete_one, key)
        elif values:
            await asyncio.to_thread(col.update_one, key, {"$set": values}, upsert=True)
        cfg = await self._get_config(ctx.guild.id) or {}
        await ctx.send("Preview for future public welcomes · clear:True removes preferences.",
                       embed=await self._greeting(cfg, ctx.author), ephemeral=True)

    @welcome_group.command(name="translation", description="Set the server greeting for a language. Omit message to reset.")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def translation(self, ctx, language: Literal["es", "en"], *, message: str = None):
        if message and len(message) > 1500:
            return await ctx.send("Maximum 1500 characters.", ephemeral=True)
        await asyncio.to_thread(self.config_col.update_one, {"guild_id": str(ctx.guild.id)},
                                {"$set": {"message_" + language: message}}, upsert=True)
        await ctx.send("Language template updated. Preview with /welcome test.", ephemeral=True)

    @welcome_group.command(name="test", description="Preview the current welcome message")
    @commands.guild_only()
    async def welcome_test(self, ctx: commands.Context):
        cfg = await self._get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            await ctx.send("❌ Run `/welcome setup` first.", ephemeral=True)
            return
        embed = await self._greeting(cfg, ctx.author)
        await ctx.send(content="-# Preview — this is what new members will see:", embed=embed, ephemeral=True)

    async def cog_command_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ You need **Manage Server** permission to do that.", ephemeral=True)
            return
        if isinstance(error, commands.NoPrivateMessage):
            await ctx.send("❌ This only works inside a server.", ephemeral=True)
            return
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            await ctx.send(f"❌ {error}", ephemeral=True)
            return
        log.error(f"Welcome command error: {error}")
        try:
            await ctx.send(f"❌ Something went wrong: {error}", ephemeral=True)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(Welcome(bot))
