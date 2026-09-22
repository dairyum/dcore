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


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_col = bot.db["welcome_config"]

    async def _get_config(self, guild_id):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_col.find_one({"guild_id": str(guild_id)}))

    def _build_embed(self, cfg: dict, member: discord.Member) -> discord.Embed:
        message = _fill_placeholders(cfg.get("message") or DEFAULT_MESSAGE, member)
        embed = discord.Embed(description=message, color=EMBED_COLOR, timestamp=datetime.now(timezone.utc))
        embed.set_author(name=f"Welcome to {member.guild.name}!", icon_url=member.guild.icon.url if member.guild.icon else None)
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
            embed = self._build_embed(cfg, member)
            await channel.send(embed=embed)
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

    @welcome_group.command(name="test", description="Preview the current welcome message")
    @commands.guild_only()
    async def welcome_test(self, ctx: commands.Context):
        cfg = await self._get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            await ctx.send("❌ Run `/welcome setup` first.", ephemeral=True)
            return
        embed = self._build_embed(cfg, ctx.author)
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
