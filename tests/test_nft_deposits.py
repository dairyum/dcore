"""Reconciliation tests use synthetic WAX receipts and an in-memory Mongo double."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from flask import Flask, jsonify
from pymongo.errors import DuplicateKeyError

from economy_fakes import Database, Collection
from tools.nft_deposits import NFTDeposits, VAULT, incoming, inventory_query
from tools.nft_actions import NFTActionError
from tools.nft_inventory import NFTInventoryView


def asset(aid='123', block=999):
    return dict(asset_id=aid, owner=VAULT, name='A', transferred_at_block=str(block),
                transferred_at_time='1900000000000', contract='atomicassets',
                collection={'collection_name': 'abc'}, template=None, data={'img': 'ipfs'})


def transfer(memo, *aids):
    return dict(sender_name='alice', recipient_name=VAULT, txid='a' * 64, contract='atomicassets',
                created_at_time='1900000000000', created_at_block='999',
                memo=memo, assets=[dict(asset_id=aid) for aid in (aids or ['123'])])


class Rows(Collection):
    def update_one(self, query, update, **kwargs):
        result = super().update_one(query, update, **kwargs)
        if result.modified_count:
            doc = self.docs[query['_id']]
            for field, item in update.get('$push', {}).items():
                doc.setdefault(field, []).append(item)
            for field in update.get('$unset', {}):
                doc.pop(field, None)
        return result


class Deposits(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.rows = self.db['user_nfts'] = Rows()
        self.api = AsyncMock()
        self.service = NFTDeposits(self.db, self.api, AsyncMock(return_value=1000))
        self.memos = self.service.memos
        self.memos.indexes()

    def old(self, user='42', memo='01234567'):
        self.db['nft_pending_deposits'].insert_one(dict(user_id=user, status='pending', memo=memo,
            expiration_time=datetime.fromtimestamp(1900000200, timezone.utc).isoformat(), bot_wax_address=VAULT))

    async def test_same_user_after_restart_and_repeated_transfers(self):
        memo = self.memos.get('42')
        self.assertNotEqual(self.memos.get('2'), memo)
        self.assertEqual(NFTDeposits(self.db, self.api, None).memos.get('42'), memo)
        self.api.side_effect = [[asset(), asset('124')], [transfer(memo, '123', '124')],
                                [asset(), asset('124')], [asset('125')], [transfer(memo, '125')]]
        self.assertEqual(len(await self.service.scan([], background=True)), 2)
        self.assertEqual(await self.service.scan([], background=True), [])
        self.assertEqual(len(await self.service.scan([], background=True)), 1)
        self.assertEqual(len(self.rows.find(inventory_query('42'))), 3)

    async def test_memo_collision_retries_and_concurrent_request_uses_winner(self):
        insert = self.memos.records.insert_one
        def colliding_request(row):
            insert(row)
            raise DuplicateKeyError('concurrent insert for same user')
        with patch.object(self.memos.records, 'insert_one', side_effect=colliding_request):
            memo = self.memos.get('42')
        self.assertEqual(memo, self.memos.get('42'))
        with patch.object(self.memos.records, 'insert_one', side_effect=[DuplicateKeyError('reserved'), None]), \
                patch('tools.nft_deposits.secrets.token_hex', side_effect=[memo[4:], 'b' * 16]):
            self.assertEqual(self.memos.get('51'), 'nft-' + 'b' * 16)

    async def test_dashboard_returns_current_inventory_and_normalizes_images(self):
        tree = ast.parse(Path('dashboard/app.py').read_text(encoding='utf-8-sig'))
        route = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'api_user_nfts')
        app = Flask(__name__)
        env = dict(app=app, db=self.db, get_current_user=lambda: {'user_id': '42'},
                   jsonify=jsonify, clean_mongo=lambda rows: rows)
        exec(compile(ast.Module(body=[route], type_ignores=[]), 'dashboard/app.py', 'exec'), env)
        for i in range(52):
            self.rows.insert_one({'asset_id': str(i), 'user_id': '42', 'status': 'deposited',
                                  'collection': 'abc', 'image': 'ipfs://cid'})
        self.rows.insert_one({'asset_id': '99', 'user_id': '42', 'status': 'withdrawn'})
        self.rows.insert_one({'asset_id': '100', 'user_id': '9', 'status': 'deposited'})
        rows = app.test_client().get('/api/user/nfts').get_json()['nfts']
        self.assertEqual(len(rows), 52)
        self.assertEqual(rows[0]['img'], 'https://ipfs.io/ipfs/cid')
        self.assertEqual(rows[0]['collection_name'], 'abc')

    async def test_recover_expired_old_memo_even_when_asset_was_already_pending(self):
        self.old()
        self.rows.insert_one(dict(asset_id='123', status='pending_claim', user_id=None, owner=VAULT))
        self.api.side_effect = [[asset()], [transfer(' 01234567 ')], [asset()]]
        receipts = await self.service.scan([], background=True)
        self.assertEqual(len(receipts), 1)
        self.assertEqual(self.memos.get('42'), '01234567')
        self.assertEqual(await self.service.scan([], background=True), [])
        row = self.rows.find_one(inventory_query('42'))
        self.assertEqual(row['status'], 'deposited')
        self.assertEqual(row['deposit_txid'], 'a' * 64)
        self.assertEqual(row['deposit_sender'], 'alice')
        self.assertEqual(len(row['nft_history']), 1)

    async def test_legacy_memos_must_be_unique_and_cannot_match_earlier_transfers(self):
        self.old()
        self.assertIsNone(self.memos.resolve('01234567', 1800000000000))
        self.old('43')
        self.assertIsNone(self.memos.resolve('01234567', 1900000000000))
        self.assertNotEqual(self.memos.get('42'), '01234567')
        self.db['wallets'].insert_one({'user_id': '5', 'wax_memo': '98765432'})
        self.assertEqual(self.memos.resolve('98765432', 1900000000000), '5')
        self.old('9', '98765432')
        self.assertIsNone(self.memos.resolve('98765432', 1900000000000))

    async def test_untrusted_or_reversed_transfers_are_never_credited(self):
        row, tx = asset(), transfer('01234567')
        for change in [dict(sender_name=VAULT), dict(recipient_name='someone'), dict(assets=[]),
                       dict(contract='fake'), dict(txid=None), dict(created_at_block=998)]:
            self.assertIsNone(incoming(row, {**tx, **change}, 1000))
        self.assertIsNone(incoming(row, tx, 998))
        self.assertIsNone(incoming({**row, 'owner': 'other'}, tx, 1000))
        tx['sender'], tx['recipient'] = tx.pop('sender_name'), tx.pop('recipient_name')
        self.assertIsNotNone(incoming(row, tx, 1000))

    async def test_claim_requires_real_memo_owner_even_for_known_asset_id(self):
        memo = self.memos.get('42')
        self.api.side_effect = [asset(), [transfer(memo)], asset(), [transfer(memo)]]
        self.assertEqual(await self.service.scan([], asset_id='123', requested_by='9'), [])
        self.assertFalse(self.rows.docs)
        self.assertEqual(len(await self.service.scan([], asset_id='123', requested_by='42')), 1)
        with self.assertRaises(NFTActionError):
            await self.service.scan([], asset_id='../assets', requested_by='42')

    async def test_pending_can_be_rechecked_but_blocked_and_locked_are_preserved(self):
        memo = self.memos.get('42')
        for i, status in enumerate(['market_locked', 'withdraw_pending', 'deposited', 'blocked']):
            self.rows.insert_one({'asset_id': str(i + 1), 'user_id': '7', 'status': status})
        self.api.side_effect = [[asset(str(i)) for i in range(1, 7)], [transfer(memo, '5'), transfer('novopass:x', '6')]]
        self.assertFalse(await self.service.scan(['abc'], background=True))
        self.assertEqual(self.rows.find_one({'asset_id':'5'})['status'], 'blocked')
        self.assertEqual(len(self.rows.find(inventory_query('7'))), 3)
        self.assertFalse(self.rows.find(inventory_query('42')))

    async def test_redeposit_requires_distinct_newer_transfer_and_preserves_history(self):
        self.rows.insert_one(dict(asset_id='123', user_id='3', status='withdrawn',
            deposit_txid='b' * 64, withdrawn_at='2029-01-01T00:00:00+00:00', nft_history=[{'kind':'withdrawal'}]))
        self.assertFalse(self.rows.find(inventory_query('3')))
        memo = self.memos.get('42')
        data = incoming(asset(), transfer(memo), 1000)
        previous = self.service._candidates(['123'])['123']
        self.assertIsNone(self.service.record(dict(data, deposit_txid='b'*64), previous, []))
        self.assertIsNone(self.service.record(dict(data, deposited_at='2028-01-01T00:00:00+00:00'), previous, []))
        self.assertTrue(self.service.record(data, previous, []))
        self.assertFalse(self.service.record(data, previous, []))
        row = self.rows.find_one(inventory_query('42'))
        self.assertEqual([item['kind'] for item in row['nft_history']], ['withdrawal','deposit'])
        self.assertNotIn('withdrawn_at',row)

    async def test_race_cannot_reassign_claimed_asset_or_duplicate_a_new_one(self):
        memo = self.memos.get('42')
        data = incoming(asset(), transfer(memo), 1000)
        self.assertTrue(self.service.record(data, None, []))
        self.assertFalse(self.service.record(data, None, []))
        old = dict(asset_id='123', status='pending_claim', user_id=None, _id='wax:123')
        self.assertFalse(self.service.record(data, old, []))
        self.assertEqual(len(self.rows.docs),1)

    async def test_recovery_checks_older_pages_and_keeps_passport_pending(self):
        self.rows.insert_one({'asset_id':'123','status':'market_locked','user_id':'7'})
        self.api.side_effect = [[asset()], [asset('124')], [transfer('novopass:abc','124')]]
        with patch('tools.nft_deposits.PAGE_SIZE',1):
            await self.service.scan([], background=True)
        self.assertEqual(self.api.await_args_list[1].args[1]['page'],2)
        self.assertEqual(self.rows.find_one({'asset_id':'124'})['status'],'pending_claim')
        self.assertEqual(self.db['nft_config'].find_one({'_id':'vault_scan_page'})['page'],3)

    async def test_empty_balance_has_refresh_and_stored_inventory_survives_outage(self):
        from cogs.nft import NFTWallet
        wallet = NFTWallet.__new__(NFTWallet)
        wallet.user_nfts = self.rows
        wallet.deposits = self.service
        wallet._scan_deposits = AsyncMock(side_effect=NFTActionError('offline'))
        view = NFTInventoryView(NS(author=NS(id=42)), [], wallet)
        self.assertIn('/nft deposit',view.render().description)
        self.assertEqual(len(view.children),1)
        self.rows.insert_one(dict(asset_id='123',status='deposited',user_id='42',name='abc'))
        click = NS(response=NS(defer=AsyncMock()),edit_original_response=AsyncMock())
        await view.children[0].callback(click)
        self.assertIn('WAX check pending',click.edit_original_response.call_args.kwargs['embed'].description)
        self.assertEqual(len(view.nfts),1)
