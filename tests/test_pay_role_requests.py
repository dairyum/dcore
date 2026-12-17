import asyncio
from datetime import timedelta
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from cogs.pay import PaySystem
from cogs.rolemenu import RoleMenu
from economy_fakes import Collection, Database, transaction
from tools.nft_actions import NFTActionError
from tools.payment_requests import PaymentRequests, request_state
from tools.role_applications import ApplicationError, RoleApplications


class PaymentRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.wallets = self.db["wallets"]
        self.receipts = self.db["transactions"]
        self.bot = NS(db=self.db, wallets_collection=self.wallets, transactions_collection=self.receipts)
        self.service = PaymentRequests(self.bot)

    async def create(self):
        return await self.service.create(requester=10, payer=20, token="NOVO", amount=2.5, precision=4,
                                         concept="Private invoice", expires_in=60, guild=1, channel=2)

    async def test_payer_confirmation_is_atomic_and_replay_safe(self):
        row = await self.create()
        self.wallets.insert_one({"user_id": "20", "NOVO": 8.0})
        self.assertIsNotNone(await self.service.lookup(row["_id"], 10))
        self.assertIsNone(await self.service.lookup(row["_id"], 30))
        with patch("tools.payment_requests.transaction", transaction):
            with self.assertRaises(NFTActionError):
                await self.service.decide(row["_id"], 10, True)
            first, second = await asyncio.gather(self.service.decide(row["_id"], 20, True),
                                                 self.service.decide(row["_id"], 20, True))
        self.assertEqual(sum(result[1] for result in (first, second)), 1)
        self.assertEqual({result[0]["state"] for result in (first, second)}, {"paid"})
        self.assertEqual(self.wallets.find_one({"user_id": "20"})["NOVO"], 5.5)
        self.assertEqual(self.wallets.find_one({"user_id": "10"})["NOVO"], 2.5)
        tx = self.receipts.find_one({"type": "pay", "from": "20", "to": "10"})
        self.assertRegex(tx["tx_hash"], r"^[a-f0-9]{64}$")
        self.assertNotIn("Private invoice", str(tx))
        self.assertEqual(len(self.receipts.docs), 1)

    async def test_insufficient_funds_expiry_and_decline_leave_wallets_untouched(self):
        row = await self.create()
        self.wallets.insert_one({"user_id": "20", "NOVO": 2.0})
        with patch("tools.payment_requests.transaction", transaction):
            with self.assertRaisesRegex(NFTActionError, "enough balance"):
                await self.service.decide(row["_id"], 20, True)
            self.assertEqual(self.service.rows.find_one({"_id": row["_id"]})["state"], "pending")
            old = row["expires_at"] + timedelta(seconds=1)
            with patch("tools.payment_requests.utc_now", return_value=old):
                self.assertEqual(request_state((await self.service.decide(row["_id"], 20, True))[0]), "expired")
            self.assertEqual((await self.service.decide(row["_id"], 20, False))[0]["state"], "declined")
        self.assertEqual(self.wallets.find_one({"user_id": "20"})["NOVO"], 2.0)
        self.assertEqual(len(self.receipts.docs), 0)

    def test_legacy_prefix_payment_callback_remains_the_send_fallback(self):
        names = {command.name for command in PaySystem.pay.app_command.commands}
        self.assertEqual(names, {"send", "request", "requests"})
        self.assertEqual(PaySystem.pay.callback.__name__, "pay")


class ApplicationsCollection(Collection):
    def insert_one(self, row, **kwargs):
        if self.find_one({"pending_key": row["pending_key"]}):
            raise DuplicateKeyError("duplicate")
        return super().insert_one(row, **kwargs)

    def update_one(self, query, update, **kwargs):
        original = self.find_one(query)
        result = super().update_one(query, update, **kwargs)
        if original:
            for field in update.get("$unset", ()):
                self.docs[original["_id"]].pop(field, None)
        return result


class RoleLike:
    def __init__(self, id, position):
        self.id, self.position, self.name = id, position, f"Role {id}"

    def __ge__(self, other):
        return self.position >= other.position


class RoleApplicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.db["role_menu_applications"] = ApplicationsCollection()
        self.roles = {uid: RoleLike(uid, uid) for uid in (10, 11, 20)}
        self.member = NS(id=2, roles=[self.roles[10], self.roles[20]], top_role=self.roles[20],
                         guild_permissions=NS(manage_roles=False))
        self.member.get_role = lambda uid: next((r for r in self.member.roles if r.id == uid), None)
        self.member.add_roles = AsyncMock(side_effect=lambda role, **kwargs: self.member.roles.append(role))
        self.member.remove_roles = AsyncMock(side_effect=lambda *roles, **kwargs: [
            self.member.roles.remove(role) for role in roles])
        self.moderator = NS(id=3, guild_permissions=NS(manage_roles=True), top_role=RoleLike(100, 100))
        self.guild = NS(id=1, owner_id=999, me=NS(guild_permissions=NS(manage_roles=True)), get_role=self.roles.get,
                        fetch_member=AsyncMock(side_effect=lambda uid: {2: self.member, 3: self.moderator}[uid]))
        self.menu = ObjectId()
        self.cog = NS(bot=NS(db=self.db), _member_locks={}, menus_col=self.db["role_menus"],
                      _is_assignable=lambda guild, role: None)
        self.cog.menus_col.insert_one({"_id": self.menu, "guild_id": "1", "posted": True, "exclusive": True,
            "required_role": "20", "roles": [{"role_id": "10"}, {"role_id": "11"}],
            "approval": {"enabled": True, "revision": "v1", "question": "Which team do you play for?"}})
        self.service = RoleApplications(self.cog)

    async def submit(self):
        return await self.service.submit(self.guild, 2, str(self.menu), "v1", 11, "Team Blue")

    async def test_application_remains_pending_without_roles_until_review(self):
        row = await self.submit()
        self.member.add_roles.assert_not_awaited()
        with self.assertRaisesRegex(ApplicationError, "open application"):
            await self.submit()
        self.assertIsNone(await self.service.lookup(9, row["_id"]))
        with self.assertRaisesRegex(ApplicationError, "Manage Roles"):
            await self.service.decide(self.guild, 2, row["_id"], True)
        approved, changed = await self.service.decide(self.guild, 3, row["_id"], True)
        self.assertTrue(changed)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual({role.id for role in self.member.roles}, {11, 20})
        self.assertFalse((await self.service.decide(self.guild, 3, row["_id"], True))[1])
        self.member.add_roles.assert_awaited_once()

    async def test_changed_menu_cannot_be_approved_but_can_be_rejected(self):
        row = await self.submit()
        self.cog.menus_col.update_one({"_id": self.menu}, {"$set": {"approval.revision": "v2"}})
        with self.assertRaisesRegex(ApplicationError, "menu changed"):
            await self.service.decide(self.guild, 3, row["_id"], True)
        rejected, changed = await self.service.decide(self.guild, 3, row["_id"], False)
        self.assertTrue(changed)
        self.assertEqual(rejected["state"], "rejected")
        self.member.add_roles.assert_not_awaited()
        self.member.remove_roles.assert_not_awaited()

    def test_role_menu_app_commands_are_registered(self):
        self.assertLessEqual({"approval", "review", "applications"},
                             {command.name for command in RoleMenu.rolemenu_group.app_command.commands})
