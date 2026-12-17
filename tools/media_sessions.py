"""Persistent queues, voting and hourly DJs shared by Discord and the cinema UI."""
from copy import deepcopy
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from pymongo.errors import DuplicateKeyError

MAX_QUEUE = 50


def youtube_id(value):
    value = str(value).strip()
    if re.fullmatch(r'[A-Za-z0-9_-]{11}', value):
        return value
    try:
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError()
        host = (parsed.hostname or '').lower()
        if host == 'youtu.be':
            candidate = parsed.path.strip('/')
        elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'):
            candidate = parse_qs(parsed.query).get('v', [''])[0] if parsed.path == '/watch' else parsed.path.split('/')[-1] if parsed.path.startswith(('/shorts/', '/embed/')) else ''
        else:
            raise ValueError()
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', candidate):
            raise ValueError()
        return candidate
    except ValueError as exc:
        raise ValueError('Use an HTTPS YouTube video link, not a playlist or another website.') from exc


def youtube_metadata(value):
    import yt_dlp
    video_id = youtube_id(value)
    with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'skip_download': True,
                          'noplaylist': True, 'socket_timeout': 10, 'retries': 1,
                          'extractor_retries': 1, 'cachedir': False}) as client:
        data = client.extract_info('https://www.youtube.com/watch?v=' + video_id, download=False)
    duration = data.get('duration')
    if data.get('is_live') or not isinstance(duration, (float, int)) or not 1 <= duration <= 21600:
        raise ValueError('Choose a video with a known duration between 1 second and 6 hours; live streams are not supported.')
    return {'id': secrets.token_hex(6), 'video_id': video_id,
            'title': str(data.get('title') or 'YouTube video')[:180], 'duration': int(duration)}


def youtube_audio(video_id):
    import yt_dlp
    video_id = youtube_id(video_id)
    with yt_dlp.YoutubeDL({'format': 'bestaudio/best', 'quiet': True, 'no_warnings': True,
                          'noplaylist': True, 'socket_timeout': 10, 'retries': 1, 'cachedir': False}) as client:
        info = client.extract_info('https://www.youtube.com/watch?v=' + video_id, download=False)
    url = info.get('url', '')
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    if parsed.scheme != 'https' or not (host.endswith('.googlevideo.com') or host.endswith('.youtube.com')):
        raise ValueError('YouTube did not provide a supported audio stream.')
    return url


def position(state, now=None):
    current = state.get('current')
    if not current:
        return 0
    now = time.time() if now is None else now
    elapsed = 0 if state.get('paused') else max(0, now - current.get('started_at', now))
    return min(current['duration'], max(0, current.get('offset', 0) + elapsed))


