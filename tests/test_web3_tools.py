import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands
from pymongo.errors import OperationFailure

from cogs.wax_explorer import WAXExplorer
from cogs.web3_community import Web3Community, RoadmapView, url
from economy_fakes import Database, transaction
from tools import wax_explorer as wax, web3_funds as funds
from tools.nft_actions import NFTActionError
from tools.wax_swap import _pool_token


class Web3FundsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.bot = NS(tokens=[{"symbol": "NOVO", "precision": 4}])
        for uid in ("1", "2", "3"):
            self.db["wallets"].insert_one({"user_id": uid, "NOVO": 100})

    async def tx(self, function, *args):
        return await transaction(self.db, lambda session: function(self.db, *args, session))

    def balance(self, uid):
        return self.db["wallets"].find_one({"user_id": uid})["NOVO"]

    async def test_bounty_reserves_and_pays_once(self):
        row = await self.tx(funds.create, self.bot, "bounty", "guild", "1", "Artwork", "20")
        ref = row["_id"]
        self.assertEqual(self.balance("1"), 80)
        with self.assertRaises(NFTActionError):
            await self.tx(funds.submit, "other", ref, "2", "work")
        await self.tx(funds.submit, "guild", ref, "2", "work")
        with self.assertRaises(NFTActionError):
            await self.tx(funds.finish, "guild", ref, "bounty", "3", "approve", "2")
        with patch.object(self.db["transactions"], "insert_one", side_effect=OperationFailure("test")):
            with self.assertRaises(OperationFailure):
                await self.tx(funds.finish, "guild", ref, "bounty", "1", "approve", "2")
        self.assertEqual(self.balance("2"), 100)
        for _ in range(2):
            await self.tx(funds.finish, "guild", ref, "bounty", "1", "approve", "2")
        self.assertEqual(self.balance("2"), 120)
        self.assertEqual(self.db["transactions"].count_documents({}), 1)

    async def test_cancel_returns_bounty_reserve(self):
        row = await self.tx(funds.create, self.bot, "bounty", "guild", "1", "Artwork", "10")
        ref = row["_id"]
        await self.tx(funds.submit, "guild", ref, "2", "work")
        with self.assertRaises(NFTActionError):
            await self.tx(funds.finish, "guild", ref, "bounty", "1", "cancel", None)
        await self.tx(funds.withdrawal, "guild", ref, "2")
        await self.tx(funds.finish, "guild", ref, "bounty", "1", "cancel", None)
        self.assertEqual(self.balance("1"), 100)

    async def test_campaign_goal_and_idempotent_contribution(self):
        row = await self.tx(funds.create, self.bot, "fundraise", "guild", "1", "Event", "50")
        ref = row["_id"]
        for _ in range(2):
            await self.tx(funds.contribute, self.bot, "guild", ref, "2", "20", "op1")
        self.assertEqual(self.balance("2"), 80)
        with self.assertRaises(NFTActionError):
            await self.tx(funds.finish, "guild", ref, "fundraise", "1", "claim", None)
        with self.assertRaises(NFTActionError):
            await self.tx(funds.contribute, self.bot, "guild", ref, "3", "31", "op2")
        await self.tx(funds.contribute, self.bot, "guild", ref, "3", "30", "op3")
        await self.tx(funds.finish, "guild", ref, "fundraise", "1", "claim", None)
        self.assertEqual([self.balance(u) for u in ("1", "2", "3")], [150, 80, 70])

    async def test_campaign_cancel_refunds_all(self):
        row = await self.tx(funds.create, self.bot, "fundraise", "guild", "1", "Event", "50")
        ref = row["_id"]
        await self.tx(funds.contribute, self.bot, "guild", ref, "2", "10", "op1")
        await self.tx(funds.contribute, self.bot, "guild", ref, "3", "20", "op2")
        for _ in range(2):
            await self.tx(funds.finish, "guild", ref, "fundraise", "1", "cancel", None)
        self.assertEqual([self.balance(u) for u in ("1", "2", "3")], [100, 100, 100])


