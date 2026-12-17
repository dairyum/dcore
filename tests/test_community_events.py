import asyncio
from datetime import datetime, timedelta, timezone
from threading import Barrier, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from cogs.community_events import CommunityEvents, invitation_view, poll_card, public_view
from economy_fakes import Collection
from test_release_flows import ReleaseCollection
from tools.community_events import change, future_time, poll_action, poll_options, session_action, tally


NOW = datetime(2027, 1, 3, 15, 0, tzinfo=timezone.utc)
REFERENCE = "a" * 32


def session(**fields):
    starts = (NOW + timedelta(hours=2)).isoformat()
    return {"_id": REFERENCE, "guild_id": "12", "state": "open", "revision": 0, "capacity": 1,
            "starts": starts, "ends": (NOW + timedelta(hours=3)).isoformat(),
            "attendees": [], "waiting": [], "invites": {}, "next_transition": starts, **fields}


def poll(**fields):
    return {"_id": REFERENCE, "guild_id": "12", "state": "open", "revision": 0, "title": "Next trivia",
            "options": ["WAX", "Animals"], "closes": (NOW + timedelta(minutes=20)).isoformat(),
            "ballots": {}, **fields}


class AtomicCollection(Collection):
    def __init__(self):
        super().__init__()
        self.lock = RLock()

    def find_one(self, *args, **kwargs):
        with self.lock:
            return super().find_one(*args, **kwargs)

    def find_one_and_update(self, query, *args, **kwargs):
        with self.lock:
            if not self.find_one(query):
                return None
            return super().find_one_and_update(query, *args, **kwargs)


class SessionAndPollTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_join_never_overbooks_the_last_place(self):
        collection = AtomicCollection()
        collection.insert_one(session())
        first_attempts = Barrier(2, timeout=5)

        def add(member):
            def decide(current):
                if not current["revision"]:
                    first_attempts.wait()
                return session_action(current, "join", member, NOW)
            return change(collection, {"_id": REFERENCE, "guild_id": "12"}, decide)

        await asyncio.gather(*(asyncio.to_thread(add, member) for member in ("100", "200")))
        row = collection.find_one({"_id": REFERENCE})
        self.assertEqual(len(row["attendees"]), 1)
        self.assertEqual(len(row["waiting"]), 1)
        self.assertEqual(set(row["attendees"] + row["waiting"]), {"100", "200"})

    async def test_waitlist_invitations_are_reserved_and_recoverable(self):
        row = session(attendees=["100"], waiting=["200", "300"])
        updates, _ = session_action(row, "leave", "100", NOW)
        row.update(updates)
        invite = row["invites"]["200"]
        saved_view = invitation_view(REFERENCE, invite)
        self.assertTrue(saved_view.is_persistent())
        self.assertEqual(set(row["invites"]), {"200"})
        updates, _ = session_action(row, "join", "400", NOW)
        row.update(updates)
        self.assertEqual(row["waiting"], ["300", "400"])
        _, denied = session_action(row, "accept", "300", NOW, invite["id"])
        self.assertIn("expired", denied)
        updates, _ = session_action(row, "accept", "200", NOW, invite["id"])
        row.update(updates)
        self.assertEqual(row["attendees"], ["200"])
        self.assertEqual(row["invites"], {})
        updates, _ = session_action(row, "accept", "200", NOW, invite["id"])
        self.assertEqual(updates, {})

    async def test_expired_or_declined_offers_advance_the_queue(self):
        row = session(attendees=["100"], waiting=["200", "300", "400"])
        updates, _ = session_action(row, "leave", "100", NOW)
        row.update(updates)
        later = NOW + timedelta(minutes=31)
        updates, _ = session_action(row, "tick", "", later)
        row.update(updates)
        self.assertEqual(set(row["invites"]), {"300"})
        updates, _ = session_action(row, "decline", "300", later, row["invites"]["300"]["id"])
        row.update(updates)
        self.assertEqual(set(row["invites"]), {"400"})
        updates, _ = session_action(row, "tick", "", NOW + timedelta(hours=2))
        row.update(updates)
        self.assertTrue(row["registration_closed"])
        self.assertEqual(row["next_transition"], row["ends"])
        self.assertFalse(row["invites"])

    async def test_poll_counts_are_hidden_until_close_and_only_latest_vote_counts(self):
        collection = AtomicCollection()
        collection.insert_one(poll())
        selector = {"_id": REFERENCE, "guild_id": "12"}
        for user, answer in (("100", 0), ("100", 1), ("200", 1)):
            result = change(collection, selector, lambda row: poll_action(row, "vote", user, NOW, answer))
        open_card = poll_card(result.row)
        self.assertNotIn("Total ballots", [field.name for field in open_card.fields])
        self.assertTrue(public_view("poll", result.row).is_persistent())
        result = change(collection, selector, lambda row: poll_action(row, "tick", "", NOW + timedelta(minutes=20)))
        self.assertEqual(tally(result.row), [0, 2])
        self.assertEqual(result.row["state"], "closed")
        self.assertIsNone(public_view("poll", result.row))
        self.assertIn("100.0%", poll_card(result.row).description)
        late = change(collection, selector, lambda row: poll_action(row, "vote", "100", NOW + timedelta(minutes=21), 0))
        self.assertEqual(tally(late.row), [0, 2])
        after_deadline, _ = poll_action(poll(), "cancel", "100", NOW + timedelta(minutes=21))
        self.assertEqual(after_deadline["state"], "closed")

    async def test_poll_voting_role_and_manage_events_gate(self):
        cog = CommunityEvents(SimpleNamespace(db={"community_polls": None, "community_sessions": None}))
        cog._modify = AsyncMock()
        member = SimpleNamespace(id=100, guild_permissions=SimpleNamespace(manage_events=False),
                                 get_role=lambda role: None)
        reply = AsyncMock()
        row = poll(organizer="200", role_id="500")
        await cog.handle(reply, member, "poll", row, "vote", option=0)
        self.assertIn("role required", reply.await_args.args[0])
        await cog.handle(reply, member, "poll", row, "close")
        self.assertIn("Manage Events", reply.await_args.args[0])
        cog._modify.assert_not_awaited()

    async def test_restart_reveals_closed_poll_on_original_announcement(self):
        records = ReleaseCollection()
        records.insert_one(poll(channel_id="45", needs_refresh=True, refresh_after=NOW.isoformat(),
                                ballots={"100": 1}))
        bot = SimpleNamespace(db={"community_sessions": None, "community_polls": records})
        message = SimpleNamespace(id=700, edit=AsyncMock())
        channel = SimpleNamespace(send=AsyncMock(return_value=message), get_partial_message=lambda identifier: message)
        with patch("cogs.community_events.utcnow", return_value=NOW), patch("tools.community_events.utcnow", return_value=NOW):
            first = CommunityEvents(bot)
            first.get_channel = lambda row: channel
            await first.refresh("poll", REFERENCE)
            self.assertEqual(records.find_one({"_id": REFERENCE})["message_id"], "700")
            restarted = CommunityEvents(bot)
            restarted.get_channel = lambda row: channel
            row = await restarted.read("poll", REFERENCE, 12)
            await restarted._modify("poll", row, "close")
            await restarted.refresh("poll", REFERENCE)
        channel.send.assert_awaited_once()
        message.edit.assert_awaited_once()
        self.assertIsNone(message.edit.await_args.kwargs["view"])
        self.assertIn("100.0%", message.edit.await_args.kwargs["embed"].description)

    def test_normalize_time_and_reject_duplicate_options(self):
        date = future_time("2027-01-04T12:00:00-05:00", NOW)
        self.assertEqual(date.isoformat(), "2027-01-04T17:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            future_time("2027-01-04T12:00:00", NOW)
        with self.assertRaisesRegex(ValueError, "different options"):
            poll_options("NOVO | novo")
