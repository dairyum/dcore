import discord
from discord.ext import commands
from discord.ui import Button, View
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.embeds import *
from tools.balance_helper import get_user_balance, ensure_wallet
from datetime import datetime, timezone
import logging
import io
import asyncio
from functools import lru_cache
from time import monotonic
from tools.runtime_metrics import runtime_metrics
from tools.provider_access import interactive_reads


def portfolio_allocation(balances):
    priced = sorted((row for row in balances if row['amount'] > 0 and row.get('price', 0) > 0),
                    key=lambda row: row['usd_value'], reverse=True)
    unpriced = [row for row in balances if row['amount'] > 0 and not row.get('price', 0) > 0]
    labels = [row['symbol'] for row in priced[:8]]
    values = [row['usd_value'] for row in priced[:8]]
    if len(priced) > 8:
        labels.append('Others')
        values.append(sum(row['usd_value'] for row in priced[8:]))
    return priced, unpriced, labels, values

try:
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()])


@lru_cache(maxsize=32)
def render_allocation(labels, sizes):
    fig = Figure(figsize=(6, 6), facecolor='#0d1117')
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set_facecolor('#0d1117')
    chart_colors = ['#3b82f6', '#22c55e', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#06b6d4', '#f97316', '#64748b']
    _, _, percentages = ax.pie(
        sizes, labels=labels, colors=chart_colors[:len(labels)], autopct='%1.1f%%', startangle=90,
        textprops={'color': 'white', 'fontsize': 10}, pctdistance=0.8, labeldistance=1.1)
    for text in percentages:
        text.set_fontweight('bold')
    ax.set_title('Portfolio Allocation', color='white', fontsize=14, fontweight='bold', pad=15)
    with io.BytesIO() as output:
        fig.savefig(output, format='png', dpi=100, bbox_inches='tight', facecolor=fig.get_facecolor())
        return output.getvalue()


class PortfolioCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.chart_lock = asyncio.Lock()
        self.chart_jobs = {}

    async def chart(self, labels, sizes):
        key = (tuple(labels), tuple(sizes))
        job = self.chart_jobs.get(key)
        if job is None:
            if len(self.chart_jobs) >= 4:
                runtime_metrics.observe("portfolio.render", failed=True)
                return None
            job = asyncio.create_task(self._chart_job(key))
            self.chart_jobs[key] = job
        return await asyncio.shield(job)

    async def _chart_job(self, key):
        queued = monotonic()
        runtime_metrics.depth("portfolio.render", len(self.chart_jobs))
        try:
            async with self.chart_lock:
                runtime_metrics.observe("portfolio.queue_wait", monotonic() - queued)
                started = monotonic()
                image = await asyncio.to_thread(render_allocation, *key)
                runtime_metrics.observe("portfolio.render", monotonic() - started)
                return image
        except Exception:
            runtime_metrics.observe("portfolio.render", monotonic() - queued, failed=True)
            logging.getLogger(__name__).exception("Portfolio chart could not be rendered")
            return None
        finally:
            self.chart_jobs.pop(key, None)
            runtime_metrics.depth("portfolio.render", len(self.chart_jobs))

    def format_balance(self, amount, precision):
        if amount == 0:
            return "0.0"
        display_precision = min(precision, 6)
        formatted = f"{amount:.{display_precision}f}"
        if '.' in formatted:
            formatted = formatted.rstrip('0').rstrip('.')
        if formatted == "": formatted = "0.0"
        elif '.' not in formatted: formatted += ".0"
        return formatted

    def format_usd(self, value):
        if value == 0: return "0.00"
        elif value < 0.01: return f"{value:.6f}"
        elif value < 1: return f"{value:.4f}"
        else: return f"{value:.2f}"

    @commands.hybrid_command(name="portfolio", description="Visual asset distribution.", aliases=["pf", "port"])
    async def portfolio(self, ctx: commands.Context):
        await ctx.defer()
        user_id = str(ctx.author.id)

        await ensure_wallet(self.bot, user_id)
        with interactive_reads():
            wallet_data = await get_user_balance(self.bot, user_id)
        user_wallet = wallet_data['raw_wallet']

        if not user_wallet:
            await ctx.send("No wallet found.")
            return

        token_data, unpriced, chart_labels, chart_values = portfolio_allocation(wallet_data['balances'])
        total_usd = wallet_data['total_usd']

        if not token_data and not unpriced:
            await ctx.send("Portfolio is empty.")
            return

        token_data.sort(key=lambda x: x['usd_value'], reverse=True)

        chart_buf = None
        if HAS_MATPLOTLIB and len(token_data) > 1:
            image = await self.chart(chart_labels, chart_values)
            if image:
                chart_buf = io.BytesIO(image)

        total_str = self.format_usd(total_usd)
        embed = discord.Embed(
            title="DCORE · Portfolio",
            description=f"**Priced assets:** `${total_str} USD`\nAssets without a quote are excluded from the valuation and chart.",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        )

        bar = ""
        colors_bar = ["🟦", "🟩", "🟨", "🟧", "🟥"]
        for i, data in enumerate(token_data[:5]):
            pct = data['usd_value'] / total_usd
            segments = max(1, int(pct * 15))
            bar += colors_bar[i % len(colors_bar)] * segments
            pct_str = f"{pct*100:.1f}%"
            usd_str = self.format_usd(data['usd_value'])
            bal_str = self.format_balance(data['amount'], data['precision'])
            embed.add_field(
                name=f"{data['emoji']} {data['symbol']}",
                value=f"`{pct_str}` · `${usd_str}`\n`{bal_str}`",
                inline=True
            )

        embed.add_field(name="Allocation", value=f"```\n{bar.ljust(15, '⬛')}\n```", inline=False)
        if unpriced:
            # Keep every asset visible without exceeding Discord's embed limits.
            pages = [unpriced[i:i + 10] for i in range(0, min(40, len(unpriced)), 10)]
            for group in pages:
                embed.add_field(name='Assets without a quote', value='\n'.join(
                    f"{row['symbol']}: {self.format_balance(row['amount'], row['precision'])}" for row in group)[:1024], inline=False)
            if len(unpriced) > 40:
                embed.set_footer(text=f'{len(unpriced) - 40} more unpriced assets are available in /balance.')

        view = View(timeout=120)
        convert_btn = Button(label="Alcor Swap", style=discord.ButtonStyle.link, url="https://alcor.exchange/v/wax/swap")
        view.add_item(convert_btn)

        if chart_buf:
            file = discord.File(chart_buf, filename="portfolio_chart.png")
            embed.set_image(url="attachment://portfolio_chart.png")
            await ctx.send(embed=embed, view=view, file=file)
        else:
            await ctx.send(embed=embed, view=view)


async def setup(bot):
    await bot.add_cog(PortfolioCog(bot))
