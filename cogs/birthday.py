# cogs/birthday.py - Opt-in birthday tracking. A user sets their birthday
# once (month/day, no year needed); every server that's configured a
# birthday channel announces it on the day, can grant a temporary role, and
# — once per user per year, no matter how many shared servers have a reward
# configured — credits a small token reward from the bot's own treasury,
# using the same atomic debit pattern /vote and /faucet already use so this
# can never pay out more than the bot actually has.
import discord
from discord.ext import commands, tasks
from discord import app_commands
import asyncio
import calendar
import logging
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, FOOTER_TEXT

log = logging.getLogger("birthday")

BOT_ID = "bot"
CHECK_INTERVAL_MINUTES = 60


class Birthday(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.birthdays = bot.db["birthdays"]
        self.config_col = bot.db["birthday_config"]
        self.announced_col = bot.db["birthday_announced"]
        self.wallets = bot.wallets_collection
        self.check_birthdays.start()

    def cog_unload(self):
        self.check_birthdays.cancel()

    @property
    def tokens(self):
        return getattr(self.bot, "tokens", [])

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get("balances", {}).get(token, 0.0))

    async def _get_config(self, guild_id):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_col.find_one({"guild_id": str(guild_id)}))

    # ------------------------------------------------------------------
    # Background: announce today's birthdays, grant/expire roles, pay the
    # once-per-year reward. Runs hourly rather than daily so a bot restart
    # never causes a birthday to be silently skipped for the rest of the day.
    # ------------------------------------------------------------------
    @tasks.loop(minutes=CHECK_INTERVAL_MINUTES)
    async def check_birthdays(self):
        if not self.bot.is_ready():
            return
        loop = asyncio.get_event_loop()
        now = datetime.now(timezone.utc)
        today_month, today_day, year = now.month, now.day, now.year

        try:
            # --- 1. Expire any birthday roles whose time is up ---
            expired = await loop.run_in_executor(
                None,
                lambda: list(self.announced_col.find({"role_expires_at": {"$lte": now.isoformat()}, "role_removed": {"$ne": True}}))
            )
            for doc in expired:
                guild = self.bot.get_guild(int(doc["guild_id"]))
                role = guild.get_role(int(doc["role_id"])) if guild and doc.get("role_id") else None
                member = guild.get_member(int(doc["user_id"])) if guild else None
                if guild and role and member and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Birthday role expired")
                    except Exception as e:
                        log.warning(f"Could not remove expired birthday role: {e}")
                await loop.run_in_executor(None, lambda d=doc: self.announced_col.update_one(
                    {"_id": d["_id"]}, {"$set": {"role_removed": True}}
                ))

            # --- 2. Find everyone whose birthday is today ---
            todays_birthdays = await loop.run_in_executor(
                None,
                lambda: list(self.birthdays.find({"month": today_month, "day": today_day}))
            )
            if not todays_birthdays:
                return

            for bday in todays_birthdays:
                user_id = bday["user_id"]
                for guild in self.bot.guilds:
                    member = guild.get_member(int(user_id))
                    if not member:
                        continue

                    cfg = await self._get_config(guild.id)
                    if not cfg or not cfg.get("enabled") or not cfg.get("channel_id"):
                        continue

                    already = await loop.run_in_executor(
                        None,
                        lambda: self.announced_col.find_one({"user_id": user_id, "guild_id": str(guild.id), "year": year})
                    )
                    if already:
                        continue

                    channel = guild.get_channel(cfg["channel_id"])
                    if not channel:
                        continue

                    # Once-per-user-per-year reward, regardless of how many
                    # shared servers have a reward configured — atomic guard
                    # so a restart or two servers celebrating at once can't
                    # double-pay.
                    reward_paid = None
                    if cfg.get("reward_amount") and cfg.get("reward_token"):
                        locked = await loop.run_in_executor(
                            None,
                            lambda: self.birthdays.find_one_and_update(
                                {"user_id": user_id, "last_rewarded_year": {"$ne": year}},
                                {"$set": {"last_rewarded_year": year}},
                                return_document=True
                            )
                        )
                        if locked:
                            token = cfg["reward_token"]
                            amount = float(cfg["reward_amount"])
                            deduct = await loop.run_in_executor(
                                None,
                                lambda: self.wallets.find_one_and_update(
                                    {"user_id": BOT_ID, token: {"$gte": amount}},
                                    {"$inc": {token: -amount}},
                                    return_document=True
                                )
                            )
                            if deduct:
                                await loop.run_in_executor(
                                    None,
                                    lambda: self.wallets.update_one(
                                        {"user_id": user_id}, {"$inc": {token: amount}}, upsert=True
                                    )
                                )
                                reward_paid = (amount, token)
                            else:
                                log.info(f"Birthday reward for {user_id} skipped — bot treasury has no {token}")

                    embed = discord.Embed(
                        title="🎂 Happy Birthday!",
                        description=f"Everyone wish {member.mention} a happy birthday! 🎉",
                        color=EMBED_COLOR,
                        timestamp=now
                    )
                    if reward_paid:
                        amount, token = reward_paid
                        embed.add_field(name="🎁 Gift", value=f"{amount} {token}", inline=True)
                    embed.set_thumbnail(url=member.display_avatar.url)
                    embed.set_footer(text=FOOTER_TEXT)

                    role_id = cfg.get("role_id")
                    role_expires_at = None
                    if role_id:
                        role = guild.get_role(role_id)
                        if role:
                            try:
                                await member.add_roles(role, reason="Birthday")
                                hours = cfg.get("role_duration_hours", 24)
                                role_expires_at = (now.timestamp() + hours * 3600)
                                embed.add_field(name="🎀 Role", value=f"{role.mention} for {hours}h", inline=True)
                            except Exception as e:
                                log.warning(f"Could not grant birthday role in {guild.id}: {e}")

                    try:
                        await channel.send(embed=embed)
                    except Exception as e:
                        log.warning(f"Could not post birthday announcement in {guild.id}: {e}")

                    await loop.run_in_executor(
                        None,
                        lambda: self.announced_col.insert_one({
                            "user_id": user_id,
                            "guild_id": str(guild.id),
                            "year": year,
                            "role_id": role_id,
                            "role_expires_at": datetime.fromtimestamp(role_expires_at, tz=timezone.utc).isoformat() if role_expires_at else None,
                            "role_removed": role_expires_at is None,
                            "announced_at": now.isoformat(),
                        })
                    )
        except Exception as e:
            log.error(f"check_birthdays loop error: {e}")

    @check_birthdays.before_loop
    async def before_check_birthdays(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    @commands.hybrid_group(name="birthday", description="Birthday tracking", invoke_without_command=True)
    async def birthday_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is not None:
            return
        embed = discord.Embed(
            title="🎂 Birthdays",
            description=(
                "`/birthday set <month> <day>` — set your birthday\n"
                "`/birthday remove` — clear your birthday\n"
                "`/birthday view [@user]` — check a birthday\n"
                "`/birthday upcoming` — next birthdays in this server\n"
                "`/birthday setup` — configure for this server (admin)"
            ),
            color=EMBED_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)

    @birthday_group.command(name="set", description="Set your birthday (month and day only, no year)")
    @app_commands.describe(month="Month (1-12)", day="Day of month")
    async def birthday_set(self, ctx: commands.Context, month: int, day: int):
        if not (1 <= month <= 12):
            await ctx.send("❌ Month must be between 1 and 12.", ephemeral=True)
            return
        max_day = calendar.monthrange(2024, month)[1]  # 2024 is a leap year, allows Feb 29
        if not (1 <= day <= max_day):
            await ctx.send(f"❌ {calendar.month_name[month]} only has {max_day} days.", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.birthdays.update_one(
                {"user_id": user_id},
                {"$set": {"user_id": user_id, "month": month, "day": day}},
                upsert=True
            )
        )
        date_str = f"{calendar.month_name[month]} {day}"
        embed = discord.Embed(
            title="🎂 Birthday Set",
            description=f"Your birthday is now set to **{date_str}**. Any server with birthday announcements configured will celebrate it with you!",
            color=SUCCESS_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)

    @birthday_group.command(name="remove", description="Clear your saved birthday")
    async def birthday_remove(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, lambda: self.birthdays.delete_one({"user_id": user_id}))
        if result.deleted_count:
            await ctx.send("✅ Your birthday has been removed.", ephemeral=True)
        else:
            await ctx.send("You don't have a birthday set.", ephemeral=True)

    @birthday_group.command(name="view", description="Check a user's birthday")
    @app_commands.describe(user="Whose birthday to check (defaults to you)")
    async def birthday_view(self, ctx: commands.Context, user: discord.Member = None):
        target = user or ctx.author
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(None, lambda: self.birthdays.find_one({"user_id": str(target.id)}))
        if not doc:
            who = "You haven't" if target.id == ctx.author.id else f"{target.display_name} hasn't"
            await ctx.send(f"{who} set a birthday yet.", ephemeral=True)
            return
        date_str = f"{calendar.month_name[doc['month']]} {doc['day']}"
        embed = discord.Embed(
            title=f"🎂 {target.display_name}'s Birthday",
            description=f"**{date_str}**",
            color=EMBED_COLOR
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        await ctx.send(embed=embed, ephemeral=True)

    @birthday_group.command(name="upcoming", description="See the next upcoming birthdays in this server")
    async def birthday_upcoming(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("❌ This only works inside a server.", ephemeral=True)
            return
        await ctx.defer()
        loop = asyncio.get_event_loop()
        all_bdays = await loop.run_in_executor(None, lambda: list(self.birthdays.find({})))

        now = datetime.now(timezone.utc)
        entries = []
        for doc in all_bdays:
            member = ctx.guild.get_member(int(doc["user_id"]))
            if not member:
                continue
            this_year = datetime(now.year, doc["month"], doc["day"], tzinfo=timezone.utc)
            next_date = this_year if this_year >= now.replace(hour=0, minute=0, second=0, microsecond=0) else datetime(now.year + 1, doc["month"], doc["day"], tzinfo=timezone.utc)
            entries.append((next_date, member, doc))

        if not entries:
            await ctx.send("No members in this server have set a birthday yet.")
            return

        entries.sort(key=lambda e: e[0])
        lines = []
        for next_date, member, doc in entries[:10]:
            date_str = f"{calendar.month_name[doc['month']]} {doc['day']}"
            days_away = (next_date.date() - now.date()).days
            when = "🎉 Today!" if days_away == 0 else f"in {days_away}d"
            lines.append(f"**{date_str}** — {member.mention} ({when})")

        embed = discord.Embed(
            title="🎂 Upcoming Birthdays",
            description="\n".join(lines),
            color=EMBED_COLOR
        )
        embed.set_footer(text=FOOTER_TEXT)
        await ctx.send(embed=embed)

    @birthday_group.command(name="setup", description="Configure birthday announcements for this server (admin)")
    @app_commands.describe(
        channel="Channel to post birthday announcements in",
        reward_amount="Token amount to gift on someone's birthday (optional)",
        reward_token="Token symbol for the gift (optional)",
        role="Temporary role to grant on someone's birthday (optional)",
        role_hours="How long the birthday role lasts, in hours (default 24)"
    )
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def birthday_setup(self, ctx: commands.Context, channel: discord.TextChannel,
                              reward_amount: float = None, reward_token: str = None,
                              role: discord.Role = None, role_hours: int = 24):
        if (reward_amount and not reward_token) or (reward_token and not reward_amount):
            await ctx.send("❌ Provide both `reward_amount` and `reward_token` together, or neither.", ephemeral=True)
            return
        if reward_token:
            reward_token = reward_token.upper()
            token_info = next((t for t in self.tokens if t["symbol"].upper() == reward_token), None)
            if not token_info:
                await ctx.send(f"❌ Token **{reward_token}** not found.", ephemeral=True)
                return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.config_col.update_one(
                {"guild_id": str(ctx.guild.id)},
                {"$set": {
                    "guild_id": str(ctx.guild.id),
                    "channel_id": channel.id,
                    "reward_amount": reward_amount,
                    "reward_token": reward_token,
                    "role_id": role.id if role else None,
                    "role_duration_hours": role_hours,
                    "enabled": True,
                }},
                upsert=True
            )
        )

        embed = discord.Embed(
            title="✅ Birthday System Configured",
            description=(
                f"**Channel:** {channel.mention}\n"
                f"**Reward:** {f'{reward_amount} {reward_token}' if reward_token else 'None'}\n"
                f"**Role:** {f'{role.mention} for {role_hours}h' if role else 'None'}"
            ),
            color=SUCCESS_COLOR
        )
        embed.set_footer(text="Members set their own birthday with /birthday set")
        await ctx.send(embed=embed, ephemeral=True)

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
        log.error(f"Birthday command error: {error}")
        try:
            await ctx.send(f"❌ Something went wrong: {error}", ephemeral=True)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(Birthday(bot))
