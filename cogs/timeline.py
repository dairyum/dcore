import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import Button, View


EVENT_META = {
    "deposit": ("📥", "Deposit"),
    "withdraw": ("📤", "Withdrawal"),
    "tip": ("💸", "Tip"),
    "tipa": ("🎁", "Anonymous tip"),
    "mine": ("⛏️", "Mining reward"),
    "airdrop": ("🎉", "Airdrop reward"),
    "faucet": ("🚰", "Faucet reward"),
    "vote": ("🗳️", "Vote reward"),
    "swap": ("🔄", "Swap"),
    "trade": ("📈", "Trade"),
    "purchase": ("🛍️", "Purchase"),
    "upgrade": ("⚙️", "Upgrade"),
    "boost": ("🚀", "Boost"),
    "nft": ("🖼️", "NFT activity"),
}

MAX_DAYS = 30
MAX_EVENTS = 250
DAYS_PER_PAGE = 5
EVENTS_PER_DAY = 5


def parse_timestamp(transaction):
    """Normalize the timestamp shapes written by the different cogs."""
    timestamp = transaction.get("timestamp")
    if isinstance(timestamp, datetime):
        return timestamp.astimezone(timezone.utc) if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)

    if timestamp:
        try:
            return datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")).astimezone(timezone.utc)
        except (TypeError, ValueError):
            pass

    epoch = transaction.get("timestamp_epoch")
    if isinstance(epoch, (int, float)):
        return datetime.fromtimestamp(epoch, timezone.utc)
    return None


def format_amount(value, token):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return ""

    formatted = f"{amount:,.6f}".rstrip("0").rstrip(".")
    return f"{formatted} {token}" if token else formatted


def format_event(transaction, occurred_at):
    event_type = str(transaction.get("type", "activity")).lower()
    icon, label = EVENT_META.get(event_type, ("•", event_type.replace("_", " ").title()))
    time_label = f"<t:{int(occurred_at.timestamp())}:t>"

    if event_type == "swap":
        sent = format_amount(transaction.get("from_amount"), transaction.get("from_token"))
        received = format_amount(transaction.get("to_amount"), transaction.get("to_token"))
        detail = f"Swapped `{sent}` for `{received}`" if sent and received else "Swap completed"
    else:
        token = transaction.get("token")
        if isinstance(token, dict):
            token = token.get("symbol", "")
        amount = format_amount(transaction.get("amount"), str(token or ""))
        detail = transaction.get("description") or (f"{label}: `{amount}`" if amount else label)

    detail = str(detail).replace("\n", " ").strip()
    return f"{icon} {time_label} {detail[:180]}"


def day_label(day, today):
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return f"{day.strftime('%A, %B')} {day.day}"


class TimelineView(View):
    def __init__(self, author_id, grouped_events):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.grouped_events = grouped_events
        self.days = sorted(grouped_events, reverse=True)
        self.page = 0
        self.total_pages = max(1, (len(self.days) + DAYS_PER_PAGE - 1) // DAYS_PER_PAGE)
        self.previous_button = Button(emoji="◀", style=discord.ButtonStyle.secondary, disabled=True)
        self.previous_button.callback = self.previous
        self.add_item(self.previous_button)
        self.page_button = Button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_button)
        self.next_button = Button(emoji="▶", style=discord.ButtonStyle.secondary, disabled=True)
        self.next_button.callback = self.next
        self.add_item(self.next_button)
        self.update_buttons()

    def update_buttons(self):
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.page_button.label = f"{self.page + 1}/{self.total_pages}"

    def get_embed(self, display_name):
        start = self.page * DAYS_PER_PAGE
        page_days = self.days[start:start + DAYS_PER_PAGE]
        today = datetime.now(timezone.utc).date()
        event_count = sum(len(events) for events in self.grouped_events.values())
        embed = discord.Embed(
            title=f"📜 {display_name}'s Activity Timeline",
            description="Your recent wallet activity, grouped by day.",
            color=0x00D4FF,
            timestamp=datetime.now(timezone.utc),
        )

        for day in page_days:
            events = self.grouped_events[day]
            lines = [format_event(transaction, occurred_at) for transaction, occurred_at in events[:EVENTS_PER_DAY]]
            if len(events) > EVENTS_PER_DAY:
                lines.append(f"*+ {len(events) - EVENTS_PER_DAY} more activities this day*")
            activity_word = "activity" if len(events) == 1 else "activities"
            embed.add_field(
                name=f"{day_label(day, today)} · {len(events)} {activity_word}",
                value="\n".join(lines),
                inline=False,
            )

        embed.set_footer(text=f"{event_count} activities in this timeline · Page {self.page + 1}/{self.total_pages}")
        return embed

    async def interaction_check(self, interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the command user can navigate this timeline.", ephemeral=True)
            return False
        return True

    async def previous(self, interaction):
        self.page = max(0, self.page - 1)
        self.update_buttons()
        await interaction.response.edit_message(embed=self.get_embed(interaction.user.display_name), view=self)

    async def next(self, interaction):
        self.page = min(self.total_pages - 1, self.page + 1)
        self.update_buttons()
        await interaction.response.edit_message(embed=self.get_embed(interaction.user.display_name), view=self)


class Timeline(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.transactions = bot.transactions_collection

    @commands.hybrid_command(name="timeline", description="View your personal activity timeline")
    @app_commands.describe(days="How many days to include (1-30, defaults to 14)")
    async def timeline(self, ctx: commands.Context, days: int = 14):
        """Show recent wallet and reward activity in a day-by-day feed."""
        if not 1 <= days <= MAX_DAYS:
            await ctx.send(f"Please choose between 1 and {MAX_DAYS} days.")
            return

        await ctx.defer()
        user_id = str(ctx.author.id)
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        loop = asyncio.get_running_loop()

        # Older transactions do not always have timestamp_epoch, so normalize
        # a bounded recent set in Python instead of excluding valid history.
        transactions = await loop.run_in_executor(
            None,
            lambda: list(self.transactions.find({"user_id": user_id}).sort("timestamp", -1).limit(MAX_EVENTS)),
        )

        grouped_events = defaultdict(list)
        for transaction in transactions:
            occurred_at = parse_timestamp(transaction)
            if not occurred_at or occurred_at < cutoff:
                continue
            grouped_events[occurred_at.date()].append((transaction, occurred_at))

        if not grouped_events:
            embed = discord.Embed(
                title="📜 Your Activity Timeline",
                description=(
                    f"No wallet activity was found in the last {days} days.\n"
                    "Mine, receive a tip, or use your wallet to start building your timeline."
                ),
                color=0x5B6B7A,
            )
            await ctx.send(embed=embed)
            return

        for events in grouped_events.values():
            events.sort(key=lambda event: event[1], reverse=True)

        view = TimelineView(ctx.author.id, grouped_events)
        await ctx.send(embed=view.get_embed(ctx.author.display_name), view=view)


async def setup(bot):
    await bot.add_cog(Timeline(bot))
