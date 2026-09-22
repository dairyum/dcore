import discord
from discord.ext import commands
from tools.embeds import *
import asyncio

DEFAULT_PREFIX = "."

class PrefixCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.prefixes_collection = bot.db['server_prefixes'] if hasattr(bot, 'db') else None

    async def get_prefix_for_guild(self, guild_id):
        if self.prefixes_collection is None:
            return DEFAULT_PREFIX

        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None,
            lambda: self.prefixes_collection.find_one({"guild_id": str(guild_id)})
        )
        return doc.get("prefix", DEFAULT_PREFIX) if doc else DEFAULT_PREFIX

    async def set_prefix_for_guild(self, guild_id, prefix):
        if self.prefixes_collection is None:
            return False
        
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.prefixes_collection.update_one(
                {"guild_id": str(guild_id)},
                {"$set": {"prefix": prefix}},
                upsert=True
            )
        )
        if hasattr(self.bot, '_prefix_cache'):
            self.bot._prefix_cache[str(guild_id)] = prefix
        return True

    async def reset_prefix_for_guild(self, guild_id):
        if self.prefixes_collection is None:
            return
        
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.prefixes_collection.delete_one({"guild_id": str(guild_id)})
        )
        if hasattr(self.bot, '_prefix_cache'):
            self.bot._prefix_cache.pop(str(guild_id), None)

    @commands.group(name="prefix", description="Manage the bot's prefix for this server.", invoke_without_command=True)
    async def prefix_group(self, ctx):
        if ctx.invoked_subcommand is None:
            current = await self.get_prefix_for_guild(ctx.guild.id)
            embed = discord.Embed(
                title="🔧 Server Prefix Settings",
                description=f"Current prefix: **`{current}`**\nDefault prefix: **`{DEFAULT_PREFIX}`**",
                color=EMBED_COLOR
            )
            embed.add_field(
                name="Available Commands",
                value=f"`/prefix set <prefix>` - Change prefix\n`/prefix show` - View current prefix\n`/prefix reset` - Reset to default",
                inline=False
            )
            await ctx.send(embed=embed)

    @prefix_group.command(name="set", description="Set a custom prefix for this server.")
    @commands.has_permissions(manage_guild=True)
    async def set_prefix(self, ctx, *, new_prefix: str):
        if len(new_prefix) > 5:
            await ctx.send("❌ Prefix must be 5 characters or less.", ephemeral=True)
            return
        
        if " " in new_prefix:
            await ctx.send("❌ Prefix cannot contain spaces.", ephemeral=True)
            return

        success = await self.set_prefix_for_guild(ctx.guild.id, new_prefix)
        if success:
            embed = discord.Embed(
                title="✅ Prefix Updated",
                description=f"Prefix for **{ctx.guild.name}** changed to **`{new_prefix}`**",
                color=SUCCESS_COLOR
            )
            await ctx.send(embed=embed)
        else:
            await ctx.send("❌ Failed to update prefix.", ephemeral=True)

    @prefix_group.command(name="show", description="Show the current prefix for this server.")
    async def show_prefix(self, ctx):
        current = await self.get_prefix_for_guild(ctx.guild.id)
        embed = discord.Embed(
            title="📋 Current Prefix",
            description=f"Server: **{ctx.guild.name}**\nPrefix: **`{current}`**",
            color=INFO_COLOR
        )
        await ctx.send(embed=embed)

    @prefix_group.command(name="reset", description="Reset the prefix to the default.")
    @commands.has_permissions(manage_guild=True)
    async def reset_prefix(self, ctx):
        await self.reset_prefix_for_guild(ctx.guild.id)
        embed = discord.Embed(
            title="🔄 Prefix Reset",
            description=f"Prefix for **{ctx.guild.name}** reset to default: **`{DEFAULT_PREFIX}`**",
            color=WARNING_COLOR
        )
        await ctx.send(embed=embed)

async def setup(bot):
    await bot.add_cog(PrefixCog(bot))
