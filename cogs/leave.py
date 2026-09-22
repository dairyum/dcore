import discord
from discord.ext import commands

class LeaveServer(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(
        name="leave_server",
        description="Make the bot leave a server by its name or ID."
    )
    async def leave_server(self, ctx: commands.Context, *, server_name_or_id: str):
        ADMIN_ID = 1336351686167629967
        if ctx.author.id != ADMIN_ID:
            return  # silent — don't reveal this command exists to non-owners
        # Search for the server by its name or ID
        guild = discord.utils.find(lambda g: g.name == server_name_or_id or str(g.id) == server_name_or_id, self.bot.guilds)

        if guild:
            # Leave the server
            await guild.leave()
            await ctx.send(f"Successfully left the server: **{guild.name}**.")
        else:
            await ctx.send(f"Could not find the server: **{server_name_or_id}**.")

# Setup the cog
async def setup(bot):
    await bot.add_cog(LeaveServer(bot))
