import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs import community_controls, incident_room
from economy_fakes import Database
from test_community_events import AtomicCollection, session
from tools.access_review import member_grants
from tools.alert_digest import current_events, enqueue_digest
from tools.community_events import change, checkin_action
from tools.quiet_hours import quiet_until, schedule


class CommunityControlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_roots_are_text_only(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            bot.db = Database()
            await community_controls.setup(bot)
            await incident_room.setup(bot)
            for name in ("access", "quiet", "checkin", "incident"):
                self.assertIsNotNone(bot.get_command(name))
            self.assertEqual(bot.tree.get_commands(), [])

    async def test_quiet_overnight_and_category(self):
        setting = schedule("22:00", "08:00", "UTC-05:00", "price")
        before = datetime(2026, 12, 18, 5, tzinfo=timezone.utc)
        end = datetime(2026, 12, 18, 13, tzinfo=timezone.utc)
        self.assertEqual(quiet_until(setting, "price", before), end)
        self.assertIsNone(quiet_until(setting, "price", end))
        self.assertIsNone(quiet_until(setting, "nft", before))
        db = Database()
        db["price_alerts"].insert_one({"_id": "alert", "owner": "42", "active": True, "generation": "one"})
        for _ in range(2):
            await enqueue_digest(db, 42, "price:alert", "occurrence", "NOVO crossed", subscription_id="alert",
                                 generation="one", due=end)
        row = db["alert_digest_events"].find_one({})
        self.assertEqual(row["check_at"], end)
        self.assertEqual(len(db["alert_digest_events"].docs), 1)
        self.assertEqual(current_events(db, "42", [row]), [row])
        db["price_alerts"].delete_one({"_id": "alert"})
        self.assertEqual(current_events(db, "42", [row]), [])

    async def test_attendance_does_not_include_waitlisted_or_duplicate_users(self):
        now = datetime(2027, 1, 3, 17, 1, tzinfo=timezone.utc)
        col = AtomicCollection()
        row = session(attendees=["1", "2"], waiting=["3"])
        col.insert_one(row)
        key = {"_id": row["_id"]}
        change(col, key, lambda r: checkin_action(r, "open", "99", now))
        await asyncio.gather(*[asyncio.to_thread(change, col, key,
                                                lambda r: checkin_action(r, "mark", "1", now)) for _ in range(2)])
        denied = change(col, key, lambda r: checkin_action(r, "mark", "3", now))
        self.assertIn("confirmed place", denied.message)
        change(col, key, lambda r: checkin_action(r, "close", "99", now + timedelta(minutes=1)))
        saved = col.find_one(key)
        self.assertEqual(saved["checkin"]["present"], ["1"])
        self.assertEqual(saved["checkin"]["registered"], ["1", "2"])
        self.assertFalse(checkin_action(saved, "mark", "2", now + timedelta(minutes=2))[0])

    async def test_access_uses_real_grant_sources(self):
        moderator = NS(id=3, name="Moderators", permissions=discord.Permissions(ban_members=True))
        staff = NS(id=4, name="Support", permissions=discord.Permissions.none())
        user = NS(id=42, guild=NS(owner_id=10), roles=[moderator, staff],
                  guild_permissions=discord.Permissions(ban_members=True))
        lines = member_grants(NS(admin_ids=(42,)), user, 4)
        self.assertIn("Ban or unban members: Moderators (3)", lines)
        self.assertIn("Support ticket access: configured role Support (4)", lines)
        self.assertTrue(any("direct user grant" in line for line in lines))

    async def test_incident_rooms_deny_everyone_even_if_misconfigured(self):
        everyone, bot, author = Mock(), Mock(), Mock()
        guild = NS(default_role=everyone, me=bot)
        rules = incident_room.room_permissions(guild, author, everyone)
        self.assertFalse(rules[everyone].view_channel)
        self.assertTrue(rules[bot].view_channel)
        self.assertTrue(rules[author].view_channel)

    async def test_publish_requires_the_reviewed_draft(self):
        db = Database()
        cog = incident_room.IncidentRooms(NS(db=db))
        cog._room = AsyncMock(return_value={"_id": "room", "draft": {"id": "new", "state": "ready", "text": "Update"}})
        ctx = NS(send=AsyncMock(), channel=NS(id=9), guild=NS(id=8))
        destination = NS(send=AsyncMock())
        await cog.incident_publish.callback(cog, ctx, destination, "old")
        destination.send.assert_not_awaited()
        self.assertIn("changed", ctx.send.await_args.args[0])

    async def test_approved_publish_claims_draft_once_and_disables_mentions(self):
        cog = incident_room.IncidentRooms(NS(db=Database()))
        cog.rooms = Mock()
        cog.rooms.update_one.side_effect = [NS(modified_count=1), NS(modified_count=1), NS(modified_count=0)]
        cog._room = AsyncMock(return_value={"_id": "room", "draft": {"id": "reviewed", "state": "ready", "text": "@everyone Update"}})
        guild = NS(id=8, me=NS(id=33))
        ctx = NS(send=AsyncMock(), author=NS(id=42), guild=guild, channel=NS(id=9))
        destination = NS(id=10, guild=guild, send=AsyncMock(return_value=NS(id=11)),
                         permissions_for=Mock(return_value=discord.Permissions(view_channel=True, send_messages=True, embed_links=True)))
        await cog.incident_publish.callback(cog, ctx, destination, "reviewed")
        await cog.incident_publish.callback(cog, ctx, destination, "reviewed")
        destination.send.assert_awaited_once()
        self.assertFalse(destination.send.await_args.kwargs["allowed_mentions"].everyone)
        self.assertEqual(cog.rooms.update_one.call_args_list[1].args[1]["$set"]["draft.message_id"], "11")
