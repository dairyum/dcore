import json
import math
import os
import threading
import time

import requests
from flask import Blueprint, jsonify, request
from pymongo.errors import DuplicateKeyError

from .security import telegram_user, neynar_signature, kick_signature, token_digest, utcnow


def create_social_blueprint(db, get_prices):
    bp = Blueprint('social', __name__)
    kick_key = {'value': '', 'until': 0}
    key_lock = threading.Lock()

    @bp.after_request
    def no_private_cache(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @bp.post('/api/telegram/wallet')
    def telegram_wallet():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error='Invalid request.'), 400
        try:
            user = telegram_user(payload.get('init_data', ''),
                                 os.getenv('TELEGRAM_BOT_TOKEN', ''))
        except (ValueError, TypeError, KeyError):
            return jsonify(error='Open or reopen this wallet from the Telegram bot.'), 401
        # Never trust a client-supplied wallet ID. Both legacy numeric and string TG IDs are supported.
        wallet = db['wallets'].find_one({'telegram_id': {'$in': [str(user['id']), user['id']]}})
        if not wallet:
            return jsonify(error='Open /start in the bot to create or link your wallet.'), 404
        uid = wallet['user_id']
        prices = {row['symbol']: row.get('price', 0) for row in get_prices()}
        balances = []
        for token in db['tokens'].find({}, {'_id': 0}):
            symbol = token['symbol']
            amount = wallet.get(symbol, wallet.get('balances', {}).get(symbol, 0)) or 0
            try:
                amount = float(amount)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(amount) or amount <= 0:
                continue
            balances.append({'symbol': symbol, 'amount': amount, 'network': token.get('blockchain', ''),
                             'precision': token.get('precision', 8), 'usd': amount * prices.get(symbol, 0)})
        mining = db['mining'].find_one({'user_id': uid}) or {}
        history = list(db['transactions'].find({'$or': [{'from': uid}, {'to': uid}, {'user_id': uid}]},
            {'_id': 0, 'token': 1, 'amount': 1, 'type': 1, 'status': 1, 'timestamp': 1}).sort('timestamp', -1).limit(15))
        return jsonify(user={'name': user.get('first_name', 'Member'), 'username': user.get('username', '')},
            balances=balances, total_usd=sum(row['usd'] for row in balances),
            level=wallet.get('level', 1), xp=wallet.get('xp', 0),
            next_level_xp=int(100 * max(1, wallet.get('level', 1)) ** 1.5),
            mining={'blocks': mining.get('total_blocks', 0), 'streak': mining.get('streak', 0)}, history=history)

    @bp.get('/api/overlay/events')
    def overlay_events():
        secret = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
        if len(secret) < 32 or len(secret) > 128:
            return jsonify(error='Invalid browser source.'), 401
        owner = db['overlay_tokens'].find_one({'digest': token_digest(secret)})
        if not owner:
            return jsonify(error='This source was revoked. Create a new URL with /social overlay.'), 401
        raw = request.args.get('cursor')
        if raw is None:
            return jsonify(events=[], cursor=f'{time.time()}|')
        try:
            stamp, event_id = raw.split('|', 1)
            stamp = float(stamp)
            if not math.isfinite(stamp) or stamp < 0 or len(event_id) > 128:
                raise ValueError()
        except ValueError:
            return jsonify(error='Invalid cursor.'), 400
        rows = list(db['overlay_events'].find({'recipient_id': owner['_id'], 'platform': 'twitch',
            '$or': [{'timestamp': {'$gt': stamp}}, {'timestamp': stamp, '_id': {'$gt': event_id}}]},
            {'sender': 1, 'amount': 1, 'symbol': 1, 'timestamp': 1}).sort([('timestamp', 1), ('_id', 1)]).limit(20))
        for row in rows:
            row['id'] = row.pop('_id')
        cursor = f'{rows[-1]["timestamp"]}|{rows[-1]["id"]}' if rows else raw
        return jsonify(events=rows, cursor=cursor)

    def enqueue(platform, event_id, payload):
        if not event_id or len(str(event_id)) > 200:
            return jsonify(error='Missing event ID.'), 400
        try:
            db['social_inbox'].insert_one({'_id': f'{platform}:{event_id}', 'platform': platform,
                'payload': payload, 'state': 'pending', 'created_at': utcnow(), 'attempts': 0})
        except DuplicateKeyError:
            return jsonify(accepted=True, duplicate=True), 200
        return jsonify(accepted=True), 202

    @bp.post('/api/social/farcaster/webhook')
    def farcaster_webhook():
        if request.content_length and request.content_length > 262144:
            return jsonify(error='Payload too large.'), 413
        if not all(os.getenv(key) for key in ('NEYNAR_WEBHOOK_SECRET', 'NEYNAR_API_KEY', 'NEYNAR_SIGNER_UUID', 'FARCASTER_BOT_FID')):
            return jsonify(error='Farcaster is not configured.'), 503
        raw = request.get_data()
        if not neynar_signature(raw, request.headers.get('X-Neynar-Signature'), os.getenv('NEYNAR_WEBHOOK_SECRET')):
            return jsonify(error='Invalid signature.'), 401
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify(error='Invalid event.'), 400
        if payload.get('type') != 'cast.created':
            return jsonify(ignored=True)
        cast = payload.get('data', {})
        return enqueue('farcaster', cast.get('hash'), cast)

    @bp.post('/api/social/kick/webhook')
    def kick_webhook():
        if request.content_length and request.content_length > 262144:
            return jsonify(error='Payload too large.'), 413
        if not os.getenv('KICK_ACCESS_TOKEN') or not os.getenv('KICK_CHANNEL_IDS'):
            return jsonify(error='Kick is not configured.'), 503
        if not all(request.headers.get(key) for key in
                   ('Kick-Event-Message-Id', 'Kick-Event-Message-Timestamp', 'Kick-Event-Signature')):
            return jsonify(error='Missing signature headers.'), 401
        raw = request.get_data()
        try:
            with key_lock:
                if kick_key['until'] <= time.time():
                    response = requests.get('https://api.kick.com/public/v1/public-key', timeout=10)
                    response.raise_for_status()
                    kick_key.update(value=response.json()['data']['public_key'], until=time.time() + 300)
            valid = kick_signature(raw, request.headers, kick_key['value'])
        except (requests.RequestException, ValueError, KeyError):
            return jsonify(error='Kick verification temporarily unavailable.'), 503
        if not valid:
            return jsonify(error='Invalid signature.'), 401
        if request.headers.get('Kick-Event-Type') != 'chat.message.sent':
            return jsonify(ignored=True)
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify(error='Invalid event.'), 400
        allowed = {value.strip() for value in os.getenv('KICK_CHANNEL_IDS', '').split(',')}
        if str(payload.get('broadcaster', {}).get('user_id')) not in allowed:
            return jsonify(ignored=True)
        return enqueue('kick', request.headers.get('Kick-Event-Message-Id'), payload)

    return bp
