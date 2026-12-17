"""Authenticated watch-party API; Discord supplies the live voice membership."""
from flask import Blueprint, jsonify, request
from tools.media_sessions import MediaStore, youtube_metadata


def create_cinema_blueprint(db, get_user):
    bp = Blueprint('cinema', __name__)
    store = MediaStore(db['media_sessions'])

    @bp.route('/api/cinema/<guild_id>', methods=['GET', 'POST'])
    def room(guild_id):
        user = get_user()
        if not user:
            return jsonify(error='Log in with Discord to join the watch party.'), 401
        uid = str(user['user_id'])
        try:
            state = store.get(guild_id, 'cinema')
            store.authorize(state, uid)
            if request.method == 'POST':
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise ValueError('Invalid request.')
                # Bind actions to the displayed session, so an old tab cannot control a new party.
                session_id = data.get('session_id')
                if session_id != state['session_id']:
                    raise ValueError('The session changed. Reload the room.')
                def ensure_session(fresh):
                    store.authorize(fresh, uid)
                    if fresh['session_id'] != session_id:
                        raise ValueError('The session changed. Reload the room.')
                action = data.get('action')
                if action == 'add':
                    item = youtube_metadata(data.get('url', ''))
                    # Recheck membership and session after resolving the video.
                    def guarded(fresh):
                        ensure_session(fresh)
                        if len(fresh['queue']) >= 50 or sum(t.get('added_by') == uid for t in fresh['queue']) >= 10:
                            raise ValueError('Queue limit reached (50 total, 10 per member).')
                        if any(t['video_id'] == item['video_id'] for t in fresh['queue']):
                            raise ValueError('This video is already in the queue.')
                        fresh['queue'].append({**item, 'added_by': uid})
                    state = store.mutate(guild_id, 'cinema', guarded)
                elif action in ('vote', 'next', 'pause', 'resume', 'stop'):
                    # A single CAS encloses session identity, permission and the resulting mutation.
                    def control(fresh):
                        ensure_session(fresh)
                        if action == 'vote':
                            item_id = data.get('item_id')
                            if item_id not in {t['id'] for t in fresh['queue']}:
                                raise ValueError('That video is no longer queued.')
                            fresh['votes'][uid] = item_id
                        else:
                            store.require_control(fresh, uid)
                            if action == 'stop':
                                fresh.update(active=False, current=None, votes={})
                            elif action in ('pause', 'resume'):
                                import time
                                from tools.media_sessions import position
                                now = time.time()
                                if fresh.get('current'):
                                    fresh['current'].update(offset=position(fresh, now), started_at=now)
                                fresh['paused'] = action == 'pause'
                            else:
                                import time
                                queue = fresh['queue']
                                if queue:
                                    index = max(range(len(queue)), key=lambda i: sum(v == queue[i]['id'] for v in fresh['votes'].values()))
                                    fresh['current'] = {**queue.pop(index), 'started_at': time.time(), 'offset': 0}
                                else:
                                    fresh['current'] = None
                                fresh.update(votes={}, paused=False)
                    state = store.mutate(guild_id, 'cinema', control)
                else:
                    raise ValueError('Unknown action.')
            response = jsonify({**store.public(state, uid), 'active': state['active']})
            response.headers['Cache-Control'] = 'no-store'
            return response
        except PermissionError as exc:
            return jsonify(error=str(exc)), 403
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except Exception:
            from flask import current_app
            current_app.logger.exception('Cinema request failed')
            return jsonify(error='The video or room is temporarily unavailable. Try again.'), 502

    return bp
