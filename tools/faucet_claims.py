"""Persistent, atomic faucet claims. Discord delivery never decides whether money moved."""
import time
import math
import re
from uuid import uuid4

from tools.nft_actions import NFTActionError, transaction


async def claim_faucet(bot, user_id, token, amount, *, exempt=False, reference=None, now=None, guild_id=None, channel_id=None):
    if not math.isfinite(amount) or not 0 < amount <= 1_000_000 or not re.fullmatch(r'[A-Z0-9]{1,12}', token['symbol']):
        raise NFTActionError('A valid supported token reward is unavailable.')
    now = time.time() if now is None else now
    reference = reference or uuid4().hex
    db = bot.db

    def apply(session):
        claims, cooldowns, wallets = db['faucet_claims'], db['faucet_cooldowns'], bot.wallets_collection
        previous = claims.find_one({'_id': reference}, session=session)
        if previous:
            if previous['user_id'] != str(user_id):
                raise NFTActionError('This claim reference belongs to another user.')
            return previous
        cooldown = cooldowns.find_one({'_id': str(user_id)}, session=session) or {}
        if not exempt and cooldown.get('next_at', 0) > now:
            return {'state': 'waiting', 'next_at': cooldown['next_at']}
        if amount <= 0:
            raise NFTActionError('No representable reward is available for this token.')
        debit = wallets.update_one({'user_id': 'bot', token['symbol']: {'$gte': amount}},
                                   {'$inc': {token['symbol']: -amount}}, session=session)
        if not debit.modified_count:
            raise NFTActionError("The faucet no longer has enough funds for this claim.")
        wallets.update_one({'user_id': str(user_id)}, {'$inc': {token['symbol']: amount}}, upsert=True, session=session)
        if not exempt:
            cooldowns.update_one({'_id': str(user_id)}, {'$set': {'claimed_at': now, 'next_at': now + 3600}}, upsert=True, session=session)
        row = {'_id': reference, 'user_id': str(user_id), 'token': token['symbol'], 'amount': amount,
               'precision': token.get('precision', 8), 'claimed_at': now, 'next_at': now if exempt else now + 3600,
               'state': 'claimed', 'receipted': False, 'guild_id': guild_id, 'channel_id': channel_id}
        claims.insert_one(row, session=session)
        return row
    return await transaction(db, apply)


async def receipt_claim(bot, row):
    from cogs.mine import create_onchain_tx
    import asyncio
    tx = await create_onchain_tx(asyncio.get_running_loop(), bot.transactions_collection,
        tx_type='faucet', from_addr='DTEMPEST_FAUCET', to_addr=row['user_id'], token_symbol=row['token'],
        amount=row['amount'], precision=row['precision'], description='Faucet claim', operation_id='faucet:' + row['_id'],
        guild_id=row.get('guild_id'), channel_id=row.get('channel_id'))
    await asyncio.to_thread(bot.db['faucet_claims'].update_one, {'_id': row['_id']}, {'$set': {'receipted': True, 'receipt': tx}})
    return tx
