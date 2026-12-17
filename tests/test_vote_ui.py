import ast
import asyncio
import os
import random
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from tools.ratelimit import is_cooldown_exempt
from tools.vote_ui import (VoteActionsView, vote_state_embed, vote_reward_embed,
                           send_vote_card, edit_vote_state)
from tools.vote_card_gen import render_vote_card


class VoteArtworkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace()
        self.user = SimpleNamespace(id=42, display_name='Player')
        self.ctx = SimpleNamespace(author=self.user, send=AsyncMock(return_value=SimpleNamespace(edit=AsyncMock())))
        self.token = {'symbol': 'DTEM', 'precision': 8, 'blockchain': 'wax'}

    async def test_cards_fit_discord_and_contain_no_unreferenced_icon(self):
        for amount in (None, 0.0123):
            buffer = render_vote_card('Player', amount, 'DTEM', 'WAX Mainnet')
            self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
            with Image.open(buffer) as image:
                self.assertEqual(image.size, (1200, 480))
        view = VoteActionsView(self.bot, self.user, '1234')
        await send_vote_card(self.ctx, vote_state_embed(self.bot), view)
        call = self.ctx.send.call_args.kwargs
        self.assertEqual([f.filename for f in call['files']], ['dcore-vote-card.png'])
        self.assertFalse(call['embed'].thumbnail.url)
        self.assertEqual(view.children[0].url, 'https://top.gg/bot/1234/vote')

    async def test_reward_edit_replaces_old_attachment(self):
        message = SimpleNamespace(edit=AsyncMock(return_value='edited'))
        view = VoteActionsView(self.bot, self.user, '1234', finished=True)
        embed = vote_reward_embed(self.bot, self.user, 0.0123, self.token, 1000)
        await send_vote_card(self.ctx, embed, view, message=message, reward=(0.0123, self.token))
        files = message.edit.call_args.kwargs['attachments']
        self.assertEqual([file.filename for file in files], ['dcore-vote-card.png'])
        self.assertIn('+0.0123 DTEM', embed.fields[0].value)
        self.assertEqual(embed.fields[2].value, '<t:44200:R>')

    async def test_status_updates_reuse_the_embedded_artwork(self):
        view = VoteActionsView(self.bot, self.user, '1234')
        view.artwork = True
        message = SimpleNamespace(edit=AsyncMock())
        embed = vote_state_embed(self.bot, 'not_detected', attempt=2)
        await edit_vote_state(message, embed, view)
        self.assertEqual(embed.image.url, 'attachment://dcore-vote-card.png')
        self.assertNotIn('attachments', message.edit.call_args.kwargs)
        self.assertIn('2/5', embed.fields[0].value)

    async def test_all_states_are_short_and_no_center_or_unsupported_heading(self):
        for state in ('waiting', 'not_detected', 'no_account', 'retry', 'no_account_final',
                      'not_detected_final', 'error', 'unavailable', 'active', 'empty', 'cooldown'):
            embed = vote_state_embed(self.bot, state, ready_at=1000)
            self.assertLess(len(embed), 1000)
            self.assertNotIn('Center', str(embed.to_dict()))
            self.assertNotIn('###', str(embed.to_dict()))


class VoteFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        source = Path(__file__).resolve().parents[1] / 'cogs' / 'vote.py'
        tree = ast.parse(source.read_text(encoding='utf-8-sig'))
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == '_do_vote')
        self.send = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock()))
        self.edit = AsyncMock()
        self.ledger = AsyncMock(return_value='tx')
        self.sleep = AsyncMock()
        ns = dict(time=time, random=random, os=os, asyncio=SimpleNamespace(sleep=self.sleep, get_event_loop=asyncio.get_event_loop),
                  is_cooldown_exempt=is_cooldown_exempt, VOTE_COOLDOWN_SECONDS=43200,
                  VOTE_CONFIRMED='confirmed', VOTE_NOT_DETECTED='not_detected', VOTE_NO_ACCOUNT='no_account',
                  MAX_VOTE_CHECKS=5, VOTE_CHECK_INTERVAL=60, VoteActionsView=VoteActionsView,
                  vote_state_embed=vote_state_embed, vote_reward_embed=vote_reward_embed,
                  send_vote_card=self.send, edit_vote_state=self.edit, create_onchain_tx=self.ledger)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), 'exec'), ns)
        self.run_vote = ns['_do_vote']
        self.token = {'symbol': 'DTEM', 'precision': 8, 'blockchain': 'wax', 'is_reward_eligible': True}
        wallets = Mock()
        wallets.find_one.side_effect = lambda query: {'user_id': 'bot', 'DTEM': 10} if query['user_id'] == 'bot' else {'user_id': query['user_id'], 'vote_block': 0}
        wallets.find_one_and_update.return_value = {'DTEM': 9}
        bot = SimpleNamespace(wallets_collection=wallets, transactions_collection=Mock())
        self.cog = SimpleNamespace(bot=bot, tokens=[self.token], _get_topgg_bot_id=lambda: '1234',
                                   _check_vote=AsyncMock(return_value=('confirmed', {})))
        self.user = SimpleNamespace(id=42, display_name='Player', name='Player')
        self.ctx = SimpleNamespace(author=self.user, guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=2), send=AsyncMock())
        self.env = patch.dict(os.environ, {'TOPGG_TOKEN': 'test-only-token'})
        self.env.start()
        self.addCleanup(self.env.stop)

    async def test_confirmed_vote_pays_once_and_shows_actual_reward(self):
        await self.run_vote(self.cog, self.ctx, self.user, '42')
        self.ledger.assert_awaited_once()
        self.cog.bot.wallets_collection.update_one.assert_called_once()
        self.assertIn('reward', self.send.call_args.kwargs)
        self.assertIn('message', self.send.call_args.kwargs)

    async def test_unconfirmed_vote_never_pays_and_stops_after_five_checks(self):
        self.cog._check_vote.return_value = ('not_detected', None)
        await self.run_vote(self.cog, self.ctx, self.user, '42')
        self.assertEqual(self.cog._check_vote.await_count, 5)
        self.ledger.assert_not_awaited()
        self.cog.bot.wallets_collection.find_one_and_update.assert_not_called()
        self.assertIn('Vote not detected', self.edit.call_args.args[1].title)

    async def test_owner_bypasses_wait_but_still_requires_verified_vote(self):
        self.user.id = 1005571216679112775
        self.cog.bot.wallets_collection.find_one.side_effect = lambda query: {'vote_block': time.time(), 'DTEM': 10}
        self.cog._check_vote.return_value = ('not_detected', None)
        await self.run_vote(self.cog, self.ctx, self.user, str(self.user.id))
        self.assertEqual(self.cog._check_vote.await_count, 5)
        self.ledger.assert_not_awaited()

    async def test_normal_cooldown_does_not_check_or_pay(self):
        self.cog.bot.wallets_collection.find_one.side_effect = None
        self.cog.bot.wallets_collection.find_one.return_value = {'vote_block': time.time()}
        await self.run_vote(self.cog, self.ctx, self.user, '42')
        self.cog._check_vote.assert_not_awaited()
        self.ledger.assert_not_awaited()
        self.assertIn('next reward', self.send.call_args.args[1].description)

    async def test_empty_treasury_leaves_wallet_and_cooldown_unchanged(self):
        self.cog.bot.wallets_collection.find_one.side_effect = lambda query: {'DTEM': 0, 'vote_block': 0}
        await self.run_vote(self.cog, self.ctx, self.user, '42')
        self.cog.bot.wallets_collection.update_one.assert_not_called()
        self.ledger.assert_not_awaited()
        self.assertIn('Reward pool empty', self.edit.call_args.args[1].title)


if __name__ == '__main__':
    unittest.main()
