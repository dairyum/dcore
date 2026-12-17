import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from tools.holder_roles import (
    HOLDER_SWEEP_BATCH_SIZE, HOLDER_SWEEP_INTERVAL_SECONDS,
    HolderRoles, lp_capital, validate_role,
)
from tools.nft_actions import NFTActionError
from cogs.nft import NFTWallet
from social_fakes import Database


def position(**changes):
    return {"id": 1, "pool": 7, "owner": "alice.wam", "closed": False, "liquidity": "100",
            "totalValue": 110, "totalFeesUSD": 10, "inRange": True, **changes}


class LiquidityTests(unittest.TestCase):
    def test_pending_fees_and_closed_positions_are_excluded(self):
        positive, capital = lp_capital([
            position(), position(id=2, closed=True, totalValue=9000),
            position(id=3, owner="other.wam", totalValue=10000),
        ], "alice.wam", 7)
        self.assertTrue(positive)
        self.assertEqual(capital, Decimal("100"))

    def test_range_requirement_and_zero_liquidity(self):
        positive, value = lp_capital([position(inRange=False)], "alice.wam", 7, True)
        self.assertFalse(positive)
        self.assertEqual(value, 0)
        self.assertFalse(lp_capital([position(liquidity="0")], "alice.wam", 7)[0])
        self.assertTrue(lp_capital([position(inRange=False)], "alice.wam", 7, False)[0])

    def test_bad_or_incomplete_data_does_not_become_a_negative_result(self):
        for row in (position(liquidity="NaN"), position(pool=8), position(closed=None),
                    position(totalFeesUSD=None), position(totalValue=5, totalFeesUSD=10)):
            with self.subTest(row=row), self.assertRaises(NFTActionError):
                lp_capital([row], "alice.wam", 7)
        with self.assertRaises(NFTActionError):
            lp_capital([position(), position()], "alice.wam", 7)

    def test_set_commands_are_separate(self):
        self.assertEqual(NFTWallet.lp_role.name, "lp_role")
        self.assertEqual(NFTWallet.nft_role_group.qualified_name, "nft role")
        self.assertEqual({item.name for item in NFTWallet.lp_role.app_command.commands},
                         {"set", "remove", "list", "check", "status"})


