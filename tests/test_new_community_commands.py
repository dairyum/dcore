import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bson.decimal128 import Decimal128

from cogs.achievements import Achievements
from cogs.agenda import event_from, CommunityAgenda
from cogs.challenge import CommunityChallenge, progress
from economy_fakes import Database, transaction
from tools.community_budget import move_wallet, reserve_budget, settle_budget
from tools.nft_actions import NFTActionError
from tools.trivia_sessions import TriviaSessions


class BudgetTests(unittest.TestCase):
    def test_budget_rejects_an_unauthorized_organizer_before_reserving(self):
        db = {"event_budgets": MagicMock(), "event_budget_commitments": MagicMock()}
        db["event_budgets"].find_one.return_value = {"owner": "42", "organizer_role": "71"}
        member = NS(id=99, guild_permissions=NS(manage_guild=False), get_role=lambda _: None)
        with self.assertRaises(NFTActionError):
            reserve_budget(db, "a" * 32, 1, member, "challenge", "event", Decimal(2), None)
        db["event_budgets"].update_one.assert_not_called()
        db["event_budget_commitments"].insert_one.assert_not_called()

    def test_a_fully_refunded_budget_event_releases_reserved_amount(self):
        db = {"event_budgets": MagicMock(), "event_budget_commitments": MagicMock()}
        db["event_budget_commitments"].find_one.return_value = {"remaining": Decimal128("2.5")}
        settle_budget(db, "a" * 32, "trivia", "event", 0, None, close=True)
        update = db["event_budgets"].update_one.call_args.args[1]["$inc"]
        self.assertEqual(update["available"].to_decimal(), Decimal("2.5"))
        self.assertEqual(update["committed"].to_decimal(), Decimal("-2.5"))
        self.assertEqual(update["spent"].to_decimal(), Decimal(0))

    def test_wallet_transfer_rejects_loss_of_precision(self):
        db = Database()
        db["wallets"].insert_one({"user_id": "4", "NOVO": 10**16})
        with self.assertRaises(NFTActionError):
            move_wallet(db["wallets"], "4", Decimal("0.001"), None)
        self.assertEqual(db["wallets"].find_one({"user_id": "4"})["NOVO"], 10**16)


class RewardsTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_challenge_claims_pay_only_once(self):
        db = Database()
        wallets = db["wallets"]
        wallets.insert_one({"user_id": "9", "NOVO": 2})
        db["community_challenges"].insert_one({"_id": "c", "owner": "8", "guild_id": "1",
            "state": "open", "slots": 1, "ends": datetime.now(timezone.utc) + timedelta(days=1),
            "reward": Decimal128("5"), "remaining": Decimal128("5"), "title": "Trivia", "target": 3})
        cog = CommunityChallenge(NS(db=db, wallets_collection=wallets))
        ctx = NS(interaction=object(), guild=NS(id=1), author=NS(id=9, bot=False), defer=AsyncMock(), send=AsyncMock())
        with patch("cogs.challenge.transaction", transaction), patch("cogs.challenge.progress", return_value=(3, [])):
            await asyncio.gather(*(CommunityChallenge.claim.callback(cog, ctx, "c") for _ in range(2)))
        self.assertEqual(wallets.find_one({"user_id": "9"})["NOVO"], 7)
        self.assertEqual(len(list(db["challenge_claims"].find({}))), 1)
        self.assertEqual(db["community_challenges"].find_one({"_id": "c"})["state"], "closed")

    async def test_budget_trivia_without_winners_settles_zero_and_returns_the_prize(self):
        db = Database()
        cog = TriviaSessions(NS(db=db, wallets_collection=db["wallets"], transactions_collection=db["transactions"]))
        cog.rows.insert_one({"_id": "t", "state": "settling", "scores": {}, "amount": "6",
                             "precision": 4, "organizer": "89", "token": "NOVO", "budget_id": "fund"})
        with patch("tools.trivia_sessions.transaction", transaction), patch("tools.trivia_sessions.settle_budget") as settle:
            await cog.settle("t")
        self.assertIsInstance(settle.call_args.args[4], Decimal)
        self.assertEqual(settle.call_args.args[4], Decimal(0))
        self.assertEqual(cog.rows.find_one({"_id": "t"})["state"], "completed")

    def test_nft_cannot_qualify_twice_in_one_challenge(self):
        db = Database()
        db["user_nfts"].insert_one({"asset_id": "700", "user_id": "9", "collection": "novopangeaio",
                                  "status": "deposited", "template_id": "12"})
        row = {"_id": "c", "kind": "album", "templates": ["12"]}
        day = datetime.now(timezone.utc)
        self.assertEqual(progress(db, row, "9", day), (1, ["700"]))
        db["challenge_asset_proofs"].insert_one({"challenge_id": "c", "asset_id": "700"})
        self.assertEqual(progress(db, row, "9", day), (0, []))


class AgendaTests(unittest.TestCase):
    def test_agenda_uses_the_actual_launch_message_and_ignores_cancelled_sessions(self):
        now = datetime.now(timezone.utc)
        starts = (now + timedelta(hours=2)).isoformat()
        launch = event_from("launches", {"_id": "a", "guild": 1, "channel": 2,
                            "message": 3, "name": "Launch", "starts": starts}, now)
        self.assertEqual(launch["url"], "https://discord.com/channels/1/2/3")
        session = {"_id": "b", "guild_id": "1", "channel_id": "2", "starts": starts,
                   "state": "open", "title": "Game Night"}
        opened = event_from("sessions", session, now)
        self.assertEqual(opened["title"], "Game Night")
        self.assertIsNone(event_from("sessions", {**session, "state": "cancelled"}, now))
        self.assertEqual(CommunityAgenda.key(opened, 4), "4:sessions:b:0")


class AchievementsTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_profiles_only_show_earned_and_featured_badges(self):
        db = Database()
        db["achievement_profiles"].insert_one({"_id": "2", "earned": {"first_block": datetime.now(timezone.utc)},
                                               "featured": ["first_block", "album_complete"]})
        cog = Achievements(NS(db=db))
        member = NS(id=2, display_name="Miner")
        ctx = NS(author=NS(id=1), defer=AsyncMock(), send=AsyncMock())
        await Achievements.achievements.callback(cog, ctx, member)
        embed = ctx.send.call_args.kwargs["embed"]
        self.assertEqual([field.name for field in embed.fields], ["First Block"])
