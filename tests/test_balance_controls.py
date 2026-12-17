import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import discord

from tools.balance_controls import BalancePaginationView


def wallet(size):
    rows = [dict(symbol='NOVO' if i == 0 else f'T{i}', name=f'Token {i}', amount=i,
                 blockchain=f'net{i:02}', usd_value=size - i if i else 0, price=1, precision=4)
            for i in range(size)]
    formatter = NS(format_balance=lambda a, p: str(a), format_usd=lambda a: str(a))
    return BalancePaginationView(NS(author=NS(id=42)), rows, 4321, {}, formatter)


def click(value=None):
    return NS(user=NS(id=42), data={'values': [value]},
              response=NS(edit_message=AsyncMock(), send_modal=AsyncMock()))


class BalanceControlsTests(unittest.IsolatedAsyncioTestCase):
    async def press(self, view, label):
        button = next(item for item in view.children if item.label == label)
        self.assertFalse(button.disabled)
        await button.callback(click())
        self.assertEqual(len(view.to_components()), 1)

    async def choose(self, view, value):
        if isinstance(view.children[0], discord.ui.Button):
            await self.press(view, 'Options')
        menu, = view.children
        self.assertIsInstance(menu, discord.ui.Select)
        self.assertLessEqual(len(menu.options), 25)
        self.assertIn(value, [opt.value for opt in menu.options])
        event = click(value)
        await menu.callback(event)
        self.assertEqual(len(view.to_components()), 1)
        return event

    async def test_one_row_on_both_pages_and_no_arrows_for_one_page(self):
        self.assertEqual([b.label for b in wallet(8).children], ['Options'])
        view = wallet(12)
        self.assertEqual([b.label for b in view.children], ['Previous', 'Options', 'Next'])
        self.assertTrue(view.children[0].disabled)
        await self.press(view, 'Next')
        self.assertEqual(view.current_page, 1)
        self.assertTrue(view.children[-1].disabled)
        await self.choose(view, 'back')
        self.assertEqual(view.current_page, 1)
        await self.press(view, 'Previous')
        self.assertEqual(view.current_page, 0)

    async def test_network_pages_sorting_and_privacy_survive_menu_changes(self):
        view = wallet(48)
        await self.choose(view, 'last')
        self.assertEqual(view.current_page, 5)
        await self.choose(view, 'mask')
        self.assertEqual(view.current_page, 5)
        await self.choose(view, 'first')
        self.assertEqual(view.current_page, 0)
        await self.choose(view, 'sort')
        self.assertEqual(view.rows()[0]['symbol'], 'T47')
        await self.choose(view, 'networks')
        await self.choose(view, 'more')
        await self.choose(view, 'network:26')
        self.assertEqual(view.network, 'net26')
        self.assertEqual([b.label for b in view.children], ['Options'])
        await self.choose(view, 'novo')
        self.assertIn('No matches', view.get_embed_for_page(0).description)
        await self.choose(view, 'reset')
        self.assertEqual(len(view.rows()), 48)
        self.assertEqual(view.order, 'value')
        self.assertNotIn('4321', str(view.get_embed_for_page(0).to_dict()))
        await self.choose(view, 'mask')
        self.assertIn('4321', view.get_embed_for_page(0).footer.text)

    async def test_search_and_zero_balance_filter(self):
        view = wallet(10)
        await self.choose(view, 'zero')
        self.assertEqual(len(view.rows()), 9)
        await self.choose(view, 'zero')
        event = await self.choose(view, 'search')
        modal = event.response.send_modal.call_args.args[0]
        modal.query._value = 'NOVO'  # Text submitted by Discord, not the initial placeholder.
        await modal.on_submit(click())
        self.assertEqual([row['symbol'] for row in view.rows()], ['NOVO'])
        self.assertEqual([b.label for b in view.children], ['Options'])
