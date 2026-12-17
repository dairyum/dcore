"""YouTube watch parties and collaborative Discord voice radio."""
import asyncio
from collections import defaultdict
import logging
import os
import shutil
import time

import discord
from discord.ext import commands, tasks

from tools.help_branding import DASHBOARD_URL
from tools.media_sessions import MediaStore, position, youtube_audio, youtube_metadata

log = logging.getLogger(__name__)


def track_id(state, value):
    if value.isdigit() and 1 <= int(value) <= len(state['queue']):
        return state['queue'][int(value) - 1]['id']
    if value in {track['id'] for track in state['queue']}:
        return value
    raise ValueError('Choose a queue number or track ID from the current queue.')


def queue_embed(state, page=1):
    cinema = state['mode'] == 'cinema'
    embed = discord.Embed(title='🎬 DCORE · Watch party' if cinema else '📻 DCORE · Collaborative radio',
        description='Watch together. Vote for what comes next.' if cinema else 'One shared playlist. A new DJ every hour.',
        color=0x00DFFF if cinema else 0x9146FF)
    current = state.get('current')
    if current:
        title = discord.utils.escape_markdown(current['title'])[:180]
        embed.add_field(name='⏸ Paused' if state.get('paused') else '▶ Now playing',
            value=f'[{title}](https://www.youtube.com/watch?v={current["video_id"]})', inline=False)
        embed.set_thumbnail(url=f'https://i.ytimg.com/vi/{current["video_id"]}/hqdefault.jpg')
    else:
        embed.add_field(name='Ready for your next pick', value='Add a YouTube video to start playback.', inline=False)
    lines = []
    pages = max(1, (len(state['queue']) + 9) // 10)
    page = max(1, min(page, pages))
    for index, item in enumerate(state['queue'][(page - 1) * 10:page * 10], (page - 1) * 10 + 1):
        votes = sum(value == item['id'] for value in state.get('votes', {}).values())
        title = discord.utils.escape_markdown(item['title'])[:65]
        marker = f' · **{votes} votes**' if cinema else (' · **DJ pick**' if item['id'] == state.get('chosen_next') else '')
        lines.append(f'`{index:02}` {title}{marker}')
    embed.add_field(name=f'Up next · {len(state["queue"])}/50', value='\n'.join(lines) or 'Your queue is empty.', inline=False)
    if pages > 1:
        embed.add_field(name=f'Playlist page {page}/{pages}', value=f'Use `/{state["mode"]} queue page:2` to see another page. Queue numbers stay the same across pages.', inline=False)
    embed.add_field(name='Host', value=f'<@{state["host_id"]}>')
    if not cinema:
        embed.add_field(name='On the decks', value=f'<@{MediaStore.dj(state)}>\nNext rotation <t:{int(state["next_dj_at"])}:R>')
        embed.add_field(name='DJ lineup', value=' → '.join(f'<@{uid}>' for uid in state['djs'])[:1000] or 'Host controls playback.', inline=False)
        if state.get('playback_error'):
            embed.add_field(name='Playback needs attention', value=state['playback_error'], inline=False)
    embed.set_footer(text='DCORE · Join the session’s voice channel to participate')
    return embed


class VoteSelect(discord.ui.Select):
    def __init__(self, cog, state):
        self.cog, self.guild_id, self.session_id = cog, int(state['guild_id']), state['session_id']
        super().__init__(placeholder='Vote for the next video', options=[discord.SelectOption(
            label=item['title'][:100], value=item['id'], emoji='🎬') for item in state['queue'][:25]])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            state = await self.cog.member_state(interaction.guild, interaction.user, 'cinema')
            if state['session_id'] != self.session_id:
                raise ValueError('This party has ended. Open the latest room.')
            await asyncio.to_thread(self.cog.store.vote, self.guild_id, self.values[0], interaction.user.id)
            await interaction.followup.send('✓ Vote saved. You can change your pick before the next video.', ephemeral=True)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)


