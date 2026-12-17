import base64
import hashlib
import hmac
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from flask import Flask

from social_fakes import Database
from tools.social.security import telegram_user, kick_signature, neynar_signature, token_digest, utcnow
from tools.social.wallet import transfer, redeem_link, validate_amount
from tools.social.web import create_social_blueprint
from tools.social.farcaster import FarcasterService
from tools.social.kick import KickService
from social_worker import process_job, reconcile
from tools.social.live import announce_live_streams

TOKEN = {'symbol': 'BAN', 'precision': 8, 'blockchain': 'banano'}


def signed_telegram(token='test-token', uid=123, age=0):
    data = {'auth_date': str(int(time.time()) - age), 'user': json.dumps({'id': uid, 'first_name': 'Dairyum'})}
    check = '\n'.join(f'{key}={value}' for key, value in sorted(data.items()))
    key = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    data['hash'] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


class SocialSecurityTests(unittest.TestCase):
    def test_telegram_authentication_expiry_and_tampering(self):
        self.assertEqual(telegram_user(signed_telegram(), 'test-token')['id'], 123)
        for data in (signed_telegram(age=3601), signed_telegram(age=-120), signed_telegram() + '&user=other'):
            with self.assertRaises(ValueError): telegram_user(data, 'test-token')
        with self.assertRaises(ValueError): telegram_user(signed_telegram(), 'wrong-token')
    def test_neynar_raw_signature(self):
        raw = b'{"type":"cast.created"}'
        signature = hmac.new(b'secret', raw, hashlib.sha512).hexdigest()
        self.assertTrue(neynar_signature(raw, signature, 'secret'))
        self.assertFalse(neynar_signature(raw + b' ', signature, 'secret'))
        self.assertFalse(neynar_signature(raw, '', ''))
    def test_kick_rsa_signature_body_id_and_timestamp(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        raw = b'{"content":"!balance"}'
        stamp = utcnow().isoformat()
        signed = b'event.' + stamp.encode() + b'.' + raw
        signature = key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
        headers = {'Kick-Event-Message-Id': 'event', 'Kick-Event-Message-Timestamp': stamp, 'Kick-Event-Signature': base64.b64encode(signature).decode()}
        self.assertTrue(kick_signature(raw, headers, public))
        self.assertFalse(kick_signature(raw + b' ', headers, public))
        self.assertFalse(kick_signature(raw, {**headers, 'Kick-Event-Message-Id': 'changed'}, public))
        self.assertFalse(kick_signature(raw, headers, public, now=time.time() + 301))


class SocialWalletTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db['wallets'].insert_one({'_id': 'sender', 'user_id': '1', 'BAN': 100})
        self.db['wallets'].insert_one({'_id': 'recipient', 'user_id': '2', 'BAN': 0})
    def send(self, event='event', amount=10, **kwargs):
        return transfer(self.db, event, '1', '2', amount, TOKEN, platform='twitch', **kwargs)
    def balances(self):
        return (self.db['wallets'].find_one({'_id': 'sender'})['BAN'], self.db['wallets'].find_one({'_id': 'recipient'})['BAN'])
    def test_receipt_replay_and_overlay_are_idempotent(self):
        self.send(); self.send()
        self.assertEqual(self.balances(), (90, 10))
        self.assertEqual(len(self.db['overlay_events'].docs), 1)
    def test_concurrent_replays_debit_once(self):
        with ThreadPoolExecutor(max_workers=8) as pool: list(pool.map(lambda _: self.send(), range(20)))
        self.assertEqual(self.balances(), (90, 10))
    def test_concurrent_overspend_is_rejected(self):
        def attempt(index):
            try: self.send(str(index), 80); return True
            except ValueError: return False
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(attempt, range(2)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(self.balances(), (20, 80))
    def test_credit_failure_resumes_without_redebit(self):
        original = self.db['wallets'].update_one
        def fail_credit(query, *args, **kwargs):
            if '_social_credits' in query:
                raise RuntimeError('offline')
            return original(query, *args, **kwargs)
        with patch.object(self.db['wallets'], 'update_one', side_effect=fail_credit):
            with self.assertRaises(RuntimeError): self.send()
        self.assertEqual(self.balances(), (90, 0))
        self.send()
        self.assertEqual(self.balances(), (90, 10))
    def test_confirm_failure_resumes_without_recredit(self):
        original = self.db['transactions'].update_one
        with patch.object(self.db['transactions'], 'update_one', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError): self.send()
        self.assertEqual(self.balances(), (90, 10))
        self.send()
        self.assertEqual(self.balances(), (90, 10))
    def test_event_cannot_be_reused_for_a_different_amount(self):
        self.send()
        with self.assertRaises(ValueError): self.send(amount=20)
        self.assertEqual(self.balances(), (90, 10))
    def test_validation_and_insufficient_balance_never_emit_alert(self):
        for amount in ('nan', 'Infinity', -1, 0, .000000001, 1000001):
            with self.assertRaises(ValueError): self.send(amount=amount)
        with self.assertRaises(ValueError): self.send(amount=101)
        self.assertEqual(self.balances(), (100, 0))
        self.assertFalse(self.db['overlay_events'].docs)
    def test_rounding_does_not_strand_an_escrow_balance(self):
        self.db['wallets'].update_one({'_id': 'sender'}, {'$set': {'BAN': .3}})
        for index in range(3): self.send(str(index), .1)
        self.assertEqual(self.balances(), (0, .3))
    def test_link_code_is_identity_bound_expiring_and_single_use(self):
        self.db['social_link_codes'].insert_one({'_id': token_digest('CODE'), 'platform': 'kick', 'external_id': '42', 'user_id': '1', 'used': False, 'expires_at': utcnow() + timedelta(minutes=15)})
        with self.assertRaises(ValueError): redeem_link(self.db, 'kick', '43', 'attacker', 'CODE')
        self.assertIn('linked', redeem_link(self.db, 'kick', '42', 'owner', 'CODE'))
        self.assertEqual(self.db['social_accounts'].find_one({'_id': 'kick:42'})['user_id'], '1')
        self.assertIn('already linked', redeem_link(self.db, 'kick', '42', 'owner', 'CODE'))


class SocialWebTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        app = Flask(__name__); app.register_blueprint(create_social_blueprint(self.db, lambda: [{'symbol': 'BAN', 'price': .01}]))
        self.client = app.test_client()
    def test_signed_neynar_event_is_queued_once(self):
        payload = {'type': 'cast.created', 'data': {'hash': '0xabc', 'text': '@dcore tip 10 BAN'}}
        raw = json.dumps(payload).encode()
        headers = {'X-Neynar-Signature': hmac.new(b'secret', raw, hashlib.sha512).hexdigest()}
        config = {'NEYNAR_WEBHOOK_SECRET': 'secret', 'NEYNAR_API_KEY': 'test', 'NEYNAR_SIGNER_UUID': 'test', 'FARCASTER_BOT_FID': '10'}
        with patch.dict(os.environ, config):
            self.assertEqual(self.client.post('/api/social/farcaster/webhook', data=raw, headers=headers, content_type='application/json').status_code, 202)
            self.assertTrue(self.client.post('/api/social/farcaster/webhook', data=raw, headers=headers, content_type='application/json').json['duplicate'])
            self.assertEqual(self.client.post('/api/social/farcaster/webhook', data=raw + b' ', headers=headers).status_code, 401)
        self.assertEqual(len(self.db['social_inbox'].docs), 1)
    def test_telegram_never_exposes_wallet_secrets_or_another_user(self):
        self.db['wallets'].insert_one({'user_id': '1', 'telegram_id': '123', 'BAN': 10, 'private_key': 'SECRET', 'seed': 'SECRET'})
        self.db['wallets'].insert_one({'user_id': '2', 'telegram_id': '456', 'BAN': 999})
        self.db['tokens'].insert_one(TOKEN)
        with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': 'test-token'}):
            response = self.client.post('/api/telegram/wallet', json={'init_data': signed_telegram(), 'user_id': '2'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['balances'][0]['amount'], 10)
            self.assertNotIn('SECRET', response.text)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(self.client.post('/api/telegram/wallet', json={'init_data': ''}).status_code, 401)
    def test_overlay_scopes_events_to_owner_and_supports_revocation(self):
        secret = 'x' * 40
        self.db['overlay_tokens'].insert_one({'_id': '1', 'digest': token_digest(secret)})
        self.db['overlay_events'].insert_one({'_id': 'a', 'recipient_id': '1', 'platform': 'twitch', 'timestamp': 10, 'sender': 'friend', 'amount': 10, 'symbol': 'BAN'})
        self.db['overlay_events'].insert_one({'_id': 'b', 'recipient_id': '2', 'platform': 'twitch', 'timestamp': 10, 'sender': 'private', 'amount': 10, 'symbol': 'BAN'})
        headers = {'Authorization': 'Bearer ' + secret}
        response = self.client.get('/api/overlay/events?cursor=0%7C', headers=headers)
        self.assertEqual([row['id'] for row in response.json['events']], ['a'])
        self.assertEqual(self.client.get('/api/overlay/events', headers=headers).json['events'], [])
        self.db['overlay_tokens'].delete_one({'_id': '1'})
        self.assertEqual(self.client.get('/api/overlay/events', headers=headers).status_code, 401)
    def test_invalid_overlay_cursor_is_rejected(self):
        self.db['overlay_tokens'].insert_one({'_id': '1', 'digest': token_digest('x' * 40)})
        self.assertEqual(self.client.get('/api/overlay/events?cursor=nan%7C', headers={'Authorization': 'Bearer ' + 'x' * 40}).status_code, 400)

    def test_kick_ingress_validates_signature_and_channel_allowlist(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        payload = {'message_id': 'chat', 'broadcaster': {'user_id': 10}, 'sender': {'user_id': 42}, 'content': '!balance'}
        raw = json.dumps(payload).encode(); stamp = utcnow().isoformat()
        signature = key.sign(b'event.' + stamp.encode() + b'.' + raw, padding.PKCS1v15(), hashes.SHA256())
        headers = {'Kick-Event-Message-Id': 'event', 'Kick-Event-Message-Timestamp': stamp,
                   'Kick-Event-Signature': base64.b64encode(signature).decode(), 'Kick-Event-Type': 'chat.message.sent'}
        response = Mock(); response.json.return_value = {'data': {'public_key': public}}
        with patch.dict(os.environ, {'KICK_ACCESS_TOKEN': 'test', 'KICK_CHANNEL_IDS': '10'}), patch('tools.social.web.requests.get', return_value=response):
            self.assertEqual(self.client.post('/api/social/kick/webhook', data=raw, headers=headers, content_type='application/json').status_code, 202)
            self.assertEqual(self.client.post('/api/social/kick/webhook', data=raw + b' ', headers=headers).status_code, 401)
            with patch.dict(os.environ, {'KICK_CHANNEL_IDS': '99'}):
                self.assertTrue(self.client.post('/api/social/kick/webhook', data=raw, headers=headers, content_type='application/json').json['ignored'])
        self.assertEqual(len(self.db['social_inbox'].docs), 1)


class SocialServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_twitch_stream_announcements_do_not_repeat(self):
        from unittest.mock import MagicMock
        db = Database()
        db['stream_alerts'].insert_one({'_id': 'guild:42', 'twitch_id': '42', 'channel_id': '99', 'enabled': True})
        stream = {'id': 'stream1', 'user_id': '42', 'user_login': 'member', 'user_name': 'Member', 'title': '@everyone Hello', 'game_name': 'Minecraft'}
        response = MagicMock(); response.__aenter__ = AsyncMock(return_value=response)
        response.__aexit__ = AsyncMock(); response.json = AsyncMock(return_value={'data': [stream]}); response.status = 200
        session = MagicMock(); session.__aenter__ = AsyncMock(return_value=session); session.__aexit__ = AsyncMock()
        session.get.return_value = response
        channel = SimpleNamespace(send=AsyncMock())
        bot = SimpleNamespace(db=db, get_channel=Mock(return_value=channel))
        with patch.dict(os.environ, {'TWITCH_CLIENT_ID': 'test', 'TWITCH_CLIENT_SECRET': 'test'}), \
             patch('tools.social.live.aiohttp.ClientSession', return_value=session), \
             patch('tools.social.live.twitch_access_token', new_callable=AsyncMock, return_value='token'):
            await announce_live_streams(bot); await announce_live_streams(bot)
        channel.send.assert_awaited_once()
        self.assertIn('@\u200beveryone', channel.send.call_args.kwargs['embed'].description)
        self.assertFalse(channel.send.call_args.kwargs['allowed_mentions'].everyone)

    async def test_twitch_tip_resolves_live_user_id_before_wallet_lookup(self):
        from twitch_bot import TwitchBotService
        db = Database(); db['tokens'].insert_one(TOKEN)
        db['wallets'].insert_one({'user_id': '1', 'twitch_id': '42', 'BAN': 100})
        db['wallets'].insert_one({'user_id': '2', 'twitch_id': '43', 'BAN': 0})
        service = TwitchBotService.__new__(TwitchBotService)
        service.db = db; service.wallets = db['wallets']; service._tokens_cache = {'data': [TOKEN], 'ts': time.time()}
        service.engine = SimpleNamespace(send_message=AsyncMock())
        ev = {'user_id': '42', 'username': 'sender', 'display_name': 'Sender', 'msg_id': 'tip-event'}
        with patch('tools.social.live.twitch_user_id', new_callable=AsyncMock, return_value='43') as resolve:
            await service.handle_tip('channel', ev, ['@recipient', '10', 'BAN'])
        resolve.assert_awaited_once_with('recipient')
        self.assertEqual(db['wallets'].find_one({'user_id': '2'})['BAN'], 10)

    async def test_farcaster_tips_parent_author_and_replays_once(self):
        db = Database()
        for uid, fid, balance in [('1', '20', 100), ('2', '30', 0)]:
            db['wallets'].insert_one({'user_id': uid, 'BAN': balance})
            db['social_accounts'].insert_one({'_id': 'farcaster:' + fid, 'user_id': uid})
        db['tokens'].insert_one(TOKEN)
        cast = {'hash': '0xabc', 'author': {'fid': 20, 'username': 'sender'}, 'mentioned_profiles': [{'fid': 10}], 'text': '@dcore tip 10 BAN', 'parent_hash': '0xparent'}
        parent = {'author': {'fid': 30, 'username': 'recipient'}}
        service = FarcasterService(db)
        with patch.dict(os.environ, {'FARCASTER_BOT_FID': '10'}), patch.object(service, 'cast', side_effect=lambda key: cast if key == '0xabc' else parent):
            self.assertIn('Sent 10 BAN', service.process({'hash': '0xabc', 'author': {'fid': 999}}))
            service.process({'hash': '0xabc'})
        self.assertEqual(db['wallets'].find_one({'user_id': '1'})['BAN'], 90)
        self.assertEqual(db['wallets'].find_one({'user_id': '2'})['BAN'], 10)
        service.http.close()
    async def test_reply_retry_uses_persisted_result(self):
        db = Database(); job = {'_id': 'job', 'platform': 'farcaster', 'payload': {'hash': '0xabc'}, 'reply': 'Already sent'}
        farcaster = SimpleNamespace(process=Mock(), reply=Mock())
        await process_job(db, job, farcaster, None)
        farcaster.process.assert_not_called()
        farcaster.reply.assert_called_once_with('0xabc', 'Already sent')
    async def test_pending_transfer_reconciliation(self):
        db = Database()
        db['tokens'].insert_one(TOKEN)
        db['wallets'].insert_one({'user_id': '1', 'BAN': 100}); db['wallets'].insert_one({'user_id': '2', 'BAN': 0})
        original = db['wallets'].update_one
        def fail_credit(query, *args, **kwargs):
            if '_social_credits' in query:
                raise RuntimeError('offline')
            return original(query, *args, **kwargs)
        with patch.object(db['wallets'], 'update_one', side_effect=fail_credit):
            with self.assertRaises(RuntimeError): transfer(db, 'recover', '1', '2', 10, TOKEN, platform='kick')
        await reconcile(db)
        self.assertEqual(db['wallets'].find_one({'user_id': '1'})['BAN'], 90)
        self.assertEqual(db['wallets'].find_one({'user_id': '2'})['BAN'], 10)
    async def test_kick_identity_comes_from_event_and_mine_is_retry_safe(self):
        db = Database(); token = {**TOKEN, 'is_reward_eligible': True}
        db['tokens'].insert_one(token)
        db['wallets'].insert_one({'user_id': 'bot', 'BAN': 100})
        db['wallets'].insert_one({'user_id': '1', 'BAN': 0})
        db['social_accounts'].insert_one({'_id': 'kick:42', 'user_id': '1'})
        service = KickService(db); service.engine.send_message = AsyncMock()
        ev = {'user_id': '42', 'username': 'member', 'msg_id': 'message'}
        await service.handle_mine('10', ev)
        amount = db['wallets'].find_one({'user_id': '1'})['BAN']
        await service.handle_mine('10', ev)
        self.assertEqual(db['wallets'].find_one({'user_id': '1'})['BAN'], amount)
        self.assertEqual(db['wallets'].find_one({'user_id': 'bot'})['BAN'], round(100 - amount, 8))
        await service.engine.close()
    async def test_kick_airdrop_conserves_funds_and_finishes_once(self):
        db = Database(); db['tokens'].insert_one(TOKEN)
        for uid in ('1', '2', '3', '4'):
            db['wallets'].insert_one({'user_id': uid, 'BAN': 1 if uid == '1' else 0})
            db['social_accounts'].insert_one({'_id': 'kick:' + uid, 'user_id': uid})
        service = KickService(db); service.engine.send_message = AsyncMock()
        ev = {'user_id': '1', 'username': 'owner', 'msg_id': 'drop'}
        await service.handle_airdrop_start('10', ev, ['.3', 'BAN', '15s'])
        for uid in ('2', '3', '4'): await service.handle_airdrop_join('10', {'user_id': uid, 'username': uid})
        await service._finish_airdrop('kick:drop'); await service._finish_airdrop('kick:drop')
        await service.handle_airdrop_start('10', ev, ['.3', 'BAN', '15s'])
        self.assertEqual(db['wallets'].find_one({'user_id': '1'})['BAN'], .7)
        for uid in ('2', '3', '4'): self.assertEqual(db['wallets'].find_one({'user_id': uid})['BAN'], .1)
        self.assertIsNone(db['social_channels'].find_one({'_id': 'kick:10'})['active_drop'])
        for task in service._countdowns.values(): task.cancel()
        await service.engine.close()