class EligibilityTests(unittest.IsolatedAsyncioTestCase):
    def service(self, role_present=True):
        role = SimpleNamespace(id=10, name="Holder")
        member = SimpleNamespace(id=42, bot=False, roles=[role] if role_present else [],
                                 add_roles=AsyncMock(), remove_roles=AsyncMock())
        guild = SimpleNamespace(id=1, get_member=lambda uid: member, get_role=lambda rid: role)
        cols = {"novo_passports": SimpleNamespace(find_one=Mock(return_value={
                    "wax_account": "alice.wam", "verified": "2026-11-05"})),
                "holder_role_members": SimpleNamespace(update_one=Mock(), delete_one=Mock())}
        storage = Database()
        cols["holder_verifications"] = storage["holder_verifications"]
        cols["holder_verification_events"] = storage["holder_verification_events"]
        service = HolderRoles(SimpleNamespace(db=cols, get_guild=lambda gid: guild), SimpleNamespace(api=AsyncMock()))
        return service, member, guild

    async def test_api_outage_preserves_role(self):
        from unittest.mock import patch
        service, member, _ = self.service()
        rule = {"_id": "lp", "kind": "lp", "guild_id": "1", "role_id": "10", "pool_id": 7}
        service.rules = AsyncMock(return_value=[rule])
        service.eligible = AsyncMock(side_effect=NFTActionError("offline"))
        with patch("tools.holder_roles.manageable", return_value=True):
            result = await service.sync_user("42", 1)
        member.remove_roles.assert_not_awaited()
        member.add_roles.assert_not_awaited()
        self.assertIn("kept", result[0])

    async def test_verified_negative_revokes_role(self):
        from unittest.mock import patch
        service, member, _ = self.service()
        service.rules = AsyncMock(return_value=[{"_id": "lp", "kind": "lp", "guild_id": "1",
                                                "role_id": "10", "pool_id": 7}])
        service.eligible = AsyncMock(return_value=False)
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.remove_roles.assert_awaited_once()

    async def test_external_nft_transfer_removes_holder_role(self):
        service, member, _ = self.service()
        service.rules = AsyncMock(return_value=[{"_id": "nft", "kind": "nft", "guild_id": "1",
            "role_id": "10", "collection": "novopangeaio", "source": "wallet", "min_count": 1}])
        service.nft_api.api.return_value = []
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        self.assertEqual(service.nft_api.api.await_args.args[1]["owner"], "alice.wam")
        member.remove_roles.assert_awaited_once()
        row = service.db["holder_verifications"].find_one({})
        self.assertEqual((row["state"], row["reason"]), ("removed", "insufficient_nfts"))
        self.assertEqual(row["policies"][0]["count"], 0)

    async def test_external_nft_api_failure_does_not_remove_role(self):
        service, member, _ = self.service()
        service.rules = AsyncMock(return_value=[{"_id": "nft", "kind": "nft", "guild_id": "1",
            "role_id": "10", "collection": "novopangeaio", "source": "wallet"}])
        service.nft_api.api.side_effect = NFTActionError("WAX unavailable")
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.remove_roles.assert_not_awaited()
        member.add_roles.assert_not_awaited()
        self.assertEqual(service.db["holder_verifications"].find_one({})["reason"], "api_unavailable")

    async def test_unlinked_wallet_loses_external_holder_eligibility(self):
        service, member, _ = self.service()
        service.db["novo_passports"].find_one.return_value = {}
        service.rules = AsyncMock(return_value=[{"_id": "nft", "kind": "nft", "guild_id": "1",
            "role_id": "10", "collection": "novopangeaio", "source": "wallet"}])
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.remove_roles.assert_awaited_once()
        service.nft_api.api.assert_not_awaited()

    async def test_same_role_from_multiple_requirements_uses_or(self):
        from unittest.mock import patch
        service, member, _ = self.service(role_present=False)
        rules = [{"_id": name, "kind": kind, "guild_id": "1", "role_id": "10"}
                 for name, kind in (("nft", "nft"), ("lp", "lp"))]
        service.rules = AsyncMock(return_value=rules)
        service.eligible = AsyncMock(side_effect=[True, NFTActionError("Alcor offline")])
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.add_roles.assert_awaited_once()
        member.remove_roles.assert_not_awaited()

    async def test_configuration_change_during_api_check_cannot_change_roles(self):
        from unittest.mock import patch
        service, member, _ = self.service()
        rule = {"_id": "lp", "kind": "lp", "guild_id": "1", "role_id": "10", "revision": "first"}
        service.rules = AsyncMock(side_effect=[[rule], [{**rule, "revision": "changed"}]])
        service.eligible = AsyncMock(return_value=False)
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.remove_roles.assert_not_awaited()

    async def test_unlink_during_api_check_cannot_grant_from_the_old_account(self):
        from unittest.mock import patch
        service, member, _ = self.service(role_present=False)
        service.db["novo_passports"].find_one.side_effect = [
            {"wax_account": "alice.wam", "verified": "first"}, {}]
        service.rules = AsyncMock(return_value=[{"_id": "lp", "kind": "lp", "guild_id": "1",
                                                "role_id": "10", "pool_id": 7}])
        service.eligible = AsyncMock(return_value=True)
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sync_user("42", 1)
        member.add_roles.assert_not_awaited()

    async def test_same_asset_in_vault_and_indexed_wallet_counts_once(self):
        service, _, _ = self.service()
        service.db["user_nfts"] = SimpleNamespace(find=Mock(return_value=[{"asset_id": "123", "template_id": "9"}]))
        service.nft_api.api.return_value = [{"asset_id": "123", "template": {"template_id": "9"},
                                            "owner": "alice.wam", "collection": {"collection_name": "novopangeaio"}}]
        rule = {"collection": "novopangeaio", "template_id": "9", "min_count": 2, "source": "both"}
        self.assertFalse(await service.nft_eligible(rule, "42", "alice.wam"))

    async def test_legacy_rules_still_count_vault_only(self):
        service, _, _ = self.service()
        service.db["user_nfts"] = SimpleNamespace(find=Mock(return_value=[]))
        self.assertFalse(await service.nft_eligible({"collection": "novopangeaio"}, "42", "alice.wam"))
        service.nft_api.api.assert_not_awaited()

    async def test_unverified_account_cannot_qualify_for_lp(self):
        service, _, _ = self.service()
        service.positions = AsyncMock(return_value=[position()])
        self.assertFalse(await service.eligible({"kind": "lp", "pool_id": 7}, "42", None))
        service.positions.assert_not_awaited()
        self.assertTrue(await service.eligible({"kind": "lp", "pool_id": 7, "min_usd": 100}, "42", "alice.wam"))
        self.assertFalse(await service.eligible({"kind": "lp", "pool_id": 7, "min_usd": 101}, "42", "alice.wam"))


