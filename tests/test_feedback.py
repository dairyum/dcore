import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.feedback import Feedback, FeedbackStore, feedback_card


FEEDBACK_ID = "b" * 32
NOTICE_ID = "c" * 32
NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def row(**values):
    return {"_id": FEEDBACK_ID, "guild_id": "42", "guild_name": "Community", "author_id": "91",
            "title": "Add an event", "kind": "suggestion", "details": "Details", "created_at": NOW,
            "history": [], "revision": 0, "status": "Received", **values}


def event(**values):
    return {"id": NOTICE_ID, "status": "Planned", "note": "Next release", "changed_at": NOW,
            "delivery": "pending", "attempts": 0, **values}


class FeedbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = MagicMock()
        self.user = NS(send=AsyncMock())
        self.bot = NS(db={"community_feedback": self.rows}, get_user=lambda _: self.user)
        self.store = FeedbackStore(self.bot)

    async def test_submission_is_scoped_to_server_and_author(self):
        created = await self.store.submit(NS(id=42, name="Community"), 91, "bug", "Broken button", "Select does not open")
        self.rows.insert_one.assert_called_once_with(created)
        self.assertEqual((created["guild_id"], created["author_id"], created["status"]), ("42", "91", "Received"))
        self.rows.find_one.return_value = None
        self.assertIsNone(await self.store.find({"author_id": "92"}, created["_id"]))
        self.rows.find_one.assert_called_once_with({"author_id": "92", "_id": created["_id"]})

    async def test_status_change_and_pending_notification_use_one_conditional_write(self):
        self.rows.find_one.return_value = row()
        self.rows.update_one.return_value = NS(modified_count=1)
        self.assertEqual(await self.store.update(42, 93, FEEDBACK_ID, "Planned", "Next release"), "updated")
        self.rows.find_one.assert_called_once_with({"guild_id": "42", "_id": FEEDBACK_ID})
        criteria, update = self.rows.update_one.call_args.args
        self.assertEqual(criteria, {"guild_id": "42", "_id": FEEDBACK_ID, "revision": 0})
        self.assertEqual(update["$set"]["status"], "Planned")
        self.assertEqual(update["$push"]["history"]["delivery"], "pending")
        self.assertEqual(update["$push"]["history"]["note"], "Next release")

    async def test_concurrent_update_to_same_state_does_not_queue_duplicate(self):
        self.rows.find_one.side_effect = [row(), row(status="Planned", revision=1)]
        self.rows.update_one.return_value = NS(modified_count=0)
        self.assertEqual(await self.store.update(42, 93, FEEDBACK_ID, "Planned", ""), "unchanged")
        self.rows.update_one.assert_called_once()

    async def test_delivery_uses_stable_nonce_and_only_finishes_its_lease(self):
        self.rows.update_one.return_value = NS(modified_count=1)
        await self.store.deliver(row(), event(), {"delivery": "pending"})
        message = self.user.send.await_args.kwargs
        self.assertEqual(message["nonce"], NOTICE_ID[:25])
        self.assertEqual(message["embed"].fields[0].value, "Planned")
        claim, finish = self.rows.update_one.call_args_list
        self.assertEqual(claim.args[1]["$set"]["history.$.claim"],
                         finish.args[0]["history"]["$elemMatch"]["claim"])
        self.assertEqual(finish.args[1]["$set"]["history.$.delivery"], "sent")

    async def test_expired_or_lost_lease_cannot_send(self):
        self.rows.update_one.return_value = NS(modified_count=1)
        self.rows.find_one.return_value = None
        await self.store.deliver(row(), event(), {"delivery": "pending"})
        self.user.send.assert_not_awaited()
        self.rows.update_one.assert_called_once()

    async def test_dm_failures_retry_and_eventually_show_unavailable(self):
        self.rows.update_one.return_value = NS(modified_count=1)
        self.user.send.side_effect = discord.Forbidden(NS(status=403, reason="Forbidden"), "Closed DMs")
        await self.store.deliver(row(), event(), {"delivery": "pending"})
        self.assertIn("history.$.notify_at", self.rows.update_one.call_args.args[1]["$set"])
        await self.store.deliver(row(), event(attempts=4), {"delivery": "pending"})
        self.assertEqual(self.rows.update_one.call_args.args[1]["$set"]["history.$.delivery"], "unavailable")

    async def test_staff_queue_rechecks_permissions_before_showing_reports(self):
        cog = Feedback(self.bot)
        ctx = NS(interaction=object(), author=NS(id=91), send=AsyncMock(), defer=AsyncMock(),
                 guild=NS(id=42, fetch_member=AsyncMock(return_value=NS(guild_permissions=NS(manage_guild=False)))))
        await Feedback.queue.callback(cog, ctx, None, FEEDBACK_ID)
        self.rows.find_one.assert_not_called()
        ctx.send.assert_awaited_once_with("You need Manage Server to review feedback.", ephemeral=True)

    def test_maximum_detail_and_note_lengths_fit_discord(self):
        full = row(title="*" * 100, details="*" * 1200, guild_name="*" * 100,
                   history=[event(note="*" * 300)] * 7)
        self.assertLessEqual(len(feedback_card(full, staff=True)), 6000)
