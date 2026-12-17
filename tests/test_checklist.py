from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.checklist import ChecklistView, CommunityChecklist, has_read_rules, language_options, saved_language
from economy_fakes import Database


def configure(db, guild=1, **overrides):
    row = {"_id": str(guild), "enabled": True, "revision": "current", "rules_channel_id": "100",
           "rules_version": "rules-v1", "languages": ["English", "Español"],
           "require_wallet": True, "require_deposit": True, "require_wax": True}
    db["community_checklists"].insert_one({**row, **overrides})
    return {**row, **overrides}


def interaction(user_id=4, can_read=True, guild_id=1):
    channel = MagicMock(spec=discord.TextChannel, id=100)
    channel.permissions_for.return_value = NS(view_channel=can_read)
    guild = NS(id=guild_id, name="Community", get_channel=lambda channel_id: channel if channel_id == 100 else None)
    channel.guild = guild
    return NS(guild=guild, user=NS(id=user_id),
              response=NS(defer=AsyncMock(), send_message=AsyncMock()), edit_original_response=AsyncMock()), channel


class StoreTests(unittest.TestCase):
    def test_language_configuration_keeps_local_names_and_rejects_casefolded_duplicates(self):
        self.assertEqual(language_options(" English , Español, 中文 "), ["English", "Español", "中文"])
        with self.assertRaisesRegex(ValueError, "different"):
            language_options("English,ＥＮＧＬＩＳＨ")
        with self.assertRaisesRegex(ValueError, "characters"):
            language_options("English,")

    def test_saved_answers_match_only_current_steps(self):
        config = {"rules_version": "revision2", "languages": ["English", "Español"]}
        prior = {"rules_version": "revision1", "language": "eSPAñOL"}
        self.assertFalse(has_read_rules(config, prior))
        self.assertEqual(saved_language(config, prior), "Español")
        self.assertIsNone(saved_language({**config, "languages": ["English"]}, prior))

    def test_wallet_and_passport_evidence_is_derived_from_actual_records(self):
        db = Database()
        config = configure(db)
        cog = CommunityChecklist(NS(db=db, wallets_collection=db["wallets"]))
        db["wallets"].insert_one({"user_id": "4", "wax_address": "legacy.wam"})
        db["novo_passports"].insert_one({"_id": "4", "wax_account": "example.wam"})
        self.assertEqual(cog.evidence(config, "4"), {"wallet": True, "deposit": False, "wax": False})
        db["lightning_invoices"].insert_one({"user_id": "4", "payment_hash": "known"})
        db["novo_passports"].update_one({"_id": "4"}, {"$set": {"verified": "2026-11-20"}})
        self.assertEqual(cog.evidence(config, "4"), {"wallet": True, "deposit": True, "wax": True})
        self.assertEqual(cog.evidence(config, "5"), {"wallet": False, "deposit": False, "wax": False})


class PrivateChecklistTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        self.cog = CommunityChecklist(NS(db=self.db, wallets_collection=self.db["wallets"]))
        self.config = configure(self.db)

    async def test_member_controls_are_private_and_cannot_be_used_by_another_member(self):
        request, rules = interaction()
        await self.cog.show_for_interaction(request)
        request.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        view = request.edit_original_response.call_args.kwargs["view"]
        self.assertIsInstance(view, ChecklistView)
        self.assertTrue(any(getattr(item, "url", None) == "https://discord.com/channels/1/100" for item in view.children))
        foreign, _ = interaction(user_id=5)
        self.assertFalse(await view.interaction_check(foreign))
        foreign.response.send_message.assert_awaited_once()
        other_server, _ = interaction(guild_id=2)
        self.assertFalse(await view.interaction_check(other_server))

    async def test_old_view_and_inaccessible_rules_cannot_mark_progress(self):
        stale, _ = interaction()
        await self.cog.apply_step(stale, "old", language="English")
        self.assertIsNone(self.cog.progress.find_one({"_id": "1:4"}))
        self.assertIn("changed", stale.edit_original_response.call_args.kwargs["content"])

        denied, _ = interaction(can_read=False)
        await self.cog.apply_step(denied, "current")
        self.assertIsNone(self.cog.progress.find_one({"_id": "1:4"}))
        view = denied.edit_original_response.call_args.kwargs["view"]
        self.assertFalse(any(getattr(item, "label", "") == "Open rules" for item in view.children))

    async def test_language_and_rules_persist_per_guild_and_member(self):
        request, _ = interaction()
        await self.cog.apply_step(request, "current")
        request, _ = interaction()
        await self.cog.apply_step(request, "current", language="Español")
        progress = self.cog.progress.find_one({"_id": "1:4"})
        self.assertEqual(progress["rules_version"], "rules-v1")
        self.assertEqual(progress["language"], "Español")
        self.assertIsNone(self.cog.progress.find_one({"_id": "2:4"}))

    async def test_setup_preserves_rule_acknowledgement_unless_reset(self):
        request, rules = interaction()
        ctx = NS(interaction=request, guild=request.guild, author=request.user, defer=AsyncMock(), send=AsyncMock())
        await CommunityChecklist.setup_checklist.callback(self.cog, ctx, rules, "English, Español")
        self.assertEqual(self.cog.configuration(1)["rules_version"], "rules-v1")
        await CommunityChecklist.setup_checklist.callback(self.cog, ctx, rules, "English, Español", reset_rules=True)
        self.assertNotEqual(self.cog.configuration(1)["rules_version"], "rules-v1")

    async def test_disable_keeps_progress_and_prefix_cannot_expose_it(self):
        request, _ = interaction()
        await self.cog.apply_step(request, "current", language="English")
        ctx = NS(interaction=request, guild=request.guild, author=request.user, defer=AsyncMock(), send=AsyncMock())
        await CommunityChecklist.disable.callback(self.cog, ctx)
        self.assertIsNone(self.cog.configuration(1))
        self.assertEqual(self.cog.progress.find_one({"_id": "1:4"})["language"], "English")
        prefix = NS(interaction=None, send=AsyncMock())
        await CommunityChecklist.checklist.callback(self.cog, prefix)
        self.assertIn("privately", prefix.send.call_args.args[0])
