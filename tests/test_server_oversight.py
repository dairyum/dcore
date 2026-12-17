import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from flask import Flask

from social_fakes import Database
from tools.server_audit import snapshot, record_changes, restore_preview, restore_configuration, begin_change, end_change
from tools.server_control_web import create_server_control_blueprint
from tools.server_permissions import scan_permissions
from cogs.server_control import ServerControl
from cogs.prefix import PrefixCog

GUILD = "123456789012345678"
USER = "323456789012345678"
OTHER = "223456789012345678"


class HistoryApiTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        app = Flask(__name__)
        app.register_blueprint(create_server_control_blueprint(self.db, lambda: {"user_id": USER},
            lambda user, guild: guild == GUILD, lambda *args: {}))
        self.client = app.test_client()

    def test_history_and_verifications_are_server_scoped(self):
        for gid in (GUILD, OTHER):
            self.db["server_config_history"].insert_one({"guild_id": gid, "created": "2026-11-05T00:00:00", "kind": "prefix"})
            self.db["holder_verifications"].insert_one({"guild_id": gid, "checked_at": "2026-11-05T00:00:00", "user_id": gid})
        history = self.client.get("/api/server-config/monitor?panel=history&guild_id=" + GUILD)
        self.assertEqual(len(history.json["rows"]), 1)
        checks = self.client.get("/api/server-config/monitor?panel=verifications&guild_id=" + GUILD)
        self.assertEqual([row["user_id"] for row in checks.json["rows"]], [GUILD])
        self.assertEqual(self.client.get("/api/server-config/monitor?guild_id=" + OTHER).status_code, 403)

    def test_foreign_history_cannot_be_previewed(self):
        self.db["server_config_history"].insert_one({"_id": "foreign", "guild_id": OTHER, "restorable": True, "kind": "prefix"})
        response = self.client.get("/api/server-config/restore-preview/foreign?guild_id=" + GUILD)
        self.assertEqual(response.status_code, 409)

    def test_member_filter_is_literal_and_scoped_to_the_server(self):
        for gid, uid, member_name in ((GUILD, USER, "Alice [Novo]"), (GUILD, OTHER, "Bob"), (OTHER, "9", "Alice [Novo]")):
            self.db["holder_verifications"].insert_one({"guild_id": gid, "user_id": uid, "member_name": member_name,
                "checked_at": "2026-11-05T00:00:00", "wax_account": "private.wam"})
        result = self.client.get("/api/server-config/monitor", query_string={"guild_id": GUILD, "q": "[Novo]"})
        self.assertEqual([row["user_id"] for row in result.json["rows"]], [USER])
        self.assertNotIn("private.wam", result.get_data(as_text=True))

    def test_public_history_does_not_round_discord_ids(self):
        self.db["server_config_history"].insert_one({"guild_id": GUILD, "kind": "tickets", "created": "now",
            "before": {"support_role_id": int(USER)}, "after": {"support_role_id": int(OTHER)}})
        response = self.client.get("/api/server-config/monitor?panel=history&guild_id=" + GUILD)
        self.assertEqual(response.json["rows"][0]["before"]["support_role_id"], USER)

    def test_flask_legacy_settings_are_audited_with_actor(self):
        app = self.client.application
        @app.post("/api/server-config/welcome")
        def change():
            self.db["welcome_config"].update_one({"guild_id": GUILD}, {"$set": {"enabled": True, "message": "Hello"}}, upsert=True)
            return {"success": True}
        response = self.client.post("/api/server-config/welcome", json={"guild_id": GUILD})
        self.assertEqual(response.status_code, 200)
        history = self.db["server_config_history"].find({})
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["actor_id"], USER)
        self.assertEqual(history[0]["after"]["message"], "Hello")

    def test_concurrent_configuration_writers_are_serialized(self):
        change = begin_change(self.db, "prefix", GUILD)
        with self.assertRaisesRegex(ValueError, "Another administrator"):
            begin_change(self.db, "prefix", GUILD)
        # Other servers and different features remain independent.
        other = begin_change(self.db, "prefix", OTHER)
        end_change(self.db, other, USER, "Admin", "prefix set", "discord")
        end_change(self.db, change, USER, "Admin", "prefix set", "discord")
        unlocked = begin_change(self.db, "prefix", GUILD)
        end_change(self.db, unlocked, USER, "Admin", "prefix set", "discord")


class RestoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix=".", intents=discord.Intents.none())
        self.bot.db = Database()
        self.bot._prefix_cache = {}
        await self.bot.add_cog(PrefixCog(self.bot))
        self.member = SimpleNamespace(id=int(USER), display_name="Admin", bot=False, guild_permissions=discord.Permissions.all())
        self.guild = SimpleNamespace(id=int(GUILD), name="Demo", me=SimpleNamespace(guild_permissions=discord.Permissions.all()),
            text_channels=[], fetch_member=AsyncMock(return_value=self.member))
        self.bot.get_guild = Mock(return_value=self.guild)

    async def asyncTearDown(self):
        await self.bot.close()

    def change_prefix(self, previous=".", current="!"):
        self.bot.db["server_prefixes"].insert_one({"guild_id": GUILD, "prefix": previous, "secret": "never expose"})
        before = snapshot(self.bot.db, "prefix", GUILD)
        self.bot.db["server_prefixes"].update_one({"guild_id": GUILD}, {"$set": {"prefix": current}})
        record_changes(self.bot.db, "prefix", GUILD, before, USER, "Admin", "prefix set", "discord")
        return self.bot.db["server_config_history"].find_one({})

    async def test_restores_previous_settings_and_cache_with_new_audit_entry(self):
        row = self.change_prefix()
        await restore_configuration(self.bot, self.guild, self.member, row["_id"])
        self.assertEqual(self.bot._prefix_cache[GUILD], ".")
        saved = self.bot.db["server_prefixes"].find_one({"guild_id": GUILD})
        self.assertEqual(saved["prefix"], ".")
        self.assertEqual(saved["secret"], "never expose")
        history = self.bot.db["server_config_history"].find({})
        self.assertEqual(len(history), 2)
        self.assertNotIn("secret", history[0]["before"])

    async def test_newer_changes_block_old_restorations(self):
        row = self.change_prefix()
        self.bot.db["server_prefixes"].update_one({"guild_id": GUILD}, {"$set": {"prefix": "?"}})
        with self.assertRaisesRegex(ValueError, "changed again"):
            await restore_configuration(self.bot, self.guild, self.member, row["_id"])
        self.assertEqual(self.bot.db["server_prefixes"].find_one({"guild_id": GUILD})["prefix"], "?")

    async def test_lost_permissions_block_a_queued_restoration(self):
        row = self.change_prefix()
        self.member.guild_permissions = discord.Permissions.none()
        with self.assertRaises(ValueError):
            await restore_configuration(self.bot, self.guild, self.member, row["_id"])

    async def test_dashboard_worker_records_before_and_after(self):
        self.bot.db["server_prefixes"].insert_one({"guild_id": GUILD, "prefix": "."})
        await ServerControl(self.bot).execute({"guild_id": GUILD, "actor_id": USER,
            "action": "prefix.set", "payload": {"new_prefix": "!"}})
        row = self.bot.db["server_config_history"].find_one({})
        self.assertEqual((row["before"]["prefix"], row["after"]["prefix"]), (".", "!"))
        self.assertEqual(row["actor_name"], "Admin")

    async def test_removed_rule_is_recreated_without_auditing_unrelated_rules(self):
        db = self.bot.db
        a = {"_id": GUILD + ":first", "guild_id": GUILD, "collection": "first", "role_id": "423456789012345678", "min_count": 1}
        b = {**a, "_id": GUILD + ":second", "collection": "second"}
        db["nft_guild_roles"].insert_one(a)
        db["nft_guild_roles"].insert_one(b)
        before = snapshot(db, "nft", GUILD)
        db["nft_guild_roles"].delete_one({"_id": a["_id"]})
        record_changes(db, "nft", GUILD, before, USER, "Admin", "nft role remove", "discord")
        row = db["server_config_history"].find_one({})
        self.guild.get_role = Mock(return_value=SimpleNamespace(is_default=lambda: False, managed=False))
        with patch("tools.holder_roles.validate_role"):
            await restore_configuration(self.bot, self.guild, self.member, row["_id"])
        self.assertEqual(len(db["server_config_history"].find({})), 2)
        self.assertEqual(db["nft_guild_roles"].find_one({"_id": a["_id"]})["collection"], 'first')
        self.assertEqual(db["nft_guild_roles"].find_one({"_id": b["_id"]}), b)

    async def test_discord_hooks_record_changes_without_duplicate_parent_history(self):
        worker = ServerControl(self.bot)
        worker._old_before = worker._old_after = None
        ctx = SimpleNamespace(guild=self.guild, author=self.member, command=SimpleNamespace(qualified_name="prefix set"))
        await worker.before_audit(ctx)
        self.bot.db["server_prefixes"].insert_one({"guild_id": GUILD, "prefix": "!"})
        await worker.after_audit(ctx)
        await worker.after_audit(ctx)
        self.assertEqual(len(self.bot.db["server_config_history"].find({})), 1)


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_reports_missing_roles_channels_and_overrides_without_mutation(self):
        db = Database()
        db["nft_guild_roles"].insert_one({"guild_id": GUILD, "role_id": "8"})
        db["welcome_config"].insert_one({"guild_id": GUILD, "enabled": True, "channel_id": 9})
        db["nft_stores"].insert_one({"_id": GUILD, "channel": 10})
        me = SimpleNamespace(guild_permissions=discord.Permissions.none(), top_role=SimpleNamespace(name="DCORE"))
        channel = SimpleNamespace(id=10, name="store", permissions_for=lambda member: discord.Permissions.none())
        guild = SimpleNamespace(id=int(GUILD), me=me, get_role=lambda rid: None,
                                get_channel=lambda cid: channel if cid == 10 else None, text_channels=[])
        bot = SimpleNamespace(db=db, intents=discord.Intents.none())
        report = await scan_permissions(bot, guild)
        codes = {item["code"] for item in report["issues"]}
        self.assertLessEqual({"missing_role", "missing_channel", "channel_permissions", "members_intent"}, codes)
        self.assertTrue(all(item["fix"] for item in report["issues"]))
        self.assertEqual(db["nft_guild_roles"].find_one({"guild_id": GUILD})["role_id"], "8")
