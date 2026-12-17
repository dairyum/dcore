"""Recoverable WAX swaps: persist one signed transaction before broadcasting it."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from dataclasses import dataclass
import hashlib
import os
from uuid import uuid4

import aiohttp
from pymongo import ReturnDocument

from tools.nft_actions import NFTActionError, transaction
from tools.wax_swap import WAX_RPC, SWAP_CONTRACT
from tools.provider_access import provider_request

TERMINAL = {'completed', 'refunded'}
HISTORY_NODES = list(dict.fromkeys([os.getenv('WAX_HISTORY_ENDPOINT', WAX_RPC),
                                  'https://api.waxsweden.org', 'https://wax.greymass.com']))


def utc():
    return datetime.now(timezone.utc)


def expired_unsubmitted(row):
    if row.get('attempts') or row.get('state') not in ('reserved', 'ready'):
        return False
    now = utc()
    return any(row.get(field) and datetime.fromisoformat(row[field]) <= now
               for field in ('quote_expires', 'expiration'))


@dataclass(frozen=True)
class VerifiedRefund:
    reason: str = 'The irreversible transaction returned the full input token amount.'


@dataclass(frozen=True)
class SwapExecution:
    received: Decimal
    network_usage: dict[str, int]


def transfer_total(traces, contract, sender, receiver, symbol):
    total, seen = Decimal(0), set()
    def visit(rows):
        nonlocal total
        for trace in rows:
            act, receipt = trace.get('act') or {}, trace.get('receipt') or {}
            data = act.get('data') or {}
            # Token transfer notifications repeat the same action. Count only
            # execution at the token contract, identified by its receipt.
            if (act.get('account') == contract and act.get('name') == 'transfer'
                    and receipt.get('receiver') == contract and data.get('from') == sender and data.get('to') == receiver):
                quantity, actual_symbol = str(data.get('quantity', '')).split(' ')
                # A single WAX contract can issue both assets in the swap.
                if actual_symbol == symbol:
                    identity = receipt.get('global_sequence') or trace.get('action_ordinal')
                    if identity is None:
                        raise ValueError('Transfer identity is missing from the transaction trace.')
                    identity = str(identity)
                    if identity not in seen:
                        seen.add(identity)
                        amount = Decimal(quantity)
                        if not amount.is_finite() or amount <= 0:
                            raise ValueError('Unexpected token transfer in the swap transaction.')
                        total += amount
            visit(trace.get('inline_traces') or [])
    visit(traces)
    return total


def confirmed_output(row, response):
    if response.get('id') != row['tx_id']:
        raise ValueError('History returned a different transaction.')
    block, irreversible = response.get('block_num', 0), response.get('last_irreversible_block', 0)
    if not isinstance(block, int) or not isinstance(irreversible, int) or not 0 < block <= irreversible:
        return None
    status = (response.get('trx', {}).get('receipt') or {}).get('status')
    if status != 'executed':
        # A missing or non-executed receipt is not evidence that a refund is safe.
        raise ValueError('Transaction execution could not be confirmed.')
    traces = response.get('traces')
    if not isinstance(traces, list):
        raise ValueError('Transaction traces are incomplete.')
    paid = transfer_total(traces, row['from_contract'], row['account'], SWAP_CONTRACT, row['from_token'])
    received = transfer_total(traces, row['to_contract'], SWAP_CONTRACT, row['account'], row['to_token'])
    returned = transfer_total(traces, row['from_contract'], SWAP_CONTRACT, row['account'], row['from_token'])
    if paid == Decimal(row['amount']) and returned == paid and received == 0:
        return VerifiedRefund()
    if returned:
        raise ValueError('Mixed or partial swap refunds require review.')
    if paid != Decimal(row['amount']) or received < Decimal(row['minimum']) or received <= 0:
        raise ValueError('Swap transfers do not match the confirmed order.')
    unit = Decimal(1).scaleb(-row['to_precision'])
    if received != received.quantize(unit):
        raise ValueError('Unexpected output token precision.')
    return received


def confirmed_execution(row, response):
    output = confirmed_output(row, response)
    if not isinstance(output, Decimal):
        return output
    receipt = response["trx"]["receipt"]
    usage = {
        field: receipt[key] * factor
        for field, key, factor in (("cpu_us", "cpu_usage_us", 1), ("net_bytes", "net_usage_words", 8))
        if type(receipt.get(key)) is int and receipt[key] >= 0
    }
    return SwapExecution(output, usage)


async def prepare_transfer(row, private_key, db):
    epoch = int(utc().timestamp())
    # Distinct orders may otherwise serialize identically within the same
    # second. A monotonic expiration makes every signed payload unique, even
    # across bot instances and restarts. It stays within WAX's validity window.
    counter = await asyncio.to_thread(db['swap_signing_counter'].find_one_and_update,
        {'_id': 'expiration'}, [{'$set': {'second': {'$max': [epoch + 600,
            {'$add': [{'$ifNull': ['$second', 0]}, 1]}]}}}], upsert=True, return_document=ReturnDocument.AFTER)
    if counter['second'] > epoch + 3000:
        raise NFTActionError('Swap signing is busy. Try again later.')
    def build():
        import httpx
        import pyntelope
        with httpx.Client(timeout=15) as client:
            net = pyntelope.WaxMainnet(host=WAX_RPC, client=client)
            data = [pyntelope.Data(name='from', value=pyntelope.types.Name(row['account'])),
                    pyntelope.Data(name='to', value=pyntelope.types.Name(SWAP_CONTRACT)),
                    pyntelope.Data(name='quantity', value=pyntelope.types.Asset(row['quantity'])),
                    pyntelope.Data(name='memo', value=pyntelope.types.String(row['memo']))]
            action = pyntelope.Action(account=row['from_contract'], name='transfer', data=data,
                authorization=[pyntelope.Authorization(actor=row['account'], permission='active')])
            linked = pyntelope.Transaction(actions=[action]).link(net=net)
            linked.expiration = datetime.fromtimestamp(counter['second'], timezone.utc).replace(tzinfo=None)
            signed = linked.sign(key=private_key)
            packed = signed.pack()
            tx_id = hashlib.sha256(bytes.fromhex(packed)).hexdigest()
            return {'tx_id': tx_id, 'packed': {'signatures': list(signed.signatures), 'compression': 0,
                    'packed_context_free_data': '', 'packed_trx': packed},
                    'expiration': signed.expiration.replace(tzinfo=timezone.utc).isoformat()}
    return await asyncio.to_thread(build)


async def broadcast(row):
    # Replaying this exact payload has the same transaction ID. Never re-sign it.
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.post(WAX_RPC.rstrip('/') + '/v1/chain/push_transaction', json=row['packed']) as response:
            return await response.json()


async def history(row):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
        for host in HISTORY_NODES:
            try:
                async with provider_request(session, "post", host.rstrip('/') + '/v1/history/get_transaction',
                                            json={'id': row['tx_id']}) as response:
                    if response.status == 200:
                        body = await response.json()
                        output = confirmed_execution(row, body)
                        if output is not None:
                            return output
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError, ArithmeticError):
                continue
    return None


class SwapJournal:
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows, self.wallets = bot.db['swap_operations'], bot.wallets_collection

    async def reserve(self, row):
        def apply(session):
            old = self.rows.find_one({'_id': row['_id']}, session=session)
            if old:
                return old
            if expired_unsubmitted({**row, 'state': 'reserved'}):
                raise NFTActionError('That quote expired. Open a new swap quote.')
            result = self.wallets.update_one({'user_id': row['user_id'], row['from_token']: {'$gte': float(row['amount'])}},
                {'$inc': {row['from_token']: -float(row['amount'])}}, session=session)
            if not result.modified_count:
                raise NFTActionError('Balance changed before confirmation. No swap was funded.')
            saved = {**row, 'state': 'reserved', 'created': utc().isoformat(), 'next_check': utc().isoformat()}
            self.rows.insert_one(saved, session=session)
            return saved
        return await transaction(self.db, apply)

    async def finish(self, reference, output=None):
        metadata = output.network_usage if isinstance(output, SwapExecution) else {}
        if isinstance(output, SwapExecution):
            output = output.received

        def apply(session):
            row = self.rows.find_one({'_id': reference}, session=session)
            if row['state'] in TERMINAL:
                return row
            signed_but_never_sent = row['state'] == 'ready' and expired_unsubmitted(row)
            refund = output is None or isinstance(output, VerifiedRefund)
            if output is None and not signed_but_never_sent and (row['state'] != 'reserved' or row.get('tx_id')):
                raise NFTActionError('A submitted swap must be verified before any refund.')
            if not refund and (not output.is_finite() or output <= 0 or output < Decimal(row['minimum'])):
                raise NFTActionError('The verified output is invalid.')
            token, amount = (row['from_token'], float(row['amount'])) if refund else (row['to_token'], float(output))
            result = self.wallets.update_one({'user_id': row['user_id']}, {'$inc': {token: amount}}, session=session)
            if not result.matched_count:
                raise NFTActionError('The swap wallet could not be found for settlement.')
            self.rows.update_one({'_id': reference}, {'$set': {'state': 'refunded' if refund else 'completed',
                'received': None if refund else str(output), 'finished': utc().isoformat(),
                'network_usage': metadata}}, session=session)
            self.bot.transactions_collection.update_one({'_id': 'swap:' + reference}, {'$setOnInsert': {
                'user_id': row['user_id'], 'type': 'swap_refund' if refund else 'swap',
                'from_token': row['from_token'], 'from_amount': float(row['amount']), 'to_token': row['to_token'],
                'to_amount': 0 if refund else float(output), 'tx_id': row.get('tx_id'),
                'pool_id': row['pool_id'], 'pool_ids': row.get('pool_ids', [row['pool_id']]), 'network': 'wax',
                'expected_receive': row.get('expected_receive'), 'minimum_receive': row.get('minimum'),
                'network_usage': metadata, 'timestamp': utc().isoformat(), 'operation_id': reference,
            }}, upsert=True, session=session)
            return self.rows.find_one({'_id': reference}, session=session)
        return await transaction(self.db, apply)

    async def advance(self, reference, private_key):
        token, now = uuid4().hex, utc()
        row = await asyncio.to_thread(self.rows.find_one_and_update,
            {'_id': reference, 'state': {'$in': ['reserved', 'ready', 'confirming', 'review']},
             '$or': [{'lease_until': {'$exists': False}}, {'lease_until': {'$lt': now.isoformat()}}]},
            {'$set': {'lease': token, 'lease_until': (now + timedelta(minutes=3)).isoformat(),
                      'next_check': (now + timedelta(seconds=30)).isoformat()}}, return_document=ReturnDocument.AFTER)
        if not row:
            return await asyncio.to_thread(self.rows.find_one, {'_id': reference})
        try:
            if row['state'] == 'reserved':
                if expired_unsubmitted(row):
                    return await self.finish(reference)
                try:
                    prepared = await prepare_transfer(row, private_key, self.db)
                except Exception:
                    return await self.finish(reference)
                def save_prepared(session):
                    current = self.rows.find_one({'_id': reference}, session=session)
                    if current['state'] != 'reserved':
                        return current
                    binding = self.db['swap_tx_bindings'].find_one({'_id': prepared['tx_id']}, session=session)
                    if binding and binding['operation'] != reference:
                        raise NFTActionError('This chain transaction belongs to another swap.')
                    if not binding:
                        self.db['swap_tx_bindings'].insert_one({'_id': prepared['tx_id'], 'operation': reference}, session=session)
                    self.rows.update_one({'_id': reference, 'state': 'reserved', 'lease': token},
                                         {'$set': {**prepared, 'state': 'ready'}}, session=session)
                    return self.rows.find_one({'_id': reference}, session=session)
                try:
                    row = await transaction(self.db, save_prepared)
                except NFTActionError:
                    return await self.finish(reference)
            if row['state'] == 'ready' and expired_unsubmitted(row):
                return await self.finish(reference)
            output = await history(row) if row['state'] in ('confirming', 'review') else None
            if output is not None:
                return await self.finish(reference, output)
            if datetime.fromisoformat(row['expiration']) > utc():
                await asyncio.to_thread(self.rows.update_one, {'_id': reference, 'lease': token},
                    {'$set': {'state': 'confirming'}, '$inc': {'attempts': 1}})
                try:
                    await broadcast(row)
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    pass
                # Even a successful push is checked against irreversible history.
                output = await history(row)
                if output is not None:
                    return await self.finish(reference, output)
            else:
                if row['state'] == 'ready' and not row.get('attempts'):
                    return await self.finish(reference)
                await asyncio.to_thread(self.rows.update_one, {'_id': reference, 'lease': token},
                    {'$set': {'state': 'review', 'note': 'Transaction result not yet verified. Funds remain reserved; automatic checks continue.'}})
        finally:
            await asyncio.to_thread(self.rows.update_one, {'_id': reference, 'lease': token}, {'$set': {'lease_until': utc().isoformat()}})
        return await asyncio.to_thread(self.rows.find_one, {'_id': reference})
