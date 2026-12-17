import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from economy_fakes import Database, transaction
from tools.faucet_claims import claim_faucet
from tools.nft_actions import NFTActionError
from tools.swap_journal import SwapExecution, SwapJournal, confirmed_output, VerifiedRefund
from tools.trivia_sessions import TriviaSessions, allocate_prizes
from tools.giveaway_rules import check_rules
from cogs.giveaway import Giveaway


class FaucetPersistenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.bot = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'])
        self.db['wallets'].insert_one({'_id': 'bot', 'user_id': 'bot', 'NOVO': 10})
        self.token = {'symbol': 'NOVO', 'precision': 8}
        self.patch = patch('tools.faucet_claims.transaction', transaction)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def test_cooldown_survives_restart_and_uses_rolling_hour(self):
        first = await claim_faucet(self.bot, '42', self.token, .01, now=10000, reference='first')
        restarted = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'])
        early = await claim_faucet(restarted, '42', self.token, .01, now=13599, reference='early')
        self.assertEqual((early['state'], early['next_at']), ('waiting', 13600))
        ready = await claim_faucet(restarted, '42', self.token, .01, now=13600, reference='next')
        self.assertEqual(ready['state'], 'claimed')
        self.assertAlmostEqual(self.db['wallets'].find_one({'user_id': '42'})['NOVO'], .02)

    async def test_parallel_claims_and_replayed_reference_cannot_pay_twice(self):
        results = await asyncio.gather(*[claim_faucet(self.bot, '42', self.token, .01, now=10000, reference=str(i)) for i in range(5)])
        self.assertEqual(sum(row['state'] == 'claimed' for row in results), 1)
        original = next(row for row in results if row['state'] == 'claimed')
        await claim_faucet(self.bot, '42', self.token, .01, now=20000, reference=original['_id'])
        self.assertAlmostEqual(self.db['wallets'].find_one({'user_id': '42'})['NOVO'], .01)

    async def test_failure_after_treasury_debit_rolls_back_every_balance_and_cooldown(self):
        self.db['faucet_claims'].insert_one = Mock(side_effect=RuntimeError('DB interrupted'))
        with self.assertRaises(RuntimeError):
            await claim_faucet(self.bot, '42', self.token, .01, now=10000)
        self.assertEqual(self.db['wallets'].find_one({'user_id': 'bot'})['NOVO'], 10)
        self.assertIsNone(self.db['wallets'].find_one({'user_id': '42'}))
        self.assertIsNone(self.db['faucet_cooldowns'].find_one({'_id': '42'}))


def swap_row():
    return {'_id': 'a' * 32, 'user_id': '42', 'account': 'tempestgame1', 'from_token': 'WAX', 'to_token': 'NOVO',
        'from_contract': 'eosio.token', 'to_contract': 'novopangeaio', 'amount': '1.00000000', 'minimum': '2.4000',
        'quantity': '1.00000000 WAX', 'memo': 'memo', 'to_precision': 4, 'pool_id': 7, 'channel_id': 1, 'message_id': 2}


def trace(contract, sender, receiver, quantity, sequence):
    return {'receipt': {'receiver': contract, 'global_sequence': sequence},
        'act': {'account': contract, 'name': 'transfer', 'data': {'from': sender, 'to': receiver, 'quantity': quantity}}}


def swap_history(row):
    incoming = trace('eosio.token', row['account'], 'swap.alcor', '1.00000000 WAX', 1)
    outgoing = trace('novopangeaio', 'swap.alcor', row['account'], '2.5000 NOVO', 2)
    notification = {**outgoing, 'receipt': {'receiver': row['account'], 'global_sequence': 3}}
    return {'id': 'b' * 64, 'block_num': 100, 'last_irreversible_block': 101, 'trx': {'receipt': {'status': 'executed'}},
        'traces': [incoming, outgoing, notification, outgoing,
                   trace('novopangeaio', 'other.wam', row['account'], '999.0000 NOVO', 4)]}


class SwapRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        self.bot = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'], transactions_collection=self.db['transactions'])
        self.db['wallets'].insert_one({'_id': 'user', 'user_id': '42', 'WAX': 10, 'NOVO': 0})
        self.journal = SwapJournal(self.bot)
        self.row = swap_row()
        self.prepared = {'tx_id': 'b' * 64, 'packed': {'packed_trx': '00', 'signatures': ['offline-fixture']},
                         'expiration': (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()}
        self.patch = patch('tools.swap_journal.transaction', transaction)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def test_expired_quote_never_signs_and_refunds_a_previous_reservation(self):
        expiration = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(NFTActionError, 'expired'):
            await self.journal.reserve({**self.row, 'quote_expires': expiration})
        self.assertEqual(self.db['wallets'].find_one({'_id': 'user'})['WAX'], 10)

        await self.journal.reserve(self.row)
        self.db['swap_operations'].update_one({'_id': self.row['_id']}, {
            '$set': {**self.prepared, 'quote_expires': expiration, 'state': 'ready'}})
        with patch('tools.swap_journal.broadcast', AsyncMock()) as send:
            result = await self.journal.advance(self.row['_id'], 'test-key')
        send.assert_not_awaited()
        self.assertEqual(result['state'], 'refunded')
        self.assertEqual(self.db['wallets'].find_one({'_id': 'user'})['WAX'], 10)

    async def test_settlement_preserves_quote_and_actual_chain_usage(self):
        await self.journal.reserve({**self.row, 'expected_receive': '2.5000', 'pool_ids': [7, 15]})
        execution = SwapExecution(Decimal('2.4900'), {'cpu_us': 1020, 'net_bytes': 80})
        result = await self.journal.finish(self.row['_id'], execution)
        self.assertEqual(result['expected_receive'], '2.5000')
        self.assertEqual(result['received'], '2.4900')
        self.assertEqual(result['network_usage'], execution.network_usage)
        saved = self.db['transactions'].find_one({'_id': 'swap:' + self.row['_id']})
        self.assertEqual(saved['pool_ids'], [7, 15])
        self.assertEqual(saved['network'], 'wax')

    async def test_actual_credit_comes_from_matching_transaction_not_global_balance(self):
        row = {**self.row, 'tx_id': 'b' * 64}
        self.assertEqual(confirmed_output(row, swap_history(row)), Decimal('2.5000'))
        data = swap_history(row)
        data['last_irreversible_block'] = 99
        self.assertIsNone(confirmed_output(row, data))
        data['id'] = 'c' * 64
        with self.assertRaises(ValueError):
            confirmed_output(row, data)

    async def test_restart_after_broadcast_recovers_credit_exactly_once(self):
        await self.journal.reserve(self.row)
        async def sent(row):
            saved = self.db['swap_operations'].find_one({'_id': self.row['_id']})
            self.assertEqual(saved['packed'], self.prepared['packed'])
            self.assertEqual(saved['state'], 'confirming')
            raise asyncio.TimeoutError('Network reply lost')
        with patch('tools.swap_journal.prepare_transfer', AsyncMock(return_value=self.prepared)), \
             patch('tools.swap_journal.broadcast', sent), patch('tools.swap_journal.history', AsyncMock(return_value=None)):
            pending = await self.journal.advance(self.row['_id'], 'offline-not-a-private-key')
        self.assertEqual(pending['state'], 'confirming')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 9)
        restarted = SwapJournal(self.bot)
        with patch('tools.swap_journal.history', AsyncMock(return_value=Decimal('2.5000'))), \
             patch('tools.swap_journal.broadcast', AsyncMock(side_effect=AssertionError('Must not broadcast a confirmed trade'))):
            await restarted.advance(self.row['_id'], '')
            await restarted.advance(self.row['_id'], '')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['NOVO'], 2.5)
        self.assertEqual(len(self.db['transactions'].find({})), 1)

    async def test_uncertain_expired_transaction_stays_reserved_until_verified(self):
        await self.journal.reserve(self.row)
        self.db['swap_operations'].update_one({'_id': self.row['_id']}, {'$set': {**self.prepared,
            'state': 'confirming', 'expiration': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}})
        with patch('tools.swap_journal.history', AsyncMock(return_value=None)):
            row = await self.journal.advance(self.row['_id'], '')
        self.assertEqual(row['state'], 'review')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 9)
        with self.assertRaises(NFTActionError):
            await self.journal.finish(self.row['_id'])

    async def test_prebroadcast_failure_refunds_once(self):
        await self.journal.reserve(self.row)
        with patch('tools.swap_journal.prepare_transfer', AsyncMock(side_effect=RuntimeError('Cannot sign'))):
            await self.journal.advance(self.row['_id'], '')
            await self.journal.advance(self.row['_id'], '')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 10)
        self.assertEqual(len(self.db['transactions'].find({})), 1)

    async def test_confirmed_full_input_refund_is_recognized_from_its_own_trace(self):
        row = {**self.row, 'tx_id': 'b' * 64}
        response = swap_history(row)
        response['traces'] = [trace('eosio.token', row['account'], 'swap.alcor', '1.00000000 WAX', 1),
                              trace('eosio.token', 'swap.alcor', row['account'], '1.00000000 WAX', 2)]
        result = confirmed_output(row, response)
        self.assertIsInstance(result, VerifiedRefund)
        await self.journal.reserve(self.row)
        self.db['swap_operations'].update_one({'_id': self.row['_id']}, {'$set': {**self.prepared, 'state': 'confirming'}})
        with patch('tools.swap_journal.history', AsyncMock(return_value=result)):
            await self.journal.advance(self.row['_id'], '')
            await self.journal.advance(self.row['_id'], '')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 10)

    async def test_expired_signed_transaction_that_was_never_broadcast_can_refund(self):
        await self.journal.reserve(self.row)
        self.db['swap_operations'].update_one({'_id': self.row['_id']}, {'$set': {**self.prepared,
            'state': 'ready', 'expiration': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}})
        await self.journal.advance(self.row['_id'], '')
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 10)

    async def test_reservation_failure_rolls_back_debit(self):
        self.db['swap_operations'].insert_one = Mock(side_effect=RuntimeError('Journal write failed'))
        with self.assertRaises(RuntimeError):
            await self.journal.reserve(self.row)
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['WAX'], 10)

    async def test_one_chain_transaction_cannot_belong_to_two_orders(self):
        self.db['wallets'].insert_one({'_id': 'other', 'user_id': '43', 'WAX': 10, 'NOVO': 0})
        second = {**self.row, '_id': 'c' * 32, 'user_id': '43'}
        await self.journal.reserve(self.row)
        await self.journal.reserve(second)
        with patch('tools.swap_journal.prepare_transfer', AsyncMock(return_value=self.prepared)), \
             patch('tools.swap_journal.history', AsyncMock(return_value=None)), \
             patch('tools.swap_journal.broadcast', AsyncMock()) as send:
            await self.journal.advance(self.row['_id'], '')
            await self.journal.advance(second['_id'], '')
        self.assertEqual(send.await_count, 1)
        self.assertEqual(self.db['wallets'].find_one({'user_id': '43'})['WAX'], 10)
        self.assertEqual(self.db['swap_tx_bindings'].find_one({'_id': self.prepared['tx_id']})['operation'], self.row['_id'])


class GiveawayEligibilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.guild = SimpleNamespace(fetch_member=AsyncMock())
        self.member = SimpleNamespace(bot=False, joined_at=datetime.now(timezone.utc) - timedelta(days=10), get_role=lambda role: object())
        self.guild.fetch_member.return_value = self.member
        self.bot = SimpleNamespace(db=self.db, get_guild=lambda gid: self.guild)

    async def test_role_and_membership_age_are_checked_fresh(self):
        result, _ = await check_rules(self.bot, 1, 42, {'role_id': '8', 'min_days': 5})
        self.assertTrue(result)
        self.member.get_role = lambda role: None
        self.assertFalse((await check_rules(self.bot, 1, 42, {'role_id': '8'}))[0])
        self.assertFalse((await check_rules(self.bot, 1, 42, {'min_days': 30}))[0])
        self.assertEqual(self.guild.fetch_member.await_count, 3)

    async def test_lost_requirement_before_payout_returns_prize_once(self):
        cog = object.__new__(Giveaway)
        cog.bot = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'])
        cog.records = self.db['giveaways']
        cog._receipt = AsyncMock()
        self.db['wallets'].insert_one({'_id': 'host', 'user_id': '1', 'NOVO': 0})
        self.db['wallets'].insert_one({'_id': 'winner', 'user_id': '42', 'NOVO': 0})
        row = {'_id': 'g', 'state': 'settling', 'guild_id': 1, 'organizer': '1', 'wallet_id': 'host',
            'token': 'NOVO', 'requirements': {'role_id': '8'}, 'payouts': [{'operation': '42', 'user': '42', 'wallet_id': 'winner', 'amount': 10}]}
        cog.records.insert_one(row)
        with patch('cogs.giveaway.transaction', transaction), patch('cogs.giveaway.check_rules', AsyncMock(return_value=(False, 'Role lost'))):
            await cog._settle(row)
            await cog._settle(row)
        self.assertEqual(self.db['wallets'].find_one({'_id': 'host'})['NOVO'], 10)
        self.assertEqual(self.db['wallets'].find_one({'_id': 'winner'})['NOVO'], 0)
        self.assertEqual(cog.records.find_one({'_id': 'g'})['winners'], [])

    async def test_unknown_eligibility_delays_draw_instead_of_excluding_a_member(self):
        cog = object.__new__(Giveaway)
        cog.bot, cog.records = self.bot, self.db['giveaways']
        row = {'_id': 'g', 'state': 'open', 'guild_id': 1, 'organizer': '1', 'wallet_id': 'host',
            'token': 'NOVO', 'precision': 2, 'total_amount': 10, 'winners_count': 1, 'entry_version': 0,
            'joined': ['42', '43'], 'entrants': {'42': 'w42', '43': 'w43'}, 'requirements': {'role_id': '8'}}
        cog.records.insert_one(row)
        with patch('cogs.giveaway.check_rules', AsyncMock(side_effect=[(True, 'OK'), NFTActionError('WAX unavailable')])):
            self.assertEqual(await cog._begin_settlement(row), 0)
        pending = cog.records.find_one({'_id': 'g'})
        self.assertEqual(pending['state'], 'open')
        self.assertTrue(pending['verification_pending'])
        self.assertNotIn('payouts', pending)
        with patch('cogs.giveaway.check_rules', AsyncMock(side_effect=[(True, 'OK'), (False, 'Role lost')])):
            self.assertEqual(await cog._begin_settlement(pending), 1)
        self.assertEqual(cog.records.find_one({'_id': 'g'})['winners'], ['42'])


class TriviaTournamentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.bot = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'], transactions_collection=self.db['transactions'],
            get_partial_messageable=lambda channel: SimpleNamespace(get_partial_message=lambda message: SimpleNamespace(edit=AsyncMock())))
        self.service = TriviaSessions(self.bot)
        for uid in ('1', '2', '3'):
            self.db['wallets'].insert_one({'_id': uid, 'user_id': uid, 'NOVO': 100 if uid == '1' else 0})
        self.patch = patch('tools.trivia_sessions.transaction', transaction)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def test_weighted_payouts_preserve_budget_and_recover_without_duplicate_payments(self):
        self.service.rows.insert_one({'_id': 't', 'state': 'settling', 'organizer': '1', 'organizer_wallet': '1',
            'token': 'NOVO', 'precision': 2, 'amount': '1.01', 'scores': {'2': 2, '3': 1}, 'entrants': {'2': '2', '3': '3'}, 'channel_id': 9})
        with patch('cogs.mine.create_onchain_tx', AsyncMock(side_effect=RuntimeError('Receipt unavailable'))):
            with self.assertRaises(RuntimeError):
                await self.service.settle('t')
        self.assertEqual(self.service.rows.find_one({'_id': 't'})['state'], 'paid')
        restarted = TriviaSessions(self.bot)
        with patch('cogs.mine.create_onchain_tx', AsyncMock()):
            await restarted.settle('t')
            await restarted.settle('t')
        paid = [self.db['wallets'].find_one({'_id': uid})['NOVO'] for uid in ('2', '3')]
        self.assertEqual(sum(Decimal(str(v)) for v in paid), Decimal('1.01'))
        self.assertGreater(paid[0], paid[1])

    async def test_round_results_are_counted_once_after_restart(self):
        row = {'_id': 't', 'state': 'open', 'round': 0, 'questions': [{'correct_index': 1, 'options': ['A', 'B', 'C', 'D']}, {'correct_index': 2}],
            'answers': {'0': {'2': 1, '3': 0}}, 'scores': {}, 'ends': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
            'channel_id': 9, 'message_id': 8}
        self.service.rows.insert_one(row)
        await self.service.close_round(row)
        await TriviaSessions(self.bot).close_round(row)
        saved = self.service.rows.find_one({'_id': 't'})
        self.assertEqual(saved['scores'], {'2': 1, '3': 0})
        self.assertEqual((saved['state'], saved['round']), ('ready', 1))

    async def test_no_correct_answers_refunds_total_budget_once(self):
        self.service.rows.insert_one({'_id': 't', 'state': 'settling', 'organizer': '1', 'organizer_wallet': '1',
            'token': 'NOVO', 'precision': 2, 'amount': '10', 'scores': {'2': 0}, 'entrants': {'2': '2'}, 'channel_id': 9})
        with patch('cogs.mine.create_onchain_tx', AsyncMock()):
            await self.service.settle('t')
            await self.service.settle('t')
        self.assertEqual(self.db['wallets'].find_one({'_id': '1'})['NOVO'], 110)
        self.assertEqual(self.db['wallets'].find_one({'_id': '2'})['NOVO'], 0)

    async def test_persisted_answers_cannot_be_changed_or_submitted_after_round_close(self):
        self.service.rows.insert_one({'_id': 't', 'state': 'open', 'organizer': '1', 'round': 0,
            'answers': {}, 'entrants': {}, 'message_id': 8, 'ends': (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()})
        interaction = SimpleNamespace(user=SimpleNamespace(id=2, bot=False), message=SimpleNamespace(id=8),
            response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
        await self.service.answer(interaction, 't', 0, 1)
        restarted = TriviaSessions(self.bot)
        await restarted.answer(interaction, 't', 0, 3)
        self.assertEqual(self.service.rows.find_one({'_id': 't'})['answers'], {'0': {'2': 1}})
        self.service.rows.update_one({'_id': 't'}, {'$set': {'round': 1}})
        await restarted.answer(interaction, 't', 0, 2)
        self.assertEqual(self.service.rows.find_one({'_id': 't'})['answers'], {'0': {'2': 1}})

    async def test_complete_two_round_tournament_charges_one_budget(self):
        questions = [{'question': 'Offline question', 'correct_index': answer, 'options': ['A', 'B', 'C', 'D'],
            'category': 'Offline fixture', 'difficulty': 'easy', 'source': 'Test fixture'} for answer in (1, 2)]
        ctx = SimpleNamespace(author=SimpleNamespace(id=1), guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=9))
        messages = [SimpleNamespace(id=800), SimpleNamespace(id=801)]
        self.bot.get_channel = lambda channel: SimpleNamespace(send=AsyncMock(side_effect=lambda **kwargs: messages.pop(0)))
        row = await self.service.create(ctx, {'symbol': 'NOVO', 'precision': 2}, 10, 60, questions)
        self.assertEqual(self.db['wallets'].find_one({'_id': '1'})['NOVO'], 90)
        for round_index, choices in enumerate(((1, 0), (0, 2))):
            await self.service.tick()
            current = self.service.rows.find_one({'_id': row['_id']})
            for uid, choice in zip((2, 3), choices):
                interaction = SimpleNamespace(user=SimpleNamespace(id=uid, bot=False), message=SimpleNamespace(id=current['message_id']),
                    response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
                await self.service.answer(interaction, row['_id'], round_index, choice)
            self.service.rows.update_one({'_id': row['_id']}, {'$set': {'ends': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}})
            await self.service.close_round(self.service.rows.find_one({'_id': row['_id']}))
        with patch('cogs.mine.create_onchain_tx', AsyncMock()):
            await self.service.settle(row['_id'])
        balances = [self.db['wallets'].find_one({'_id': uid})['NOVO'] for uid in ('1', '2', '3')]
        self.assertEqual(balances, [90, 5, 5])
        self.assertEqual(sum(balances), 100)

    def test_rounding_never_creates_tokens(self):
        for amount in (.01, 1.01, 123.45):
            prizes = allocate_prizes({'2': 3, '3': 2, '4': 1}, amount, 2)
            self.assertEqual(sum(Decimal(str(v)) for v in prizes.values()), Decimal(str(amount)))
        for amount in ('1', '0.12345678901234568', '999999.9999999999', '0.000000000000000001'):
            prizes = allocate_prizes({'2': 3, '3': 2, '4': 1}, amount, 18)
            self.assertLessEqual(sum(Decimal(str(v)) for v in prizes.values()), Decimal(amount))
