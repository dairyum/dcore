import ast
import asyncio
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import price
from tools.wax_prices import positive_price, wax_token_ids, token_price, pool_price, wax_cache_key


ADDRESS = 'DTEM-wax-tempestgame1'


def pool(address=ADDRESS, value='0.02', liquidity='100', quote=False):
    base_id, quote_id = f'wax_{address}', 'wax_WAX-wax-eosio.token'
    if quote:
        base_id, quote_id = quote_id, base_id
    return {
        'attributes': {'base_token_price_usd': '99' if quote else value,
                       'quote_token_price_usd': value if quote else '0.006',
                       'reserve_in_usd': liquidity,
                       'price_change_percentage': {'h24': '12'}},
        'relationships': {'base_token': {'data': {'id': base_id}},
                          'quote_token': {'data': {'id': quote_id}}},
    }


class Response:
    def __init__(self, status=200, data=None):
        self.status = status
        self.status_code = status
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class WaxPriceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        price.price_cache.clear()
        price._source_status.clear()
        self.session = Mock()
        self.session_patch = patch.object(price, 'get_session', AsyncMock(return_value=self.session))
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.addCleanup(price.price_cache.clear)

    async def test_alcor_valid_price_has_priority_and_is_cached(self):
        self.session.get.return_value = Response(data={'usd_price': '0.05'})
        self.assertEqual(await price.get_wax_price('DTEM'), 0.05)
        self.assertEqual(await price.get_wax_price('DTEM'), 0.05)
        self.session.get.assert_called_once()

    async def test_alcor_failures_use_geckoterminal(self):
        failures = [Response(503), asyncio.TimeoutError(),
                    Response(data=ValueError('bad JSON')),
                    *[Response(data={'usd_price': value})
                      for value in (None, 0, -1, 'NaN', 'Infinity', 'bad')]]
        for failure in failures:
            with self.subTest(failure=failure):
                price.price_cache.clear()
                self.session.get.side_effect = [failure, Response(data={
                    'data': {'attributes': {'price_usd': '0.03'}}})]
                self.assertEqual(await price.get_wax_price('DTEM'), 0.03)
                self.assertTrue(self.session.get.call_args.args[0].endswith(ADDRESS))

    async def test_null_token_price_uses_matching_pool_quote_price(self):
        self.session.get.side_effect = [Response(500), Response(data={
            'data': {'attributes': {'price_usd': None}}}),
            Response(data={'data': [pool(quote=True)]})]
        self.assertEqual(await price.get_wax_price('DTEM'), 0.02)
        self.assertTrue(self.session.get.call_args.args[0].endswith(f'{ADDRESS}/pools'))

    async def test_failed_token_endpoint_still_tries_pools(self):
        self.session.get.side_effect = [Response(503), Response(404),
                                        Response(data={'data': [pool()]})]
        self.assertEqual(await price.get_wax_price('DTEM'), 0.02)

    async def test_total_failure_is_cached_briefly_and_recovers(self):
        with patch.object(price.time, 'time', return_value=1000):
            self.session.get.side_effect = [Response(500), Response(429)]
            self.assertEqual(await price.get_wax_price('DTEM'), 0)
        with patch.object(price.time, 'time', return_value=1020):
            self.assertEqual(await price.get_wax_price('DTEM'), 0)
            # A rate-limited provider is paused before its pool fallback runs.
            self.assertEqual(self.session.get.call_count, 2)
        with patch.object(price.time, 'time', return_value=1046):
            self.session.get.side_effect = [Response(data={'usd_price': '0.04'})]
            self.assertEqual(await price.get_wax_price('DTEM'), 0.04)

    async def test_configured_contract_supports_unlisted_tokens(self):
        self.session.get.side_effect = [Response(500), Response(data={
            'data': {'attributes': {'price_usd': '0.01'}}})]
        self.assertEqual(await price.get_token_price({
            'symbol': 'NEW', 'blockchain': 'wax', 'contract': 'token.new'}), 0.01)
        self.assertTrue(self.session.get.call_args.args[0].endswith('NEW-wax-token.new'))

    async def test_same_symbol_different_contract_does_not_share_price(self):
        self.session.get.side_effect = [Response(data={'usd_price': '1'}),
                                       Response(data={'usd_price': '2'})]
        self.assertEqual(await price.get_wax_price('DTEM'), 1)
        self.assertEqual(await price.get_wax_price('DTEM', 'other.token'), 2)


