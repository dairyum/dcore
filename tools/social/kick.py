import asyncio
import os
import time

import aiohttp

from twitch_bot import TwitchBotService
from tools.twitch_engine import RateLimiter
from tools.ratelimit import is_cooldown_exempt
from .wallet import linked_wallet, redeem_link, transfer, validate_amount
from .security import utcnow, token_digest


class KickEngine:
    def __init__(self):
        self.limit = RateLimiter()
        self.session = None

    async def send_message(self, channel, text):
        await self.limit.acquire(str(channel))
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        content = str(text).replace('\n', ' ')[:500].encode('utf-8')[:2048].decode('utf-8', errors='ignore')
        async with self.session.post('https://api.kick.com/public/v1/chat',
            headers={'Authorization': 'Bearer ' + os.environ['KICK_ACCESS_TOKEN']},
            json={'broadcaster_user_id': int(channel), 'content': content, 'type': 'user'}) as response:
            response.raise_for_status()

    async def close(self):
        if self.session:
            await self.session.close()

    async def resolve_username(self, username):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        async with self.session.get('https://api.kick.com/public/v1/channels',
            params={'slug': username}, headers={'Authorization': 'Bearer ' + os.environ['KICK_ACCESS_TOKEN']}) as response:
            response.raise_for_status()
            rows = (await response.json()).get('data', [])
            return str(rows[0]['broadcaster_user_id']) if rows and rows[0]['slug'].lower() == username else None


