import ast
import asyncio
import logging
import random
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from PIL import Image

from tools.tiprain_ui import (rain_embed, drop_embed, summary_embed, reminder_embed,
    setup_embed, render_rain_card, send_rain_card, close_rain_status, RainActionsView)


class RainUITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace()
        self.owner = SimpleNamespace(id=42, display_name='Dairyum', mention='<@42>')
        self.token = {'symbol': 'DTEM', 'precision': 8}
        self.channel = SimpleNamespace(id=1, mention='<#1>', send=AsyncMock(return_value='sent'))

    async def test_event_card_and_artwork_use_real_parameters(self):
        embed = rain_embed(self.bot, self.token, self.owner, self.channel, 5, .1, 1, 10, 30)
        self.assertIn('10 DTEM', embed.fields[0].value)
        self.assertIn('30s', embed.fields[2].value)
        self.assertLess(len(embed), 1500)
        for finished in (False, True):
            buffer = render_rain_card('Dairyum', self.token, 10, 5, 30, finished=finished, drops=8, winners=4)
            self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
            with Image.open(buffer) as image:
                self.assertEqual(image.size, (1200, 480))

    async def test_only_referenced_art_is_attached(self):
        embed = rain_embed(self.bot, self.token, self.owner, self.channel, 5, .1, 1, 10, 30)
        await send_rain_card(self.channel, embed,
            artwork=dict(host='Dairyum', token=self.token, amount=10, duration=5, interval=30))
        files = self.channel.send.call_args.kwargs['files']
        self.assertEqual([file.filename for file in files], ['dcore-tiprain.png'])
        self.assertEqual(embed.image.url, 'attachment://dcore-tiprain.png')
        self.assertNotIn('ephemeral', self.channel.send.call_args.kwargs)

    async def test_summary_distinguishes_refunded_and_failed_returns(self):
        okay = summary_embed(self.bot, self.token, self.owner, 4, 5, 3, 6)
        self.assertTrue(any(field.name == 'Returned to host' for field in okay.fields))
        failed = summary_embed(self.bot, self.token, self.owner, 4, 5, 3, 6, returned=False, failed=.5)
        self.assertIn('review needed', failed.title)
        self.assertTrue(any(field.name == 'Return needs attention' for field in failed.fields))
        self.assertTrue(any(field.name == 'Uncredited drops' for field in failed.fields))

    async def test_closed_status_clears_old_image_without_changing_summary(self):
        message = SimpleNamespace(edit=AsyncMock())
        view = RainActionsView(self.bot)
        embed = summary_embed(self.bot, self.token, self.owner, 10, 10, 5, 0)
        embed.set_image(url='attachment://dcore-tiprain.png')
        await close_rain_status(message, embed, view)
        self.assertEqual(message.edit.call_args.kwargs['attachments'], [])
        self.assertFalse(message.edit.call_args.kwargs['embed'].image.url)
        self.assertTrue(embed.image.url)
        self.assertTrue(view.is_finished())


class RainFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / 'cogs' / 'tiprain.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == 'start_rain')

        class Clock:
            tick = 0
            step = 1

            @classmethod
            def now(cls, tz=None):
                cls.tick += cls.step
                return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=cls.tick)

        self.clock = Clock
        self.send = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock()))
        self.close = AsyncMock()
        ns = dict(discord=discord, datetime=Clock, timedelta=timedelta, timezone=timezone,
            asyncio=asyncio, random=random, defaultdict=defaultdict,
            create_onchain_tx=AsyncMock(return_value='tx'), RAIN_BLACKLIST={'1005571216679112775'},
            rain_embed=rain_embed, drop_embed=drop_embed, summary_embed=summary_embed,
            reminder_embed=reminder_embed, RainActionsView=RainActionsView,
            send_rain_card=self.send, close_rain_status=self.close)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), 'exec'), ns)
        self.run_rain = ns['start_rain']
        self.token = {'symbol': 'DTEM', 'precision': 8}
        self.winner = SimpleNamespace(id=7, name='Player', display_name='Player', mention='<@7>', bot=False)
        self.owner = SimpleNamespace(id=42, name='Host', display_name='Host', mention='<@42>')
        self.channel = SimpleNamespace(id=1, mention='<#1>', send=AsyncMock())
        bot = SimpleNamespace(wallets_collection=SimpleNamespace(find_one=lambda q: {'nft_verified': False}),
                              transactions_collection=object(), wait_for=AsyncMock(side_effect=[
                                  SimpleNamespace(author=self.winner), asyncio.TimeoutError()]))
        self.cog = SimpleNamespace(bot=bot, get_token_info=lambda symbol: self.token,
            update_user_balance=AsyncMock(return_value=True), log_to_mongodb=AsyncMock(),
            log_transaction=AsyncMock(), format_quantity=lambda amount, symbol: f'{amount} {symbol}')
        self.ctx = SimpleNamespace(author=self.owner,
            guild=SimpleNamespace(id=2, get_member=lambda user: self.winner), send=AsyncMock())

    async def test_successful_drop_keeps_payout_and_winner_notification(self):
        await self.run_rain(self.cog, self.ctx, self.channel, 'DTEM', 50, 1, 1, 1, 5)
        calls = [call.args for call in self.cog.update_user_balance.await_args_list]
        self.assertEqual(calls, [('42', 'DTEM', -1), ('7', 'DTEM', 1)])
        self.assertEqual(self.channel.send.call_args.kwargs['content'], '<@7>')
        summary = self.send.call_args.args[1]
        self.assertIn('1 DTEM', summary.fields[0].value)
        self.assertEqual(summary.fields[1].value, '1')
        self.close.assert_awaited_once()

    async def test_no_activity_returns_unspent_tokens(self):
        self.clock.step = 100
        await self.run_rain(self.cog, self.ctx, self.channel, 'DTEM', 1, .1, 1, 10, 5)
        calls = [call.args for call in self.cog.update_user_balance.await_args_list]
        self.assertEqual(calls, [('42', 'DTEM', -10), ('42', 'DTEM', 10)])
        summary = self.send.call_args.args[1]
        self.assertIn('0 DTEM', summary.fields[0].value)
        self.assertTrue(any(field.name == 'Returned to host' for field in summary.fields))

    async def test_failed_credit_is_not_reported_as_delivered(self):
        self.cog.update_user_balance.side_effect = [True, False]
        await self.run_rain(self.cog, self.ctx, self.channel, 'DTEM', 50, 1, 1, 1, 5)
        summary = self.send.call_args.args[1]
        self.assertIn('0 DTEM', summary.fields[0].value)
        self.assertIn('review needed', summary.title)
        self.assertTrue(any(field.name == 'Uncredited drops' for field in summary.fields))


if __name__ == '__main__':
    unittest.main()
