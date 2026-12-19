"""Private wallet reports. Both commands are registered as text commands only."""
import asyncio
from datetime import timedelta

import discord
from discord.ext import commands
from pymongo.errors import PyMongoError

from tools.admin_access import bot_admin
from tools.operation_receipts import explorer_url
from tools.wallet_activity import parse_filters, wallet_health, wallet_history
from tools.ratelimit import owner_cooldown

ORANGE = 0xFF994C
PAGE_SIZE = 8
LABELS = {"deposit": "Deposit", "withdrawal": "Withdrawal", "tip_sent": "Tip sent",
          "tip_received": "Tip received", "nft": "NFT purchase"}


def movement_text(row):
    value = f"{row['amount']} {row['token']}" if row["amount"] else "Amount not available"
    return f"{value} · {(row['network'] or 'Unknown network').upper()} · {row['status'].title()}"


class WalletHistoryView(discord.ui.View):
    def __init__(self, user_id, rows, filters, truncated):
        super().__init__(timeout=300)
        self.owner_id, self.rows, self.filters = user_id, rows, filters
        self.truncated, self.page = truncated, 0
        self.pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE

    async def interaction_check(self, interaction):
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Open your own wallet history.", ephemeral=True)
        return False

    def render(self):
        first = self.page * PAGE_SIZE
        visible = self.rows[first:first + PAGE_SIZE]
        period = f"{self.filters.start:%Y-%m-%d} to {self.filters.end - timedelta(days=1):%Y-%m-%d} UTC"
        embed = discord.Embed(title="DCORE · Private wallet history", description=period, color=ORANGE)
        if not visible:
            embed.description += "\nNo recorded movements match these filters."
            return embed
        self.clear_items()
        options = []
        for index, row in enumerate(visible, first):
            title = f"{LABELS[row['kind']]} · {row['date']:%d %b %H:%M} UTC"
            embed.add_field(name=title, value=movement_text(row), inline=False)
            options.append(discord.SelectOption(label=title[:100], value=str(index),
                                                description=movement_text(row)[:100]))
        embed.set_footer(text=f"Page {self.page + 1}/{self.pages} · "
                         + ("Latest 100 matches · Narrow filters for older records" if self.truncated
                            else f"{len(self.rows)} recorded movements"))
        select = discord.ui.Select(placeholder="Open a receipt", options=options, row=0)

        async def choose(interaction):
            index = int(select.values[0])
            if index < first or index >= first + len(visible):
                await interaction.response.send_message("Choose a receipt from this page.", ephemeral=True)
                return
            row = self.rows[index]
            detail = discord.Embed(title=LABELS[row["kind"]], description=movement_text(row), color=ORANGE)
            detail.add_field(name="UTC", value=f"{row['date']:%Y-%m-%d %H:%M:%S}", inline=False)
            if row["reference"]:
                detail.add_field(name="Receipt", value=f"`{row['reference']}`", inline=False)
            if row["tx"]:
                detail.add_field(name="Transaction ID", value=str(row["tx"])[:160], inline=False)
            if row.get("assets"):
                detail.add_field(name="NFT assets", value=", ".join(map(str, row["assets"]))[:200], inline=False)
            url = explorer_url(row["network"], row["tx"])
            view = discord.ui.View()
            if url:
                view.add_item(discord.ui.Button(label="Open explorer", url=url))
            await interaction.response.send_message(embed=detail, view=view if url else None,
                                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

        select.callback = choose
        self.add_item(select)
        for label, step in (("Previous", -1), ("Next", 1)):
            button = discord.ui.Button(label=label, row=1, disabled=not 0 <= self.page + step < self.pages)

            async def move(interaction, delta=step):
                self.page = min(self.pages - 1, max(0, self.page + delta))
                await interaction.response.edit_message(embed=self.render(), view=self)

            button.callback = move
            self.add_item(button)
        return embed


class WalletActivity(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @staticmethod
    async def private_reply(ctx, *, text=None, embed=None, view=None):
        if ctx.guild is None:
            await ctx.send(text, embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
            return
        try:
            await ctx.author.send(text, embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await ctx.send("I couldn't open a DM. Enable DMs or run the command in a DM with me.",
                           delete_after=12, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="wallet_history", help="Private wallet history. Filters: since= until= token= network= status= kind=.")
    @owner_cooldown(2, 15, commands.BucketType.user)
    async def wallet_history_command(self, ctx, *, filters=""):
        try:
            parsed = parse_filters(filters)
        except ValueError as exc:
            return await self.private_reply(ctx, text=str(exc))
        try:
            rows, truncated = await asyncio.to_thread(wallet_history, self.bot.db, ctx.author.id, parsed)
        except PyMongoError:
            return await self.private_reply(ctx, text="Wallet history is temporarily unavailable.")
        view = WalletHistoryView(ctx.author.id, rows, parsed, truncated)
        await self.private_reply(ctx, embed=view.render(), view=view if rows else None)

    @commands.command(name="wallet_health", help="Private report on withdrawals, deposit reviews and Discord log failures.")
    @owner_cooldown(1, 15, commands.BucketType.user)
    async def wallet_health_command(self, ctx):
        if not bot_admin(self.bot, ctx.author.id):
            return await self.private_reply(ctx, text="This report is available to configured DCORE bot administrators.")
        try:
            stats = await asyncio.to_thread(wallet_health, self.bot.db)
        except PyMongoError:
            return await self.private_reply(ctx, text="Wallet health is temporarily unavailable.")
        embed = discord.Embed(title="DCORE · Wallet health", color=ORANGE)
        embed.add_field(name="Unresolved withdrawals", value=str(stats["withdrawals"]), inline=True)
        embed.add_field(name="Deposits in review", value=str(stats["deposit_reviews"]), inline=True)
        embed.add_field(name="Discord log failures · 7 days", value=str(stats["log_failures"]), inline=True)
        for title, rows in (
            ("Latest withdrawals", stats["withdrawal_rows"]),
            ("Latest deposit reviews", (stats["deposit_rows"] + stats["ambiguous_rows"])[:5]),
            ("Latest log failures", stats["failure_rows"]),
        ):
            if rows:
                lines = [f"`{str(r.get('reference') or r.get('tx_id') or r['_id'])[:80]}` · "
                         f"{str(r.get('network', '—')).upper()[:24]} · {str(r.get('error') or r.get('status'))[:60]}"
                         for r in rows]
                embed.add_field(name=title, value="\n".join(lines), inline=False)
        embed.set_footer(text="Read only · Shows recorded cases and log failures")
        await self.private_reply(ctx, embed=embed)


async def setup(bot):
    await bot.add_cog(WalletActivity(bot))