class MediaStore:
    def __init__(self, collection):
        self.col = collection

    def get(self, guild_id, mode):
        return self.col.find_one({'_id': f'{mode}:{guild_id}'})

    def mutate(self, guild_id, mode, action):
        for _ in range(8):
            original = self.get(guild_id, mode)
            if not original or not original.get('active'):
                raise ValueError(f'No active {mode} session. Start one first.')
            updated = deepcopy(original)
            action(updated)
            updated.pop('_id', None)
            updated.pop('revision', None)
            result = self.col.update_one({'_id': original['_id'], 'revision': original['revision']},
                {'$set': updated, '$inc': {'revision': 1}})
            if result.matched_count:
                return self.get(guild_id, mode)
        raise ValueError('The queue changed. Please try again.')

    def start(self, guild_id, mode, host_id, voice_id, members, now=None):
        now = time.time() if now is None else now
        key = f'{mode}:{guild_id}'
        old = self.get(guild_id, mode)
        if old and old.get('active'):
            raise ValueError('A session is already active in this server.')
        state = {'guild_id': str(guild_id), 'mode': mode, 'host_id': str(host_id), 'voice_id': str(voice_id),
                 'active': True, 'session_id': secrets.token_hex(12), 'revision': (old or {}).get('revision', -1) + 1,
                 'members': [str(member) for member in members], 'members_at': now,
                 'queue': (old or {}).get('queue', []), 'votes': {}, 'current': None, 'paused': False,
                 'djs': [str(host_id)] if mode == 'radio' else [], 'dj_index': 0, 'next_dj_at': now + 3600,
                 'chosen_next': None}
        if old:
            result = self.col.update_one({'_id': key, 'active': False, 'revision': old['revision']}, {'$set': state})
            if not result.matched_count:
                raise ValueError('A session was started by another member.')
        else:
            try:
                self.col.insert_one({'_id': key, **state})
            except DuplicateKeyError as exc:
                raise ValueError('A session was started by another member.') from exc
        return self.get(guild_id, mode)

    def authorize(self, state, user_id, now=None):
        now = time.time() if now is None else now
        if not state or not state.get('active') or now - state.get('members_at', 0) > 45 or str(user_id) not in state.get('members', []):
            raise PermissionError('Join the session’s Discord voice channel first. The Discord bot must be online.')

    def add(self, guild_id, mode, item, user_id):
        def action(state):
            self.authorize(state, user_id)
            if len(state['queue']) >= MAX_QUEUE:
                raise ValueError('This queue already has 50 videos.')
            if any(track['video_id'] == item['video_id'] for track in state['queue']):
                raise ValueError('This video is already in the queue.')
            if sum(track.get('added_by') == str(user_id) for track in state['queue']) >= 10:
                raise ValueError('You can queue up to 10 videos at a time.')
            state['queue'].append({**item, 'added_by': str(user_id)})
        return self.mutate(guild_id, mode, action)

    def vote(self, guild_id, item_id, user_id):
        def action(state):
            self.authorize(state, user_id)
            if item_id not in {track['id'] for track in state['queue']}:
                raise ValueError('That video is no longer in the queue.')
            state['votes'][str(user_id)] = item_id
        return self.mutate(guild_id, 'cinema', action)

    def advance(self, guild_id, mode, expected_id=None, now=None, user_id=None):
        now = time.time() if now is None else now
        def action(state):
            if user_id is not None:
                self.require_control(state, user_id)
            if expected_id and (state.get('current') or {}).get('id') != expected_id:
                return
            if not state['queue']:
                state['current'] = None
                return
            votes = state.get('votes', {})
            if mode == 'cinema':
                selected = max(range(len(state['queue'])), key=lambda index: sum(value == state['queue'][index]['id'] for value in votes.values()))
            else:
                selected = next((index for index, track in enumerate(state['queue']) if track['id'] == state.get('chosen_next')), 0)
            track = state['queue'].pop(selected)
            state['current'] = {**track, 'started_at': now, 'offset': 0}
            state['paused'] = False
            state['votes'] = {}
            state['chosen_next'] = None
        return self.mutate(guild_id, mode, action)

    def pause(self, guild_id, mode, paused, now=None, user_id=None):
        now = time.time() if now is None else now
        def action(state):
            if user_id is not None:
                self.require_control(state, user_id)
            if state.get('current'):
                state['current']['offset'] = position(state, now)
                state['current']['started_at'] = now
            state['paused'] = paused
        return self.mutate(guild_id, mode, action)

    def require_control(self, state, user_id):
        self.authorize(state, user_id)
        controller = self.dj(state) if state['mode'] == 'radio' else state['host_id']
        if str(user_id) not in (controller, state['host_id']):
            raise PermissionError('Only the host or current DJ can control playback.')

    def stop(self, guild_id, mode, user_id=None):
        def action(state):
            if user_id is not None:
                self.require_control(state, user_id)
            state.update(active=False, current=None, paused=False, votes={})
        return self.mutate(guild_id, mode, action)

    def dj_action(self, guild_id, user_id, action, item_id=None):
        def change(state):
            self.authorize(state, user_id)
            uid = str(user_id)
            if action == 'join':
                if uid not in state['djs']:
                    state['djs'].append(uid)
            elif action == 'leave':
                old = self.dj(state)
                state['djs'] = [member for member in state['djs'] if member != uid]
                state['dj_index'] = state['djs'].index(old) if old in state['djs'] else 0
                if old == uid:
                    state['next_dj_at'] = time.time() + 3600
            elif action == 'choose':
                self.require_control(state, user_id)
                if item_id not in {item['id'] for item in state['queue']}:
                    raise ValueError('That track is no longer in the queue.')
                state['chosen_next'] = item_id
            else:
                raise ValueError('Unknown DJ action.')
        return self.mutate(guild_id, 'radio', change)

    def refresh(self, guild_id, mode, members, now=None):
        now = time.time() if now is None else now
        members = [str(member) for member in members]
        def action(state):
            state['members'], state['members_at'] = members, now
            state['votes'] = {uid: value for uid, value in state.get('votes', {}).items() if uid in members}
            if not members:
                state['active'] = False
                state['current'] = None
                return
            if state['host_id'] not in members:
                state['host_id'] = members[0]
            if mode == 'radio':
                old_dj = self.dj(state)
                state['djs'] = [uid for uid in state.get('djs', []) if uid in members]
                if not state['djs']:
                    state['djs'] = [state['host_id']]
                if old_dj in state['djs']:
                    state['dj_index'] = state['djs'].index(old_dj)
                else:
                    state['dj_index'] = 0
                    state['next_dj_at'] = now + 3600
                if now >= state['next_dj_at']:
                    turns = int((now - state['next_dj_at']) // 3600) + 1
                    state['dj_index'] = (state['dj_index'] + turns) % len(state['djs'])
                    state['next_dj_at'] += turns * 3600
        return self.mutate(guild_id, mode, action)

    @staticmethod
    def dj(state):
        djs = state.get('djs', [])
        return djs[state.get('dj_index', 0) % len(djs)] if djs else state['host_id']

    def public(self, state, user_id, now=None):
        now = time.time() if now is None else now
        return {'guild_id': state['guild_id'], 'session_id': state['session_id'],
                'current': state.get('current'), 'paused': state.get('paused', False),
                'position': position(state, now), 'server_now': now,
                'can_control': str(user_id) == state['host_id'], 'member_count': len(state.get('members', [])),
                'queue': [{**track, 'votes': sum(value == track['id'] for value in state.get('votes', {}).values()),
                           'voted': state.get('votes', {}).get(str(user_id)) == track['id']} for track in state['queue']]}
