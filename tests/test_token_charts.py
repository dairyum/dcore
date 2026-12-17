import io
import time
import unittest
from types import SimpleNamespace
from urllib.parse import unquote
from unittest.mock import AsyncMock, Mock, patch
import discord

from cogs.tracker import PriceTracker
from tools.token_charts import matching_pools, wax_chart, clean_points, _pool_cache, _chart_cache


ADDRESS = 'NOVO-wax-tokens.novo'


def pool(address='swap.alcor:900', side='quote', liquidity='10000', target=ADDRESS):
    return {'id': 'wax_' + address, 'attributes': {'address': address, 'name': 'NOVO / WAX',
        'reserve_in_usd': liquidity, 'base_token_price_usd': '0.03', 'quote_token_price_usd': '0.0002',
        'price_change_percentage': {'h24': '5'}, 'volume_usd': {'h24': '100'}},
        'relationships': {'base_token': {'data': {'id': 'wax_' + (target if side == 'base' else 'WAX-wax-eosio.token')}},
                          'quote_token': {'data': {'id': 'wax_' + (target if side == 'quote' else 'WAX-wax-eosio.token')}}}}


class Response:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    async def __aenter__(self): return self
    async def __aexit__(self, *args): return False
    async def json(self): return self.body


class TokenChartTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _pool_cache.clear()
        _chart_cache.clear()

    async def test_exact_contract_and_quote_side_are_used_for_historical_prices(self):
        clock = int(time.time())
        payload = {'data': [pool(target='NOVO-wax-wrong.token', liquidity='99999999'), pool(),
                            pool(address='swap.alcor:901', side='base', liquidity='1')]}
        history = {'meta': {'quote': {'address': ADDRESS}}, 'data': {'attributes': {'ohlcv_list': [
            [clock, .1, .1, .1, .0003, 1], [clock - 600, .1, .1, .1, .0002, 1],
            [clock - 9000, .1, .1, .1, 999, 1]]}}}
        session = SimpleNamespace(get=Mock(side_effect=lambda url, **kw: Response(payload if url.endswith('/pools') else history)))
        result = await wax_chart(session, 'NOVO', 'tokens.novo', {}, 1)
        self.assertEqual(result['prices'], [.0002, .0003])
        self.assertEqual(result['price'], .0002, 'Must use NOVO price, not the WAX base token price')
        self.assertIsNone(result['change24'], 'Base-token changes do not describe the quote token')
        self.assertEqual(result['pool_address'], 'swap.alcor:900')
        url, = session.get.call_args.args
        self.assertIn('/swap.alcor:900/ohlcv/minute', unquote(url))
        self.assertEqual(session.get.call_args.kwargs['params']['token'], 'quote')
        self.assertEqual(session.get.call_args.kwargs['params']['currency'], 'usd')
        await wax_chart(session, 'NOVO', 'tokens.novo', {}, 1)
        self.assertEqual(session.get.call_count, 2, 'Identical chart requests should reuse the short cache')

    async def test_response_for_another_token_is_not_plotted(self):
        clock = int(time.time())
        history = {'meta': {'quote': {'address': 'WAX-wax-eosio.token'}},
                   'data': {'attributes': {'ohlcv_list': [[clock, 1, 1, 1, 1, 1], [clock - 60, 1, 1, 1, 1, 1]]}}}
        session = SimpleNamespace(get=Mock(side_effect=lambda url, **kw: Response({'data': [pool()]} if url.endswith('/pools') else history)))
        self.assertIsNone(await wax_chart(session, 'NOVO', 'tokens.novo', {}, 1))

    async def test_missing_pool_does_not_construct_a_pool_from_a_spot_market_id(self):
        session = SimpleNamespace(get=Mock(return_value=Response({'data': []})))
        self.assertIsNone(await wax_chart(session, 'NOVO', 'tokens.novo', {}, 24))
        self.assertEqual(session.get.call_count, 1)

    async def test_historical_png_is_attached_to_embed_image_below_its_fields(self):
        clock = int(time.time() * 1000)
        series = {'timestamps': [clock - 300000, clock], 'prices': [.0002, .0003], 'source': 'geckoterminal.com',
            'currency': 'USD', 'market': 'NOVO / WAX', 'url': 'https://www.geckoterminal.com/wax/pools/swap.alcor:900',
            'price': .0003, 'change24': None, 'volume': 100, 'price_time': int(time.time())}
        message = SimpleNamespace(edit=AsyncMock())
        cog = PriceTracker(SimpleNamespace())
        with patch('cogs.tracker.wax_chart', AsyncMock(return_value=series)), \
             patch('cogs.tracker.build_chart_png', return_value=io.BytesIO(b'\x89PNG\r\n\x1a\nfixture')):
            await cog.render_period(message, {'symbol': 'NOVO', 'blockchain': 'wax', 'contract': 'tokens.novo'}, 1, 42)
        sent = message.edit.call_args.kwargs
        self.assertEqual(len(sent['attachments']), 1)
        self.assertEqual(sent['embed'].image.url, 'attachment://' + sent['attachments'][0].filename)
        self.assertTrue(sent['embed'].fields)
        self.assertFalse(sent['embed'].thumbnail.url)
        self.assertIn('1h', sent['attachments'][0].filename)
        self.assertEqual({field.name: field.value for field in sent['embed'].fields}['Chart source'], 'geckoterminal.com')

    async def test_no_history_does_not_display_a_sample_chart(self):
        message = SimpleNamespace(edit=AsyncMock())
        cog = PriceTracker(SimpleNamespace())
        with patch('cogs.tracker.wax_chart', AsyncMock(return_value=None)), \
             patch('cogs.tracker.alcor_token_info', AsyncMock(return_value={'usd_price': .001})), \
             patch('cogs.tracker._get_alcor_market', AsyncMock(return_value=None)), \
             patch('cogs.tracker.build_chart_png') as plot:
            await cog.render_period(message, {'symbol': 'NOVO', 'blockchain': 'wax', 'contract': 'tokens.novo'}, 1, 42)
        plot.assert_not_called()
        self.assertEqual(message.edit.call_args.kwargs['attachments'], [])
        self.assertFalse(message.edit.call_args.kwargs['embed'].image.url)

    async def test_attachment_permission_failure_explains_how_to_enable_the_image(self):
        clock = int(time.time() * 1000)
        series = {'timestamps': [clock - 60000, clock], 'prices': [.001, .002], 'source': 'geckoterminal.com',
            'currency': 'USD', 'market': 'NOVO / WAX', 'url': 'https://www.geckoterminal.com/wax/pools/swap.alcor:900',
            'price': .002, 'change24': None, 'volume': 0, 'price_time': int(time.time())}
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing Attach Files')
        message = SimpleNamespace(edit=AsyncMock(side_effect=[error, None]))
        with patch('cogs.tracker.wax_chart', AsyncMock(return_value=series)), \
             patch('cogs.tracker.build_chart_png', return_value=io.BytesIO(b'PNG fixture')):
            await PriceTracker(SimpleNamespace()).render_period(message, {'symbol': 'NOVO', 'blockchain': 'wax'}, 1, 42)
        fields = {field.name: field.value for field in message.edit.call_args.kwargs['embed'].fields}
        self.assertIn('Attach Files', fields['Chart image could not be attached'])
        self.assertEqual(message.edit.call_args.kwargs['attachments'], [])

    def test_invalid_or_out_of_window_points_are_not_fabricated(self):
        ts, prices = clean_points([0, 8000000, 9000000, 9000001, 9000002], [999, '1.5', float('nan'), None, -1],
                                  1, now_ms=9000010)
        self.assertEqual((ts, prices), ([8000000], [1.5]))
