# cogs/rank.py - Chat XP, /rank card, /leaderboard, and level-based
# auto-roles — all built on the SAME global level/xp system mining already
# uses (bot.add_xp / bot.calculate_xp_for_level, on the wallets collection).
# A user's level reflects mining AND chat activity combined, not two
# competing systems.
import discord
from discord.ext import commands
import asyncio
import io
import logging
import time
from datetime import datetime, timezone
from tools.rank_card_gen import generate_rank_card
from tools.levelup_ui import prepare_levelup, send_levelup
from tools.help_branding import prepare_emojis, DASHBOARD_URL, emoji
from cogs.mine import get_rank, LEVEL_RANKS
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, WARNING_COLOR, FOOTER_TEXT

logger = logging.getLogger("rank")

CHAT_XP_MIN = 15
CHAT_XP_MAX = 25
CHAT_XP_COOLDOWN_SECONDS = 60


class RankProfileView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=120)
        self.bot = bot
        leaderboard = discord.ui.Button(label='Leaderboard', style=discord.ButtonStyle.primary,
                                        emoji=emoji(bot, 'levelup'))
        leaderboard.callback = self.show_leaderboard
        self.add_item(leaderboard)
        self.add_item(discord.ui.Button(label='Dashboard', url=DASHBOARD_URL,
                                       emoji=emoji(bot, 'dashboard')))

    async def show_leaderboard(self, interaction):
        command = self.bot.get_command('leaderboard')
        if command is None:
            await interaction.response.send_message('Leaderboard is temporarily unavailable.', ephemeral=True)
            return
        ctx = await commands.Context.from_interaction(interaction)
        await ctx.invoke(command)

    async def on_timeout(self):
        if getattr(self, 'message', None):
            for item in self.children:
                if not item.url:
                    item.disabled = True
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class Rank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self._last_xp_at = {}  # user_id -> unix timestamp, in-memory anti-spam cooldown
        self._emoji_task = None

    async def cog_load(self):
        if self.bot.is_ready():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._emoji_task is None or self._emoji_task.done():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    async def cog_unload(self):
        if self._emoji_task and not self._emoji_task.done():
            self._emoji_task.cancel()

    async def _get_rank_position(self, user_id: str, level: int, xp: int) -> int:
        """1-indexed position: how many users rank strictly above this one,
        plus one. Same (level desc, xp desc) ordering /leaderboard uses."""
        loop = asyncio.get_event_loop()
        count_above = await loop.run_in_executor(
            None,
            lambda: self.wallets.count_documents({
                "user_id": {"$ne": user_id},
                "$or": [
                    {"level": {"$gt": level}},
                    {"level": level, "xp": {"$gt": xp}},
                ]
            })
        )
        return count_above + 1

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        user_id = str(message.author.id)
        now = time.time()
        last = self._last_xp_at.get(user_id, 0)
        if now - last < CHAT_XP_COOLDOWN_SECONDS:
            return
        self._last_xp_at[user_id] = now

        if not hasattr(self.bot, 'add_xp'):
            return

        loop = asyncio.get_event_loop()
        exists = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}, {"_id": 1, "level": 1}))
        if not exists:
            await loop.run_in_executor(
                None, lambda: self.wallets.update_one({"user_id": user_id}, {"$setOnInsert": {"level": 1, "xp": 0}}, upsert=True)
            )

        import random
        xp_gain = random.randint(CHAT_XP_MIN, CHAT_XP_MAX)

        try:
            level_up, new_level = await self.bot.add_xp(user_id, xp_gain)
        except Exception as e:
            logger.error(f"add_xp error for {user_id}: {e}")
            return

        if level_up:
            try:
                wallet = await loop.run_in_executor(None, lambda: self.wallets.find_one({'user_id': user_id}))
                embed, files = await prepare_levelup(
                    self.bot, message.author, new_level, get_rank(new_level)['name'],
                    (wallet or {}).get('xp', 0), self.bot.calculate_xp_for_level(new_level),
                    (exists or {}).get('level', 1))
                await send_levelup(message.channel, embed, files)
            except Exception:
                logger.warning('Could not send level-up announcement for %s', user_id, exc_info=True)
            try:
                await self._sync_user_level_roles(message.guild, message.author, new_level)
            except Exception as e:
                logger.warning(f"Level auto-role sync error for {user_id}: {e}")

    async def _sync_user_level_roles(self, guild: discord.Guild, member: discord.Member, level: int):
        """Grants every configured level-milestone role the member now
        qualifies for. Roles are permanent badges once earned — levels only
        go up in this system, so nothing is ever revoked here."""
        if self.bot.db is None:
            return
        loop = asyncio.get_event_loop()
        configs = await loop.run_in_executor(
            None,
            lambda: list(self.bot.db['level_guild_roles'].find({"guild_id": str(guild.id), "level": {"$lte": level}}))
        )
        for cfg in configs:
            try:
                role = guild.get_role(int(cfg.get("role_id", 0)))
                if not role or role in member.roles:
                    continue
                await member.add_roles(role, reason=f"Reached level {cfg.get('level')}")
                logger.info(f"Level auto-role: granted {role.name} to {member.id} in {guild.name} (level {cfg.get('level')})")
            except discord.Forbidden:
                logger.warning(f"Level auto-role: missing permission in guild {guild.id}")
            except Exception as e:
                logger.warning(f"Level auto-role error: {e}")

    @commands.command(name="rank", description="View your (or someone else's) level card")
    async def rank(self, ctx: commands.Context, user: discord.Member = None):
        await ctx.defer()
        target = user or ctx.author
        target_id = str(target.id)

        loop = asyncio.get_event_loop()
        wallet = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": target_id}))
        level = (wallet or {}).get("level", 1)
        xp = (wallet or {}).get("xp", 0)
        max_xp = self.bot.calculate_xp_for_level(level)

        rank_pos = await self._get_rank_position(target_id, level, xp)
        rank_name = get_rank(level)['name']
        next_rank = next((entry for entry in LEVEL_RANKS if entry['min_level'] > level), None)
        embed = discord.Embed(title='RANK · Player profile', color=0x00F0FF,
            description=f'{target.mention} · **{rank_name}**')
        embed.add_field(name='Level', value=f'**{level}**')
        embed.add_field(name='Global position', value=f'**#{rank_pos:,}**')
        embed.add_field(name='XP progress', value=f'**{xp:,} / {max_xp:,}**')
        embed.set_footer(text='DCORE · Progress from chat and mining')
        view = RankProfileView(self.bot)

        file = None
        try:
            buf = await loop.run_in_executor(
                None,
                lambda: generate_rank_card(
                    username=target.display_name,
                    level=level,
                    current_xp=xp,
                    max_xp=max_xp,
                    rank=rank_pos,
                    avatar_url=target.display_avatar.url,
                    rank_name=rank_name,
                    next_rank_name=next_rank['name'] if next_rank else None,
                    next_rank_level=next_rank['min_level'] if next_rank else None,
                )
            )
            file = discord.File(fp=buf, filename="rank.png")
            embed.set_image(url='attachment://rank.png')
            view.message = await ctx.send(embed=embed, file=file, view=view)
        except Exception as e:
            logger.error(f"Rank card generation error for {target_id}: {e}")
            embed.set_image(url=None)
            view.message = await ctx.send(embed=embed, view=view)
        finally:
            if file:
                file.close()

    @commands.command(name="leaderboard", description="Top 10 most active members by level/XP", aliases=["lb"])
    async def leaderboard(self, ctx: commands.Context):
        await ctx.defer()
        loop = asyncio.get_event_loop()
        top = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find(
                {"user_id": {"$ne": "bot"}, "level": {"$exists": True}},
                {"user_id": 1, "level": 1, "xp": 1}
            ).sort([("level", -1), ("xp", -1)]).limit(10))
        )

        if not top:
            await ctx.send("No one has any XP yet — start chatting or mining!", ephemeral=True)
            return

        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, doc in enumerate(top):
            medal = medals[i] if i < len(medals) else f"`#{i + 1}`"
            lines.append(f"{medal} <@{doc['user_id']}> — Level **{doc.get('level', 1)}** ({doc.get('xp', 0):,} XP)")

        embed = discord.Embed(
            title="🏆 Server Leaderboard",
            description="\n".join(lines),
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed)

    # -------------------------------------------------
    # /levelrole <subcommand> — admin config for level-milestone auto-roles,
    # same shape as /nft role in cogs/nft.py.
    # -------------------------------------------------
    @commands.group(name="levelrole", description="Configure auto-roles for level milestones (server admin)", invoke_without_command=True)
    async def levelrole_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.levelrole_list(ctx)

    @levelrole_group.command(name="set", description="Grant a role automatically at a given level (admin)")
    @commands.has_permissions(manage_guild=True)
    @discord.app_commands.describe(level="Level required", role="Role to grant")
    async def levelrole_set(self, ctx: commands.Context, level: int, role: discord.Role):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return
        if level < 1:
            await ctx.send("❌ Level must be at least 1.", ephemeral=True)
            return
        if role >= ctx.guild.me.top_role:
            await ctx.send(f"❌ I can't manage **{role.name}** — it's above my highest role.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.bot.db['level_guild_roles'].update_one(
                {"_id": f"{ctx.guild.id}:{level}"},
                {"$set": {
                    "guild_id": str(ctx.guild.id), "level": level, "role_id": str(role.id),
                    "configured_by": str(ctx.author.id), "configured_at": datetime.now(timezone.utc).isoformat(),
                }},
                upsert=True
            )
        )
        await ctx.send(f"✅ Members reaching **Level {level}** now get {role.mention} automatically.")

    @levelrole_group.command(name="remove", description="Stop auto-granting a role at a level (admin)")
    @commands.has_permissions(manage_guild=True)
    async def levelrole_remove(self, ctx: commands.Context, level: int):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, lambda: self.bot.db['level_guild_roles'].delete_one({"_id": f"{ctx.guild.id}:{level}"})
        )
        if result.deleted_count == 0:
            await ctx.send(f"No auto-role configured for level {level} in this server.", ephemeral=True)
            return
        await ctx.send(f"🗑️ Auto-role for level {level} removed. Members who already have it keep it.")

    @levelrole_group.command(name="list", description="View this server's level auto-role config")
    async def levelrole_list(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return
        loop = asyncio.get_event_loop()
        configs = await loop.run_in_executor(
            None, lambda: list(self.bot.db['level_guild_roles'].find({"guild_id": str(ctx.guild.id)}).sort("level", 1))
        )
        embed = discord.Embed(title="🎖️ Level Auto-Roles — This Server", color=EMBED_COLOR, timestamp=datetime.now(timezone.utc))
        if not configs:
            embed.description = "None configured yet. Admins: `/levelrole set <level> <role>`."
        else:
            lines = []
            for cfg in configs:
                role = ctx.guild.get_role(int(cfg.get("role_id", 0)))
                role_text = role.mention if role else "*(role deleted)*"
                lines.append(f"**Level {cfg.get('level')}** → {role_text}")
            embed.description = "\n".join(lines)
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Rank(bot))