class KickService(TwitchBotService):
    """Same balance/mining/airdrop/chat controls, fed only verified Kick events."""
    platform = 'kick'

    def __init__(self, db):
        self.db = db
        self.wallets, self.airdrops = db['wallets'], db['airdrops']
        self.engine = KickEngine()
        self._tokens_cache = {'data': [], 'ts': 0}
        self._last_command_at = {}
        self._countdowns = {}

    def get_user_wallet(self, user_id, username=''):
        wallet = linked_wallet(self.db, 'kick', user_id)
        if not wallet:
            raise ValueError('Link your wallet with /social link kick on Discord, then !link <code> here.')
        return wallet

    def _on_cooldown(self, channel, user_id, command):
        wallet = linked_wallet(self.db, 'kick', user_id)
        if wallet and is_cooldown_exempt(wallet['user_id']):
            return 0
        key = (channel, user_id, command)
        now = time.monotonic()
        if now - self._last_command_at.get(key, 0) < 3:
            return 3
        self._last_command_at[key] = now
        return 0

    async def handle_link(self, channel, ev, args):
        if len(args) != 1:
            raise ValueError('Usage: !link <code>. Generate your code with /social link kick on Discord.')
        text = await asyncio.to_thread(redeem_link, self.db, 'kick', ev['user_id'], ev['username'], args[0])
        await self.engine.send_message(channel, text)

    async def handle_tip(self, channel, ev, args):
        if len(args) != 3:
            raise ValueError('Usage: !tip @username <amount> <token>')
        import re
        username = args[0].lstrip('@').lower()
        if not re.fullmatch(r'[a-z0-9_]{1,40}', username):
            raise ValueError('Invalid recipient username.')
        target_id = await self.engine.resolve_username(username)
        account = self.db['social_accounts'].find_one({'_id': f'kick:{target_id}'}) if target_id else None
        token = self._get_token_info(args[2].upper())
        if not account or not token:
            raise ValueError('Recipient must link their wallet and token must be supported.')
        if account.get('external_id') == ev['user_id']:
            raise ValueError('You cannot tip yourself.')
        sender = self.get_user_wallet(ev['user_id'])
        receipt = await asyncio.to_thread(transfer, self.db, f'kick:{ev["msg_id"]}',
            sender['user_id'], account['user_id'], args[1], token, platform='kick',
            extra={'sender_name': ev['username'], 'channel': channel})
        await self.engine.send_message(channel, f'@{ev["username"]} sent {receipt["amount"]:g} {token["symbol"]} to @{username}!')

    async def handle_mine(self, channel, ev):
        import random
        wallet = self.get_user_wallet(ev['user_id'])
        uid = wallet['user_id']
        event_id = f'kick:mine:{ev["msg_id"]}'
        receipt_id = 'social:' + token_digest(event_id)
        receipt = self.db['transactions'].find_one({'_id': receipt_id})
        plan_id = 'kick-mine:' + ev['msg_id']
        plan = self.db['social_plans'].find_one({'_id': plan_id})
        if plan is None:
            mining = self.db['mining'].find_one({'user_id': uid}) or {}
            cooldown = max(2100, 3600 - mining.get('upgrades', {}).get('speed', 0) * 300)
            now = time.time()
            gate = {'_id': wallet['_id'], '$or': [{'_kick_mining': {'$exists': False}}, {'_kick_mining': None}]}
            if not is_cooldown_exempt(uid):
                gate['$and'] = [{'$or': [{'last_mine': {'$lte': now - cooldown}}, {'last_mine': {'$exists': False}}]}]
            locked = self.wallets.find_one_and_update(gate, {'$set': {'_kick_mining': ev['msg_id']}})
            if locked is None:
                # Resume a plan interrupted immediately after acquiring its wallet lock.
                current = self.wallets.find_one({'_id': wallet['_id']})
                if (current or {}).get('_kick_mining') != ev['msg_id']:
                    raise ValueError('Mining is on cooldown or another session is finishing.')
            bot_wallet = self.wallets.find_one({'user_id': 'bot'}) or {}
            available = [token for token in self.get_tokens() if token.get('is_reward_eligible') and bot_wallet.get(token['symbol'], 0) > 0]
            if not available:
                self.wallets.update_one({'_id': wallet['_id'], '_kick_mining': ev['msg_id']}, {'$set': {'_kick_mining': None}})
                raise ValueError('Reward pool is empty. Try again later.')
            token = random.choice(available)
            amount = round(random.uniform(.001, .01) if token['symbol'] == 'WAX' else random.uniform(.01, .05), token.get('precision', 8))
            if amount <= 0:
                self.wallets.update_one({'_id': wallet['_id'], '_kick_mining': ev['msg_id']}, {'$set': {'_kick_mining': None}})
                raise ValueError('This reward token cannot represent the mining amount.')
            self.db['social_plans'].update_one({'_id': plan_id}, {'$setOnInsert': {
                'token': token, 'amount': amount, 'user_id': uid}}, upsert=True)
            plan = self.db['social_plans'].find_one({'_id': plan_id})
        try:
            receipt = await asyncio.to_thread(transfer, self.db, event_id, 'bot', uid,
                plan['amount'], plan['token'], platform='kick', kind='mine')
        except ValueError:
            self.wallets.update_one({'_id': wallet['_id'], '_kick_mining': ev['msg_id']}, {'$set': {'_kick_mining': None}})
            raise
        self.wallets.update_one({'_id': wallet['_id'], '_kick_mining': ev['msg_id']},
                               {'$set': {'last_mine': time.time(), '_kick_mining': None}})
        await self.engine.send_message(channel, f'@{ev["username"]} mined +{receipt["amount"]:g} {receipt["token"]}!')

    async def handle_airdrop_start(self, channel, ev, args):
        from twitch_bot import parse_duration
        from pymongo.errors import DuplicateKeyError
        if len(args) != 3:
            raise ValueError('Usage: !airdrop <amount> <token> <duration> (15s to 10m).')
        token = self._get_token_info(args[1].upper())
        if not token:
            raise ValueError('Unsupported token.')
        amount = validate_amount(args[0], token)
        duration = max(15, min(600, parse_duration(args[2])))
        owner = self.get_user_wallet(ev['user_id'])['user_id']
        drop_id = f'kick:{ev["msg_id"]}'
        existing = self.airdrops.find_one({'_id': drop_id})
        if existing and existing.get('status') in ('completed', 'failed'):
            return
        channel_key = 'kick:' + channel
        self.db['social_channels'].update_one({'_id': channel_key}, {'$setOnInsert': {'active_drop': None}}, upsert=True)
        lock = self.db['social_channels'].find_one_and_update(
            {'_id': channel_key, 'active_drop': {'$in': [None, drop_id]}}, {'$set': {'active_drop': drop_id}})
        if lock is None:
            raise ValueError('An airdrop is already active in this channel.')
        escrow_uid = 'escrow:' + token_digest(drop_id)
        self.wallets.update_one({'user_id': escrow_uid}, {'$setOnInsert': {'created_at': utcnow()}}, upsert=True)
        self.airdrops.update_one({'_id': drop_id}, {'$setOnInsert': {
            'message_id': drop_id, 'platform': 'kick', 'status': 'funding', 'channel_id': channel,
            'token_symbol': token['symbol'], 'token_info': token, 'amount': amount,
            'duration': duration, 'start_time': utcnow().isoformat(), 'participants': [],
            'user_id': owner, 'escrow_uid': escrow_uid}}, upsert=True)
        doc = self.airdrops.find_one({'_id': drop_id})
        if doc['status'] in ('completed', 'failed'):
            return
        try:
            await asyncio.to_thread(transfer, self.db, drop_id + ':fund', owner, escrow_uid,
                amount, token, platform='kick', kind='airdrop_fund')
        except ValueError:
            self.airdrops.update_one({'_id': drop_id}, {'$set': {'status': 'failed'}})
            self.db['social_channels'].update_one({'_id': channel_key, 'active_drop': drop_id}, {'$set': {'active_drop': None}})
            raise
        self.airdrops.update_one({'_id': drop_id, 'status': 'funding'}, {'$set': {'status': 'active'}})
        if drop_id not in self._countdowns:
            self._countdowns[drop_id] = asyncio.create_task(self._airdrop_countdown(doc))
        await self.engine.send_message(channel, f'@{ev["username"]} started an airdrop: {amount:g} {token["symbol"]}. Type !join within {duration}s!')

    async def handle_airdrop_join(self, channel, ev):
        from datetime import datetime
        doc = self.airdrops.find_one({'platform': 'kick', 'channel_id': channel, 'status': 'active'})
        if not doc or time.time() >= datetime.fromisoformat(doc['start_time']).timestamp() + doc['duration']:
            raise ValueError('No airdrop is accepting participants right now.')
        uid = self.get_user_wallet(ev['user_id'])['user_id']
        if uid == doc['user_id']:
            raise ValueError('You cannot join your own airdrop.')
        joined = self.airdrops.update_one({'_id': doc['_id'], 'status': 'active'}, {'$addToSet': {'participants': uid}})
        if joined.modified_count:
            await self.engine.send_message(channel, f'@{ev["username"]} you joined the airdrop!')

    async def _finish_airdrop(self, message_id):
        from decimal import Decimal, ROUND_DOWN
        doc = self.airdrops.find_one_and_update({'_id': message_id, 'status': {'$in': ['active', 'closing']}},
                                               {'$set': {'status': 'closing'}})
        if doc is None:
            return
        token = doc['token_info']
        users = list(dict.fromkeys(doc.get('participants', [])))
        total = Decimal(str(doc['amount']))
        quantum = Decimal(1).scaleb(-int(token.get('precision', 8)))
        each = (total / len(users)).quantize(quantum, rounding=ROUND_DOWN) if users else Decimal(0)
        if each > 0:
            for uid in users:
                await asyncio.to_thread(transfer, self.db, message_id + ':pay:' + uid,
                    doc['escrow_uid'], uid, each, token, platform='kick', kind='airdrop')
        remaining = total - each * len(users)
        if remaining > 0:
            await asyncio.to_thread(transfer, self.db, message_id + ':refund', doc['escrow_uid'],
                doc['user_id'], remaining, token, platform='kick', kind='airdrop_refund')
        self.airdrops.update_one({'_id': message_id}, {'$set': {'status': 'completed'}})
        self.db['social_channels'].update_one({'_id': 'kick:' + doc['channel_id'], 'active_drop': message_id},
                                             {'$set': {'active_drop': None}})
        await self.engine.send_message(doc['channel_id'], f'Airdrop complete: {len(users)} participants, {each} {token["symbol"]} each. Unused funds returned.')

    async def resume_airdrops_on_startup(self):
        from datetime import datetime
        for key, task in list(self._countdowns.items()):
            if task.done():
                if not task.cancelled():
                    task.exception()  # closing drops are retried below after any task failure
                self._countdowns.pop(key, None)
        for doc in self.airdrops.find({'platform': 'kick', 'status': {'$in': ['active', 'closing']}}):
            if doc.get('status') == 'closing' or datetime.fromisoformat(doc['start_time']).timestamp() + doc['duration'] <= time.time():
                await self._finish_airdrop(doc['_id'])

    async def process(self, payload):
        sender = payload.get('sender', {})
        if sender.get('is_anonymous') or not sender.get('user_id'):
            return
        ev = {'user_id': str(sender['user_id']), 'username': sender.get('username', '').lower(),
              'display_name': sender.get('username', ''), 'text': payload.get('content', ''),
              'channel': str(payload['broadcaster']['user_id']), 'msg_id': payload['message_id']}
        parts = ev['text'].strip().split()
        if not parts or not parts[0].startswith('!'):
            return
        command, args = parts[0][1:].lower(), parts[1:]
        if command not in ('id', 'help', 'commands', 'balance', 'bal', 'mine', 'link', 'tip', 'airdrop', 'join'):
            return
        if self._on_cooldown(ev['channel'], ev['user_id'], command):
            return
        try:
            if command == 'id':
                await self.engine.send_message(ev['channel'], f'@{ev["username"]} your Kick user ID is {ev["user_id"]}.')
            elif command in ('help', 'commands'):
                await self.handle_help(ev['channel'], ev)
            elif command == 'link':
                await self.handle_link(ev['channel'], ev, args)
            else:
                self.get_user_wallet(ev['user_id'])
                if command in ('balance', 'bal'):
                    await self.handle_balance(ev['channel'], ev)
                elif command == 'mine':
                    await self.handle_mine(ev['channel'], ev)
                elif command == 'tip':
                    await self.handle_tip(ev['channel'], ev, args)
                elif command == 'airdrop':
                    await self.handle_airdrop_start(ev['channel'], ev, args)
                elif command == 'join':
                    await self.handle_airdrop_join(ev['channel'], ev)
        except ValueError as exc:
            await self.engine.send_message(ev['channel'], str(exc))
