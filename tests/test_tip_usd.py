import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cogs.tip import TipSystem, UsdTipConfirmView, parse_tip_amount, usd_to_token


class ParseAmountTests(unittest.TestCase):
    def test_plain_and_dollar_amounts(self):
        self.assertEqual(parse_tip_amount(10), (10.0, None))
        self.assertEqual(parse_tip_amount('2.5'), (2.5, None))
        for text in ('$5', '$ 5', '5$', '5usd', '5 USD', ' $5.00 '):
            self.assertEqual(parse_tip_amount(text), (None, 5.0), text)

    def test_invalid_amounts(self):
        for value in (None, 'abc', '$', '$-5', '-$5', '5 eur', 'nan', 'inf', float('nan'), float('inf')):
            self.assertEqual(parse_tip_amount(value), (None, None), value)

    def test_conversion_rounds_down_to_precision(self):
        self.assertEqual(usd_to_token(5, 0.003, 8), 1666.66666666)
        self.assertEqual(usd_to_token(1, 3, 2), 0.33)


class UsdTipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sender = SimpleNamespace(id=1, mention='<@1>', display_name='Dairyum', bot=False)
        self.user = SimpleNamespace(id=2, mention='<@2>', display_name='A friend', bot=False, send=AsyncMock())
        self.wallets = Mock()
        self.wallets.find_one_and_update.return_value = {'user_id': '1', 'BAN': 900}
        self.bot = SimpleNamespace(tokens=[{'symbol': 'BAN', 'precision': 8, 'blockchain': 'banano'}],
                                   wallets_collection=self.wallets, transactions_collection=Mock())
        self.ctx = SimpleNamespace(bot=self.bot, author=self.sender, guild=SimpleNamespace(id=3),
                                   channel=SimpleNamespace(id=4), interaction=None, send=AsyncMock())
        self.system = TipSystem(self.bot)
        self.system._resolve_recipients = AsyncMock(return_value=[self.user])
        self.system.send_dm_notification = AsyncMock()
        self.system.send_log_message = AsyncMock()

    async def _tip(self, amount, price=0.005, confirmed=True):
        self.system._confirm_usd_tip = AsyncMock(return_value=confirmed)
        with patch('cogs.tip.get_token_price', new_callable=AsyncMock, return_value=price), \
             patch('cogs.tip.create_onchain_tx', new_callable=AsyncMock, return_value='receipt'), \
             patch('tools.event_webhooks.dispatch_event', new_callable=AsyncMock):
            await TipSystem.tip.callback(self.system, self.ctx, recipient='<@2>', amount=amount, token='ban')

    async def test_dollar_tip_converts_confirms_and_charges_token_amount(self):
        await self._tip('$5')
        self.system._confirm_usd_tip.assert_awaited_once()
        self.assertEqual(self.system._confirm_usd_tip.call_args.args[1:4], (1000.0, 'BAN', (5.0, 0.005)))
        self.wallets.find_one_and_update.assert_called_once_with(
            {'user_id': '1', 'BAN': {'$gte': 1000.0}}, {'$inc': {'BAN': -1000.0}}, return_document=True)
        self.assertIn('≈ $5.00', self.ctx.send.call_args.args[0])

    async def test_cancelled_dollar_tip_never_charges(self):
        await self._tip('$5', confirmed=False)
        self.wallets.find_one_and_update.assert_not_called()
        self.wallets.bulk_write.assert_not_called()

    async def test_missing_price_never_charges(self):
        await self._tip('$5', price=0)
        self.system._confirm_usd_tip.assert_not_awaited()
        self.wallets.find_one_and_update.assert_not_called()
        self.assertIn('no USD price', self.ctx.send.call_args.args[0])

    async def test_invalid_amount_never_charges(self):
        await self._tip('five')
        self.wallets.find_one_and_update.assert_not_called()
        self.assertIn('Invalid amount', self.ctx.send.call_args.args[0])

    async def test_token_amount_tip_skips_confirmation(self):
        await self._tip('10')
        self.system._confirm_usd_tip.assert_not_awaited()
        self.wallets.find_one_and_update.assert_called_once()

    async def test_only_sender_can_press_buttons(self):
        view = UsdTipConfirmView(author_id=1)
        stranger = SimpleNamespace(user=SimpleNamespace(id=99),
                                   response=SimpleNamespace(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(stranger))
        self.assertTrue(await view.interaction_check(SimpleNamespace(user=SimpleNamespace(id=1))))
        self.assertFalse(view.confirmed)


if __name__ == '__main__':
    unittest.main()
