import os
import re

import requests

from .security import token_digest
from .wallet import linked_wallet, redeem_link, transfer


class FarcasterService:
    def __init__(self, db):
        self.db = db
        self.http = requests.Session()

    def cast(self, cast_hash):
        response = self.http.get('https://api.neynar.com/v2/farcaster/cast/',
            params={'identifier': cast_hash, 'type': 'hash'},
            headers={'x-api-key': os.environ['NEYNAR_API_KEY']}, timeout=15)
        response.raise_for_status()
        return response.json()['cast']

    def process(self, payload):
        # Re-fetch canonical cast and parent; the webhook can never choose a different payee.
        cast = self.cast(payload['hash'])
        bot_fid = int(os.environ['FARCASTER_BOT_FID'])
        if cast['hash'].lower() != payload['hash'].lower() or int(cast['author']['fid']) == bot_fid:
            return None
        mentions = {int(profile['fid']) for profile in cast.get('mentioned_profiles', [])}
        if bot_fid not in mentions:
            return None
        author = cast['author']
        text = cast.get('text', '').strip()
        username = os.getenv('FARCASTER_BOT_USERNAME', 'dcore')
        text = re.sub(r'^@' + re.escape(username) + r'\s+', '', text, flags=re.I)
        parts = text.split()
        if not parts:
            return None
        try:
            if parts[0].lower() == 'link' and len(parts) == 2:
                return redeem_link(self.db, 'farcaster', str(author['fid']), author.get('username', ''), parts[1])
            if parts[0].lower() != 'tip' or len(parts) != 3:
                return f'Reply to a cast with @{username} tip 10 BAN. Link your wallet using /social link on Discord first.'
            if not cast.get('parent_hash'):
                raise ValueError('Reply to the post you want to tip.')
            parent = self.cast(cast['parent_hash'])
            sender = linked_wallet(self.db, 'farcaster', str(author['fid']))
            recipient = linked_wallet(self.db, 'farcaster', str(parent['author']['fid']))
            if not sender or not recipient:
                raise ValueError('Both accounts must link a DCORE wallet using /social link on Discord.')
            token = self.db['tokens'].find_one({'symbol': parts[2].upper()})
            if not token:
                raise ValueError('Unsupported token.')
            receipt = transfer(self.db, f'farcaster:{cast["hash"]}', sender['user_id'],
                recipient['user_id'], parts[1], token, platform='farcaster',
                extra={'sender_name': author.get('username', ''), 'cast_hash': cast['hash']})
            return f'Sent {receipt["amount"]:g} {token["symbol"]} to @{parent["author"].get("username", "member")}! Credited to their DCORE wallet.'
        except ValueError as exc:
            return str(exc)

    def reply(self, cast_hash, text):
        if not text:
            return
        response = self.http.post('https://api.neynar.com/v2/farcaster/cast',
            headers={'x-api-key': os.environ['NEYNAR_API_KEY']}, json={
                'signer_uuid': os.environ['NEYNAR_SIGNER_UUID'], 'text': text[:320],
                'parent': cast_hash, 'idem': token_digest('reply:' + cast_hash)[:32]}, timeout=15)
        response.raise_for_status()
