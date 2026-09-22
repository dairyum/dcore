import discord
from discord.ext import commands
from discord import app_commands
import psutil
import os
import asyncio
from datetime import datetime, timezone, timedelta

class AdminStats(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def is_admin(self, user_id):
        return str(user_id) == self.bot.admin_id or str(user_id) == "1336351686167629967"

    @commands.command(name="stats_pro", description="Secret advanced monitoring command (Admin only).")
    async def stats_pro(self, ctx: commands.Context):
        """Advanced system and economy metrics."""
        if not await self.is_admin(ctx.author.id):
            await ctx.send("❌ Access Denied: Core privileges required.", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)
        loop = asyncio.get_event_loop()

        # 1. SERVER RESOURCE METRICS
        cpu_usage = psutil.cpu_percent(interval=1)
        ram = psutil.virtual_memory()
        ram_usage = ram.percent
        disk = psutil.disk_usage('/')
        
        # 2. COMMAND USAGE (Last 24h)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        usage_cursor = await loop.run_in_executor(None, lambda: list(self.bot.command_usage_collection.find({"date": today}).sort("count", -1).limit(5)))
        
        usage_text = "\n".join([f"• `/{u['command']}`: {u['count']} times" for u in usage_cursor]) or "No command data for today."

        # 3. TOKEN FLOW (Last 24h)
        flow_cursor = await loop.run_in_executor(None, lambda: list(self.bot.token_flow_collection.find({"date": today})))
        
        flow_text = ""
        for f in flow_cursor:
            net = f.get('total_in', 0) - f.get('total_out', 0)
            flow_text += f"• **{f['symbol']}**: +{f.get('total_in', 0):.4f} IN | -{f.get('total_out', 0):.4f} OUT (Net: {net:+.4f})\n"
        
        flow_text = flow_text or "No token movements registered today."

        # BUILD EMBED
        embed = discord.Embed(
            title="📊 DTEMPEST CORE ANALYTICS",
            description="```ansi\n\u001b[1;31m[SYSTEM OVERRIDE] Deep Infrastructure Monitoring Enabled\n```",
            color=0xFF0000,
            timestamp=datetime.now(timezone.utc)
        )

        embed.add_field(
            name="🖥️ Server Resources",
            value=f"```yaml\nCPU Usage: {cpu_usage}%\nRAM Usage: {ram_usage}%\nDisk Free: {disk.free // (2**30)} GB\n```",
            inline=False
        )

        embed.add_field(
            name="⌨️ Top Commands (24h)",
            value=usage_text,
            inline=True
        )

        embed.add_field(
            name="💸 Net Token Flow (24h)",
            value=flow_text,
            inline=False
        )

        embed.set_footer(text=f"DTEMPEST PRO MONITORING • v2.1", icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None)
        
        await ctx.send(embed=embed, ephemeral=True)

    # Listener to track command usage automatically
    @commands.Cog.listener()
    async def on_command_completion(self, ctx):
        if ctx.command:
            await self.bot.track_command_usage(ctx.command.name, str(ctx.author.id))

async def setup(bot):
    await bot.add_cog(AdminStats(bot))
