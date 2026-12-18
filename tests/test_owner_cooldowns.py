import ast
import asyncio
import random
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from tools.ratelimit import RateLimiter, is_cooldown_exempt, owner_cooldown
from tools.faucet_ui import reward_embed, waiting_embed, FaucetRewardView

OWNER = 1005571216679112775


class OwnerCooldownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"COOLDOWN_EXEMPT_USER_IDS": str(OWNER)}))

    async def test_shared_limiter_ignores_owner_even_with_previous_bans(self):
        limiter = RateLimiter()
        key = f'{OWNER}:faucet'
        limiter.bans[key] = time.time() + 3600
        limiter.cooldowns[key] = time.time()
        self.assertEqual(limiter.is_banned(OWNER, 'faucet'), (False, 0))
        self.assertEqual(limiter.check_cooldown(OWNER, 'faucet'), (False, 0))
        limiter.record_use(OWNER, 'mine')
        self.assertNotIn(f'{OWNER}:mine', limiter.cooldowns)
        self.assertEqual(limiter.add_strike(OWNER, 'faucet'), (False, 0, 0))
        self.assertEqual(limiter.get_strikes(OWNER, 'faucet'), 0)
        self.assertTrue(is_cooldown_exempt(str(OWNER)))
        self.assertFalse(is_cooldown_exempt(42))

    async def test_other_users_keep_normal_cooldowns_and_bans(self):
        limiter = RateLimiter()
        limiter.record_use(42, 'faucet')
        self.assertTrue(limiter.check_cooldown(42, 'faucet')[0])
        for _ in range(5):
            limiter.add_strike(42, 'faucet')
        self.assertTrue(limiter.is_banned(42, 'faucet')[0])

    async def test_discord_command_decorator_exempts_only_owner(self):
        @commands.hybrid_command()
        @owner_cooldown(1, 60, commands.BucketType.user)
        async def example(ctx):
            pass

        def context(user):
            return SimpleNamespace(author=SimpleNamespace(id=user), guild=None,
                message=SimpleNamespace(edited_at=None, created_at=datetime.now(timezone.utc)))

        for _ in range(5):
            example._prepare_cooldowns(context(OWNER))
        example._prepare_cooldowns(context(42))
        with self.assertRaises(commands.CommandOnCooldown):
            example._prepare_cooldowns(context(42))

    async def test_reward_card_and_controls_show_real_availability(self):
        bot = SimpleNamespace()
        user = SimpleNamespace(id=OWNER, display_name='Dairyum')
        token = {'symbol': 'DTEM', 'precision': 8, 'blockchain': 'wax'}
        embed = reward_embed(bot, user, 0.0071, token, 1000, exempt=True)
        self.assertIn('Ready now', embed.fields[2].value)
        self.assertIn('0.0071 DTEM', embed.fields[0].value)
        self.assertNotIn('Center', str(embed.to_dict()))
        self.assertIn('Claim again', [b.label for b in FaucetRewardView(bot, user, True).children])
        self.assertNotIn('Claim again', [b.label for b in FaucetRewardView(bot, user, False).children])
        self.assertIn('<t:4600:R>', reward_embed(bot, user, 0.0071, token, 1000).fields[2].value)

    async def test_all_user_cooldown_decorators_use_exempt_wrapper(self):
        for path in Path('cogs').rglob('*.py'):
            self.assertNotIn('@commands.cooldown(', path.read_text(encoding='utf-8-sig'), str(path))


class FaucetClaimTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"COOLDOWN_EXEMPT_USER_IDS": str(OWNER)}))
        from cogs.faucet import Faucet
        from economy_fakes import Database, transaction
        self.db = Database()
        self.db['wallets'].insert_one({'_id': 'treasury', 'user_id': 'bot', 'DTEM': 10.0})
        bot = SimpleNamespace(db=self.db, wallets_collection=self.db['wallets'], transactions_collection=self.db['transactions'],
            tokens=[{'symbol': 'DTEM', 'blockchain': 'wax', 'precision': 8}])
        self.cog, self.claim = Faucet(bot), Faucet.faucet.callback
        self.send, self.ledger, self.limiter = AsyncMock(), AsyncMock(return_value='txhash'), RateLimiter()
        self.counter = 0
        patches = [patch('tools.faucet_claims.transaction', transaction), patch('cogs.faucet.receipt_claim', self.ledger),
                   patch('cogs.faucet.send_faucet_card', self.send), patch('cogs.faucet.rate_limiter', self.limiter)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def context(self, user):
        self.counter += 1
        return SimpleNamespace(author=SimpleNamespace(id=user, display_name='Test'), message=SimpleNamespace(id=self.counter),
                               interaction=None, guild=SimpleNamespace(id=1),
                               channel=SimpleNamespace(id=2), send=AsyncMock())

    async def test_owner_can_claim_repeatedly_despite_stale_cooldown_and_ban(self):
        self.db['faucet_cooldowns'].insert_one({'_id': str(OWNER), 'claimed_at': time.time(), 'next_at': time.time() + 3600})
        self.limiter.bans[f'{OWNER}:faucet'] = time.time() + 3600
        for _ in range(3):
            await self.claim(self.cog, self.context(OWNER))
        self.assertEqual(self.ledger.await_count, 3)
        self.assertEqual(len(self.db['faucet_claims'].find({})), 3)

    async def test_normal_user_second_claim_waits_without_moving_funds(self):
        ctx = self.context(42)
        await self.claim(self.cog, ctx)
        balance = self.db['wallets'].find_one({'user_id': '42'})['DTEM']
        await self.claim(self.cog, self.context(42))
        self.assertEqual(self.ledger.await_count, 1)
        self.assertEqual(self.db['wallets'].find_one({'user_id': '42'})['DTEM'], balance)
        self.assertTrue(self.send.call_args.kwargs['ephemeral'])

    async def test_owner_still_needs_available_treasury_funds(self):
        self.db['wallets'].update_one({'user_id': 'bot'}, {'$set': {'DTEM': 0}})
        ctx = self.context(OWNER)
        await self.claim(self.cog, ctx)
        self.ledger.assert_not_awaited()
        self.assertFalse(self.db['faucet_claims'].find({}))
        ctx.send.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
