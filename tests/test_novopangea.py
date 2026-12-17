import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from tools.nft_actions import NFTActionError
from tools.novopangea import (NovoPangea, COLLECTION, launch_time, template_id, template_ids, safe_https, launch_view)
from cogs.nft import NFTWallet
from cogs.help import COMMAND_SECTIONS
from social_fakes import Collection


class PublicInterfaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_launch_buttons_survive_restart_and_do_not_add_a_root(self):
        self.assertTrue(launch_view("a" * 32).is_persistent())
        self.assertLessEqual(len(NFTWallet.nft_group.app_command.commands), 25)
        commands = {command.qualified_name for command in NFTWallet.nft_group.walk_commands()
                    if command.app_command and not hasattr(command, "commands")}
        documented = {name.split(" <")[0].split(" [")[0] for name in COMMAND_SECTIONS["nft"]["commands"]}
        self.assertLessEqual(commands, documented)

    async def test_other_member_cannot_read_a_private_passport(self):
        col = SimpleNamespace(find_one=Mock(return_value={"public": False}))
        cog = object.__new__(NFTWallet)
        cog.bot = SimpleNamespace(db={"novo_passports": col})
        cog.novopangea = SimpleNamespace(holdings=AsyncMock())
        ctx = SimpleNamespace(author=SimpleNamespace(id=1), defer=AsyncMock(), send=AsyncMock())
        member = SimpleNamespace(id=2, display_name="Other member")
        await NFTWallet.nft_passport_show.callback(cog, ctx, member)
        self.assertIn("private", ctx.send.call_args.args[0])
        cog.novopangea.holdings.assert_not_awaited()


class ParsingTests(unittest.TestCase):
    def test_launch_dates_require_timezone_and_future(self):
        with self.assertRaises(NFTActionError):
            launch_time("2030-01-01T18:00:00")
        with self.assertRaises(NFTActionError):
            launch_time("2000-01-01T18:00:00Z")
        future = (datetime.now(timezone.utc) + timedelta(days=5)).astimezone(timezone(timedelta(hours=-5)))
        self.assertEqual(launch_time(future.isoformat()), future.astimezone(timezone.utc))

    def test_album_templates_and_metadata_shapes(self):
        self.assertEqual(template_ids("1,2,1"), ["1", "2"])
        for bad in ("", "1,not-an-id", ",".join(str(i) for i in range(21))):
            with self.assertRaises(NFTActionError):
                template_ids(bad)
        self.assertEqual(template_id({"data": {"template": {"template_id": 12}}}), "12")
        self.assertTrue(safe_https("https://wax.atomichub.io"))
        self.assertFalse(safe_https("javascript:alert(1)"))
        self.assertFalse(safe_https("https://user:password@example.com"))


