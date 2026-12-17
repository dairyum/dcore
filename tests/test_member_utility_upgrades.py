import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from bson import ObjectId

from cogs.floor import DEPTH_SCAN_LIMIT, listing_depth
from cogs.remindme import RemindMe
from cogs.supported import asset_card, asset_matches
from cogs.vouch import Vouch
from economy_fakes import Collection
from tools.reminder_recurrence import next_occurrence, parse_schedule
from tools.reminder_ui import recurring_view


class MarketDepthTests(unittest.TestCase):
    def test_prices_preserve_decimal_precision_and_only_compare_single_asset_sales(self):
        def sale(identifier, units, token="WAX", count=1):
            return {"sale_id": identifier, "assets": [{}] * count,
                    "price": {"token_symbol": token, "token_precision": 8, "amount": str(units)}}

        rows = [sale("2", 101), sale("1", 100), sale("3", 112), sale("4", 150), sale("5", 200),
                sale("6", 250), sale("2", 101), sale("7", 2, token="OTHER"), sale("8", 1, count=2)]
        prices, count, ceiling, bounded = listing_depth(rows, "WAX")
        self.assertEqual(sum(prices), Decimal("0.00000663"))
        self.assertEqual((count, ceiling, bounded), (2, Decimal("0.0000011"), False))

    def test_depth_is_flagged_when_the_whole_sample_is_near_floor(self):
        rows = [{"sale_id": str(n), "price": {"amount": "100", "token_precision": 2, "token_symbol": "WAX"}}
                for n in range(DEPTH_SCAN_LIMIT)]
        self.assertEqual(listing_depth(rows, "WAX")[1:], (DEPTH_SCAN_LIMIT, Decimal("1.1"), True))


class SupportedTests(unittest.TestCase):
    def test_token_network_selects_memo_and_registered_operation_commands(self):
        token = {"symbol": "NOVO", "name": "Novo Token", "blockchain": "wax",
                 "contract_address": "tokens.novo", "precision": 8}
        rogue = {"symbol": "NOVOS", "name": "Different", "blockchain": "polygon"}
        cogs = {"Deposit": SimpleNamespace(handlers={"wax": object()}),
                "Withdraw": SimpleNamespace(handlers={}), "Swap": SimpleNamespace(_get_wax_token=lambda _: token)}
        bot = SimpleNamespace(tokens=[token, rogue], get_cog=cogs.get)
        self.assertEqual(asset_matches(bot.tokens, "novo", "wax"), [token])
        fields = {field.name: field.value for field in asset_card(bot, token, {"deposit": 49, "swap": 50}).fields}
        self.assertIn("Required", fields["Deposit memo"])
        self.assertIn("tokens.novo", fields["Contract"])
        self.assertIn("</deposit:49>", fields["Available operations"])
        self.assertIn("**Withdraw** · Unavailable", fields["Available operations"])


class RecurrenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_occurrence_on_dst_fallback_and_spring_gap_skipped(self):
        fall = parse_schedule("Sun,Sunday", "01:30", "America/New_York")
        first = next_occurrence(fall, datetime(2026, 11, 1, 0, tzinfo=timezone.utc))
        self.assertEqual(first, datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc))
        self.assertEqual(next_occurrence(fall, first), datetime(2026, 11, 8, 6, 30, tzinfo=timezone.utc))
        spring = parse_schedule("Sunday", "02:30", "America/New_York")
        self.assertEqual(next_occurrence(spring, datetime(2026, 3, 8, 0, tzinfo=timezone.utc)),
                         datetime(2026, 3, 15, 6, 30, tzinfo=timezone.utc))

    async def test_skip_from_dm_can_only_skip_one_occurrence(self):
        cog = RemindMe.__new__(RemindMe)
        cog.reminders = Collection()
        schedule = parse_schedule("Monday", "18:30", "America/Bogota")
        due = next_occurrence(schedule, datetime.now(timezone.utc))
        row = {"_id": ObjectId(), "user_id": "42", "status": "scheduled", "due_at": due,
               "schedule_revision": 0, "recurrence": schedule, "last_delivery_id": "a" * 32}
        cog.reminders.insert_one(row)
        view = recurring_view({**row, "delivery_id": row["last_delivery_id"]})
        self.assertTrue(view.is_persistent())
        message = await cog.update_series(row, "skip", delivery=row["last_delivery_id"])
        updated = cog.reminders.find_one({"_id": row["_id"]})
        self.assertIn("Next reminder", message)
        self.assertEqual(updated["due_at"], next_occurrence(schedule, due))
        self.assertIn("already skipped", await cog.update_series(updated, "skip", delivery=row["last_delivery_id"]))

    async def test_delivery_schedules_following_occurrence_and_persists_matching_controls(self):
        cog = RemindMe.__new__(RemindMe)
        cog.reminders = Collection()
        send = AsyncMock()
        cog.bot = SimpleNamespace(get_user=lambda _: SimpleNamespace(send=send))
        schedule = parse_schedule("Monday,Wednesday", "14:00", "UTC")
        due = next_occurrence(schedule, datetime.now(timezone.utc))
        row = {"_id": ObjectId(), "user_id": "42", "status": "processing", "due_at": due,
               "schedule_revision": 0, "recurrence": schedule, "delivery_id": "b" * 32, "text": "Check in"}
        cog.reminders.insert_one(row)
        await cog._deliver(row)
        updated = cog.reminders.find_one({"_id": row["_id"]})
        self.assertEqual(updated["status"], "scheduled")
        self.assertEqual(updated["due_at"], next_occurrence(schedule, due))
        self.assertEqual(send.call_args.kwargs["nonce"], updated["last_delivery_id"][:24])
        self.assertTrue(all(updated["last_delivery_id"] in item.custom_id for item in send.call_args.kwargs["view"].children))


class VerifiedReviewTests(unittest.TestCase):
    def setUp(self):
        self.transactions, self.assets = Collection(), Collection()
        self.cog = Vouch(SimpleNamespace(transactions_collection=self.transactions,
                         db={"vouches": Collection(), "user_nfts": self.assets}))

    def test_exchange_is_confirmed_and_belongs_to_both_participants(self):
        reference = "a" * 64
        self.transactions.insert_one({"_id": reference, "type": "pay", "status": "confirmed",
                                      "from": "42", "to": "43", "amount": "private"})
        self.assertEqual(self.cog.find_exchange(reference, "42", "43"), "pay")
        self.assertEqual(self.cog.find_exchange(reference, "43", "42"), "pay")
        self.assertIsNone(self.cog.find_exchange(reference, "42", "99"))

    def test_unfinished_nft_custody_is_excluded_until_recovery(self):
        reference = hashlib.sha256("dcore:nft_sale:pending".encode()).hexdigest()
        self.transactions.insert_one({"_id": reference, "type": "nft_sale", "status": "confirmed",
                                      "from": "42", "to": "43", "description": "NFT purchase: Test (123)",
                                      "chain_id": "dcore"})
        self.assets.insert_one({"asset_id": "123", "status": "market_sold_pending", "purchase": {"id": "pending"}})
        self.assertIsNone(self.cog.find_exchange(reference, "42", "43"))
        self.assets.update_one({"asset_id": "123"}, {"$set": {"status": "deposited"}})
        self.assertEqual(self.cog.find_exchange(reference, "42", "43"), "nft_sale")
