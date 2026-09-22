import discord
from discord.ext import commands
from discord import app_commands
import asyncio
from datetime import datetime, timezone

class GasStats(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(
        name="gas",
        description="Check current gas prices for multiple blockchain networks."
    )
    async def gas(self, ctx: commands.Context):
        """Display real-time gas metrics for integrated EVM networks."""
        await ctx.defer()
        
        networks = getattr(self.bot, 'networks', {})
        evm_chains = {
            "ethereum": {"name": "Ethereum", "emoji": "🔹"},
            "base": {"name": "Base", "emoji": "🔵"},
            "polygon": {"name": "Polygon", "emoji": "💜"},
            "bnb": {"name": "BNB Chain", "emoji": "🟡"}
        }

        embed = discord.Embed(
            title="⛽ Network Gas Monitor",
            description="Current transaction fees in **Gwei** for integrated core protocols.",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url="https://i.ibb.co/dYL5x5k/logo.png")

        loop = asyncio.get_event_loop()
        
        for key, info in evm_chains.items():
            if key in networks:
                try:
                    w3 = networks[key]["web3"]
                    # Increased timeout and handling for gas price
                    gas_price_wei = await loop.run_in_executor(None, lambda: w3.eth.gas_price)
                    gas_gwei = round(w3.from_wei(gas_price_wei, 'gwei'), 2)
                    
                    status = "🟢 Low" if gas_gwei < 30 else "🟡 Moderate" if gas_gwei < 100 else "🔴 High"
                    
                    embed.add_field(
                        name=f"{info['emoji']} {info['name']}",
                        value=f"```fix\nPrice: {gas_gwei} Gwei\nStatus: {status}\n```",
                        inline=True
                    )
                except Exception as e:
                    embed.add_field(
                        name=f"{info['emoji']} {info['name']}",
                        value="```diff\n- API Timeout\n```",
                        inline=True
                    )

        embed.set_footer(text="DTEMPEST CORE • Real-time Blockchain Intelligence", icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None)
        
        await ctx.send(embed=embed)

async def setup(bot):
    await bot.add_cog(GasStats(bot))
