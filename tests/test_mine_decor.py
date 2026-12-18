import unittest
from datetime import datetime, timezone
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from PIL import Image

from cogs.mine import MiningSimulator
from economy_fakes import Collection
from tools.mine_decor import BLUEPRINT_DAYS_FIELD, TROPHY, decoration_progress, room_decorations, workshop_credit_fields


class MineDecorTests(unittest.IsolatedAsyncioTestCase):
    async def test_decor_persists_after_streak_reset_and_requires_personal_milestones(self):
        mining = Collection()
        wallets = Collection()
        mining.insert_one({'user_id': '42', 'streak': 7, 'total_blocks': 11})
        wallets.insert_one({'user_id': '42', 'mining_points': 25})
        cog = object.__new__(MiningSimulator)
        cog.bot = SimpleNamespace(mining_collection=mining, wallets_collection=wallets)
        send = AsyncMock()

        await cog.show_decor(42, send, change=('foundry', True))
        panel = send.await_args.kwargs['view']
        self.assertTrue(panel.children[2].disabled)
        self.assertNotIn('room_decor', mining.find_one({'user_id': '42'}))
        await cog.show_decor(42, send, change=('starlight', True))
        await cog.show_decor(42, send, change=('aurora', True))
        mining.update_one({'user_id': '42'}, {'$set': {'streak': 1}})

        await cog.show_decor(42, send)
        embed = send.await_args.kwargs['embed']
        alt = send.await_args.kwargs['file'].description
        self.assertIn('Starlight · Poster: Equipped', alt)
        self.assertIn('Aurora · Lights: Equipped', alt)
        self.assertEqual(mining.find_one({'user_id': '42'})['best_streak'], 7)
        self.assertTrue(embed.image.url)
        view = send.await_args.kwargs['view']
        intruder = SimpleNamespace(user=SimpleNamespace(id=99),
                                   response=SimpleNamespace(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(intruder))

        await cog.show_decor(42, send, change=('starlight', False))
        self.assertIn('Starlight · Poster: Unlocked', send.await_args.kwargs['file'].description)
        self.assertFalse(mining.find_one({'user_id': '42'})['room_decor']['starlight'])

    async def test_repeat_mining_days_and_rare_trophy_inspection(self):
        mining, wallets = Collection(), Collection()
        query = {'user_id': '42'}
        wallets.insert_one(query)
        for day, hour, rare in [(4, 8, True), (4, 9, False), (6, 9, False), (13, 10, True)]:
            instant = datetime(2026, 11, day, hour, tzinfo=timezone.utc)
            update = workshop_credit_fields(wallets.find_one(query), instant, rare)
            update.setdefault('$inc', {})['mining_points'] = 1
            wallets.update_one(query, update)
        progress = decoration_progress({}, wallets.find_one(query))
        self.assertEqual((progress['days'], progress['rare_blocks'], progress['last_rare_at']),
                         (3, 2, int(instant.timestamp())))
        self.assertIn(TROPHY, room_decorations({}, progress))

        cog = object.__new__(MiningSimulator)
        cog.bot = SimpleNamespace(mining_collection=mining, wallets_collection=wallets)
        ctx = SimpleNamespace(author=SimpleNamespace(id=42, display_name='Miner 42'), send=AsyncMock())
        await cog.show_trophy_case(ctx)
        embed = ctx.send.await_args.kwargs['embed']
        self.assertEqual([field.value for field in embed.fields], ['2', f'<t:{int(instant.timestamp())}:F>'])
        self.assertTrue(embed.image.url)

    async def test_mission_blueprint_must_be_crafted_and_only_crafts_once(self):
        mining, wallets = Collection(), Collection()
        query = {'user_id': '42'}
        mining.insert_one(query)
        wallets.insert_one({**query, BLUEPRINT_DAYS_FIELD: ['2026-11-04', '2026-11-06', '2026-11-13']})
        cog = object.__new__(MiningSimulator)
        cog.bot = SimpleNamespace(mining_collection=mining, wallets_collection=wallets)
        send = AsyncMock()

        await cog.show_decor(42, send, craft='ion', change=('circuit', True))
        self.assertNotIn('room_decor', mining.find_one(query))
        self.assertIn('Circuit · Rug: Ready to craft', send.await_args.kwargs['file'].description)
        await cog.show_decor(42, send, craft='circuit')
        record = mining.find_one(query)
        self.assertTrue(record['room_crafted']['circuit'])
        self.assertTrue(record['room_decor']['circuit'])
        await cog.show_decor(42, send, change=('circuit', False))
        removed = deepcopy(mining.find_one(query))
        await cog.show_decor(42, send, craft='circuit')
        self.assertEqual(mining.find_one(query), removed)

    async def test_postcard_download_contains_a_png(self):
        cog = object.__new__(MiningSimulator)
        cog.bot = SimpleNamespace(mining_collection=Collection(), wallets_collection=Collection())
        cog.bot.mining_collection.insert_one({'user_id': '42', 'upgrades': {'speed': 1}})
        async def send(*, file, ephemeral):
            self.assertTrue(ephemeral)
            self.assertEqual(file.filename, 'dcore-workshop-postcard.png')
            with Image.open(file.fp) as image:
                self.assertEqual((image.format, image.size), ('PNG', (1200, 576)))
        ctx = SimpleNamespace(author=SimpleNamespace(id=42, display_name='Miner 42'), send=send)
        await cog.show_postcard(ctx)
