import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands

from PIL import Image

from cogs.mine import MiningDashboardView, MiningSimulator, forecast, suggested_part, UPGRADE_CAPS
from economy_fakes import Database, transaction
from tools import mine_expedition as ex
from tools.mine_leaderboard import MiningLeaderboardView, leaderboard_page
from tools.mine_station import StationView, ART, change_station, open_station
from tools.nft_actions import NFTActionError


class ExpeditionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = db = Database()
        self.bot = NS(db=db, wallets_collection=db["wallets"], mining_collection=db["mining"],
                      calculate_xp_for_level=lambda level: int(100 * level**1.5),
                      tokens=[{"symbol": "WAX", "precision": 8, "is_reward_eligible": True}])
        db["wallets"].insert_one({"user_id": "bot", "WAX": 100})
        db["wallets"].insert_one({"user_id": "42", "WAX": 1, "level": 1})
        self.cog = object.__new__(MiningSimulator)
        self.cog.bot = self.bot
        self.cog.cooldowns_col = db["mine_cooldowns"]
        self.cog.config_mine_col = db["config_mine"]
        self.cog.active_mining_sessions = {}
        self.ctx = NS(author=NS(id=42, display_name="Pilot", display_avatar=NS(url="local")),
                      guild=NS(id=500), channel=NS(id=2), message=NS(id=8),
                      send=AsyncMock(), interaction=None)
        self.now = datetime(2026, 12, 17, 15, tzinfo=timezone.utc)

    async def block(self, **changes):
        args = dict(uid="42", scope="500", channel="2", now=self.now, request="r1",
                    cooldown=3600, exempt=False, symbol="WAX", amount=.5, xp_base=32,
                    lucky=False, critical=True, item="coil", overclock_roll=.8)
        args.update(changes)
        return await transaction(self.db, lambda session: ex.settle(self.bot, session, **args))

    async def test_command_receipt_and_dashboard(self):
        with patch("cogs.mine.show_mining_rig", return_value=None), \
             patch("cogs.mine.upgrade_transaction", transaction), \
             patch("cogs.mine.generate_mine_card", return_value=None), \
             patch("cogs.mine.rate_limiter") as limiter, patch("cogs.mine.random.random", return_value=.01):
            limiter.is_banned.return_value = limiter.check_cooldown.return_value = (False, 0)
            await MiningSimulator.mine.callback(self.cog, self.ctx)
        embed = self.ctx.send.call_args.kwargs["embeds"][0]
        self.assertIn("Critical", embed.title)
        self.assertEqual(self.db["mine_daily"].find_one({})["blocks"], 1)
        self.assertFalse(self.cog.active_mining_sessions)
        await MiningSimulator.minedash.callback(self.cog, self.ctx)
        artwork = self.ctx.send.call_args.kwargs["file"]
        self.assertEqual(artwork.filename, "dcore-minedash.jpg")
        self.assertIn("Miner level:", artwork.description)
        self.assertIn("Geode", artwork.description)
        self.assertIn("Station & prestige", [b.label for b in self.ctx.send.call_args.kwargs["view"].children])

    async def test_capped_critical_budget_and_inventory(self):
        self.db["mine_critical_budget"].insert_one({"_id": "2026-12-17", "spent": 495})
        first = await self.block()
        self.assertEqual(first["record"]["workshop_credits"], 5)
        second = await self.block(request="r2", scope="501", item="chest")
        self.assertFalse(second["critical"])
        self.assertEqual(second["record"]["finds"], {"coil": 1, "chest": 1})
        self.assertEqual(second["record"]["shields"], 1)
        self.assertEqual(second["wallet"]["WAX"], 2)
        self.assertEqual(self.db["wallets"].find_one({"user_id": "bot"})["WAX"], 99)
        self.assertEqual(self.db["mine_critical_budget"].find_one({})["spent"], 500)
        tomorrow = await self.block(request="r3", now=self.now + timedelta(days=1))
        self.assertTrue(tomorrow["critical"])

    async def test_replay_cooldown_and_rollback(self):
        await self.block()
        with self.assertRaises(NFTActionError):
            await self.block(exempt=True)
        with self.assertRaises(NFTActionError):
            await self.block(request="r2")
        with patch.object(self.db["mine_daily"], "update_one", side_effect=RuntimeError("offline")):
            with self.assertRaises(RuntimeError):
                await self.block(request="r3", scope="dm")
        self.assertEqual(self.db["wallets"].find_one({"user_id": "bot"})["WAX"], 99.5)
        self.assertEqual(self.db["mining"].find_one({"user_id": "42"})["total_blocks"], 1)
        self.assertEqual(len(self.db["mine_claims"].docs), 1)

    async def test_server_bonus_excludes_dm_other_guild_and_tomorrow(self):
        self.db["mine_teams"].insert_one({"_id": "500:2026-12-17", "blocks": 24})
        self.assertEqual((await self.block())["xp"], 40)
        self.assertEqual((await self.block(request="2", scope="dm"))["xp"], 32)
        self.assertEqual((await self.block(request="3", scope="501"))["xp"], 32)
        self.assertEqual((await self.block(request="4", now=self.now + timedelta(days=1)))["xp"], 32)

    def test_streak_shields(self):
        row = {"last_mine_date": "2026-12-15", "streak": 7, "shields": 1}
        self.assertEqual(ex.advance(row, self.now.date()), (8, 0, True, False))
        self.assertEqual(ex.advance(row, date(2026, 12, 18)), (1, 1, False, False))
        self.assertEqual(ex.advance(row, date(2026, 12, 15)), (7, 1, False, False))
        row.update(streak=6)
        self.assertEqual(ex.advance(row, date(2026, 12, 16)), (7, 2, False, True))

    async def test_cosmetics_and_confirmed_prestige_are_atomic(self):
        col = self.db["mining"]
        col.insert_one({"user_id": "42", "expedition": 50, "upgrades": {"speed": 2},
                        "workshop_credits": 15, "shields": 2, "total_blocks": 200})
        self.assertFalse(change_station(col, "42", "aurum", 0))
        self.assertTrue(change_station(col, "42", "craft", 0))
        self.assertFalse(change_station(col, "42", "craft", 0))
        self.assertTrue(change_station(col, "42", "shield", 0))
        self.assertTrue(change_station(col, "42", "prestige", 0))
        self.assertFalse(change_station(col, "42", "prestige", 0))
        record = col.find_one({})
        self.assertEqual((record["expedition"], record["total_blocks"], record["upgrades"]["speed"]), (0, 200, 2))
        self.assertEqual((record["station"], record["prestige"], record["workshop_credits"]), ("aurum", 1, 0))
        view = StationView(self.cog, "42", record)
        self.assertFalse(await view.interaction_check(NS(user=NS(id=777), response=AsyncMock())))
        await open_station(self.ctx, self.cog)
        payload = self.ctx.send.await_args.kwargs
        self.assertEqual(payload["file"].filename, "dcore-station.jpg")
        self.assertIn("Aurum", payload["file"].description)
        for scene in ("geode", "frostline", "aurum"):
            with Image.open(ART / (scene + ".png")) as image:
                image.verify()

    def test_simulation(self):
        base, xp = forecast({}, 1, 1, 1)
        self.assertAlmostEqual(base, 24 * 1.06)
        for key in ("speed", "efficiency", "luck"):
            self.assertGreater(forecast({key: 1}, 1, 1, 1)[0], base)
        self.assertEqual(forecast({"xp_boost": 1}, 1, 1, 1)[1], 2 * xp)
        self.assertEqual(suggested_part(UPGRADE_CAPS, 30, 1), "All parts maxed")

    async def test_period_boundaries_and_daily_history(self):
        today = self.now.date()
        for period, expected in (("week", "2026-12-14"), ("month", "2026-12-01"), ("season", "2026-10-01")):
            self.assertEqual(ex.period_start(period, today).isoformat(), expected)
        await self.block()
        await self.block(request="older", now=self.now - timedelta(days=9), scope="501")
        for days in (7, 15, 30):
            self.assertIn("1 blocks" if days == 7 else "2 blocks", ex.production(self.db, "42", today, days))
        with patch.object(self.db["mine_daily"], "aggregate", create=True, return_value=[]) as aggregate:
            ex.standings(self.db, "season", today)
            self.assertEqual(aggregate.call_args.args[0][0]["$match"]["day"]["$gte"], "2026-10-01")

    async def test_existing_commands_render(self):
        panels = {
            "mine_stats": "dcore-mine-stats.jpg",
            "mine_streak": "dcore-streak.jpg",
            "mine_boost": "dcore-server-drive.jpg",
            "mine_upgrades": "dcore-hardware.jpg",
            "mine_compare": "dcore-comparison.jpg",
        }
        for command, args in (("mine_stats", (30,)), ("mine_streak", ()), ("mine_compare", (NS(id=88, display_name="New"),)),
                              ("mine_boost", ()), ("mine_upgrades", ())):
            await getattr(MiningSimulator, command).callback(self.cog, self.ctx, *args)
            payload = self.ctx.send.call_args.kwargs
            self.assertLess(len(payload["embed"]), 6000)
            if command in panels:
                self.assertEqual(payload["file"].filename, panels[command])

    async def test_live_cog_period_controls_offline(self):
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        bot.db = self.db
        bot.wallets_collection = self.bot.wallets_collection
        bot.mining_collection = self.bot.mining_collection
        bot.fetch_user = AsyncMock(return_value=NS(display_name="Pilot from Discord"))
        with patch("discord.ext.tasks.Loop.start"):
            cog = MiningSimulator(bot)
        try:
            await bot.add_cog(cog)
            await self.block()
            interaction = NS(user=self.ctx.author, channel=self.ctx.channel, guild=self.ctx.guild,
                             response=AsyncMock(), edit_original_response=AsyncMock())
            await cog.mine_stats(self.ctx)
            view = self.ctx.send.call_args.kwargs["view"]
            await view.children[-1].callback(interaction)
            stats_payload = interaction.edit_original_response.call_args.kwargs
            self.assertIn("30 days", stats_payload["embed"].description)
            self.assertEqual(stats_payload["attachments"][0].filename, "dcore-mine-stats.jpg")
            self.assertIn("Blocks per day (UTC)", stats_payload["attachments"][0].description)
            with patch("cogs.mine.draw_mining_stats", side_effect=OSError("Missing artwork")), \
                 self.assertLogs("cogs.mine", "ERROR"):
                await stats_payload["view"].children[1].callback(interaction)
            fallback = interaction.edit_original_response.call_args.kwargs
            self.assertEqual(fallback["attachments"], [])
            self.assertTrue(any("15 days" in field.name for field in fallback["embed"].fields))
            await cog.mine_leaderboard(self.ctx)
            view = self.ctx.send.call_args.kwargs["view"]
            row = {"mining_points": 1, "user_id": "42", "level": 1}
            with patch.object(self.db["mine_daily"], "aggregate", create=True, return_value=[row]):
                await view.children[2].callback(interaction)
            payload = interaction.edit_original_response.call_args.kwargs
            self.assertIn("Season", payload["embed"].description)
            self.assertEqual(payload["attachments"][0].filename, "mining-leaderboard.jpg")
            self.assertIn("Pilot from Discord", payload["attachments"][0].description)
            bot.fetch_user.assert_awaited_once_with(42)
            view = payload["view"]
            with patch.object(self.db["mine_daily"], "aggregate", create=True, return_value=[]):
                await view.children[1].callback(interaction)
            self.assertEqual(interaction.edit_original_response.call_args.kwargs["attachments"], [])
        finally:
            await bot.close()

    async def test_leaderboard_pagination_replaces_the_attachment(self):
        async def page(index):
            row = (11, "Pilot", 50, 3, "Novice")
            return await leaderboard_page([row], "All time", index, 2, 11, 700)

        interaction = NS(user=self.ctx.author, response=AsyncMock(), edit_original_response=AsyncMock())
        view = MiningLeaderboardView(self.ctx.author, page, 2)
        await view.next_page(interaction)
        payload = interaction.edit_original_response.await_args.kwargs
        self.assertEqual(payload["attachments"][0].filename, "mining-leaderboard.jpg")
        self.assertIn("11. Pilot", payload["attachments"][0].description)
        self.assertEqual(view.page_btn.label, "2/2")
        self.assertTrue(view.next_btn.disabled)

    async def test_dashboard_compare_opens_personal_picker(self):
        self.cog.show_comparison = AsyncMock()
        self.bot.get_cog = lambda name: self.cog
        view = MiningDashboardView(self.bot, "42")
        interaction = NS(user=self.ctx.author, guild=self.ctx.guild, channel=self.ctx.channel,
                         response=AsyncMock())
        await view.compare_callback(interaction)
        prompt = interaction.response.send_message.await_args.kwargs
        self.assertTrue(prompt["ephemeral"])
        picker = prompt["view"].children[0]
        target = NS(id=88, bot=False)
        with patch.object(type(picker), "values", [target]):
            await picker.callback(interaction)
        call = self.cog.show_comparison.await_args
        self.assertIs(call.args[1], target)
        self.assertTrue(call.kwargs["ephemeral"])

    async def test_paid_boost_decline_and_extension(self):
        col = self.db["wallets"]
        col.update_one({"user_id": "42"}, {"$set": {"WAX": 15}})
        with patch("cogs.mine.confirm_purchase", side_effect=[False, True, True]), patch("cogs.mine.upgrade_transaction", transaction):
            await MiningSimulator.mine_boost.callback(self.cog, self.ctx, 1)
            self.assertEqual(col.find_one({"user_id": "42"})["WAX"], 15)
            await MiningSimulator.mine_boost.callback(self.cog, self.ctx, 1)
            expiry = self.db["mining"].find_one({})["boost_end_time"]
            await MiningSimulator.mine_boost.callback(self.cog, self.ctx, 2)
            self.assertEqual(self.db["mining"].find_one({})["boost_end_time"], expiry + 7200)
            self.assertEqual(col.find_one({"user_id": "42"})["WAX"], 0)
