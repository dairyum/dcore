"""Retry-safe internal transfers. A durable receipt and per-wallet operation
markers make debit and credit idempotent even on standalone MongoDB.
An interrupted credit stays pending and can be resumed with the same event ID.
"""
import math
import re
from decimal import Decimal, InvalidOperation

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .security import token_digest, utcnow


def validate_amount(raw, token):
    symbol = token.get('symbol', '')
    if not re.fullmatch(r'[A-Z0-9]{1,12}', symbol):
        raise ValueError('Unsupported token.')
    try:
        value = Decimal(str(raw))
        precision = int(token.get('precision', 8))
        if not value.is_finite() or value <= 0 or value > 1000000:
            raise ValueError('Amount must be positive and at most 1,000,000.')
        if value != value.quantize(Decimal(1).scaleb(-precision)):
            raise ValueError(f'{symbol} supports {precision} decimal places.')
    except InvalidOperation as exc:
        raise ValueError('Invalid amount.') from exc
    return float(value)


def linked_wallet(db, platform, external_id):
    link = db['social_accounts'].find_one({'_id': f'{platform}:{external_id}'})
    if link:
        return db['wallets'].find_one({'user_id': link['user_id']})
    if platform in ('twitch', 'telegram'):
        return db['wallets'].find_one({f'{platform}_id': str(external_id)})
    return None


def redeem_link(db, platform, external_id, username, code):
    identity = f'{platform}:{external_id}'
    existing = db['social_accounts'].find_one({'_id': identity})
    if existing:
        return 'This account is already linked.'
    record = db['social_link_codes'].find_one_and_update(
        {'_id': token_digest(code.strip().upper()), 'platform': platform,
         'external_id': str(external_id), 'used': False, 'expires_at': {'$gt': utcnow()}},
        {'$set': {'used': True}}, return_document=ReturnDocument.AFTER)
    if not record:
        raise ValueError('Invalid or expired code. Generate a new code with /social link on Discord.')
    wallet = db['wallets'].find_one({'user_id': record['user_id']})
    if not wallet:
        raise ValueError('Create your Discord wallet first.')
    try:
        db['social_accounts'].insert_one({'_id': identity, 'platform': platform,
            'external_id': str(external_id), 'username': username.lower(),
            'user_id': record['user_id'], 'linked_at': utcnow()})
    except DuplicateKeyError:
        raise ValueError('This account was already linked.')
    return 'Account linked! Your DCORE wallet is now available here.'


def transfer(db, event_id, sender_uid, recipient_uid, raw_amount, token, *, platform, extra=None, kind='tip'):
    symbol = token['symbol']
    amount = validate_amount(raw_amount, token)
    sender = db['wallets'].find_one({'user_id': str(sender_uid)})
    recipient = db['wallets'].find_one({'user_id': str(recipient_uid)})
    if not sender or not recipient:
        raise ValueError('Both users must have a linked DCORE wallet.')
    if sender['_id'] == recipient['_id']:
        raise ValueError('You cannot tip yourself.')
    receipt_id = 'social:' + token_digest(event_id)
    receipt = {'_id': receipt_id, 'tx_hash': receipt_id, 'event_id': event_id, 'type': kind, 'platform': platform,
               'from': str(sender_uid), 'to': str(recipient_uid), 'user_id': str(sender_uid),
               'token': symbol, 'amount': amount, 'precision': token.get('precision', 8),
               'timestamp': utcnow().isoformat(), 'status': 'pending', 'extra': extra or {}}
    try:
        db['transactions'].insert_one(receipt)
    except DuplicateKeyError:
        receipt = db['transactions'].find_one({'_id': receipt_id})
        if any(receipt[key] != expected for key, expected in
               (('from', str(sender_uid)), ('to', str(recipient_uid)), ('token', symbol), ('amount', amount))):
            raise ValueError('Event already belongs to a different transfer.')
    if receipt['status'] == 'failed':
        raise ValueError('Insufficient balance.')
    if receipt['status'] != 'confirmed':
        precision = int(token.get('precision', 8))
        # Wallets use BSON doubles elsewhere. Round in Mongo at token precision,
        # so 0.3 split into 0.1 payouts cannot strand a floating-point remainder.
        debited = db['wallets'].find_one_and_update(
            {'_id': sender['_id'], '_social_debits': {'$ne': receipt_id},
             '$expr': {'$gte': [{'$round': [{'$ifNull': ['$' + symbol, 0]}, precision]}, amount]}},
            [{'$set': {symbol: {'$round': [{'$subtract': [{'$ifNull': ['$' + symbol, 0]}, amount]}, precision]},
                        '_social_debits': {'$setUnion': [{'$ifNull': ['$_social_debits', []]}, [receipt_id]]}}}])
        if debited is None:
            current = db['wallets'].find_one({'_id': sender['_id']})
            if receipt_id not in (current or {}).get('_social_debits', []):
                db['transactions'].update_one({'_id': receipt_id}, {'$set': {'status': 'failed'}})
                raise ValueError('Insufficient balance.')
        credited = db['wallets'].update_one(
            {'_id': recipient['_id'], '_social_credits': {'$ne': receipt_id}},
            [{'$set': {symbol: {'$round': [{'$add': [{'$ifNull': ['$' + symbol, 0]}, amount]}, precision]},
                        '_social_credits': {'$setUnion': [{'$ifNull': ['$_social_credits', []]}, [receipt_id]]}}}])
        if not credited.matched_count:
            current = db['wallets'].find_one({'_id': recipient['_id']})
            if receipt_id not in (current or {}).get('_social_credits', []):
                raise RuntimeError('Recipient credit is pending; retry the same receipt.')
        db['transactions'].update_one({'_id': receipt_id}, {'$set': {'status': 'confirmed'}})
    receipt['status'] = 'confirmed'
    if kind == 'tip':
        # Idempotent outbox: each receipt becomes at most one OBS alert.
        db['overlay_events'].update_one({'_id': receipt_id}, {'$setOnInsert': {
            'recipient_id': str(recipient_uid), 'sender': (extra or {}).get('sender_name', 'Someone'),
            'amount': amount, 'symbol': symbol, 'platform': platform,
            'created_at': utcnow(), 'timestamp': utcnow().timestamp()}}, upsert=True)
    return receipt
