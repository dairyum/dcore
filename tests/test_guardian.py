import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import discord

from cogs.guardian import Guardian, _normalize, _similarity, extract_domains


def make_guardian(config):
    g = Guardian.__new__(Guardian)
    g.bot = SimpleNamespace()
    g._recent_joins = {}
    g._admin_cache = {}
    g._config_cache = {}
    g._blacklist_domains = set()
    g._blacklist_users = set()
    g._get_config = lambda gid: config
    g._alerts = []
    g._activate_lockdown = AsyncMock()
    g._alert = AsyncMock(side_effect=lambda *a, **k: g._alerts.append((a, k)))
    return g


def make_member(guild_id, member_id, name="user", avatar_key="av"):
    return SimpleNamespace(
        guild=SimpleNamespace(id=guild_id),
        id=member_id,
        bot=False,
        display_name=name,
        name=name,
        display_avatar=SimpleNamespace(key=avatar_key),
        guild_permissions=SimpleNamespace(administrator=False),
        mention=f"<@{member_id}>",
    )


class HelperTests(unittest.TestCase):
    def test_normalize_strips_noise(self):
        self.assertEqual(_normalize("Dtem_pest | Official"), "dtempestofficial")
        self.assertEqual(_normalize("Ádmin\u200b"), "admin")

    def test_similarity(self):
        self.assertGreater(_similarity("admin", "admln"), 0.5)
        self.assertLess(_similarity("admin", "zzzzz"), 0.4)

    def test_extract_domains(self):
        got = extract_domains("join https://evil-claim.xyz/x and free.ml now")
        self.assertIn("evil-claim.xyz", got)
        self.assertIn("free.ml", got)


class AntiRaidTests(unittest.IsolatedAsyncioTestCase):
    def config(self, threshold=3, window=5):
        return {
            "antiraid": {"enabled": True, "threshold": threshold, "window_seconds": window,
                         "lockdown_seconds": 60, "alert_channel_id": None, "quarantine_role_id": None},
            "impersonation": {"enabled": False, "threshold": 0.85, "alert_channel_id": None},
            "scamguard": {"enabled": True},
        }

    async def test_join_wave_triggers_lockdown(self):
        g = make_guardian(self.config(threshold=3))
        for i in range(3):
            await Guardian.on_member_join(g, make_member(1, 100 + i))
        g._activate_lockdown.assert_awaited_once()
        reason = g._activate_lockdown.await_args[0][1]
        self.assertIn("3 entradas", reason)

    async def test_joins_below_threshold_do_not_trigger(self):
        g = make_guardian(self.config(threshold=3))
        await Guardian.on_member_join(g, make_member(1, 1))
        await Guardian.on_member_join(g, make_member(1, 2))
        g._activate_lockdown.assert_not_awaited()

    async def test_old_joins_outside_window_are_pruned(self):
        g = make_guardian(self.config(threshold=3, window=5))
        g._recent_joins[1] = [(time.time() - 100, 1), (time.time() - 90, 2)]
        await Guardian.on_member_join(g, make_member(1, 3))
        g._activate_lockdown.assert_not_awaited()


class ImpersonationTests(unittest.IsolatedAsyncioTestCase):
    def config(self):
        return {
            "antiraid": {"enabled": False, "threshold": 8, "window_seconds": 15, "lockdown_seconds": 60,
                         "alert_channel_id": None, "quarantine_role_id": None},
            "impersonation": {"enabled": True, "threshold": 0.85, "alert_channel_id": None},
            "scamguard": {"enabled": True},
        }

    def make(self, admin_names, admin_avatar="avX"):
        g = make_guardian(self.config())
        g._admin_cache[1] = (time.time(), [(111, [_normalize(n) for n in admin_names], admin_avatar)])
        return g

    async def test_decorated_name_is_flagged(self):
        g = self.make(["dtempest"])
        await g._check_impersonation(make_member(1, 999, name="Dtem.pest | Official", avatar_key="other"), self.config())
        g._alert.assert_awaited()

    async def test_same_avatar_is_flagged(self):
        g = self.make(["someadminname"], admin_avatar="SAMEHASH")
        await g._check_impersonation(make_member(1, 999, name="totally different", avatar_key="SAMEHASH"), self.config())
        g._alert.assert_awaited()

    async def test_innocent_name_is_not_flagged(self):
        g = self.make(["dtempest"])
        await g._check_impersonation(make_member(1, 999, name="randomplayer", avatar_key="nope"), self.config())
        g._alert.assert_not_awaited()


class GuardianRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def guardian(self):
        g = Guardian.__new__(Guardian)
        g._config_cache = {}
        g._blacklist_domains = set()
        g._blacklist_users = set()
        g._alert = AsyncMock()
        return g

    async def test_failed_restore_keeps_durable_record(self):
        g = self.guardian()
        coll = Mock()
        coll.find.return_value = [{"_id": "1", "until": 0, "prev_level": 0}]
        guild = SimpleNamespace(id=1, verification_level=discord.VerificationLevel.highest,
                                edit=AsyncMock(side_effect=discord.Forbidden(Mock(status=403, reason="Forbidden"), "denied")))
        g.bot = SimpleNamespace(db={"guardian_lockdowns": coll}, get_guild=lambda gid: guild)
        await Guardian.check_lockdowns.coro(g)
        coll.delete_one.assert_not_called()
        g._alert.assert_not_awaited()

    async def test_successful_restore_recovers_overwrites_and_quarantine(self):
        g = self.guardian()
        coll = Mock()
        coll.find.return_value = [{"_id": "1", "until": 0, "prev_level": 0,
            "overwrites": [{"channel_id": 2, "role_id": 3, "previous": {"send_messages": None}}],
            "quarantine_role_id": "3", "quarantined": [4]}]
        role = object()
        member = SimpleNamespace(roles=[role], remove_roles=AsyncMock())
        channel = SimpleNamespace(overwrites_for=lambda r: discord.PermissionOverwrite(send_messages=False), set_permissions=AsyncMock())
        guild = SimpleNamespace(id=1, verification_level=discord.VerificationLevel.highest, edit=AsyncMock(),
            get_channel=lambda cid: channel, get_role=lambda rid: role, get_member=lambda mid: member)
        g.bot = SimpleNamespace(db={"guardian_lockdowns": coll}, get_guild=lambda gid: guild)
        g._get_config_async = AsyncMock(return_value={"antiraid": {"alert_channel_id": None}})
        await Guardian.check_lockdowns.coro(g)
        self.assertIsNone(channel.set_permissions.call_args.kwargs["overwrite"])
        member.remove_roles.assert_awaited_once()
        coll.delete_one.assert_called_once()

    async def test_evidence_links_are_not_automatically_blacklisted(self):
        g = self.guardian()
        g.add_blacklist_entry = AsyncMock()
        await g.publish_scam_report({"report_id": 1, "target_id": "9", "reason": "Evidence https://discord.com/channels/123"})
        g.add_blacklist_entry.assert_not_awaited()
        await g.publish_scam_report({"report_id": 1, "blocked_domains": ["evil.example"]})
        g.add_blacklist_entry.assert_awaited_once_with("domain", "evil.example", source="report#1")

    async def test_regular_member_cannot_configure_guardian(self):
        g = self.guardian()
        ctx = SimpleNamespace(guild=object(), author=SimpleNamespace(guild_permissions=SimpleNamespace(administrator=False)))
        with self.assertRaises(discord.ext.commands.MissingPermissions):
            await g.cog_check(ctx)

    async def test_edited_scam_link_is_checked(self):
        g = self.guardian()
        g.on_message = AsyncMock()
        before = SimpleNamespace(content="hello")
        after = SimpleNamespace(content="https://evil.example")
        await g.on_message_edit(before, after)
        g.on_message.assert_awaited_once_with(after)


class ReportReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_owner_cannot_approve_even_by_direct_call(self):
        from cogs.reportscam import ReportScam
        col = Mock()
        bot = SimpleNamespace(admin_id=123, db={"scam_reports": col})
        report = ReportScam(bot)
        result = await report.set_status(1, "approved", 999)
        self.assertIn("Only the bot owner", result)
        col.update_one.assert_not_called()

    async def test_approval_publishes_only_explicit_domains(self):
        from cogs.reportscam import ReportScam
        col = Mock()
        col.find_one.return_value = {"report_id": 1, "status": "pending", "target_id": "9",
                                   "reason": "proof https://discord.com/channels/123"}
        col.update_one.return_value = SimpleNamespace(modified_count=1)
        guardian = SimpleNamespace(publish_scam_report=AsyncMock())
        bot = SimpleNamespace(admin_id=123, db={"scam_reports": col}, get_cog=lambda name: guardian)
        result = await ReportScam(bot).set_status(1, "approved", 123, ["https://evil.example/claim"])
        self.assertIn("approved", result)
        published = guardian.publish_scam_report.call_args.args[0]
        self.assertEqual(published["blocked_domains"], ["evil.example"])

    async def test_racing_review_does_not_publish_twice(self):
        from cogs.reportscam import ReportScam
        col = Mock()
        col.find_one.return_value = {"report_id": 1, "status": "pending", "target_id": "9"}
        col.update_one.return_value = SimpleNamespace(modified_count=0)
        guardian = SimpleNamespace(publish_scam_report=AsyncMock())
        bot = SimpleNamespace(admin_id=123, db={"scam_reports": col}, get_cog=lambda name: guardian)
        await ReportScam(bot).set_status(1, "approved", 123, ["evil.example"])
        guardian.publish_scam_report.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
