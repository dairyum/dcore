import asyncio
import io
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cogs.tracker import PriceTracker, PricePeriodView, alcor_chart_with_fallback


class PricePeriodTests(unittest.IsolatedAsyncioTestCase):
    async def test_controls_are_owner_scoped_and_request_exact_period(self):
        cog = SimpleNamespace(render_period=AsyncMock())
        token = {'symbol': 'NOVO'}
        view = PricePeriodView(cog, token, 42, 24)
        self.assertEqual([button.label for button in view.children], ['1h', '24h', '7d'])
        self.assertTrue(view.children[1].disabled)
        interaction = SimpleNamespace(user=SimpleNamespace(id=99), message=object(),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()))
        await view.children[0].callback(interaction)
        cog.render_period.assert_not_awaited()
        interaction.user.id = 42
        await view.children[2].callback(interaction)
        cog.render_period.assert_awaited_once_with(interaction.message, token, 168, 42)

    async def test_fallback_does_not_replace_a_one_hour_request_with_longer_history(self):
        points = ([1, 2, 3, 4, 5, 6], [1] * 6)
        with patch('cogs.tracker.alcor_chart', AsyncMock(return_value=points)) as api:
            await alcor_chart_with_fallback(object(), 'market', 1, hours=1)
        self.assertEqual(api.await_args.kwargs['hours'], 1)
        self.assertEqual(api.await_args.kwargs['resolution'], 1)

    async def test_render_clips_history_and_labels_native_wax_prices(self):
        cog = PriceTracker(SimpleNamespace())
        message = SimpleNamespace(edit=AsyncMock())
        clock = time.time() * 1000
        points = ([clock - 7200000, clock - 1800000, clock], [999, .1, .2], 'alcor.exchange')
        with patch('cogs.tracker.alcor_token_info', AsyncMock(return_value={'usd_price': .005, 'change24': 1})), \
             patch('cogs.tracker.wax_chart', AsyncMock(return_value=None)), \
             patch('cogs.tracker._get_alcor_market', AsyncMock(return_value={'ticker_id': 'novo-wax', 'id': 7})), \
             patch('cogs.tracker.alcor_chart_with_fallback', AsyncMock(return_value=points)), \
             patch('cogs.tracker.build_chart_png', return_value=io.BytesIO(b'offline fixture')) as chart:
            await cog.render_period(message, {'symbol': 'NOVO', 'blockchain': 'wax', 'contract': 'novopangeaio'}, 1, 42)
        self.assertEqual(chart.call_args.args[1], [.1, .2])
        self.assertEqual(chart.call_args.args[-2:], ('1h', 'WAX'))
        embed = message.edit.call_args.kwargs['embed']
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields['Selected period'], '1h')
        self.assertEqual(fields['Chart source'], 'alcor.exchange')
        self.assertIn('Price fetched', fields)

    async def test_coingecko_fetches_seven_days_for_week_chart(self):
        cog = PriceTracker(SimpleNamespace())
        message = SimpleNamespace(edit=AsyncMock())
        with patch('cogs.tracker.cg_price_and_change', AsyncMock(return_value=(2, 1))), \
             patch('cogs.tracker.cg_chart', AsyncMock(return_value=(None, None))) as api:
            await cog.render_period(message, {'symbol': 'WAX', 'blockchain': 'wax'}, 168, 42)
        self.assertEqual(api.await_args.kwargs['days'], 7)

    async def test_only_price_display_can_fall_back_to_a_dated_quote(self):
        cog = PriceTracker(SimpleNamespace())
        message = SimpleNamespace(edit=AsyncMock())
        token = {'symbol': 'WAX', 'blockchain': 'wax'}
        with patch('cogs.tracker.cg_price_and_change', AsyncMock(return_value=(2, 1))), \
             patch('cogs.tracker.cg_chart', AsyncMock(return_value=(None, None))), \
             patch('cogs.tracker.time.time', return_value=1000):
            await cog.render_period(message, token, 24, 42)
        with patch('cogs.tracker.cg_price_and_change', AsyncMock(return_value=(0, 0))), \
             patch('cogs.tracker.cg_chart', AsyncMock(return_value=(None, None))), \
             patch('cogs.tracker.time.time', return_value=1120):
            await cog.render_period(message, token, 24, 42)
            self.assertIsNone(await cog.alert_quote(token))
        fields = {field.name: field.value for field in message.edit.call_args.kwargs['embed'].fields}
        self.assertEqual(fields['Price fetched'], '<t:1000:R>')
        self.assertIn('last known price', fields['Market status'])
