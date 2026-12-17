import asyncio
import os
import re
import secrets
from datetime import timedelta
from typing import Literal

import discord
from discord.ext import commands, tasks

from tools.help_branding import DASHBOARD_URL
from tools.social.security import token_digest, utcnow


class Social(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.live_poll.start()

    def cog_unload(self):
        self.live_poll.cancel()

    @commands.hybrid_group(name='social', description='Link social accounts, OBS alerts and stream announcements', invoke_without_command=True)
    async def social(self, ctx):
        await ctx.send('Use `/social link`, `/social overlay`, `/social live` or `/social live_off`.', ephemeral=True)

    @social.command(name='link', description='Verify your Farcaster or Kick identity with a single-use code')
    async def link(self, ctx, platform: Literal['farcaster', 'kick'], identity: str):
        if not re.fullmatch(r'[1-9][0-9]{0,19}', identity):
            await ctx.send('Enter your numeric Farcaster FID or Kick user ID. In Kick, type !id to find it.', ephemeral=True)
            return
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {'user_id': str(ctx.author.id)})
        if not wallet:
            await ctx.send('Create your wallet with /register first.', ephemeral=True)
            return
        code = secrets.token_hex(12).upper()
        await asyncio.to_thread(self.bot.db['social_link_codes'].insert_one, {
            '_id': token_digest(code), 'platform': platform, 'external_id': identity,
            'user_id': str(ctx.author.id), 'used': False, 'expires_at': utcnow() + timedelta(minutes=15)})
        handle = os.getenv('FARCASTER_BOT_USERNAME', 'dcore')
        instruction = f'@{handle} link {code}' if platform == 'farcaster' else f'!link {code}'
        text = f'Post this from your **{platform}** account within 15 minutes:\n```\n{instruction}\n```\nThis code only works for ID `{identity}`.'
        if ctx.interaction:
            await ctx.send(text, ephemeral=True)
        else:
            try:
                await ctx.author.send(text)
                await ctx.send('Your account-linking code was sent privately.')
            except discord.Forbidden:
                await ctx.send('Open your DMs or use /social link to receive a private code.')

    @social.command(name='overlay', description='Create or revoke your private OBS browser source')
    async def overlay(self, ctx, action: Literal['create', 'revoke'] = 'create'):
        uid = str(ctx.author.id)
        if action == 'revoke':
            await asyncio.to_thread(self.bot.db['overlay_tokens'].delete_one, {'_id': uid})
            await ctx.send('Your OBS browser source has been revoked.', ephemeral=True)
            return
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {'user_id': uid})
        if not wallet or not wallet.get('twitch_id'):
            await ctx.send('Link your Twitch account with /twitch first.', ephemeral=True)
            return
        secret = secrets.token_urlsafe(32)
        await asyncio.to_thread(self.bot.db['overlay_tokens'].update_one, {'_id': uid},
                                {'$set': {'digest': token_digest(secret), 'created_at': utcnow()}}, upsert=True)
        url = f'{DASHBOARD_URL.rstrip("/")}/overlay/tips#{secret}'
        embed = discord.Embed(title='DCORE · OBS tip alerts', color=0x9146FF,
            description=f'Add a **Browser Source** in OBS (960 × 320). Paste this private URL:\n{url}\n\nNew confirmed Twitch tips will animate on a transparent background. Creating a new URL revokes the previous one.')
        if ctx.interaction:
            await ctx.send(embed=embed, ephemeral=True)
        else:
            try:
                await ctx.author.send(embed=embed)
                await ctx.send('Your private OBS URL was sent by DM.')
            except discord.Forbidden:
                await ctx.send('Open your DMs or use /social overlay to receive the private URL.')

    @social.command(name='live', description='Announce when a linked Twitch streamer goes live')
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def live(self, ctx, streamer: discord.Member, channel: discord.TextChannel):
        if channel.guild.id != ctx.guild.id:
            await ctx.send('Choose a channel in this server.', ephemeral=True)
            return
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {'user_id': str(streamer.id)})
        if not wallet or not wallet.get('twitch_id'):
            await ctx.send('This member must link Twitch with /twitch first.', ephemeral=True)
            return
        await asyncio.to_thread(self.bot.db['stream_alerts'].update_one,
            {'_id': f'{ctx.guild.id}:{wallet["twitch_id"]}'}, {'$set': {
                'guild_id': str(ctx.guild.id), 'channel_id': str(channel.id),
                'twitch_id': str(wallet['twitch_id']), 'enabled': True}}, upsert=True)
        await ctx.send(f'Live announcements for {streamer.mention} will appear in {channel.mention}.', ephemeral=True)

    @social.command(name='live_off', description='Disable a linked streamer’s announcements in this server')
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def live_off(self, ctx, streamer: discord.Member):
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {'user_id': str(streamer.id)})
        if wallet and wallet.get('twitch_id'):
            await asyncio.to_thread(self.bot.db['stream_alerts'].delete_one, {'_id': f'{ctx.guild.id}:{wallet["twitch_id"]}'})
        await ctx.send('Live announcements disabled for this member in this server.', ephemeral=True)

    @tasks.loop(minutes=2)
    async def live_poll(self):
        from tools.social.live import announce_live_streams
        await announce_live_streams(self.bot)

    @live_poll.before_loop
    async def before_live_poll(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Social(bot))