class OwnershipTests(unittest.IsolatedAsyncioTestCase):
    def service(self):
        proof = {"account": "alice.wam", "memo": "novopass:" + "a" * 32,
                 "issued": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}
        cols = {name: Mock() for name in ("novo_passport_challenges", "novo_passports",
                                         "novo_wax_accounts", "user_nfts")}
        cols["novo_passport_challenges"].find_one.return_value = proof
        cols["novo_passports"].find_one.return_value = None
        cols["novo_wax_accounts"].find_one.return_value = None
        cols["user_nfts"].find_one.return_value = {"_id": "vault-asset", "asset_id": "123",
                                                 "user_id": None, "status": "pending_claim"}
        bot = SimpleNamespace(db=cols, get_cog=lambda _: SimpleNamespace(_sync_user_nft_roles=AsyncMock()))
        service = NovoPangea(bot, [], "tempestgame1")
        transfer = {"sender_name": "alice.wam", "recipient_name": "tempestgame1", "memo": proof["memo"],
                    "created_at_time": datetime.now(timezone.utc).timestamp() * 1000,
                    "assets": [{"asset_id": "123"}]}
        return service, cols, transfer

    async def test_link_requires_the_challenged_source_account(self):
        service, cols, transfer = self.service()
        service.api = AsyncMock(return_value=[{**transfer, "sender_name": "attacker.wam"}])
        with self.assertRaises(NFTActionError):
            await service.confirm_link("42")
        cols["novo_wax_accounts"].update_one.assert_not_called()
        cols["user_nfts"].update_one.assert_not_called()

    async def test_link_claims_vault_nft_and_consumes_proof_together(self):
        service, cols, transfer = self.service()
        service.api = AsyncMock(side_effect=[[transfer], {"asset_id": "123", "owner": "tempestgame1"}])
        async def transact(db, callback):
            return callback(None)
        with patch("tools.novopangea.transaction", side_effect=transact):
            self.assertEqual(await service.confirm_link("42"), "alice.wam")
        cols["novo_wax_accounts"].update_one.assert_called_once()
        claim = cols["user_nfts"].update_one.call_args.args[1]
        self.assertEqual(claim["$set"]["user_id"], "42")
        self.assertEqual(claim["$set"]["status"], "deposited")
        self.assertTrue(cols["novo_passport_challenges"].update_one.call_args.args[1]["$set"]["used"])

    async def test_nft_no_longer_in_vault_cannot_prove_ownership(self):
        service, cols, transfer = self.service()
        service.api = AsyncMock(side_effect=[[transfer], {"asset_id": "123", "owner": "someoneelse"}])
        with self.assertRaises(NFTActionError):
            await service.confirm_link("42")
        cols["novo_wax_accounts"].update_one.assert_not_called()

    async def test_album_combines_vault_and_verified_wallet_without_double_counting(self):
        profiles = SimpleNamespace(find_one=Mock(return_value={"wax_account": "alice.wam"}))
        assets = SimpleNamespace(find=Mock(return_value=[
            {"asset_id": "123", "template_id": "1"}, {"asset_id": "124", "template_id": "2"}]))
        sets = SimpleNamespace(find_one=Mock(return_value={"name": "Starter",
            "templates": [{"id": "1"}, {"id": "2"}, {"id": "3"}]}))
        service = NovoPangea(SimpleNamespace(db={"novo_passports": profiles, "user_nfts": assets,
                                                "novo_album_sets": sets}), [], "tempestgame1")
        service.api = AsyncMock(return_value=[
            {"asset_id": "123", "owner": "alice.wam", "template": {"template_id": "1"}},
            {"asset_id": "125", "owner": "alice.wam", "template": {"template_id": "2"}},
        ])
        _, missing, count = await service.album("42", "starter")
        self.assertEqual(missing, [{"id": "3"}])
        self.assertEqual(count, 3)
        service.api.assert_awaited_once()
        self.assertEqual(service.api.call_args.args[1]["collection_name"], COLLECTION)


class LaunchRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def service(self, cancelled=False):
        launches, reminders = Collection(), Collection()
        starts = datetime.now(timezone.utc) + timedelta(hours=1)
        launches.insert_one({"_id": "a" * 32, "name": "New release", "starts": starts.isoformat(),
                             "price": "100 NOVO", "requirements": "WAX account", "url": "https://example.com",
                             "cancelled": cancelled})
        reminders.insert_one({"_id": "subscription", "launch_id": "a" * 32, "user_id": "42",
                              "active": True, "status": "scheduled", "due": 1, "generation": "original"})
        user = SimpleNamespace(send=AsyncMock())
        bot = SimpleNamespace(db={"novo_launches": launches, "novo_launch_reminders": reminders},
                              get_user=lambda _: user)
        return NovoPangea(bot, [], "tempestgame1"), reminders, user

    async def test_delivered_reminder_is_not_sent_again_on_next_worker_run(self):
        service, reminders, user = self.service()
        await service.launch_reminders()
        await service.launch_reminders()
        user.send.assert_awaited_once()
        self.assertEqual(reminders.find_one({"_id": "subscription"})["status"], "delivered")

    async def test_cancelled_launch_does_not_send_reminders(self):
        service, reminders, user = self.service(cancelled=True)
        await service.launch_reminders()
        user.send.assert_not_awaited()
        self.assertEqual(reminders.find_one({"_id": "subscription"})["status"], "expired")