class HourlySweepTests(unittest.IsolatedAsyncioTestCase):
    def service(self, profiles=(), tracked=(), holders=()):
        db = {
            "novo_passports": SimpleNamespace(find=Mock(return_value=[{"_id": uid} for uid in profiles])),
            "user_nfts": SimpleNamespace(distinct=Mock(return_value=[])),
            "holder_role_members": SimpleNamespace(find=Mock(return_value=list(tracked))),
        }
        db["holder_verification_runs"] = Database()["holder_verification_runs"]
        role = SimpleNamespace(members=[SimpleNamespace(id=uid) for uid in holders])
        guild = SimpleNamespace(id=1, get_role=lambda rid: role)
        service = HolderRoles(SimpleNamespace(db=db, get_guild=lambda gid: guild), None)
        service.rules = AsyncMock(return_value=[{"_id": "nft", "kind": "nft", "guild_id": "1",
            "role_id": "10", "collection": "novopangeaio"}])
        service.sync_user = AsyncMock()
        return service

    async def test_runs_at_startup_and_again_after_exactly_one_hour(self):
        service = self.service(profiles=["42"])
        self.assertEqual(HOLDER_SWEEP_INTERVAL_SECONDS, 3600)
        with patch("tools.holder_roles.time.monotonic", return_value=100) as clock:
            await service.sweep()
            service.sync_user.assert_awaited_once_with("42", 1)
            clock.return_value = 3699
            await service.sweep()
            self.assertEqual(service.sync_user.await_count, 1)
            clock.return_value = 3700
            await service.sweep()
            self.assertEqual(service.sync_user.await_count, 2)

    async def test_checks_previous_holders_even_without_linked_wallet_or_vault_nfts(self):
        service = self.service(tracked=[{"guild_id": "1", "user_id": "42"}], holders=[43])
        await service.sweep()
        self.assertEqual({call.args for call in service.sync_user.await_args_list}, {("42", 1), ("43", 1)})

    async def test_drains_batches_without_waiting_an_hour_and_prioritizes_holders(self):
        service = self.service(profiles=[str(uid) for uid in range(1, HOLDER_SWEEP_BATCH_SIZE + 4)], holders=[999])
        with patch("tools.holder_roles.time.monotonic", return_value=100):
            await service.sweep()
            self.assertEqual(service.sync_user.await_count, HOLDER_SWEEP_BATCH_SIZE)
            self.assertEqual(service.sync_user.await_args_list[0].args, ("999", 1))
            self.assertTrue(service.queue)
            await service.sweep()
            self.assertFalse(service.queue)
            self.assertEqual(service.sync_user.await_count, HOLDER_SWEEP_BATCH_SIZE + 4)
            self.assertEqual(service.rules.await_count, 1)

    async def test_restart_rebuilds_hourly_checks_from_saved_registrations(self):
        first = self.service(profiles=["42"])
        with patch("tools.holder_roles.time.monotonic", return_value=100):
            await first.sweep()
            restarted = self.service(profiles=["42"])
            await restarted.sweep()
        restarted.sync_user.assert_awaited_once_with("42", 1)

    async def test_manual_check_is_scoped_and_records_progress(self):
        service = self.service(profiles=["42"])
        service.next_sweep = float('inf')
        count = await service.request_guild_check(1)
        self.assertEqual(count, 1)
        service.rules.assert_awaited_once_with(1)
        await service.request_guild_check(1)
        self.assertEqual(len(service.queue), 1, 'Repeated requests must reuse queued work')
        await service.sweep()
        run = service.db["holder_verification_runs"].find_one({"_id": "1"})
        self.assertEqual((run["processed"], run["total"], run["status"]), (1, 1, 'completed'))