class ExplorerTests(unittest.IsolatedAsyncioTestCase):
    async def test_holders_validate_exact_contract_and_fallback(self):
        with patch.object(wax, "token_info", new_callable=AsyncMock, return_value={"supply": "100 WAX"}), \
             patch.object(wax, "history", new_callable=AsyncMock, side_effect=wax.ExplorerError("offline")), \
             patch.object(wax, "read", new_callable=AsyncMock, return_value={"holders": [{"account": "test.wam", "amount": "5"}]}) as read:
            rows, supply, source = await wax.holder_rows(None, "token", "eosio.token", "WAX")
        self.assertEqual((rows, supply, source), ([{"account": "test.wam", "amount": "5"}], "100 WAX", "Alcor"))
        self.assertIn("wax-eosio.token", read.await_args.args[2])

    async def test_pool_filter_matches_contract(self):
        with patch.object(wax, "read", new_callable=AsyncMock, return_value={"pools": [
            {"token_a_id": "novo-tokens.novo", "token_b_id": "wax-eosio.token"},
            {"token_a_id": "novo-other.novo", "token_b_id": "wax-eosio.token"}]}):
            result = await wax.pool_rows(None, "novo-tokens.novo")
        self.assertEqual(len(result), 1)

    def test_ram_formula_and_account_validation(self):
        estimate, spot = wax.ram_estimate(Decimal(2048), Decimal(10), 1)
        self.assertEqual((estimate, spot), (Decimal(10), Decimal(5)))
        with self.assertRaises(wax.ExplorerError):
            wax.ram_estimate(Decimal(2048), Decimal(10), 2)
        with self.assertRaises(wax.ExplorerError):
            wax.account_name("https://example.com")
        with self.assertRaises(NFTActionError):
            url("http://example.com")

    def test_current_alcor_token_ids_validate_contract_identity(self):
        self.assertEqual(_pool_token({"id": "novo-tokens.novo", "symbol": "NOVO"}), ("NOVO", "tokens.novo"))
        with self.assertRaises(ValueError):
            _pool_token({"id": "novo-tokens.novo", "symbol": "NOVO", "contract": "other.novo"})

    async def test_all_twenty_are_prefix_only(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            with patch.object(WAXExplorer, "cog_load", new_callable=AsyncMock):
                await bot.add_cog(WAXExplorer(bot))
            await bot.add_cog(Web3Community(bot))
            roots = ("wax resources ram tx contract holders tokencheck pools slippage permissions jobs bounty "
                     "partners snapshot governance fundraise translate gamestatus verify roadmap").split()
            self.assertTrue(all(bot.get_command(name) for name in roots))
            self.assertFalse(bot.tree.get_commands())


class CommunityControlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_vote_prevents_relinked_member_and_duplicate_wax_account(self):
        db = Database()
        db["web3_snapshots"].insert_one({"_id": "snap", "guild_id": "8", "payload": {"holders": [
            {"account": "first.wam", "amount": "1"}, {"account": "second.wam", "amount": "2"}]}})
        db["web3_proposals"].insert_one({"_id": "proposal", "guild_id": "8", "eligibility": "snapshot",
            "rule": "snap", "ends": datetime.now(timezone.utc) + timedelta(hours=1), "votes": {}})
        db["novo_wax_accounts"].insert_one({"_id": "first.wam", "user_id": "2"})
        cog = Web3Community(NS(db=db))
        user = NS(id=2)
        ctx = NS(author=user, guild=NS(id=8), send=AsyncMock())
        with patch("cogs.web3_community.transaction", side_effect=transaction):
            await Web3Community.governance_vote.callback(cog, ctx, "proposal", "yes")
            db["novo_wax_accounts"].delete_one({"_id": "first.wam"})
            db["novo_wax_accounts"].insert_one({"_id": "second.wam", "user_id": "2"})
            with self.assertRaises(NFTActionError):
                await Web3Community.governance_vote.callback(cog, ctx, "proposal", "no")
            db["novo_wax_accounts"].insert_one({"_id": "first.wam", "user_id": "3"})
            ctx.author = NS(id=3)
            with self.assertRaises(NFTActionError):
                await Web3Community.governance_vote.callback(cog, ctx, "proposal", "no")
        self.assertEqual(list(db["web3_proposals"].find_one({"_id": "proposal"})["votes"].values()), ["yes"])

    async def test_roadmap_select_has_readable_milestones(self):
        view = RoadmapView([{"_id": "alpha", "title": "Launch", "progress": 40,
                             "deadline": "2027-01-15", "description": "Launch the project"}])
        self.assertEqual(view.selector.options[0].value, "alpha")
        self.assertIn("40%", view.selector.options[0].description)