class WaxParsingTests(unittest.TestCase):
    def test_pool_uses_highest_liquidity_matching_valid_price(self):
        payload = {'data': [pool(value='0.01'), pool(value='0.02', liquidity='200'),
                            pool('OTHER-wax-other.token', '1000', '100000'),
                            pool(value='NaN', liquidity='300'), None]}
        self.assertEqual(pool_price(payload, ADDRESS), (0.02, 12.0))
        self.assertEqual(pool_price({'data': [pool(quote=True)]}, ADDRESS), (0.02, None))

    def test_invalid_numbers_and_payloads_are_not_prices(self):
        for value in (None, '', 'NaN', 'Infinity', -1, 0, {}, []):
            self.assertEqual(positive_price(value), 0)
        for payload in (None, {}, {'data': None}, {'data': {'attributes': None}}):
            self.assertEqual(token_price(payload), 0)

    def test_wax_identifiers_and_contract_cache_keys(self):
        self.assertEqual(wax_token_ids('dtem', None, price.WAX_TOKENS),
                         ('dtem-tempestgame1', ADDRESS))
        self.assertEqual(wax_token_ids('DTEM', 'None', price.WAX_TOKENS),
                         ('dtem-tempestgame1', ADDRESS))
        self.assertEqual(wax_token_ids('NEW', '../bad', price.WAX_TOKENS), (None, None))
        self.assertNotEqual(wax_cache_key('DTEM', None, price.WAX_TOKENS),
                            wax_cache_key('DTEM', 'other.token', price.WAX_TOKENS))


class DashboardWaxPriceTests(unittest.TestCase):
    def setUp(self):
        # Exercise the dashboard's real fetch function without starting Flask/MongoDB.
        source = Path(__file__).resolve().parents[1] / 'dashboard' / 'app.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'fetch_wax_price')
        self.requests = Mock()
        ns = dict(requests=self.requests, math=math, positive_price=positive_price,
                  wax_token_ids=wax_token_ids, token_price=token_price, pool_price=pool_price,
                  ALCOR_WAX_TOKENS=price.WAX_TOKENS)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), 'exec'), ns)
        self.fetch = ns['fetch_wax_price']

    def response(self, data, status=200):
        return SimpleNamespace(status_code=status, json=lambda: data)

    def test_alcor_price_survives_invalid_change(self):
        self.requests.get.return_value = self.response({'usd_price': '0.05', 'change24': 'bad'})
        self.assertEqual(self.fetch('DTEM'), (0.05, None))
        self.requests.get.assert_called_once()

    def test_alcor_failure_uses_geckoterminal_token_price(self):
        self.requests.get.side_effect = [self.response({}, 503),
            self.response({'data': {'attributes': {'price_usd': '0.03'}}})]
        self.assertEqual(self.fetch('DTEM'), (0.03, None))

    def test_null_geckoterminal_token_uses_pools(self):
        self.requests.get.side_effect = [self.response({'usd_price': 0}),
            self.response({'data': {'attributes': {'price_usd': None}}}),
            self.response({'data': [pool()]})]
        self.assertEqual(self.fetch('DTEM'), (0.02, 12.0))

    def test_all_sources_fail_returns_unavailable(self):
        self.requests.get.side_effect = [TimeoutError(), TimeoutError(), TimeoutError()]
        self.assertEqual(self.fetch('DTEM'), (None, None))


if __name__ == '__main__':
    unittest.main()
