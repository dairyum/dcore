# cogs/rain_schedule.py - Recurring, activity-based "rain" events
#
# /tiprain already does the hard part: it measures real chat activity in a
# channel and rewards whoever's most active. What it doesn't do is run
# itself — an admin has to sit through an interactive wizard and manually
# start it every single time, and it drains the admin's own personal
# balance for a one-off pool.
#
# /rain_schedule turns that into a recurring, unattended campaign: an admin
# configures it ONCE (channel, token, amount, how many winners, how long each
# activity window lasts, how often it repeats), and the bot runs it forever
# on that schedule — funded from the shared bot vault (same pool /mine pays
# out of) rather than a personal balance, since nobody wants to keep
# re-funding a recurring event by hand. Persisted in MongoDB so schedules
# survive a bot restart.
import asyncio
import logging
import math
import random
import string
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.mine import create_onchain_tx

log = logging.getLogger("rain_schedule")

RAIN_BLACKLIST = {"1005571216679112775", "266429934229127178"}  # same exclusion list as tiprain.py

MIN_WINDOW_MINUTES = 1
MAX_WINDOW_MINUTES = 120
MIN_INTERVAL_MINUTES = 5
MAX_INTERVAL_MINUTES = 10080  # 1 week
MAX_SCHEDULES_PER_GUILD = 10


def _new_schedule_id() -> str:
    return "rs_" + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))


