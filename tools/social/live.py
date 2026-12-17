import asyncio
import logging
import os
import time

import aiohttp
import discord

log = logging.getLogger(__name__)
_access = {'token': '', 'expires': 0}


async def twitch_access_token(session):
    client_id, secret = os.getenv('TWITCH_CLIENT_ID'), os.getenv('TWITCH_CLIENT_SECRET')
    if not client_id or not secret:
        raise ValueError('Twitch API credentials are not configured.')
    if _access['expires'] < time.time():
        async with session.post('https://id.twitch.tv/oauth2/token', data={
            'client_id': client_id, 'client_secret': secret, 'grant_type': 'client_credentials'}) as response:
            response.raise_for_status()
            data = await response.json()
            _access.update(token=data['access_token'], expires=time.time() + data['expires_in'] - 60)
    return _access['token']


async def twitch_user_id(username):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        token = await twitch_access_token(session)
        async with session.get('https://api.twitch.tv/helix/users', params={'login': username},
            headers={'Client-Id': os.environ['TWITCH_CLIENT_ID'], 'Authorization': 'Bearer ' + token}) as response:
            if response.status == 401:
                _access['expires'] = 0
            response.raise_for_status()
            users = (await response.json())['data']
            return str(users[0]['id']) if users else None


async def announce_live_streams(bot):
    client_id, secret = os.getenv('TWITCH_CLIENT_ID'), os.getenv('TWITCH_CLIENT_SECRET')
    if not client_id or not secret:
        return
    try:
        alerts = await asyncio.to_thread(lambda: list(bot.db['stream_alerts'].find({'enabled': True})))
        if not alerts:
            return
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            await twitch_access_token(session)
            ids = list({row['twitch_id'] for row in alerts})
            streams = {}
            for start in range(0, len(ids), 100):
                async with session.get('https://api.twitch.tv/helix/streams',
                    params=[('user_id', uid) for uid in ids[start:start + 100]],
                    headers={'Client-Id': client_id, 'Authorization': 'Bearer ' + _access['token']}) as response:
                    if response.status == 401:
                        _access['expires'] = 0
                    response.raise_for_status()
                    streams.update({str(row['user_id']): row for row in (await response.json())['data']})
            for alert in alerts:
                stream = streams.get(alert['twitch_id'])
                if not stream or alert.get('last_stream_id') == stream['id']:
                    continue
                channel = bot.get_channel(int(alert['channel_id']))
                if channel is None:
                    continue
                # Durable claim prevents duplicate announcements across reconnects/processes.
                claim_id = f'{alert["_id"]}:{stream["id"]}'
                from pymongo.errors import DuplicateKeyError
                try:
                    await asyncio.to_thread(bot.db['stream_announcements'].insert_one,
                                            {'_id': claim_id, 'state': 'sending'})
                except DuplicateKeyError:
                    continue
                try:
                    embed = discord.Embed(title=f'{stream["user_name"]} is live!',
                        description=discord.utils.escape_mentions(stream.get('title', ''))[:2048],
                        url=f'https://twitch.tv/{stream["user_login"]}', color=0x9146FF)
                    embed.add_field(name='Playing', value=stream.get('game_name') or 'Just chatting')
                    embed.add_field(name='Watching', value=f'{stream.get("viewer_count", 0):,}')
                    thumb = stream.get('thumbnail_url', '')
                    if thumb.startswith('https://static-cdn.jtvnw.net/'):
                        embed.set_image(url=thumb.replace('{width}', '960').replace('{height}', '540'))
                    embed.set_footer(text='DCORE · Twitch live alerts')
                    await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    await asyncio.to_thread(bot.db['stream_announcements'].delete_one, {'_id': claim_id})
                    continue
                await asyncio.to_thread(bot.db['stream_alerts'].update_one, {'_id': alert['_id']},
                                        {'$set': {'last_stream_id': stream['id']}})
                await asyncio.to_thread(bot.db['stream_announcements'].update_one, {'_id': claim_id},
                                        {'$set': {'state': 'sent'}})
    except Exception:
        log.exception('Twitch live polling failed; will retry next cycle')
