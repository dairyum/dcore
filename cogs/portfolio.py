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

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                    handlers=[logging.FileHandler('bot.log'), logging.StreamHandler()])


class PortfolioCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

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
        wallet_data = await get_user_balance(self.bot, user_id)
        user_wallet = wallet_data['raw_wallet']

        if not user_wallet:
            await ctx.send("No wallet found.")
            return

        token_data = [b for b in wallet_data['balances'] if b['usd_value'] > 0.001]
        total_usd = wallet_data['total_usd']

        if total_usd == 0:
            await ctx.send("Portfolio is empty.")
            return

        token_data.sort(key=lambda x: x['usd_value'], reverse=True)

        chart_buf = None
        if HAS_MATPLOTLIB and len(token_data) > 1:
            fig, ax = plt.subplots(figsize=(6, 6))
            fig.patch.set_facecolor('#0d1117')
            ax.set_facecolor('#0d1117')

            labels = [f"{d['symbol']}" for d in token_data[:8]]
            sizes = [d['usd_value'] for d in token_data[:8]]
            chart_colors = ['#3b82f6', '#22c55e', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#06b6d4', '#f97316']

            result = ax.pie(
                sizes, labels=labels, colors=chart_colors[:len(labels)],
                autopct='%1.1f%%', startangle=90,
                textprops={'color': 'white', 'fontsize': 10},
                pctdistance=0.8, labeldistance=1.1
            )
            autotexts = result[2] if len(result) > 2 else []
            for autotext in autotexts:
                autotext.set_fontweight('bold')

            ax.set_title('Portfolio Allocation', color='white', fontsize=14, fontweight='bold', pad=15)

            buf = io.BytesIO()
            plt.savefig(buf, format='png', dpi=100, bbox_inches='tight', facecolor=fig.get_facecolor())
            buf.seek(0)
            chart_buf = buf
            plt.close(fig)

        total_str = self.format_usd(total_usd)
        embed = discord.Embed(
            title="DTEMPEST Portfolio",
            description=f"**Total Value:** `${total_str} USD`",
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