def _fmt_duration(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


class RainSchedule(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.schedules = bot.rain_schedules_collection
        self.wallets = bot.wallets_collection
        # In-memory activity tally, only while a window is open:
        # schedule_id -> user_id -> message count
        self.activity = defaultdict(lambda: defaultdict(int))
        # channel_id -> set of schedule_ids currently measuring that channel
        self.open_channels = defaultdict(set)
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    @property
    def tokens(self):
        return getattr(self.bot, "tokens", [])

    def _get_token_info(self, symbol):
        return next((t for t in self.tokens if t["symbol"].upper() == symbol.upper()), None)

    def _fmt_amount(self, amount, token_info):
        precision = token_info.get("precision", 4) if token_info else 4
        if amount == int(amount):
            return str(int(amount))
        return f"{amount:.{precision}f}".rstrip("0").rstrip(".")

    # ------------------------------------------------------------------
    # Message tracking — only counts while a channel has an open window
    # ------------------------------------------------------------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        channel_id = str(message.channel.id)
        schedule_ids = self.open_channels.get(channel_id)
        if not schedule_ids:
            return
        user_id = str(message.author.id)
        if user_id in RAIN_BLACKLIST:
            return
        for sid in schedule_ids:
            self.activity[sid][user_id] += 1

    # ------------------------------------------------------------------
    # Scheduler loop
    # ------------------------------------------------------------------
    @tasks.loop(seconds=60)
    async def tick(self):
        if not self.bot.is_ready():
            return
        loop = asyncio.get_event_loop()
        now = datetime.now(timezone.utc)

        # Open due windows
        due = await loop.run_in_executor(
            None,
            lambda: list(self.schedules.find({
                "active": True,
                "current_window_end": None,
                "paused": {"$ne": True},
                "next_run": {"$lte": now.isoformat()},
            })),
        )
        for sched in due:
            await self._open_window(sched)

        # Send reminders for open windows that are approaching their close
        # and haven't been reminded yet this round.
        reminder_due = await loop.run_in_executor(
            None,
            lambda: list(self.schedules.find({
                "active": True,
                "reminder_enabled": True,
                "reminder_sent": {"$ne": True},
                "current_window_end": {"$ne": None},
            })),
        )
        for sched in reminder_due:
            window_end = datetime.fromisoformat(sched["current_window_end"])
            minutes_before = sched.get("reminder_minutes_before") or 0
            if minutes_before and now >= window_end - timedelta(minutes=minutes_before):
                await self._send_reminder(sched, window_end, now)

        # Close finished windows
        finished = await loop.run_in_executor(
            None,
            lambda: list(self.schedules.find({
                "active": True,
                "current_window_end": {"$ne": None, "$lte": now.isoformat()},
            })),
        )
        for sched in finished:
            await self._close_window(sched)

    @tick.before_loop
    async def _before_tick(self):
        await self.bot.wait_until_ready()

    async def _send_reminder(self, sched, window_end, now):
        loop = asyncio.get_event_loop()
        sid = sched["_id"]

        await loop.run_in_executor(
            None, lambda: self.schedules.update_one({"_id": sid}, {"$set": {"reminder_sent": True}})
        )

        channel = self.bot.get_channel(int(sched["channel_id"]))
        if not channel:
            return

        remaining = max(0, int((window_end - now).total_seconds() // 60))
        token_info = self._get_token_info(sched["token_symbol"])
        role_id = sched.get("notify_role_id")
        ping = f"<@&{role_id}> " if role_id else None
        try:
            await channel.send(
                content=ping,
                embed=discord.Embed(
                    description=(
                        f"⏳ **{remaining}m left** in this Activity Rain — chat now to make the top "
                        f"{sched['winners_count']} for **{self._fmt_amount(sched['amount_per_event'], token_info)} "
                        f"{sched['token_symbol']}**!"
                    ),
                    color=discord.Color.gold(),
                ),
                allowed_mentions=discord.AllowedMentions(roles=True) if role_id else discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            log.warning(f"Rain schedule {sid}: missing permission to send reminder in channel {sched['channel_id']}")

    async def _open_window(self, sched):
        loop = asyncio.get_event_loop()
        sid = sched["_id"]
        channel = self.bot.get_channel(int(sched["channel_id"]))
        window_end = datetime.now(timezone.utc) + timedelta(minutes=sched["window_minutes"])

        wallet = await asyncio.to_thread(self.wallets.find_one, {"user_id": "bot"})
        budget = (wallet or {}).get(sched["token_symbol"], 0)
        if budget < sched["amount_per_event"]:
            retry_at = datetime.now(timezone.utc) + timedelta(minutes=5)
            await asyncio.to_thread(self.schedules.update_one,
                {"_id": sid, "active": True, "paused": {"$ne": True}, "current_window_end": None},
                {"$set": {"next_run": retry_at.isoformat(), "budget_warning": True}})
            if channel and not sched.get("budget_warning"):
                try:
                    await channel.send(f"⚠️ Rain `{sid}` is waiting for vault funding: "
                                       f"{budget} / {sched['amount_per_event']} {sched['token_symbol']}. Retrying in 5 minutes.")
                except discord.HTTPException:
                    pass
            return
        claimed = await asyncio.to_thread(self.schedules.update_one,
            {"_id": sid, "active": True, "paused": {"$ne": True}, "current_window_end": None,
             "next_run": sched["next_run"]},
            {"$set": {"current_window_end": window_end.isoformat(), "reminder_sent": False, "budget_warning": False}})
        if not claimed.modified_count:
            return
        self.activity[sid] = defaultdict(int)
        self.open_channels[sched["channel_id"]].add(sid)

        if channel:
            token_info = self._get_token_info(sched["token_symbol"])
            emoji = token_info.get("emoji", "🌧️") if token_info else "🌧️"
            role_id = sched.get("notify_role_id")
            ping = f"<@&{role_id}> " if role_id else None
            try:
                await channel.send(
                    content=ping,
                    embed=discord.Embed(
                        title="🌧️ Activity Rain Started!",
                        description=(
                            f"Chat in the next **{_fmt_duration(sched['window_minutes'])}** to win a share of "
                            f"**{self._fmt_amount(sched['amount_per_event'], token_info)} {sched['token_symbol']}** {emoji}\n\n"
                            f"Top **{sched['winners_count']}** most active chatter(s) split the pool evenly."
                        ),
                        color=discord.Color.blurple(),
                        timestamp=datetime.now(timezone.utc),
                    ).set_footer(text=f"Schedule {sid}"),
                    allowed_mentions=discord.AllowedMentions(roles=True) if role_id else discord.AllowedMentions.none(),
                )
            except discord.Forbidden:
                log.warning(f"Rain schedule {sid}: missing permission to post in channel {sched['channel_id']}")

    async def _close_window(self, sched):
        loop = asyncio.get_event_loop()
        sid = sched["_id"]
        channel = self.bot.get_channel(int(sched["channel_id"]))
        token = sched["token_symbol"]
        amount = sched["amount_per_event"]
        winners_count = sched["winners_count"]
        token_info = self._get_token_info(token)

        counts = self.activity.pop(sid, {})
        self.open_channels[sched["channel_id"]].discard(sid)

        now = datetime.now(timezone.utc)
        next_run = now + timedelta(minutes=sched["interval_minutes"])
        update_fields = {
            "current_window_end": None,
            "next_run": next_run.isoformat(),
            "last_run": now.isoformat(),
        }

        if not token_info:
            update_fields["active"] = False
            await loop.run_in_executor(None, lambda: self.schedules.update_one({"_id": sid}, {"$set": update_fields}))
            if channel:
                try:
                    await channel.send(f"⚠️ Rain schedule `{sid}` disabled — token **{token}** is no longer supported.")
                except discord.Forbidden:
                    pass
            log.info(f"Rain schedule {sid} disabled: token {token} no longer supported")
            return

        participants = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        winners = [uid for uid, _ in participants[:winners_count]]

        if not winners:
            await loop.run_in_executor(
                None, lambda: self.schedules.update_one({"_id": sid}, {"$set": update_fields, "$inc": {"total_events_run": 1}})
            )
            if channel:
                try:
                    await channel.send(f"🌥️ Activity Rain ended — nobody chatted this round. Pool stays in the vault for next time.")
                except discord.Forbidden:
                    pass
            log.info(f"Rain schedule {sid}: no participants this window")
            return

        # Atomic vault deduction — funds this whole event, not any admin's balance.
        deducted = await loop.run_in_executor(
            None,
            lambda: self.wallets.find_one_and_update(
                {"user_id": "bot", token: {"$gte": amount}},
                {"$inc": {token: -amount}},
            ),
        )
        if not deducted:
            if channel:
                try:
                    await channel.send(f"🚫 Rain schedule `{sid}` skipped this round — vault is out of **{token}**.")
                except discord.Forbidden:
                    pass
            log.warning(f"Rain schedule {sid}: vault insufficient {token} for {amount}")
            await loop.run_in_executor(None, lambda: self.schedules.update_one({"_id": sid}, {"$set": update_fields}))
            return

        precision = token_info.get("precision", 4)
        amount_per_winner = round(amount / len(winners), precision)
        distributed = round(amount_per_winner * len(winners), precision)
        leftover = round(amount - distributed, precision)  # rounding remainder stays in vault

        bulk_updates = []
        loop2 = asyncio.get_event_loop()
        for uid in winners:
            await loop2.run_in_executor(
                None, lambda uid=uid: self.wallets.update_one({"user_id": uid}, {"$inc": {token: amount_per_winner}}, upsert=True)
            )
            try:
                await create_onchain_tx(
                    loop2, self.bot.transactions_collection,
                    tx_type="rain_schedule", from_addr="RAIN_SCHEDULE_VAULT", to_addr=uid,
                    token_symbol=token, amount=amount_per_winner, precision=precision,
                    description=f"Scheduled activity rain payout ({sid})",
                    guild_id=int(sched["guild_id"]) if sched.get("guild_id") else None,
                    channel_id=int(sched["channel_id"]),
                    extra={"message_count": counts.get(uid, 0)},
                )
            except Exception as e:
                log.error(f"Rain schedule {sid}: on-chain log failed for {uid}: {e}")

        if leftover:
            await loop2.run_in_executor(None, lambda: self.wallets.update_one({"user_id": "bot"}, {"$inc": {token: leftover}}))

        await loop.run_in_executor(
            None,
            lambda: self.schedules.update_one(
                {"_id": sid},
                {"$set": update_fields, "$inc": {"total_events_run": 1}},
            ),
        )

        if channel:
            mentions = " ".join(f"<@{uid}>" for uid in winners)
            emoji = token_info.get("emoji", "🌧️")
            try:
                await channel.send(embed=discord.Embed(
                    title="🌧️ Activity Rain Complete!",
                    description=(
                        f"{mentions}\n\n"
                        f"Each won **{self._fmt_amount(amount_per_winner, token_info)} {token}** {emoji} "
                        f"for being most active this round."
                    ),
                    color=discord.Color.green(),
                    timestamp=datetime.now(timezone.utc),
                ).set_footer(text=f"Next round in {_fmt_duration(sched['interval_minutes'])} • Schedule {sid}"))
            except discord.Forbidden:
                pass

        log.info(f"Rain schedule {sid} paid {len(winners)} winner(s): {amount_per_winner} {token} each")

    # ------------------------------------------------------------------
    # Commands — prefix-only group (admin config, doesn't need a slash
    # command slot; Discord caps at 100 global slash commands)
    # ------------------------------------------------------------------
    @commands.group(name="rain_schedule", description="Manage recurring activity-based rain events (Admin only)", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def rain_schedule_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🌧️ Rain Schedules",
                description=(
                    "`/rain_schedule create <channel> <token> <amount> <winners> <window_minutes> <interval_minutes>`\n"
                    "`/rain_schedule list` — view this server's schedules\n"
                    "`rain_schedule calendar` — upcoming rounds and vault funding\n"
                    "`rain_schedule pause <id>` · `rain_schedule resume <id>`\n"
                    "`rain_schedule edit <id> [amount] [winners] [window] [interval]`\n"
                    "`/rain_schedule cancel <id>` — stop one"
                ),
                color=discord.Color.blurple(),
            )
            await ctx.send(embed=embed, ephemeral=True)

    @rain_schedule_group.command(name="create", description="Create a recurring activity rain in a channel")
    @app_commands.describe(
        channel="Channel where the rain will run",
        token="Token symbol to distribute",
        amount_per_event="Total pool distributed each time the window closes",
        winners="How many top chatters split the pool each round (1-10)",
        window_minutes="How long each activity window lasts (1-120)",
        interval_minutes="How often a new window starts, from the end of the last one (5-10080)",
        notify_role="Optional role to ping when each round starts",
        reminder_minutes_before="Optional: send a reminder this many minutes before the round ends",
    )
    @commands.has_permissions(administrator=True)
    async def create(self, ctx: commands.Context, channel: discord.TextChannel, token: str,
                      amount_per_event: float, winners: app_commands.Range[int, 1, 10],
                      window_minutes: app_commands.Range[int, MIN_WINDOW_MINUTES, MAX_WINDOW_MINUTES],
                      interval_minutes: app_commands.Range[int, MIN_INTERVAL_MINUTES, MAX_INTERVAL_MINUTES],
                      notify_role: discord.Role = None, reminder_minutes_before: app_commands.Range[int, 1, MAX_WINDOW_MINUTES] = None):
        token = token.upper()
        token_info = self._get_token_info(token)
        if not token_info:
            available = ", ".join(t["symbol"] for t in self.tokens)
            await ctx.send(f"❌ Token not found. Available: {available}", ephemeral=True)
            return

        if not math.isfinite(amount_per_event) or amount_per_event <= 0:
            await ctx.send("❌ Amount must be positive.", ephemeral=True)
            return
        if (not 1 <= winners <= 10 or not MIN_WINDOW_MINUTES <= window_minutes <= MAX_WINDOW_MINUTES
                or not MIN_INTERVAL_MINUTES <= interval_minutes <= MAX_INTERVAL_MINUTES):
            await ctx.send("Use 1–10 winners, a 1–120 minute window and a 5–10080 minute interval.", ephemeral=True)
            return

        if interval_minutes < window_minutes:
            await ctx.send("❌ The interval must be at least as long as the activity window.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        existing_count = await loop.run_in_executor(
            None, lambda: self.schedules.count_documents({"guild_id": str(ctx.guild.id), "active": True})
        )
        if existing_count >= MAX_SCHEDULES_PER_GUILD:
            await ctx.send(
                f"❌ This server already has {MAX_SCHEDULES_PER_GUILD} active rain schedules (the max). Cancel one first.",
                ephemeral=True,
            )
            return

        reminder_enabled = reminder_minutes_before is not None
        if reminder_enabled and reminder_minutes_before >= window_minutes:
            await ctx.send("❌ reminder_minutes_before must be less than window_minutes.", ephemeral=True)
            return

        sid = _new_schedule_id()
        now = datetime.now(timezone.utc)
        doc = {
            "_id": sid,
            "guild_id": str(ctx.guild.id),
            "channel_id": str(channel.id),
            "created_by": str(ctx.author.id),
            "token_symbol": token,
            "amount_per_event": amount_per_event,
            "winners_count": winners,
            "window_minutes": window_minutes,
            "interval_minutes": interval_minutes,
            "notify_role_id": str(notify_role.id) if notify_role else None,
            "reminder_enabled": reminder_enabled,
            "reminder_minutes_before": reminder_minutes_before,
            "reminder_sent": False,
            "active": True,
            "next_run": now.isoformat(),  # first window opens on the next tick
            "current_window_end": None,
            "last_run": None,
            "total_events_run": 0,
            "created_at": now.isoformat(),
            "source": "discord",
        }
        await loop.run_in_executor(None, lambda: self.schedules.insert_one(doc))

        extra_lines = []
        if notify_role:
            extra_lines.append(f"**Notify role:** {notify_role.mention}")
        if reminder_enabled:
            extra_lines.append(f"**Reminder:** {reminder_minutes_before}m before each round ends")

        embed = discord.Embed(
            title="✅ Rain Schedule Created",
            description=(
                f"**ID:** `{sid}`\n"
                f"**Channel:** {channel.mention}\n"
                f"**Pool per round:** {self._fmt_amount(amount_per_event, token_info)} {token}\n"
                f"**Winners per round:** top {winners}\n"
                f"**Activity window:** {_fmt_duration(window_minutes)}\n"
                f"**Repeats every:** {_fmt_duration(interval_minutes)}\n"
                + ("".join(f"\n{line}" for line in extra_lines)) +
                f"\n\nFirst round starts on the next check (≤30s)."
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed, ephemeral=True)
        log.info(f"Rain schedule {sid} created by {ctx.author.id} in guild {ctx.guild.id}")

    @rain_schedule_group.command(name="list", description="List this server's rain schedules")
    @commands.has_permissions(administrator=True)
    async def list_schedules(self, ctx: commands.Context):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None, lambda: list(self.schedules.find({"guild_id": str(ctx.guild.id)}))
        )

        if not docs:
            await ctx.send("No rain schedules configured for this server.", ephemeral=True)
            return

        lines = []
        for d in docs:
            status = "⏸️ paused" if d.get("active") and d.get("paused") else ("🟢 active" if d.get("active") else "⏹️ cancelled")
            channel = self.bot.get_channel(int(d["channel_id"]))
            chan_txt = channel.mention if channel else f"#{d['channel_id']}"
            lines.append(
                f"`{d['_id']}` — {status} — {chan_txt} — "
                f"{self._fmt_amount(d['amount_per_event'], self._get_token_info(d['token_symbol']))} {d['token_symbol']} "
                f"to top {d['winners_count']}, every {_fmt_duration(d['interval_minutes'])} "
                f"({_fmt_duration(d['window_minutes'])} window) — {d.get('total_events_run', 0)} run(s) so far"
            )

        embed = discord.Embed(title="🌧️ Rain Schedules", description="\n".join(lines), color=discord.Color.blurple())
        await ctx.send(embed=embed, ephemeral=True)

    @rain_schedule_group.command(name="pause", description="Pause future rounds; let the current round finish")
    @commands.has_permissions(administrator=True)
    async def pause(self, ctx, schedule_id: str):
        result = await asyncio.to_thread(self.schedules.update_one,
            {"_id": schedule_id, "guild_id": str(ctx.guild.id), "active": True},
            {"$set": {"paused": True}})
        await ctx.send("Future rounds paused. Any open round will finish normally." if result.matched_count
                       else "No active schedule with that ID in this server.")

    @rain_schedule_group.command(name="resume", description="Resume a paused schedule")
    @commands.has_permissions(administrator=True)
    async def resume(self, ctx, schedule_id: str):
        result = await asyncio.to_thread(self.schedules.update_one,
            {"_id": schedule_id, "guild_id": str(ctx.guild.id), "active": True, "paused": True},
            {"$set": {"paused": False, "next_run": datetime.now(timezone.utc).isoformat()}})
        await ctx.send("Schedule resumed. The next round starts when the current round is finished and the scheduler checks it."
                       if result.modified_count else "No paused schedule with that ID in this server.")

    @rain_schedule_group.command(name="edit", description="Change the prize, winners or timing between rounds")
    @commands.has_permissions(administrator=True)
    async def edit(self, ctx, schedule_id: str, amount: float = None, winners: int = None,
                   window_minutes: int = None, interval_minutes: int = None):
        query = {"_id": schedule_id, "guild_id": str(ctx.guild.id), "active": True, "current_window_end": None}
        row = await asyncio.to_thread(self.schedules.find_one, query)
        if not row:
            await ctx.send("Choose an active schedule between rounds. Pause it first if needed.")
            return
        updates = {"amount_per_event": amount, "winners_count": winners,
                   "window_minutes": window_minutes, "interval_minutes": interval_minutes}
        updates = {key: value for key, value in updates.items() if value is not None}
        if not updates:
            await ctx.send("Specify at least one change.")
            return
        after = {**row, **updates}
        if (not math.isfinite(after["amount_per_event"]) or after["amount_per_event"] <= 0
                or not 1 <= after["winners_count"] <= 10
                or not MIN_WINDOW_MINUTES <= after["window_minutes"] <= MAX_WINDOW_MINUTES
                or not MIN_INTERVAL_MINUTES <= after["interval_minutes"] <= MAX_INTERVAL_MINUTES
                or after["interval_minutes"] < after["window_minutes"]):
            await ctx.send("Use a positive prize, 1–10 winners, a 1–120 minute window and a 5–10080 minute interval at least as long as the window.")
            return
        if after.get("reminder_enabled") and after.get("reminder_minutes_before", 0) >= after["window_minutes"]:
            await ctx.send("The window must be longer than the configured reminder lead time.")
            return
        # Compare the editable fields as well as the round state.
        query.update({key: row[key] for key in updates})
        result = await asyncio.to_thread(self.schedules.update_one, query, {"$set": updates})
        await ctx.send("Schedule updated." if result.matched_count else "The schedule changed. Open the calendar and try again.")

    @rain_schedule_group.command(name="calendar", description="See upcoming rounds and the shared vault budget")
    @commands.has_permissions(administrator=True)
    async def calendar(self, ctx):
        rows = await asyncio.to_thread(lambda: list(self.schedules.find(
            {"guild_id": str(ctx.guild.id), "active": True}).sort("next_run", 1).limit(10)))
        vault = await asyncio.to_thread(self.wallets.find_one, {"user_id": "bot"}) or {}
        embed = discord.Embed(title="Activity rain calendar",
                              description="Funded from the shared bot vault. Balances can change before payout.",
                              color=discord.Color.blurple())
        for row in rows:
            token = row["token_symbol"]
            balance = vault.get(token, 0)
            when = row.get("current_window_end") or row["next_run"]
            at = int(datetime.fromisoformat(when).timestamp())
            label = "Current round closes" if row.get("current_window_end") else "Next round opens"
            state = "Paused" if row.get("paused") else "Scheduled"
            next_event = f"{label}: <t:{at}:F>" if row.get("current_window_end") or not row.get("paused") else "Next round waits for resume."
            rounds = int(balance // row["amount_per_event"]) if row["amount_per_event"] > 0 else 0
            embed.add_field(name=row["_id"], value=f"<#{row['channel_id']}> · {state}\n"
                f"{next_event}\nPrize: {row['amount_per_event']} {token}\n"
                f"Shared vault: {balance} {token} · About {rounds} rounds at this prize"
                + ("\n⚠️ Insufficient vault funding." if rounds == 0 else ""), inline=False)
        if not rows:
            embed.description = "No active rain schedules in this server."
        await ctx.send(embed=embed, ephemeral=True)

    @rain_schedule_group.command(name="cancel", description="Cancel a rain schedule")
    @app_commands.describe(schedule_id="The schedule ID shown in /rain_schedule list")
    @commands.has_permissions(administrator=True)
    async def cancel(self, ctx: commands.Context, schedule_id: str):
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None, lambda: self.schedules.find_one({"_id": schedule_id, "guild_id": str(ctx.guild.id)})
        )
        if not doc:
            await ctx.send("❌ Schedule not found in this server.", ephemeral=True)
            return

        await loop.run_in_executor(
            None, lambda: self.schedules.update_one({"_id": schedule_id}, {"$set": {"active": False, "cancelled": True}})
        )
        self.open_channels[doc["channel_id"]].discard(schedule_id)
        self.activity.pop(schedule_id, None)

        await ctx.send(f"✅ Rain schedule `{schedule_id}` cancelled.", ephemeral=True)
        log.info(f"Rain schedule {schedule_id} cancelled by {ctx.author.id}")


async def setup(bot):
    await bot.add_cog(RainSchedule(bot))
