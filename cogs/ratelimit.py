import discord
from discord.ext import commands
from tools.ratelimit import rate_limiter
from datetime import datetime, timezone


class RateLimitCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(
        name="ratelimit_status",
        description="🛡️ View your rate limit and strike status"
    )
    async def ratelimit_status(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        
        embed = discord.Embed(
            title="🛡️ Rate Limit Status",
            color=discord.Color.blue(),
            timestamp=datetime.now(timezone.utc)
        )
        
        commands_list = ["mine", "faucet", "vote", "tip", "tiprain"]
        
        for cmd in commands_list:
            is_banned, ban_remaining = rate_limiter.is_banned(user_id, cmd)
            # Mining cooldown is tracked per server (see cogs/mine.py)
            cd_key = f"mine:{ctx.guild.id if ctx.guild else 'dm'}" if cmd == "mine" else cmd
            in_cooldown, cd_remaining = rate_limiter.check_cooldown(
                user_id, cd_key, rate_limiter.defaults[cmd]["cooldown"]
            )
            strikes = rate_limiter.get_strikes(user_id, cmd)
            
            if is_banned:
                mins, secs = divmod(ban_remaining, 60)
                status = f"🔴 **BANNED** ({int(mins)}m {int(secs)}s)"
            elif in_cooldown:
                mins, secs = divmod(cd_remaining, 60)
                status = f"🟡 Cooldown ({int(mins)}m {int(secs)}s)"
            else:
                status = "🟢 Ready"
            
            strike_bar = "⚠️" * strikes if strikes > 0 else "✅"
            embed.add_field(
                name=f"`{ctx.clean_prefix}{cmd}`",
                value=f"Status: {status}\nStrikes: {strike_bar}",
                inline=True
            )
        
        embed.set_footer(text="DTEMPEST Security • Anti-Spam System")
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(RateLimitCog(bot))
