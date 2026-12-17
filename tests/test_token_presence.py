import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tools.token_presence import STATUS_TOKENS, find_status_token, price_status, rotate_token_presence


class TokenPresenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_wraps_and_queries_configured_contracts(self):
        tokens = [{'symbol': symbol, 'blockchain': 'wax', 'contract': 'test.token'} for symbol in STATUS_TOKENS]
        bot = SimpleNamespace(tokens=tokens, change_presence=AsyncMock())
        with patch('tools.token_presence.get_token_price', new_callable=AsyncMock, return_value=.0000345) as fetch:
            for index in range(6):
                await rotate_token_presence(bot)
                token = tokens[index % 5]
                fetch.assert_awaited_with(token)
                self.assertEqual(bot.change_presence.call_args.kwargs['activity'].name,
                                 f'{token["symbol"]}: $0.0000345 USD')

    async def test_nkfe_alias_uses_actual_symbol_and_contract(self):
        token = {'symbol': 'NKFE', 'blockchain': 'wax', 'contract': 'real.token'}
        bot = SimpleNamespace(tokens=[token], change_presence=AsyncMock(), _token_presence_index=4)
        with patch('tools.token_presence.get_token_price', new_callable=AsyncMock, return_value=.01) as fetch:
            await rotate_token_presence(bot)
        fetch.assert_awaited_once_with(token)
        self.assertEqual(bot.change_presence.call_args.kwargs['activity'].name, 'NKFE: $0.01 USD')
        exact = {'symbol': 'KNFE', 'blockchain': 'wax'}
        self.assertIs(find_status_token([token, exact], 'KNFE'), exact)

    async def test_price_failure_does_not_stop_rotation(self):
        bot = SimpleNamespace(tokens=[], change_presence=AsyncMock())
        with patch('tools.token_presence.get_token_price', new_callable=AsyncMock,
                   side_effect=TimeoutError('offline')):
            with self.assertLogs('tools.token_presence', level='WARNING'):
                await rotate_token_presence(bot)
        self.assertEqual(bot._token_presence_index, 1)
        self.assertEqual(bot.change_presence.call_args.kwargs['activity'].name, 'DTEM | Price unavailable')

    async def test_missing_token_is_not_queried_as_an_unrelated_asset(self):
        bot = SimpleNamespace(tokens=[], change_presence=AsyncMock(), _token_presence_index=4)
        with patch('tools.token_presence.get_token_price', new_callable=AsyncMock) as fetch:
            await rotate_token_presence(bot)
        fetch.assert_not_awaited()
        self.assertEqual(bot.change_presence.call_args.kwargs['activity'].name, 'KNFE | Price unavailable')

    async def test_price_precision_and_invalid_values(self):
        self.assertEqual(price_status('DTEM', 100), 'DTEM: $100 USD')
        self.assertEqual(price_status('DTEM', 1e-15), 'DTEM: $0.000000000000001 USD')
        for value in (0, -1, None, float('nan'), float('inf')):
            self.assertEqual(price_status('DTEM', value), 'DTEM | Price unavailable')

    async def test_presence_cadence_and_heartbeat_remain_independent(self):
        tree = ast.parse(Path('app.py').read_text(encoding='utf-8-sig'))
        for name, minutes in (('rotate_status', 10), ('update_bot_stats', 5)):
            node = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == name)
            loop = node.decorator_list[0]
            self.assertEqual(next(keyword.value.value for keyword in loop.keywords if keyword.arg == 'minutes'), minutes)
