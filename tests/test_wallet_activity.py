from datetime import date, datetime, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.wallet_activity import WalletActivity, setup
from economy_fakes import Database
from social_fakes import Cursor
from tools.wallet_activity import parse_filters, receipt_query, wallet_health, wallet_history
from tools.wallet_channel_log import send_wallet_log


NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)


class WalletActivityTests(unittest.IsolatedAsyncioTestCase):
    async def test_extension_uses_no_slash_slots(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            await setup(bot)
            self.assertIsNotNone(bot.get_command("wallet_history"))
            self.assertIsNotNone(bot.get_command("wallet_health"))
            self.assertEqual(bot.tree.get_commands(), [])

    async def test_private_source_filters_and_receipts(self):
        filters = parse_filters("token=novo network=wax status=credited since=2026-12-18 until=2026-12-18")
        self.assertEqual(filters.end.day, 19)
        self.assertEqual(receipt_query("42", filters, NOW)["user_id"], "42")
        with self.assertRaises(ValueError):
            parse_filters("since=2026-12-19 until=2026-12-18")
        db = Database()
        for uid, ref in (("42", "mine"), ("43", "other")):
            db["wallet_operation_receipts"].insert_one({"_id": ref, "user_id": uid, "kind": "deposit",
                "network": "wax", "token": "NOVO", "amount": "2.5", "status": "credited", "created": NOW,
                "reversed_by": None})
        rows, truncated = wallet_history(db, "42", filters, NOW)
        self.assertFalse(truncated)
        self.assertEqual([(row["reference"], row["amount"]) for row in rows], [("mine", "2.5")])

    async def test_ledger_uses_exact_recipient_and_hides_anonymous_reference(self):
        txs = Mock()
        txs.find.return_value = Cursor([
            {"_id": "nft", "type": "nft_sale", "from": "42", "amount": 10,
             "timestamp": NOW.isoformat(), "asset_ids": ["900"]},
            {"_id": "private", "type": "tipa", "from": "51", "amount": 12, "amount_per_recipient": 3,
             "timestamp": NOW.isoformat()},
        ])
        rows, _ = wallet_history({"transactions": txs, "wallet_operation_receipts": Database()["receipts"]},
                                 "42", parse_filters("network=dcore", today=date(2026, 12, 18)), NOW)
        query = txs.find.call_args.args[0]
        self.assertEqual(query["$or"][1]["recipient_ids"], "42")
        self.assertEqual(query["$or"][2]["to"]["$regex"], "(?:^|,)42(?:,|$)")
        by_kind = {row["kind"]: row for row in rows}
        self.assertEqual(by_kind["nft"]["reference"], "nft")
        self.assertEqual(by_kind["tip_received"]["amount"], "3")
        self.assertIsNone(by_kind["tip_received"]["reference"])

    async def test_admin_health_requires_explicit_grant_and_sends_dm(self):
        db = Database()
        now = datetime.now(timezone.utc)
        db["wallet_operation_receipts"].insert_one({"kind": "withdrawal", "status": "pending", "created": now})
        db["wallet_deposit_reviews"].insert_one({"status": "review", "created": now})
        db["wallet_log_failures"].insert_one({"created": now, "network": "wax", "error": "Forbidden"})
        data = wallet_health(db, now)
        self.assertEqual([data[k] for k in ("withdrawals", "deposit_reviews", "log_failures")], [1, 1, 1])
        ctx = NS(author=NS(id=42, send=AsyncMock()), guild=NS(id=21), send=AsyncMock())
        bot = NS(admin_ids=(99,), db=db)
        cog = WalletActivity(bot)
        with patch("cogs.wallet_activity.wallet_health", wraps=wallet_health) as query:
            await WalletActivity.wallet_health_command.callback(cog, ctx)
            query.assert_not_called()
        bot.admin_ids = (42,)
        await WalletActivity.wallet_health_command.callback(cog, ctx)
        embed = ctx.author.send.await_args.kwargs["embed"]
        self.assertEqual([f.value for f in embed.fields[:3]], ["1", "1", "1"])
        ctx.send.assert_not_awaited()

    async def test_closed_dm_does_not_publish_history_in_guild(self):
        forbidden = discord.Forbidden(NS(status=403, reason="Forbidden"), "Cannot DM")
        ctx = NS(author=NS(id=42, send=AsyncMock(side_effect=forbidden)), guild=NS(id=21), send=AsyncMock())
        details = discord.Embed(description="Private receipt")
        await WalletActivity.private_reply(ctx, embed=details)
        self.assertNotIn("Private receipt", str(ctx.send.await_args))
        self.assertNotIn("embed", ctx.send.await_args.kwargs)

    async def test_failed_alert_is_recorded(self):
        db = Database()
        channel = NS(send=AsyncMock(side_effect=TimeoutError))
        bot = NS(db=db, get_channel=Mock(return_value=channel))
        with self.assertLogs("tools.wallet_channel_log", "WARNING"):
            await send_wallet_log(bot, "withdraw", "42", "NOVO", 1, network="wax", reference="ref")
        stored = db["wallet_log_failures"].find_one({})
        self.assertEqual((stored["reference"], stored["error"]), ("ref", "TimeoutError"))