class Media(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.store = MediaStore(bot.db['media_sessions'])
        self.locks = defaultdict(asyncio.Lock)
        self.generations = defaultdict(int)

    async def cog_load(self):
        # Voice streams cannot survive a process restart. Preserve the current track for /radio start.
        for state in await asyncio.to_thread(lambda: list(self.store.col.find({'mode': 'radio', 'active': True}))):
            def recover(fresh):
                current = fresh.get('current')
                if current:
                    fresh['queue'].insert(0, {k: v for k, v in current.items() if k not in ('offset', 'started_at')})
                fresh.update(active=False, current=None, paused=False)
            await asyncio.to_thread(self.store.mutate, state['guild_id'], 'radio', recover)
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()
        for guild in self.bot.guilds:
            if guild.voice_client and self.generations.get(guild.id):
                self.generations[guild.id] += 1
                asyncio.create_task(guild.voice_client.disconnect(force=True))

    async def cog_command_error(self, ctx, error):
        original = getattr(error, 'original', error)
        if isinstance(original, (ValueError, PermissionError, commands.NoPrivateMessage)):
            await ctx.send(str(original), ephemeral=True)
        else:
            log.error('Media command failed', exc_info=(type(original), original, original.__traceback__))
            await ctx.send('Playback is unavailable. Check the bot’s voice permissions, FFmpeg and YouTube access, then try again.', ephemeral=True)

    async def member_state(self, guild, member, mode):
        if not guild:
            raise ValueError('Use this command in a server.')
        state = await asyncio.to_thread(self.store.get, guild.id, mode)
        if not state or not state['active']:
            raise ValueError(f'No active {mode} session. Use /{mode} start first.')
        if not member.voice or str(member.voice.channel.id) != state['voice_id']:
            raise PermissionError('Join the session’s voice channel first.')
        channel = member.voice.channel
        state = await asyncio.to_thread(self.store.refresh, guild.id, mode, [m.id for m in channel.members if not m.bot])
        return state

    async def show(self, ctx, mode, page=1):
        state = await self.member_state(ctx.guild, ctx.author, mode)
        view = discord.ui.View(timeout=180)
        if mode == 'cinema':
            view.add_item(discord.ui.Button(label='Open watch room', emoji='🎬',
                url=f'{DASHBOARD_URL.rstrip("/")}/cinema/{ctx.guild.id}'))
            if state['queue']:
                view.add_item(VoteSelect(self, state))
        await ctx.send(embed=queue_embed(state, page), view=view, allowed_mentions=discord.AllowedMentions.none())

    async def start_session(self, ctx, mode):
        if not ctx.author.voice or not ctx.author.voice.channel:
            raise ValueError('Join a voice channel first, then start your session.')
        await ctx.defer()
        channel = ctx.author.voice.channel
        async with self.locks[(ctx.guild.id, mode)]:
            existing = await asyncio.to_thread(self.store.get, ctx.guild.id, mode)
            if existing and existing['active']:
                raise ValueError('A session is already active in this server.')
            if mode == 'radio':
                self.ffmpeg()
                vc = ctx.guild.voice_client
                if vc and vc.channel.id != channel.id:
                    raise ValueError('The bot is already connected to another voice channel.')
                if not vc:
                    await channel.connect(timeout=20, self_deaf=True)
            try:
                state = await asyncio.to_thread(self.store.start, ctx.guild.id, mode, ctx.author.id, channel.id,
                    [m.id for m in channel.members if not m.bot])
                if mode == 'radio':
                    self.generations[ctx.guild.id] += 1
            except Exception:
                if mode == 'radio' and ctx.guild.voice_client:
                    await ctx.guild.voice_client.disconnect(force=True)
                raise
            if state['queue']:
                state = await asyncio.to_thread(self.store.advance, ctx.guild.id, mode)
                if mode == 'radio':
                    await self.play(ctx.guild, state)
        await self.show(ctx, mode)

    async def add_video(self, ctx, mode, url):
        await ctx.defer()
        await self.member_state(ctx.guild, ctx.author, mode)
        item = await asyncio.to_thread(youtube_metadata, url)
        await asyncio.to_thread(self.store.add, ctx.guild.id, mode, item, ctx.author.id)
        await ctx.send('✓ Added to the shared queue. Playback starts automatically when the player is idle.', ephemeral=True)

    @staticmethod
    def ffmpeg():
        executable = os.getenv('FFMPEG_EXECUTABLE') or shutil.which('ffmpeg')
        if not executable or not shutil.which(executable):
            raise ValueError('Radio needs FFmpeg on the bot server. Install it or set FFMPEG_EXECUTABLE to its full path.')
        return executable

    async def play(self, guild, state):
        vc = guild.voice_client
        if not vc or not vc.is_connected():
            await asyncio.to_thread(self.store.stop, guild.id, 'radio')
            raise ValueError('Voice connection lost. Use /radio start to reconnect.')
        self.generations[guild.id] += 1
        generation = self.generations[guild.id]
        vc.stop()
        if not state.get('current'):
            return
        current = state['current']
        offset = int(position(state))
        try:
            url = await asyncio.to_thread(youtube_audio, current['video_id'])
            source = discord.FFmpegOpusAudio(url, executable=self.ffmpeg(),
                before_options=f'-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -ss {offset}', options='-vn')
            loop = asyncio.get_running_loop()
            def after(error):
                future = asyncio.run_coroutine_threadsafe(self.finished(guild, state['session_id'], current['id'], generation, error), loop)
                future.add_done_callback(lambda task: log.error('Radio completion failed: %s', task.exception()) if not task.cancelled() and task.exception() else None)
            try:
                vc.play(source, after=after)
            except Exception:
                source.cleanup()
                raise
            # Extraction may take seconds; align the persisted clock with actual playback.
            def started(fresh):
                if (fresh.get('current') or {}).get('id') == current['id']:
                    fresh['current'].update(started_at=time.time(), offset=offset)
                    fresh.pop('playback_error', None)
            await asyncio.to_thread(self.store.mutate, guild.id, 'radio', started)
        except Exception:
            log.exception('Radio stream failed')
            def failed(fresh):
                fresh.update(paused=True, playback_error='This track could not be played. The DJ can use /radio next.')
            await asyncio.to_thread(self.store.mutate, guild.id, 'radio', failed)
            raise ValueError('This track could not be played. Use /radio next to skip it.')

    async def finished(self, guild, session_id, item_id, generation, error=None):
        async with self.locks[(guild.id, 'radio')]:
            state = await asyncio.to_thread(self.store.get, guild.id, 'radio')
            if self.generations[guild.id] != generation or not state or not state['active'] or state['session_id'] != session_id or (state.get('current') or {}).get('id') != item_id:
                return
            if error:
                log.warning('Radio audio ended with an error: %s', error)
            state = await asyncio.to_thread(self.store.advance, guild.id, 'radio', item_id)
            await self.play(guild, state)

    async def control(self, ctx, mode, action):
        await ctx.defer()
        async with self.locks[(ctx.guild.id, mode)]:
            await self.member_state(ctx.guild, ctx.author, mode)
            if action == 'next':
                state = await asyncio.to_thread(self.store.advance, ctx.guild.id, mode, user_id=ctx.author.id)
                if mode == 'radio':
                    await self.play(ctx.guild, state)
            elif action == 'stop':
                await asyncio.to_thread(self.store.stop, ctx.guild.id, mode, ctx.author.id)
                if mode == 'radio' and ctx.guild.voice_client:
                    self.generations[ctx.guild.id] += 1
                    await ctx.guild.voice_client.disconnect(force=True)
                await ctx.send('Session ended. Queued videos are saved for the next session.')
                return
            else:
                await asyncio.to_thread(self.store.pause, ctx.guild.id, mode, action == 'pause', user_id=ctx.author.id)
                if mode == 'radio' and ctx.guild.voice_client:
                    if action == 'pause':
                        ctx.guild.voice_client.pause()
                    else:
                        ctx.guild.voice_client.resume()
        await self.show(ctx, mode)

    @commands.hybrid_group(name='cinema', description='Watch YouTube together and vote for the next video', invoke_without_command=True)
    @commands.guild_only()
    async def cinema(self, ctx):
        await self.show(ctx, 'cinema')

    @cinema.command(name='start', description='Start a synchronized watch party in your voice channel')
    async def cinema_start(self, ctx):
        await self.start_session(ctx, 'cinema')

    @cinema.command(name='add', description='Add a YouTube video to the shared watch queue')
    async def cinema_add(self, ctx, url: str):
        await self.add_video(ctx, 'cinema', url)

    @cinema.command(name='queue', description='Show the queue, voting menu and watch room')
    async def cinema_queue(self, ctx, page: int = 1):
        await self.show(ctx, 'cinema', page)

    @cinema.command(name='vote', description='Vote for a queue number or video ID; one active vote per member')
    async def cinema_vote(self, ctx, video: str):
        state = await self.member_state(ctx.guild, ctx.author, 'cinema')
        await asyncio.to_thread(self.store.vote, ctx.guild.id, track_id(state, video), ctx.author.id)
        await ctx.send('✓ Your vote is saved.', ephemeral=True)

    @cinema.command(name='next', description='Host: play the most-voted queued video')
    async def cinema_next(self, ctx):
        await self.control(ctx, 'cinema', 'next')

    @cinema.command(name='pause', description='Host: pause the watch party for everyone')
    async def cinema_pause(self, ctx):
        await self.control(ctx, 'cinema', 'pause')

    @cinema.command(name='resume', description='Host: resume the watch party')
    async def cinema_resume(self, ctx):
        await self.control(ctx, 'cinema', 'resume')

    @cinema.command(name='stop', description='Host: end the party and save the remaining queue')
    async def cinema_stop(self, ctx):
        await self.control(ctx, 'cinema', 'stop')

    @commands.hybrid_group(name='radio', description='Share a voice-channel playlist with an hourly rotating DJ', invoke_without_command=True)
    @commands.guild_only()
    async def radio(self, ctx):
        await self.show(ctx, 'radio')

    @radio.command(name='start', description='Connect the radio to your voice channel')
    async def radio_start(self, ctx):
        await self.start_session(ctx, 'radio')

    @radio.command(name='add', description='Add a YouTube track to the shared radio playlist')
    async def radio_add(self, ctx, url: str):
        await self.add_video(ctx, 'radio', url)

    @radio.command(name='queue', description='Show the playlist, current DJ and rotation time')
    async def radio_queue(self, ctx, page: int = 1):
        await self.show(ctx, 'radio', page)

    @radio.command(name='join', description='Join the hourly DJ rotation')
    async def radio_join(self, ctx):
        await self.member_state(ctx.guild, ctx.author, 'radio')
        state = await asyncio.to_thread(self.store.dj_action, ctx.guild.id, ctx.author.id, 'join')
        await ctx.send(embed=queue_embed(state), allowed_mentions=discord.AllowedMentions.none())

    @radio.command(name='leave', description='Leave the DJ rotation without leaving voice')
    async def radio_leave(self, ctx):
        await self.member_state(ctx.guild, ctx.author, 'radio')
        await asyncio.to_thread(self.store.dj_action, ctx.guild.id, ctx.author.id, 'leave')
        await ctx.send('You left the DJ lineup.', ephemeral=True)

    @radio.command(name='choose', description='Current DJ: choose which queued track plays next')
    async def radio_choose(self, ctx, track: str):
        state = await self.member_state(ctx.guild, ctx.author, 'radio')
        await asyncio.to_thread(self.store.dj_action, ctx.guild.id, ctx.author.id, 'choose', track_id(state, track))
        await ctx.send('✓ DJ pick saved. It will play when the current track ends.', ephemeral=True)

    @radio.command(name='next', description='Host or current DJ: skip to the next track')
    async def radio_next(self, ctx):
        await self.control(ctx, 'radio', 'next')

    @radio.command(name='pause', description='Host or current DJ: pause the radio')
    async def radio_pause(self, ctx):
        await self.control(ctx, 'radio', 'pause')

    @radio.command(name='resume', description='Host or current DJ: resume the radio')
    async def radio_resume(self, ctx):
        await self.control(ctx, 'radio', 'resume')

    @radio.command(name='stop', description='Host or current DJ: disconnect and save the playlist')
    async def radio_stop(self, ctx):
        await self.control(ctx, 'radio', 'stop')

    @tasks.loop(seconds=10)
    async def tick(self):
        try:
            states = await asyncio.to_thread(lambda: list(self.store.col.find({'active': True})))
        except Exception:
            log.exception('Media database unavailable; retrying next session update')
            return
        for snapshot in states:
            guild = self.bot.get_guild(int(snapshot['guild_id']))
            if not guild:
                continue
            mode = snapshot['mode']
            try:
                async with self.locks[(guild.id, mode)]:
                    channel = guild.get_channel(int(snapshot['voice_id']))
                    members = [m.id for m in channel.members if not m.bot] if channel else []
                    state = await asyncio.to_thread(self.store.refresh, guild.id, mode, members)
                    if not state['active']:
                        if mode == 'radio' and guild.voice_client:
                            self.generations[guild.id] += 1
                            await guild.voice_client.disconnect(force=True)
                        continue
                    current = state.get('current')
                    if mode == 'radio':
                        if not guild.voice_client or not guild.voice_client.is_connected():
                            await asyncio.to_thread(self.store.stop, guild.id, mode)
                            continue
                        if not current and state['queue']:
                            state = await asyncio.to_thread(self.store.advance, guild.id, mode)
                            await self.play(guild, state)
                    elif (not current and state['queue']) or (current and not state['paused'] and position(state) >= current['duration']):
                        await asyncio.to_thread(self.store.advance, guild.id, mode, (current or {}).get('id'))
            except ValueError:
                log.info('Media state changed or playback unavailable for guild %s', guild.id)
            except Exception:
                log.exception('Media session update failed for guild %s', guild.id)

    @tick.before_loop
    async def before_tick(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Media(bot))
