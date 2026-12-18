# cogs/server_stats.py - Locked voice-channel "counters" that auto-update
# with live server stats (members, verified count, token price, etc.),
# configurable per server. Names/labels are always English regardless of
# the server's own language, matching how a Discord channel name is
# expected to read.
#
# Update interval is a hard 10 minutes, not a design choice — Discord
# itself rate-limits channel renames to 2 per 10 minutes per channel.
# Anything faster would get the bot throttled (or worse) on busy servers.
import discord
from discord.ext import commands, tasks
import asyncio
import logging
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, FOOTER_TEXT

logger = logging.getLogger("server_stats")

UPDATE_INTERVAL_MINUTES = 10

STAT_TYPES = {
    "members": {"emoji": "👥", "label": "Members"},
    "online": {"emoji": "🟢", "label": "Online"},
    "verified": {"emoji": "🛡️", "label": "Verified"},
    "bots": {"emoji": "🤖", "label": "Bots"},
    "boosts": {"emoji": "🚀", "label": "Boosts"},
    "price": {"emoji": "🪙", "label": "Price"},
}


class ServerStats(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.update_stat_channels.start()
        self.observe.start()

    async def cog_load(self):
        days = self.bot.db["guild_activity_days"]
        await asyncio.to_thread(days.create_index, "expires", expireAfterSeconds=0)
        await asyncio.to_thread(days.create_index, [("guild", 1), ("day", 1)])

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.guild and not message.author.bot and not message.webhook_id:
            from tools.admin_insights import record
            await asyncio.to_thread(record, self.bot.db, message.guild.id, "messages", message.author.id)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if not member.bot:
            from tools.admin_insights import record
            await asyncio.to_thread(record, self.bot.db, member.guild.id, "joins")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        if not member.bot:
            from tools.admin_insights import record
            await asyncio.to_thread(record, self.bot.db, member.guild.id, "leaves")

    @tasks.loop(minutes=30)
    async def observe(self):
        from tools.admin_insights import record
        for guild in self.bot.guilds:
            await asyncio.to_thread(record, self.bot.db, guild.id, "samples")

    @observe.before_loop
    async def before_observe(self):
        await self.bot.wait_until_ready()

    async def cog_unload(self):
        self.observe.cancel()
        self.update_stat_channels.cancel()

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _get_token(self, symbol: str):
        symbol = (symbol or "").upper()
        return next((t for t in self.tokens if t['symbol'] == symbol), None)

    async def _compute_value(self, guild: discord.Guild, cfg: dict):
        """Returns the current value for one configured stat, or None if it
        can't be computed right now (e.g. a deleted role)."""
        stat_type = cfg.get("stat_type")

        if stat_type == "members":
            return guild.member_count

        if stat_type == "online":
            # member_count is always accurate without an intent; presence
            # requires the guild's members to be cached with presences —
            # fall back gracefully if that's not available.
            online = sum(1 for m in guild.members if m.status != discord.Status.offline)
            return online if guild.members else None

        if stat_type == "bots":
            return sum(1 for m in guild.members if m.bot) if guild.members else None

        if stat_type == "boosts":
            return guild.premium_subscription_count or 0

        if stat_type == "verified":
            role = guild.get_role(int(cfg.get("role_id", 0)))
            if not role:
                return None
            return len(role.members)

        if stat_type == "price":
            token = self._get_token(cfg.get("token_symbol", ""))
            if not token:
                return None
            from tools.balance_helper import get_cached_price_async
            price = await get_cached_price_async(token)
            return price or 0.0

        return None

    def _format_channel_name(self, cfg: dict, value) -> str:
        meta = STAT_TYPES.get(cfg.get("stat_type"), {})
        emoji = cfg.get("emoji") or meta.get("emoji", "📊")
        label = cfg.get("label") or meta.get("label", cfg.get("stat_type", "Stat"))

        if cfg.get("stat_type") == "price":
            symbol = cfg.get("token_symbol", "")
            price_str = f"{value:.6f}" if value < 1 else f"{value:,.2f}"
            return f"{emoji} {symbol} Price: ${price_str}"[:100]

        return f"{emoji} {label}: {value:,}"[:100]

    @tasks.loop(minutes=UPDATE_INTERVAL_MINUTES)
    async def update_stat_channels(self):
        if not self.bot.is_ready() or self.bot.db is None:
            return
        loop = asyncio.get_event_loop()
        configs = await loop.run_in_executor(None, lambda: list(self.bot.db['server_stats_channels'].find({})))

        for cfg in configs:
            try:
                guild = self.bot.get_guild(int(cfg.get("guild_id", 0)))
                if not guild:
                    continue
                channel = guild.get_channel(int(cfg.get("channel_id", 0)))
                if not channel:
                    # Channel was deleted manually — clean up the orphaned config.
                    await loop.run_in_executor(None, lambda: self.bot.db['server_stats_channels'].delete_one({"_id": cfg["_id"]}))
                    continue

                value = await self._compute_value(guild, cfg)
                if value is None:
                    continue

                new_name = self._format_channel_name(cfg, value)
                if new_name == channel.name:
                    continue  # no rename needed, saves rate-limit budget

                await channel.edit(name=new_name, reason="Server stats update")
                await loop.run_in_executor(
                    None,
                    lambda: self.bot.db['server_stats_channels'].update_one(
                        {"_id": cfg["_id"]},
                        {"$set": {"last_value": value, "last_updated": datetime.now(timezone.utc).isoformat()}}
                    )
                )
            except discord.Forbidden:
                logger.warning(f"Server stats: missing permission to rename channel in guild {cfg.get('guild_id')}")
            except discord.HTTPException as e:
                logger.warning(f"Server stats: rename failed ({e})")
            except Exception as e:
                logger.error(f"Server stats update error: {e}")

    @update_stat_channels.before_loop
    async def before_update(self):
        await self.bot.wait_until_ready()

    # ---------------- Commands ----------------

    @commands.group(name="serverstats", description="Configure live stat counter channels for this server (admin)", invoke_without_command=True)
    async def serverstats_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.serverstats_list(ctx)

    @serverstats_group.command(name="add", description="Add a live stat counter channel (admin)")
    @commands.has_permissions(manage_guild=True)
    @discord.app_commands.describe(
        stat_type="What to display",
        role="Required for 'verified' — which role counts as verified",
        token="Required for 'price' — token symbol to track",
    )
    @discord.app_commands.choices(stat_type=[
        discord.app_commands.Choice(name="Total Members", value="members"),
        discord.app_commands.Choice(name="Online Members", value="online"),
        discord.app_commands.Choice(name="Verified Role Count", value="verified"),
        discord.app_commands.Choice(name="Bot Count", value="bots"),
        discord.app_commands.Choice(name="Server Boosts", value="boosts"),
        discord.app_commands.Choice(name="Token Price", value="price"),
    ])
    async def serverstats_add(self, ctx: commands.Context, stat_type: str,
                               role: discord.Role = None, token: str = None):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return
        if stat_type not in STAT_TYPES:
            await ctx.send(f"❌ Unknown stat type. Choose one of: {', '.join(STAT_TYPES)}", ephemeral=True)
            return
        if stat_type == "verified" and not role:
            await ctx.send("❌ The `verified` stat needs a `role` — which role counts as verified.", ephemeral=True)
            return
        if stat_type == "price":
            if not token:
                await ctx.send("❌ The `price` stat needs a `token` symbol.", ephemeral=True)
                return
            if not self._get_token(token):
                await ctx.send(f"❌ **{token.upper()}** isn't a supported token.", ephemeral=True)
                return

        await ctx.defer()

        bot_member = ctx.guild.me
        if not bot_member.guild_permissions.manage_channels:
            await ctx.send("❌ I need the **Manage Channels** permission to create stat counters.", ephemeral=True)
            return

        cfg = {
            "guild_id": str(ctx.guild.id),
            "stat_type": stat_type,
            "role_id": str(role.id) if role else None,
            "token_symbol": token.upper() if token else None,
            "configured_by": str(ctx.author.id),
            "configured_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            placeholder_name = f"{STAT_TYPES[stat_type]['emoji']} Loading..."
            channel = await ctx.guild.create_voice_channel(
                name=placeholder_name,
                position=0,
                overwrites={ctx.guild.default_role: discord.PermissionOverwrite(connect=False)},
                reason=f"Server stats counter added by {ctx.author}"
            )
        except discord.Forbidden:
            await ctx.send("❌ Missing permission to create the channel.", ephemeral=True)
            return
        except Exception as e:
            await ctx.send(f"❌ Couldn't create the channel: {e}", ephemeral=True)
            return

        cfg["channel_id"] = str(channel.id)
        cfg["_id"] = str(channel.id)

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.bot.db['server_stats_channels'].insert_one(cfg))

        value = await self._compute_value(ctx.guild, cfg)
        if value is not None:
            try:
                await channel.edit(name=self._format_channel_name(cfg, value))
            except Exception:
                pass

        embed = discord.Embed(
            title="✅ Stat Counter Added",
            description=f"{channel.mention} will refresh every {UPDATE_INTERVAL_MINUTES} minutes.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed)

    @serverstats_group.command(name="remove", description="Remove a stat counter channel (admin)")
    @commands.has_permissions(manage_guild=True)
    @discord.app_commands.describe(channel="The stat counter channel to remove")
    async def serverstats_remove(self, ctx: commands.Context, channel: discord.VoiceChannel):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, lambda: self.bot.db['server_stats_channels'].delete_one({"_id": str(channel.id), "guild_id": str(ctx.guild.id)})
        )
        if result.deleted_count == 0:
            await ctx.send("❌ That channel isn't a configured stat counter.", ephemeral=True)
            return

        try:
            await channel.delete(reason=f"Server stats counter removed by {ctx.author}")
        except Exception:
            pass

        await ctx.send("🗑️ Stat counter removed.", ephemeral=True)

    @serverstats_group.command(name="list", description="View this server's configured stat counters")
    async def serverstats_list(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        configs = await loop.run_in_executor(
            None, lambda: list(self.bot.db['server_stats_channels'].find({"guild_id": str(ctx.guild.id)}))
        )

        embed = discord.Embed(title="📊 Live Stat Counters — This Server", color=EMBED_COLOR, timestamp=datetime.now(timezone.utc))
        if not configs:
            embed.description = "None configured yet. Admins: `/serverstats add <type>`."
        else:
            lines = []
            for cfg in configs:
                channel = ctx.guild.get_channel(int(cfg.get("channel_id", 0)))
                ch_text = channel.mention if channel else "*(channel deleted)*"
                extra = f" ({cfg['token_symbol']})" if cfg.get("token_symbol") else ""
                lines.append(f"**{cfg.get('stat_type')}**{extra} → {ch_text}")
            embed.description = "\n".join(lines)
        embed.set_footer(text=f"Updates every {UPDATE_INTERVAL_MINUTES} minutes • {FOOTER_TEXT}")
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ServerStats(bot))
