import ast
import unittest
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.ext import commands
from flask import Flask
from social_fakes import Database

from cogs.prefix import PrefixCog
from cogs.server_control import ServerControl
from tools.server_control_specs import ACTIONS, validate_payload
from tools.server_control_web import create_server_control_blueprint

GUILD = "123456789012345678"
OTHER = "223456789012345678"
USER = "323456789012345678"
ROLE = "423456789012345678"


class ControlApiTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db["server_control_jobs"].count_documents = lambda query: len(self.db["server_control_jobs"].find(query))
        self.user = {"user_id": USER}
        self.metadata = {"channels": [], "categories": [], "roles": [], "tokens": ["NOVO"],
                         "permissions": {"administrator": True, "manage_roles": True, "manage_guild": True}}
        app = Flask(__name__)
        app.register_blueprint(create_server_control_blueprint(self.db, lambda: self.user,
            lambda user, guild: user == USER and guild == GUILD, lambda *args: self.metadata,
            allowed_origins=["http://localhost:5559"]))
        self.client = app.test_client()
        self.body = {"guild_id": GUILD, "action": "prefix.set", "payload": {"new_prefix": ","},
                     "request_id": "a" * 32}
        self.headers = {"X-DCORE-Action": "1"}

    def test_other_servers_and_signed_out_users_are_rejected(self):
        result = self.client.get("/api/server-config/control?guild_id=" + OTHER)
        self.assertEqual(result.status_code, 403)
        self.user = None
        self.assertEqual(self.client.post("/api/server-config/actions", json=self.body, headers=self.headers).status_code, 401)

    def test_mutations_require_dashboard_header_and_trusted_origin(self):
        self.assertEqual(self.client.post("/api/server-config/actions", json=self.body).status_code, 403)
        self.assertEqual(self.client.post("/api/server-config/actions", json=self.body,
            headers={**self.headers, "Origin": "https://attacker.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/server-config/actions", json=self.body,
            headers={**self.headers, "Origin": "http://localhost:5559"}).status_code, 202)

    def test_idempotent_request_does_not_create_a_second_action(self):
        first = self.client.post("/api/server-config/actions", json=self.body, headers=self.headers)
        second = self.client.post("/api/server-config/actions", json=self.body, headers=self.headers)
        self.assertEqual(first.json["job"]["id"], second.json["job"]["id"])
        self.assertEqual(len(self.db["server_control_jobs"].find({})), 1)
        self.assertEqual(self.client.post("/api/server-config/actions",
            json={**self.body, "payload": {"new_prefix": "!"}}, headers=self.headers).status_code, 409)

    def test_queue_uses_session_identity_and_does_not_allow_arbitrary_commands(self):
        response = self.client.post("/api/server-config/actions",
            json={**self.body, "actor_id": "999"}, headers=self.headers)
        row = self.db["server_control_jobs"].find_one({"_id": response.json["job"]["id"]})
        self.assertEqual(row["actor_id"], USER)
        self.assertEqual(self.client.post("/api/server-config/actions",
            json={**self.body, "action": "withdraw"}, headers=self.headers).status_code, 400)

    def test_status_lookup_cannot_read_other_servers(self):
        self.db["server_control_jobs"].insert_one({"_id": "foreign", "guild_id": OTHER})
        self.assertEqual(self.client.get("/api/server-config/actions/foreign?guild_id=" + GUILD).status_code, 404)

    def test_member_preview_result_is_visible_only_to_the_requesting_admin(self):
        jobs = self.db["server_control_jobs"]
        jobs.insert_one({"_id": "someone-elses-preview", "guild_id": GUILD, "actor_id": OTHER,
                         "action": "preview.giveaway", "status": "done", "results": [{"content": "Eligible"}]})
        self.assertEqual(self.client.get(
            "/api/server-config/actions/someone-elses-preview?guild_id=" + GUILD).status_code, 404)

    def test_snapshot_excludes_secrets_and_preserves_snowflake_precision(self):
        role = int(ROLE)
        self.db["ticket_config"].insert_one({"guild_id": GUILD, "support_role_id": role, "secret": "do-not-expose"})
        self.db["nft_guild_roles"].insert_one({"guild_id": GUILD, "collection": "novopangeaio",
                                               "role_id": ROLE, "secret": "do-not-expose"})
        response = self.client.get("/api/server-config/control?guild_id=" + GUILD)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("do-not-expose", response.get_data(as_text=True))
        self.assertEqual(response.json["resources"]["tickets"]["support_role_id"], ROLE)


class ValidationTests(unittest.TestCase):
    def test_every_dashboard_action_matches_an_existing_command_signature(self):
        callbacks = {}
        for path in (Path(__file__).resolve().parents[1] / "cogs").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
                names = {}
                for node in cls.body:
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    for dec in node.decorator_list:
                        if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                                and dec.func.attr in ("group", "command", "hybrid_group", "hybrid_command")):
                            continue
                        title = next((item.value.value for item in dec.keywords if item.arg == "name"
                                      and isinstance(item.value, ast.Constant)), node.name)
                        parent = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                        full_name = (names[parent] + " " if parent in names else "") + title
                        names[node.name] = full_name
                        callbacks[full_name] = node
        for action in ACTIONS.values():
            if action["command"] is None:
                continue
            with self.subTest(action=action["id"]):
                self.assertIn(action["command"], callbacks)
                node = callbacks[action["command"]]
                positional = node.args.args[2:]
                required = positional[:len(positional) - len(node.args.defaults)]
                required += [arg for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults) if default is None]
                accepted = {arg.arg for arg in positional + node.args.kwonlyargs}
                supplied = {item["name"] for item in action["fields"]} - {"post_channel"}
                self.assertLessEqual(supplied, accepted)
                self.assertLessEqual({arg.arg for arg in required}, supplied)

    def test_form_validation_rejects_unknown_fields_and_bad_numbers(self):
        for action, payload in [
            ("prefix.set", {"new_prefix": ",", "guild_id": OTHER}),
            ("mining.set", {"token": "NOVO", "min_reward": float("nan"), "max_reward": 1}),
            ("lp.set", {"pool_id": -1, "role": ROLE}),
            ("lp.set", {"pool_id": 1, "role": ROLE, "in_range_only": "false"}),
            ("prefix.set", {"new_prefix": " "}),
        ]:
            with self.subTest(action=action, payload=payload), self.assertRaises(ValueError):
                validate_payload(action, payload)


class WorkerPermissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix=".", intents=discord.Intents.none())
        self.bot.db = Database()
        self.bot._prefix_cache = {}
        await self.bot.add_cog(PrefixCog(self.bot))
        self.member = SimpleNamespace(id=int(USER), guild_permissions=discord.Permissions.all(), bot=False)
        self.guild = SimpleNamespace(id=int(GUILD), name="Demo",
            me=SimpleNamespace(guild_permissions=discord.Permissions.all()), text_channels=[],
            fetch_member=AsyncMock(return_value=self.member))
        self.bot.get_guild = Mock(return_value=self.guild)
        self.worker = ServerControl(self.bot)
        self.job = {"action": "prefix.set", "payload": {"new_prefix": ","}, "actor_id": USER, "guild_id": GUILD}

    async def asyncTearDown(self):
        await self.bot.close()

    async def test_live_permission_loss_rejects_a_previously_queued_action(self):
        self.member.guild_permissions = discord.Permissions.none()
        with self.assertRaises(commands.CheckFailure):
            await self.worker.execute(self.job)
        self.assertFalse(self.bot.db["server_prefixes"].find({}))

    async def test_worker_reuses_real_command_and_updates_bot_cache(self):
        result = await self.worker.execute(self.job)
        self.assertEqual(self.bot._prefix_cache[GUILD], ",")
        self.assertEqual(result[0]["embed"]["title"], "✅ Prefix Updated")
        self.guild.fetch_member.assert_awaited_once_with(int(USER))

    async def test_cross_guild_channel_is_rejected_before_publication(self):
        channel = Mock(spec=discord.TextChannel)
        channel.guild = SimpleNamespace(id=int(OTHER))
        self.guild.get_channel = Mock(return_value=channel)
        job = {**self.job, "action": "tickets.panel", "payload": {"channel": OTHER}}
        with self.assertRaises(ValueError):
            await self.worker.execute(job)
        self.assertFalse(self.bot.db["ticket_config"].find({}))
