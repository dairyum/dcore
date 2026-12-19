import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from PIL import Image

from cogs.tip import TipSystem
from tools.gift_ui import gift_embed, render_gift_card, send_gift_card


class GiftTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sender = SimpleNamespace(id=1, mention='<@1>', display_name='Dairyum', bot=False)
        self.user = SimpleNamespace(id=2, mention='<@2>', display_name='A friend', bot=False, send=AsyncMock())
        self.wallets = Mock()
        self.wallets.find_one_and_update.return_value = {'user_id': '1', 'DTEM': 90}
        self.bot = SimpleNamespace(tokens=[{'symbol': 'DTEM', 'precision': 8, 'blockchain': 'wax'}],
                                   wallets_collection=self.wallets, transactions_collection=Mock())
        self.ctx = SimpleNamespace(bot=self.bot, author=self.sender, guild=SimpleNamespace(id=3),
                                   channel=SimpleNamespace(id=4), interaction=None,
                                   send=AsyncMock(return_value=SimpleNamespace(attachments=[])))
        self.system = TipSystem(self.bot)
        self.system.tip_dm_enabled = AsyncMock(return_value=False)
        self.system.send_log_message = AsyncMock()

    async def test_validation_never_calls_transfer(self):
        self.system._execute_tip = AsyncMock()
        cases = [(self.sender, 10, 'DTEM', ''),
                 (SimpleNamespace(id=3, bot=True), 10, 'DTEM', ''),
                 (self.user, float('nan'), 'DTEM', ''),
                 (self.user, float('inf'), 'DTEM', ''),
                 (self.user, -10, 'DTEM', ''),
                 (self.user, 1000001, 'DTEM', ''),
                 (self.user, 10, 'UNKNOWN', ''),
                 (self.user, .000000011, 'DTEM', ''),
                 (self.user, 10, 'DTEM', 'x' * 201)]
        for user, amount, symbol, message in cases:
            await TipSystem.gift.callback(self.system, self.ctx, user, amount, symbol, message=message)
        self.system._execute_tip.assert_not_awaited()
        self.wallets.find_one_and_update.assert_not_called()

    async def test_gift_uses_existing_tip_transfer_and_respects_dm_off(self):
        with patch('cogs.tip.get_token_price', new_callable=AsyncMock, return_value=0), \
             patch('cogs.tip.create_onchain_tx', new_callable=AsyncMock, return_value='receipt') as tx, \
             patch('tools.event_webhooks.dispatch_event', new_callable=AsyncMock):
            await TipSystem.gift.callback(self.system, self.ctx, self.user, 10, 'dtem', message='Happy birthday!')
        self.wallets.find_one_and_update.assert_called_once_with(
            {'user_id': '1', 'DTEM': {'$gte': 10}}, {'$inc': {'DTEM': -10}}, return_document=True)
        self.wallets.bulk_write.assert_called_once()
        credit = self.wallets.bulk_write.call_args.args[0][0]
        self.assertEqual(credit._filter, {'user_id': '2'})
        self.assertEqual(credit._doc, {'$inc': {'DTEM': 10}})
        self.assertTrue(tx.call_args.kwargs['extra']['gift'])
        self.user.send.assert_not_awaited()
        self.system.tip_dm_enabled.assert_awaited_once_with(2)
        self.assertEqual(self.ctx.send.await_count, 1)

    async def test_insufficient_balance_never_credits_or_sends_gift(self):
        self.wallets.find_one_and_update.return_value = None
        self.wallets.find_one.return_value = {'DTEM': 2}
        with patch('cogs.tip.send_gift_card', new_callable=AsyncMock) as card:
            await TipSystem.gift.callback(self.system, self.ctx, self.user, 10, 'DTEM')
        self.wallets.bulk_write.assert_not_called()
        card.assert_not_awaited()
        self.assertIn('Insufficient Balance', self.ctx.send.call_args.args[0])

    async def test_regular_tip_keeps_its_existing_receipt_and_notifications(self):
        self.system._resolve_recipients = AsyncMock(return_value=[self.user])
        self.system.send_dm_notification = AsyncMock()
        with patch('cogs.tip.get_token_price', new_callable=AsyncMock, return_value=0), \
             patch('cogs.tip.create_onchain_tx', new_callable=AsyncMock, return_value='receipt') as tx, \
             patch('tools.event_webhooks.dispatch_event', new_callable=AsyncMock), \
             patch('cogs.tip.send_gift_card', new_callable=AsyncMock) as card:
            await TipSystem.tip.callback(self.system, self.ctx, recipient='<@2>', amount=10, token='DTEM')
        self.assertIn('tipped', self.ctx.send.call_args.args[0])
        self.system.send_dm_notification.assert_awaited_once()
        card.assert_not_awaited()
        self.assertEqual(tx.call_args.kwargs['extra'], {"recipient_ids": ["2"], "amount_per_recipient": 10.0})
        self.wallets.bulk_write.assert_called_once()

    async def test_gift_dm_on_sends_the_receipt(self):
        self.system.tip_dm_enabled.return_value = True
        with patch('cogs.tip.get_token_price', new_callable=AsyncMock, return_value=0), \
             patch('cogs.tip.create_onchain_tx', new_callable=AsyncMock, return_value='receipt'), \
             patch('tools.event_webhooks.dispatch_event', new_callable=AsyncMock):
            await TipSystem.gift.callback(self.system, self.ctx, self.user, 10, 'DTEM')
        self.user.send.assert_awaited_once()
        self.assertIn('GIFT', self.user.send.call_args.kwargs['embed'].title)

    async def test_art_failure_does_not_repeat_transfer(self):
        with patch('cogs.tip.get_token_price', new_callable=AsyncMock, return_value=0), \
             patch('cogs.tip.create_onchain_tx', new_callable=AsyncMock, return_value='receipt'), \
             patch('tools.event_webhooks.dispatch_event', new_callable=AsyncMock), \
             patch('tools.gift_ui.render_gift_card', side_effect=OSError('missing')):
            with self.assertLogs('tools.gift_ui', level='ERROR'):
                await TipSystem.gift.callback(self.system, self.ctx, self.user, 10, 'DTEM')
        self.wallets.find_one_and_update.assert_called_once()
        self.wallets.bulk_write.assert_called_once()
        self.assertNotIn('file', self.ctx.send.call_args.kwargs)

    async def test_attachment_permission_fallback_and_safe_mentions(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        self.ctx.send.side_effect = [error, SimpleNamespace(attachments=[])]
        embed = await send_gift_card(self.ctx, self.user, 10, 'DTEM', 8, '@everyone **Happy birthday!**')
        self.assertFalse(embed.image.url)
        self.assertFalse(self.ctx.send.call_args.kwargs['allowed_mentions'].everyone)
        self.assertNotIn('file', self.ctx.send.call_args.kwargs)
        self.assertIn('@\u200beveryone', embed.fields[1].value)

    async def test_card_size_and_full_message_in_embed(self):
        buffer = render_gift_card('Dairyum', 'A friend', .00000001, 'DTEM', 8, 'a' * 200)
        self.assertEqual(buffer.tell(), 0)
        self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
        with Image.open(buffer) as image:
            self.assertEqual(image.size, (1200, 480))
        embed = gift_embed(self.sender, self.user, .00000001, 'DTEM', 8, 'a' * 200)
        self.assertEqual(embed.fields[1].value, 'a' * 200)
        self.assertIn('0.00000001 DTEM', embed.fields[0].value)
