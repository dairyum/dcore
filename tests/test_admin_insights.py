import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from cogs.guardian import Guardian, inspect_link, risk
from cogs.rolemenu import RoleMenu
from cogs.security import Moderation
from cogs.tickets import Tickets
from cogs.welcome import personalized
from economy_fakes import Database
from tools import admin_insights as insights, network_health as rpc, ticket_support as support


class AdminTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.bot = NS(db=self.db)
        self.ctx = NS(guild=NS(id=1), author=NS(id=2, guild_permissions=NS(administrator=False, manage_channels=False),
                      roles=[]), channel=NS(id=3, send=AsyncMock()), interaction=True, send=AsyncMock(), defer=AsyncMock())

    async def test_routes_and_prefix_compatibility(self):
        async with commands.Bot(command_prefix="!", intents=discord.Intents.none()) as bot:
            await bot.add_cog(Moderation(bot))
            for group, expected in [("security", {"history", "warnings"}), ("server_stats", {"compare", "info"})]:
                self.assertEqual({c.name for c in bot.tree.get_command(group).commands}, expected)
            for prefix in ("warnings", "serverinfo"):
                self.assertIsNotNone(bot.get_command(prefix))

    def test_risk_expires_and_lockdown_overrides(self):
        settings = {"window_seconds": 10, "threshold": 2}
        events = [(1, False), (10, True)]
        self.assertIn("80/100", risk(settings, events, False, 11)[0])
        self.assertIn("0/100", risk(settings, events, False, 21)[0])
        self.assertIn("100/100", risk(settings, [], True, 21)[0])

    async def test_false_positive_only_saves_host(self):
        raw = "https://discord.com@a.bad.example/path?secret=xyz"
        host, signals = inspect_link(raw, {"bad.example"})
        self.assertEqual(host, "a.bad.example")
        self.assertEqual(len(signals), 2)
        cog = Guardian.__new__(Guardian)
        cog.bot, cog._blacklist_domains = self.bot, {"bad.example"}
        await Guardian.false_positive.callback(cog, self.ctx, raw)
        row = self.db["scam_reviews"].find_one({"guild_id": "1"})
        self.assertNotIn("xyz", str(row))
        self.assertEqual(cog._blacklist_domains, {"bad.example"})
        self.assertTrue(self.ctx.send.await_args.kwargs["ephemeral"])

    async def test_suspicion_alert_preserves_message(self):
        cog = Guardian.__new__(Guardian)
        cog._blacklist_domains, cog._blacklist_users = set(), set()
        cog._get_config_async = AsyncMock(return_value={"antiraid": {"alert_channel_id": 3}, "scamguard": {"enabled": True}})
        cog._alert = AsyncMock()
        message = NS(guild=NS(id=1, get_channel=lambda i: True), channel=NS(mention="chan"),
                     content="https://bit.ly/a", author=NS(id=1, bot=False, mention="user"), delete=AsyncMock())
        await cog.on_message(message)
        cog._alert.assert_awaited_once()
        message.delete.assert_not_awaited()

    async def test_ticket_excerpts(self):
        async def history(limit):
            for uid, text in [(2, "Missing NFT?"), (3, "Checking"), (2, "password is test")]:
                yield NS(author=NS(id=uid, bot=False), content=text)
        text = await support.summary(NS(history=history), {"user_id": "2", "reason": "Deposit", "awaiting_staff_response": True})
        self.assertIn("Missing NFT", text)
        self.assertIn("Checking", text)
        self.assertNotIn("password", text)
        self.assertIn("Awaiting staff", text)

    async def test_templates_require_staff_and_explicit_publication(self):
        cog = Tickets.__new__(Tickets)
        cog.tickets_col = self.db["tickets"]
        cog._get_config = AsyncMock(return_value={"support_role_id": 44})
        cog.tickets_col.insert_one({"guild_id": "1", "channel_id": "3", "category": "nft", "status": "open"})
        await Tickets.ticket_reply.callback(cog, self.ctx, template="purchase", publish=True)
        self.ctx.channel.send.assert_not_awaited()
        self.ctx.author.roles = [NS(id=44)]
        await Tickets.ticket_reply.callback(cog, self.ctx, template="purchase")
        self.ctx.channel.send.assert_not_awaited()
        await Tickets.ticket_reply.callback(cog, self.ctx, template="purchase", publish=True)
        self.ctx.channel.send.assert_awaited_once()
        self.assertFalse(cog.tickets_col.find_one({})["awaiting_staff_response"])

    async def test_link_owned_receipt_to_existing_ticket(self):
        cog = Tickets.__new__(Tickets)
        cog.bot, cog.tickets_col = self.bot, self.db["tickets"]
        self.ctx.guild.get_channel = lambda i: self.ctx.channel
        cog.tickets_col.insert_one({"guild_id": "1", "user_id": "2", "channel_id": "3", "status": "open", "intake": {}})
        self.db["wallet_operation_receipts"].insert_one({"_id": "ref", "user_id": "2", "status": "pending"})
        self.db["transactions"].insert_one({"type": "nft_sale", "from": "2", "tx_hash": "abc",
            "amount": 1, "token": "WAX", "status": "confirmed"})
        self.assertIsNone(support.lookup(self.db, 3, "ref"))
        self.assertIsNone(support.lookup(self.db, 3, "nft-abc"))
        self.assertEqual(support.lookup(self.db, 2, "nft-abc")["kind"], "nft")
        await Tickets.ticket_operation.callback(cog, self.ctx, "ref")
        await Tickets.ticket_operation.callback(cog, self.ctx, "nft-abc")
        self.assertEqual(cog.tickets_col.find_one({})["intake"]["operation"], "ref")

    async def test_rpc_semantics_and_redaction(self):
        self.assertTrue(rpc.valid("Base", {"result": "0x15"}))
        self.assertFalse(rpc.valid("Base", {"error": {"message": "denied"}}))
        self.assertFalse(rpc.valid("Solana", {"result": "bad"}))
        response = NS(status=200, json=AsyncMock(return_value={"result": "ok"}))
        request = AsyncMock()
        request.__aenter__.return_value = response
        session = NS(request=Mock(return_value=request))
        line = await rpc.probe(session, "Solana", "https://private.rpc/path/key", {})
        self.assertNotIn("private", line)
        self.assertIn("OK", line)
        self.assertFalse(session.request.call_args.kwargs["allow_redirects"])

    def test_cohorts_use_previous_authors_only(self):
        now = datetime(2026, 11, 3, tzinfo=timezone.utc)
        for offset, members in [(1, [1, 3]), (2, [1, 2]), (3, [1])]:
            with patch.object(insights, "now", return_value=now-timedelta(days=offset)):
                for uid in members:
                    insights.record(self.db, 1, "messages", uid)
                insights.record(self.db, 1, "joins")
        with patch.object(insights, "now", return_value=now):
            report = insights.compare(self.db, 1, 1)
            self.assertIn("50.0%", report.fields[0].value)
            self.assertIn("100.0%", report.fields[1].value)
            self.assertIn("net +1", report.fields[0].value)
            self.assertIn("No observations", insights.compare(self.db, 2, 1).fields[0].value)

    async def test_security_history_separates_scopes(self):
        self.db["server_config_history"].insert_one({"guild_id": "1", "created": "2026-01-01",
            "action": "change", "source": "dashboard", "actor_id": "9", "before": {"secret": "private"}})
        self.assertNotIn("private", insights.history(self.db, 2, 1, True))
        self.assertNotIn("change", insights.history(self.db, 2, 2, True))
        self.assertNotIn("change", insights.history(self.db, 2, 1, False))
        await Moderation.security.callback(Moderation(self.bot), self.ctx, True)
        self.assertIn("administrators", self.ctx.send.await_args.args[0])
        self.assertTrue(self.ctx.send.await_args.kwargs["ephemeral"])

    async def test_preview_checks_visibility_and_never_assigns(self):
        cog = RoleMenu.__new__(RoleMenu)
        cog._get_menu = AsyncMock(return_value={"posted": True, "title": "Test", "channel_id": "3", "required_role": "8",
            "roles": [{"role_id": "4"}], "approval": {"enabled": True}})
        cog._is_assignable = Mock(return_value=None)
        self.ctx.guild.get_channel = lambda i: NS(permissions_for=lambda member: NS(view_channel=True))
        self.ctx.guild.get_role = lambda i: NS(id=i, name="Test", permissions=discord.Permissions(send_messages=True))
        await RoleMenu.preview.callback(cog, self.ctx, 1)
        embed = self.ctx.send.await_args.kwargs["embed"]
        self.assertIn("missing", embed.description)
        self.assertIn("approval", embed.description)
        self.assertIn("send messages", embed.fields[0].value)

    def test_localized_interests_and_profile(self):
        body, heading = personalized({"message_es": "Hola {mention} {profile}"}, NS(guild=NS()),
                                      {"language": "es", "interest": "mining", "profile": "collector"})
        self.assertIn("Bienvenido", heading)
        self.assertIn("/minedash", body)
        self.assertEqual(body.count("/nft profile"), 1)
