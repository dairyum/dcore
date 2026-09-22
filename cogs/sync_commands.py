import discord
from discord.ext import commands
import logging
from datetime import datetime, timezone

class SyncCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def is_admin(self, user_id):
        authorized = [str(self.bot.admin_id), "1336351686167629967", "1005571216679112775"]
        return str(user_id) in authorized

    @commands.command(
        name="sync",
        description="🔄 Synchronize all slash commands with the core protocol."
    )
    async def sync(self, ctx: commands.Context, scope: str = "local"):
        """Synchronize Slash commands manually."""
        if not await self.is_admin(ctx.author.id):
            await ctx.send("❌ Access Denied: Admin privileges required.", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)
        
        embed = discord.Embed(
            title="⚡ COMMAND SYNCHRONIZATION",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_author(name="DTEMPEST Security Core")

        try:
            if scope.lower() == "global":
                # Clear local guild commands first to avoid duplicates
                for guild in self.bot.guilds:
                    self.bot.tree.clear_commands(guild=guild)
                synced = await self.bot.tree.sync()
                embed.description = f"```fix\nCLEANED: Removed all local guild commands.\nSUCCESS: {len(synced)} commands synced GLOBALLY.\n```\n*Duplicates removed. May take a few minutes to reflect.*"
            elif scope.lower() == "clean":
                # Full clean: clear global + all guild commands, then re-sync global
                self.bot.tree.clear_commands(guild=None)
                for guild in self.bot.guilds:
                    self.bot.tree.clear_commands(guild=guild)
                synced = await self.bot.tree.sync()
                embed.description = f"```fix\nFULL CLEAN: Cleared all commands everywhere.\nSUCCESS: {len(synced)} commands re-synced globally.\n```\n*All duplicates removed. Wait 1-2 minutes for Discord to update.*"
            else:
                if not ctx.guild:
                    await ctx.send("❌ Local sync only works within a server.", ephemeral=True)
                    return
                
                self.bot.tree.copy_global_to(guild=ctx.guild)
                synced = await self.bot.tree.sync(guild=ctx.guild)
                embed.description = f"```fix\nSUCCESS: {len(synced)} commands synced LOCALLY to {ctx.guild.name}.\n```\n*Changes are instant for this server node.*"

            embed.set_footer(text="DTEMPEST Protocol v2.1")
            await ctx.send(embed=embed, ephemeral=True)
            logging.info(f"Command sync ({scope}) executed by {ctx.author}")

        except Exception as e:
            embed.title = "🛑 SYNC FAILURE"
            embed.color = discord.Color.red()
            embed.description = f"```py\nError: {str(e)}\n```"
            await ctx.send(embed=embed, ephemeral=True)
            logging.error(f"Sync error: {e}")

async def setup(bot):
    await bot.add_cog(SyncCommands(bot))
