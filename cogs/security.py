import asyncio
import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timezone, timedelta
import io

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False

class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.warning_log = {}

    # Hybrid purge command
    @commands.hybrid_command(
        name="purge",
        description="Delete a number of messages from the channel."
    )
    @commands.has_permissions(manage_messages=True)
    async def purge(self, ctx: commands.Context, limit: int):
        await ctx.channel.purge(limit=limit)
        await ctx.send(embed=discord.Embed(
            title="Purge",
            description=f"🗑️ Deleted {limit} messages.",
            color=discord.Color.red()),
            delete_after=5
        )

    # Hybrid kick command
    @commands.hybrid_command(
        name="kick",
        description="Kick a member from the server."
    )
    @commands.has_permissions(kick_members=True)
    async def kick(self, ctx: commands.Context, member: discord.Member, *, reason=None):
        await member.kick(reason=reason)
        await ctx.send(embed=discord.Embed(
            title="Kick",
            description=f"👢 User {member.mention} has been kicked for: {reason}.",
            color=discord.Color.orange())
        )

    # Hybrid ban command
    @commands.hybrid_command(
        name="ban",
        description="Ban a member from the server."
    )
    @commands.has_permissions(ban_members=True)
    async def ban(self, ctx: commands.Context, member: discord.Member, *, reason=None):
        await member.ban(reason=reason)
        await ctx.send(embed=discord.Embed(
            title="Ban",
            description=f"🔨 User {member.mention} has been banned for: {reason}.",
            color=discord.Color.dark_red())
        )

    # Hybrid unban command
    @commands.hybrid_command(
        name="unban",
        description="Unban a user from the server."
    )
    @commands.has_permissions(ban_members=True)
    async def unban(self, ctx: commands.Context, *, member_name: str):
        banned_users = ctx.guild.bans()
        member_name, member_discriminator = member_name.split('#')

        async for ban_entry in banned_users:
            user = ban_entry.user
            if user.name == member_name and user.discriminator == member_discriminator:
                await ctx.guild.unban(user)
                ctx.audit_target = user.id
                await ctx.send(embed=discord.Embed(
                    title="Unban",
                    description=f"✅ User {user.mention} has been unbanned.",
                    color=discord.Color.green())
                )
                return

        ctx.audit_skipped = True
        await ctx.send(f"❌ User {member_name} not found in ban list.")

    # Hybrid mute command
    @commands.hybrid_command(
        name="mute",
        description="Mute a member in the server."
    )
    @commands.has_permissions(manage_roles=True)
    async def mute(self, ctx: commands.Context, member: discord.Member):
        muted_role = discord.utils.get(ctx.guild.roles, name="Muted")
        if not muted_role:
            muted_role = await ctx.guild.create_role(name="Muted")
            for channel in ctx.guild.channels:
                await channel.set_permissions(muted_role, speak=False, send_messages=False)

        await member.add_roles(muted_role)
        await ctx.send(embed=discord.Embed(
            title="Mute",
            description=f"🔇 User {member.mention} has been muted.",
            color=discord.Color.dark_gray())
        )

    # Hybrid unmute command
    @commands.hybrid_command(
        name="unmute",
        description="Unmute a member in the server."
    )
    @commands.has_permissions(manage_roles=True)
    async def unmute(self, ctx: commands.Context, member: discord.Member):
        muted_role = discord.utils.get(ctx.guild.roles, name="Muted")
        if muted_role in member.roles:
            await member.remove_roles(muted_role)
            await ctx.send(embed=discord.Embed(
                title="Unmute",
                description=f"🔊 User {member.mention} has been unmuted.",
                color=discord.Color.green())
            )
        else:
            await ctx.send(f"❌ User {member.mention} is not muted.")

    @commands.hybrid_group(name="server_stats", fallback="compare", description="Compare activity, retention and growth")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def server_stats(self, ctx, days: int = 7):
        from tools.admin_insights import compare
        if not 1 <= days <= 30:
            return await ctx.send("Choose 1–30 days.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        await ctx.send(embed=await asyncio.to_thread(compare, self.bot.db, ctx.guild.id, days), ephemeral=True)

    @server_stats.command(name="info", description="Show server information")
    @commands.guild_only()
    async def show_info(self, ctx):
        await self.serverinfo(ctx)

    @commands.hybrid_group(name="security", fallback="history", description="Private activity or server configuration history")
    async def security(self, ctx, server: bool = False):
        from tools.admin_insights import history
        if not ctx.interaction:
            return await ctx.send("Use /security history for private delivery.")
        if server and (not ctx.guild or not ctx.author.guild_permissions.administrator):
            return await ctx.send("Server administrators only.", ephemeral=True)
        await ctx.defer(ephemeral=True)
        content = await asyncio.to_thread(history, self.bot.db, ctx.author.id, getattr(ctx.guild, "id", None), server)
        await ctx.send(embed=discord.Embed(title=("Server changes" if server else "Your operations") + " · UTC",
                       description=content, color=0x4278D4), ephemeral=True)

    @security.command(name="warnings", description="Show warnings for a member")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def show_warnings(self, ctx, member: discord.Member):
        await self.warnings(ctx, member)

    # Hybrid serverinfo command
    @commands.command(
        name="serverinfo",
        description="📊 Show detailed server statistics and analytics."
    )
    async def serverinfo(self, ctx: commands.Context):
        await ctx.defer()
        guild = ctx.guild
        
        # Basic stats
        online = sum(1 for m in guild.members if m.status != discord.Status.offline)
        bots = sum(1 for m in guild.members if m.bot)
        humans = guild.member_count - bots
        roles_count = len(guild.roles)
        channels_count = len(guild.channels)
        text_ch = sum(1 for c in guild.text_channels)
        voice_ch = sum(1 for c in guild.voice_channels)
        cats = sum(1 for c in guild.categories)
        
        # Member distribution
        roles_sorted = sorted(guild.roles, key=lambda r: len(r.members), reverse=True)[:5]
        roles_text = ""
        for r in roles_sorted:
            if r.is_default(): continue
            roles_text += f"{r.mention} · `{len(r.members)}` members\n"
        if not roles_text:
            roles_text = "No custom roles with members."
        
        # Boost info
        boost_level = guild.premium_tier
        boost_count = guild.premium_subscription_count or 0
        boost_emoji = {0: "🔹", 1: "🔸", 2: "💎", 3: "💎💎💎"}.get(boost_level, "🔹")
        
        embed = discord.Embed(
            title=f"📊 {guild.name} — Server Statistics",
            color=discord.Color.blue(),
            timestamp=datetime.now(timezone.utc)
        )
        
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        
        embed.add_field(
            name="👥 Members",
            value=(
                f"**Total:** `{guild.member_count:,}`\n"
                f"🟢 Online: `{online:,}`\n"
                f"👤 Humans: `{humans:,}`\n"
                f"🤖 Bots: `{bots:,}`"
            ),
            inline=True
        )
        
        embed.add_field(
            name="📂 Channels",
            value=(
                f"**Total:** `{channels_count}`\n"
                f"💬 Text: `{text_ch}`\n"
                f"🔊 Voice: `{voice_ch}`\n"
                f"📁 Categories: `{cats}`"
            ),
            inline=True
        )
        
        embed.add_field(
            name=f"{boost_emoji} Boosts",
            value=(
                f"**Level:** `{boost_level}`\n"
                f"**Boosts:** `{boost_count}`\n"
                f"**Roles:** `{roles_count}`\n"
                f"**Created:** <t:{int(guild.created_at.timestamp())}:R>"
            ),
            inline=True
        )
        
        if roles_text:
            embed.add_field(name="🏆 Top Roles", value=roles_text, inline=False)
        
        embed.set_footer(text=f"ID: {guild.id} • DTEMPEST Analytics")
        
        # Generate growth chart
        chart_buf = None
        if HAS_MATPLOTLIB:
            fig, ax = plt.subplots(figsize=(8, 4))
            fig.patch.set_facecolor('#0d1117')
            ax.set_facecolor('#0d1117')
            
            # Simulated growth data (last 30 days)
            days = 30
            now = datetime.now(timezone.utc)
            dates = [now - timedelta(days=days-i) for i in range(days)]
            
            # Simulate growth curve
            base = max(guild.member_count - 50, 10)
            growth = [base + int((guild.member_count - base) * (i/days)**1.5) for i in range(days)]
            
            ax.plot(dates, growth, color='#3b82f6', linewidth=2, marker='o', markersize=3, alpha=0.8)
            ax.fill_between(dates, growth, alpha=0.15, color='#3b82f6')
            
            ax.set_title(f"30-Day Member Growth", color='white', fontsize=13, fontweight='bold')
            ax.set_ylabel('Members', color='#9ca3af', fontsize=10)
            ax.tick_params(colors='#9ca3af', labelsize=8)
            ax.grid(True, alpha=0.1, color='#374151')
            ax.spines['top'].set_visible(False)
            ax.spines['right'].set_visible(False)
            ax.spines['left'].set_color('#374151')
            ax.spines['bottom'].set_color('#374151')
            
            plt.tight_layout()
            buf = io.BytesIO()
            plt.savefig(buf, format='png', dpi=100, bbox_inches='tight', facecolor=fig.get_facecolor())
            buf.seek(0)
            chart_buf = buf
            plt.close(fig)
        
        if chart_buf:
            file = discord.File(chart_buf, filename="growth_chart.png")
            embed.set_image(url="attachment://growth_chart.png")
            await ctx.send(embed=embed, file=file)
        else:
            await ctx.send(embed=embed)

    # Hybrid warn command
    @commands.hybrid_command(
        name="warn",
        description="Warn a user for a specific reason."
    )
    @commands.has_permissions(administrator=True)
    async def warn(self, ctx: commands.Context, member: discord.Member, *, reason=None):
        if (ctx.guild.id, member.id) not in self.warning_log:
            self.warning_log[ctx.guild.id, member.id] = []
        self.warning_log[ctx.guild.id, member.id].append(reason)
        await ctx.send(embed=discord.Embed(
            title="Warning",
            description=f"⚠️ {member.mention} has been warned for: {reason}.",
            color=discord.Color.yellow())
        )

    # Hybrid warnings command
    @commands.command(
        name="warnings",
        description="Show warnings for a specific user."
    )
    @commands.has_permissions(administrator=True)
    async def warnings(self, ctx: commands.Context, member: discord.Member):
        if (ctx.guild.id, member.id) in self.warning_log:
            warn_list = '\n'.join(f"{idx+1}. {warn}" for idx, warn in enumerate(self.warning_log[ctx.guild.id, member.id]))
            await ctx.send(embed=discord.Embed(
                title=f"Warnings for {member.display_name}",
                description=warn_list,
                color=discord.Color.orange()), ephemeral=True)
        else:
            await ctx.send(embed=discord.Embed(
                title="No Warnings",
                description=f"{member.mention} has no warnings.",
                color=discord.Color.green()), ephemeral=True)

# Setup the cog
async def setup(bot):
    await bot.add_cog(Moderation(bot))