class HourlyLiquidityTests(unittest.IsolatedAsyncioTestCase):
    def service(self, in_range_only=False):
        db = Database()
        db["alcor_guild_roles"].insert_one({"_id": "1:7", "guild_id": "1", "role_id": "10",
            "pool_id": 7, "min_usd": 100, "in_range_only": in_range_only})
        db["novo_passports"].insert_one({"_id": "42", "wax_account": "alice.wam", "verified": "yes"})
        db["user_nfts"].distinct = Mock(return_value=[])
        role = SimpleNamespace(id=10, name="Liquidity provider")
        member = SimpleNamespace(id=42, bot=False, roles=[role])
        member.remove_roles = AsyncMock(side_effect=lambda *args, **kwargs: member.roles.remove(role))
        member.add_roles = AsyncMock(side_effect=lambda *args, **kwargs: member.roles.append(role))
        role.members = [member]
        guild = SimpleNamespace(id=1, get_member=lambda uid: member, get_role=lambda rid: role)
        service = HolderRoles(SimpleNamespace(db=db, get_guild=lambda gid: guild), None)
        service.alcor = AsyncMock(return_value=[position()])
        return service, member

    async def test_hourly_pass_revokes_each_type_of_lost_liquidity(self):
        # This exercises the complete scheduled path with only an LP rule:
        # saved wallet -> pool API -> principal/range validation -> Discord role.
        cases = [[], [position(closed=True)], [position(liquidity="0")],
                 [position(totalValue=109)], [position(inRange=False)], [position(owner="other.wam")]]
        for rows in cases:
            with self.subTest(rows=rows):
                service, member = self.service(in_range_only=True)
                with patch("tools.holder_roles.manageable", return_value=True), \
                        patch("tools.holder_roles.time.monotonic", return_value=100) as clock:
                    await service.sweep()
                    member.remove_roles.assert_not_awaited()
                    service.alcor.return_value = rows
                    clock.return_value = 3700
                    await service.sweep()
                member.remove_roles.assert_awaited_once()
                self.assertEqual(service.alcor.await_count, 2)

    async def test_fresh_pass_ignores_recent_cached_positions(self):
        service, member = self.service()
        with patch("tools.holder_roles.manageable", return_value=True), \
                patch("tools.holder_roles.time.monotonic", return_value=100):
            service.position_cache["7"] = (200, [position()])
            service.alcor.return_value = []
            await service.sweep()
        service.alcor.assert_awaited_once_with("/pools/7/positions")
        member.remove_roles.assert_awaited_once()

    async def test_alcor_outage_keeps_role_then_recovers_next_hour(self):
        service, member = self.service()
        service.alcor.side_effect = NFTActionError("Alcor offline")
        with patch("tools.holder_roles.manageable", return_value=True), \
                patch("tools.holder_roles.time.monotonic", return_value=100) as clock:
            await service.sweep()
            member.remove_roles.assert_not_awaited()
            member.add_roles.assert_not_awaited()
            service.alcor.side_effect = None
            service.alcor.return_value = []
            clock.return_value = 3700
            await service.sweep()
        member.remove_roles.assert_awaited_once()

    async def test_hourly_pass_restores_role_when_liquidity_returns(self):
        service, member = self.service()
        service.alcor.return_value = []
        with patch("tools.holder_roles.manageable", return_value=True), \
                patch("tools.holder_roles.time.monotonic", return_value=100) as clock:
            await service.sweep()
            member.remove_roles.assert_awaited_once()
            service.alcor.return_value = [position()]
            clock.return_value = 3700
            await service.sweep()
        member.add_roles.assert_awaited_once()

    async def test_malformed_alcor_response_cannot_revoke_role(self):
        service, member = self.service()
        service.alcor.return_value = {"error": "unavailable"}
        with patch("tools.holder_roles.manageable", return_value=True):
            await service.sweep()
        member.remove_roles.assert_not_awaited()
        member.add_roles.assert_not_awaited()
