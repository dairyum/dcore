import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from cogs.giveaway import Giveaway
from cogs.rain_schedule import RainSchedule
from social_fakes import Collection
from tools.history_ui import history_query
from tools.antiraid_setup import simulated_peak, validation_issues
from tools.reminder_ui import SnoozeButton
from bson import ObjectId


def get_path(row, path):
    for key in path.split("."):
        if not isinstance(row, dict) or key not in row:
            return None
        row = row[key]
    return row


def evaluate(value, row):
    if isinstance(value, str) and value.startswith("$"):
        return get_path(row, value[1:])
    if isinstance(value, list):
        return [evaluate(item, row) for item in value]
    if not isinstance(value, dict):
        return value
    operator, args = next(iter(value.items()))
    if operator == "$cond":
        return evaluate(args[1] if evaluate(args[0], row) else args[2], row)
    args = evaluate(args, row)
    if operator == "$ifNull": return args[1] if args[0] is None else args[0]
    if operator == "$gte": return args[0] >= args[1]
    if operator == "$eq": return args[0] == args[1]
    if operator == "$add": return sum(args)
    if operator == "$subtract": return args[0] - args[1]
    raise AssertionError(operator)


class WalletDouble:
    def __init__(self, row):
        self.row = row

    def find_one(self, query, projection=None):
        return deepcopy(self.row) if query.get("_id") == self.row["_id"] else None

    def update_one(self, query, pipeline):
        if query.get("_id") != self.row["_id"]:
            return SimpleNamespace(matched_count=0, modified_count=0)
        for key, condition in query.items():
            if isinstance(condition, dict) and "$exists" in condition:
                if (get_path(self.row, key) is not None) != condition["$exists"]:
                    return SimpleNamespace(matched_count=0, modified_count=0)
        for stage in pipeline:
            values = {key: evaluate(value, self.row) for key, value in stage["$set"].items()}
            for path, value in values.items():
                parts = path.split(".")
                target = self.row
                for key in parts[:-1]:
                    target = target.setdefault(key, {})
                target[parts[-1]] = value
        return SimpleNamespace(matched_count=1, modified_count=1)


class GiveawayRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def cog(self, wallet, records):
        cog = object.__new__(Giveaway)
        cog.records = records
        cog.bot = SimpleNamespace(wallets_collection=wallet)
        return cog

    async def test_crash_after_debit_reuses_funding_decision(self):
        records = Collection()
        records.insert_one({"_id": "a" * 32, "wallet_id": "payer", "organizer": "42",
                            "token": "DTEM", "total_amount": 10, "state": "funding"})
        wallet = WalletDouble({"_id": "payer", "DTEM": 30})
        cog = self.cog(wallet, records)
        cog._receipt = AsyncMock(side_effect=RuntimeError("receipt DB unavailable"))
        with self.assertRaises(RuntimeError):
            await cog._fund("a" * 32)
        self.assertEqual(wallet.row["DTEM"], 20)
        restarted = self.cog(wallet, records)
        restarted._receipt = AsyncMock()
        await restarted._fund("a" * 32)
        await restarted._fund("a" * 32)
        self.assertEqual(wallet.row["DTEM"], 20)
        self.assertEqual(records.find_one({"_id": "a" * 32})["state"], "open")

    async def test_crash_after_credit_does_not_duplicate_prize(self):
        records = Collection()
        row = {"_id": "b" * 32, "state": "settling", "token": "DTEM", "payouts": [
            {"wallet_id": "winner", "user": "55", "amount": 10, "operation": "55"}]}
        records.insert_one(row)
        wallet = WalletDouble({"_id": "winner", "DTEM": 2})
        cog = self.cog(wallet, records)
        cog._receipt = AsyncMock(side_effect=RuntimeError("interrupted"))
        with self.assertRaises(RuntimeError):
            await cog._settle(row)
        restarted = self.cog(wallet, records)
        restarted._receipt = AsyncMock()
        await restarted._settle(row)
        await restarted._settle(row)
        self.assertEqual(wallet.row["DTEM"], 12)
        self.assertEqual(records.find_one({"_id": row["_id"]})["state"], "completed")

    async def test_draw_keeps_winners_and_returns_rounding_remainder(self):
        records = Collection()
        row = {"_id": "c" * 32, "state": "open", "precision": 2, "total_amount": 1,
               "organizer": "42", "wallet_id": "payer", "winners_count": 3,
               "joined": ["51", "52", "53"], "entrants": {"51": "w1", "52": "w2", "53": "w3"},
               "entry_version": 4}
        records.insert_one(row)
        cog = self.cog(None, records)
        await cog._begin_settlement(row)
        first = records.find_one({"_id": row["_id"]})
        await cog._begin_settlement(row)
        self.assertEqual(first["winners"], records.find_one({"_id": row["_id"]})["winners"])
        self.assertAlmostEqual(sum(p["amount"] for p in first["payouts"]), 1)
        self.assertEqual(first["remainder"], .01)


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    async def test_snooze_is_owner_scoped_and_cannot_replay(self):
        records = Collection()
        records.count_documents = lambda query: len(records.find(query))
        reminder_id = ObjectId()
        records.insert_one({"_id": reminder_id, "user_id": "42", "status": "delivered",
                            "delivery_id": "a" * 32})
        bot = SimpleNamespace(get_cog=lambda name: SimpleNamespace(reminders=records))
        interaction = SimpleNamespace(client=bot, user=SimpleNamespace(id=99),
            response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
        snooze = SnoozeButton(reminder_id, "a" * 32, 10)
        await snooze.callback(interaction)
        self.assertEqual(records.find_one({"_id": reminder_id})["status"], "delivered")
        interaction.user.id = 42
        await snooze.callback(interaction)
        first = records.find_one({"_id": reminder_id})
        self.assertEqual(first["status"], "scheduled")
        await snooze.callback(interaction)
        self.assertEqual(records.find_one({"_id": reminder_id})["due_at"], first["due_at"])

    async def test_pause_keeps_open_round_for_normal_completion(self):
        records = Collection()
        end = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        records.insert_one({"_id": "rain", "guild_id": "1", "active": True,
                            "current_window_end": end, "next_run": end})
        cog = object.__new__(RainSchedule)
        cog.schedules = records
        ctx = SimpleNamespace(guild=SimpleNamespace(id=1), send=AsyncMock())
        await RainSchedule.pause.callback(cog, ctx, "rain")
        row = records.find_one({"_id": "rain"})
        self.assertTrue(row["paused"])
        self.assertEqual(row["current_window_end"], end)
        cog.bot = SimpleNamespace(is_ready=lambda: True)
        cog._close_window = AsyncMock()
        cog._open_window = AsyncMock()
        await RainSchedule.tick.coro(cog)
        cog._close_window.assert_awaited_once()
        cog._open_window.assert_not_awaited()


class HistoryAndSimulationTests(unittest.TestCase):
    def test_history_filters_are_scoped_and_support_legacy_token_shape(self):
        query = history_query("42", "wax", "deposit", "2026-11-01", "2026-11-05")
        self.assertEqual(query["user_id"], "42")
        self.assertEqual(query["$or"], [{"token": "WAX"}, {"token.symbol": "WAX"}])
        self.assertEqual(query["type"], "deposit")
        self.assertIn("$expr", query)
        with self.assertRaises(ValueError):
            history_query("42", since="2026-11-06", until="2026-11-05")
        with self.assertRaises(ValueError):
            history_query("42", since="11/05/2026")

    def test_join_simulation_uses_a_rolling_window(self):
        self.assertEqual(simulated_peak(10, 15, 15), 10)
        self.assertEqual(simulated_peak(10, 90, 15), 2)
        self.assertEqual(simulated_peak(1, 15, 15), 1)

    def test_missing_bot_membership_blocks_enable(self):
        self.assertTrue(validation_issues(SimpleNamespace(me=None), {}))
