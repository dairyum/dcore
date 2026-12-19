import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands
from pymongo.errors import OperationFailure

from cogs.nft_sales_tools import NFTSalesTools, read_deadline, setup
from economy_fakes import Database, transaction
from test_web_market import Assets
from tools.nft_auction import close_auction, open_auction, place_bid
from tools.nft_cart import CartChanged, buy_cart, change_cart, inspect_cart
from tools.nft_listing_rules import ListingRuleError, create_coupon, expire_listings, set_deadline, utc
from tools.nft_web_market import MarketError, card, listings, review, settle, terms


class TimedAssets(Assets):
    def update_many(self, query, update, **kwargs):
        rows = self.find(query)
        count = sum(self.update_one({**query, "_id": row["_id"]}, update, **kwargs).modified_count for row in rows)
        return SimpleNamespace(modified_count=count)


class NFTSalesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.db["user_nfts"] = TimedAssets()
        self.db["tokens"].insert_one({"symbol": "NOVO", "precision": 4})
        for uid, amount in (("1", 0), ("2", 100), ("3", 100), ("4", 0)):
            self.db["wallets"].insert_one({"user_id": uid, "NOVO": amount})

    def asset(self, identifier, owner="1", price=None):
        row = {"_id": identifier, "asset_id": identifier, "user_id": owner, "collection": "test",
               "name": "Miner NFT", "status": "deposited"}
        if price is not None:
            row.update(status="market_locked", list_price=price, list_token="NOVO", listing_id="listing-"+identifier)
        self.db["user_nfts"].insert_one(row)

    def balance(self, user):
        return self.db["wallets"].find_one({"user_id": user})["NOVO"]

    async def run_tx(self, function, *args, **kwargs):
        return await transaction(self.db, lambda session: function(self.db, *args, session=session, **kwargs))

    async def test_auction_reserves_only_new_money_refunds_loser_and_settles_once(self):
        self.asset("101")
        row = await self.run_tx(open_auction, "1", "101", "20", "NOVO", 24, "8")
        ref = row["_id"]
        self.assertEqual(self.db["user_nfts"].find_one({"_id": "101"})["status"], "auction_locked")
        for guild, bidder, amount in (("9", "2", "20"), ("8", "1", "20"), ("8", "2", "19")):
            with self.assertRaises(ListingRuleError):
                await self.run_tx(place_bid, ref, guild, bidder, amount)
        await self.run_tx(place_bid, ref, "8", "2", "20")
        await self.run_tx(place_bid, ref, "8", "3", "25")
        await self.run_tx(place_bid, ref, "8", "2", "28")
        self.assertEqual([self.balance(uid) for uid in ("1", "2", "3")], [0, 72, 75])
        with self.assertRaises(ListingRuleError):
            await self.run_tx(close_auction, ref, cancel_by="1")
        with self.assertRaises(ListingRuleError):
            await self.run_tx(close_auction, ref)
        with patch("tools.nft_auction.utc", return_value=row["ends"]):
            settled = await self.run_tx(close_auction, ref)
            retried = await self.run_tx(close_auction, ref)
        self.assertEqual(settled, retried)
        self.assertEqual(settled["state"], "sold")
        self.assertEqual([self.balance(uid) for uid in ("1", "2", "3")], [28, 72, 100])
        self.assertEqual(self.db["transactions"].count_documents({"source": "discord_auction"}), 1)
        sold = self.db["user_nfts"].find_one({"_id": "101"})
        self.assertEqual((sold["status"], sold["user_id"]), ("deposited", "2"))
        self.assertNotIn("auction_id", sold)

    async def test_failed_sale_rolls_back_then_blocked_auction_refunds_everyone(self):
        self.asset("101")
        row = await self.run_tx(open_auction, "1", "101", "20", "NOVO", 24, "8")
        ref = row["_id"]
        await self.run_tx(place_bid, ref, "8", "2", "20")
        await self.run_tx(place_bid, ref, "8", "3", "22")
        with patch("tools.nft_auction.utc", return_value=row["ends"]):
            with patch.object(self.db["transactions"], "insert_one", side_effect=OperationFailure("offline")):
                with self.assertRaises(OperationFailure):
                    await self.run_tx(close_auction, ref)
            self.assertEqual([self.balance(uid) for uid in ("1", "2", "3")], [0, 80, 78])
            self.assertEqual(self.db["user_nfts"].find_one({"_id": "101"})["status"], "auction_locked")
            self.db["nft_config"].insert_one({"_id": "blocked_collections", "collections": ["test"]})
            self.assertEqual((await self.run_tx(close_auction, ref))["state"], "cancelled")
        self.assertEqual([self.balance(uid) for uid in ("1", "2", "3")], [0, 100, 100])
        self.assertEqual(self.db["user_nfts"].find_one({"_id": "101"})["user_id"], "1")

    async def test_coupon_scopes_discount_and_uses_to_atomic_checkout(self):
        self.asset("101", price=10)
        self.asset("102", owner="4", price=12)
        self.asset("103", price=30)
        with self.assertRaises(ListingRuleError):
            await self.run_tx(create_coupon, "1", ["101", "102"], 10, 24, 1)
        coupon = await self.run_tx(create_coupon, "1", ["101", "103"], 10, 24, 1)
        code = coupon["_id"]
        change_cart(self.db, "2", "add", ["101", "102"])
        change_cart(self.db, "3", "add", ["103"])
        _, _, quote, total = inspect_cart(self.db, "2", coupon=code)
        _, _, other_quote, _ = inspect_cart(self.db, "3", coupon=code)
        self.assertEqual(total, Decimal("21"))
        with patch.object(self.db["transactions"], "insert_one", side_effect=OperationFailure("offline")):
            with self.assertRaises(OperationFailure):
                await self.run_tx(buy_cart, quote)
        self.assertEqual(self.db["nft_coupons"].find_one({"_id": code})["uses"], 0)
        self.assertEqual(self.balance("2"), 100)
        first = await self.run_tx(buy_cart, quote)
        self.assertEqual(first, await self.run_tx(buy_cart, quote))
        self.assertEqual(self.db["nft_coupons"].find_one({"_id": code})["uses"], 1)
        with self.assertRaises(CartChanged):
            await self.run_tx(buy_cart, other_quote)
        self.assertEqual([self.balance(uid) for uid in ("1", "2", "3", "4")], [9, 79, 100, 12])
        self.assertEqual(self.db["transactions"].find_one({"coupon": code})["original_price"], 10)

    async def test_expired_coupon_invalidates_confirmation_and_preserves_regular_checkout(self):
        self.asset("101", price=10)
        coupon = await self.run_tx(create_coupon, "1", ["101"], 25, 24, 3)
        change_cart(self.db, "2", "add", ["101"])
        quote = inspect_cart(self.db, "2", coupon=coupon["_id"])[2]
        with patch("tools.nft_listing_rules.utc", return_value=coupon["expires"]):
            with self.assertRaises(CartChanged):
                await self.run_tx(buy_cart, quote)
        self.assertEqual(self.balance("2"), 100)
        self.assertEqual(inspect_cart(self.db, "2")[3], Decimal("10"))

    async def test_expired_listing_cannot_be_purchased_before_cleanup_and_returns_to_seller(self):
        self.asset("101", price=10)
        with self.assertRaises(ListingRuleError):
            set_deadline(self.db, "2", "101", utc() + timedelta(hours=1))
        deadline = utc() + timedelta(hours=1)
        set_deadline(self.db, "1", "101", deadline)
        row, _ = review(self.db, "2", "listing-101")
        self.assertEqual(card(row)["expires_at"], deadline.isoformat())
        quote = terms(row, "2")
        change_cart(self.db, "2", "add", ["101"])
        checkout = inspect_cart(self.db, "2")[2]
        with patch("tools.nft_listing_rules.utc", return_value=deadline):
            self.assertEqual(self.db["user_nfts"].count_documents(listings(self.db)), 0)
            with self.assertRaises(MarketError):
                await self.run_tx(settle, quote)
            with self.assertRaises(CartChanged):
                await self.run_tx(buy_cart, checkout)
        self.assertEqual(expire_listings(self.db, deadline), 1)
        self.assertEqual(expire_listings(self.db, deadline), 0)
        asset = self.db["user_nfts"].find_one({"_id": "101"})
        self.assertEqual((asset["user_id"], asset["status"], self.balance("2")), ("1", "deposited", 100))
        self.assertTrue({"listing_id", "listing_expires", "list_price"}.isdisjoint(asset))

    async def test_worker_automatically_releases_unsold_auction_and_expired_listing(self):
        self.asset("101")
        auction = await self.run_tx(open_auction, "1", "101", "20", "NOVO", 24, "8")
        self.asset("102", price=10)
        set_deadline(self.db, "1", "102", auction["ends"])
        cog = NFTSalesTools(SimpleNamespace(db=self.db))

        async def commit(db, action):
            return await transaction(db, action)

        with patch("cogs.nft_sales_tools.utc", return_value=auction["ends"]), \
             patch("tools.nft_auction.utc", return_value=auction["ends"]), \
             patch("cogs.nft_sales_tools.transaction", side_effect=commit):
            await cog.settle_timed_sales()
        self.assertEqual(self.db["user_nfts"].count_documents({"status": "deposited"}), 2)
        self.assertEqual(self.db["nft_auctions"].find_one({"_id": auction["_id"]})["state"], "unsold")

    async def test_prefix_registration_leaves_slash_tree_empty(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            with patch.object(NFTSalesTools, "cog_load", new_callable=AsyncMock):
                await setup(bot)
            for name in ("auction open", "auction bid", "auction cancel", "coupon make", "coupon off", "listuntil"):
                self.assertIsNotNone(bot.get_command(name))
            self.assertEqual(bot.tree.get_commands(), [])

    def test_deadline_requires_timezone_and_limits_duration(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        self.assertEqual(read_deadline("24h", now), now + timedelta(hours=24))
        self.assertEqual(read_deadline("2026-12-19T01:00:00+01:00", now), now + timedelta(hours=24))
        self.assertIsNone(read_deadline("off", now))
        for bad in ("721h", "2026-12-19T01:00:00", "0h"):
            with self.assertRaises(ListingRuleError):
                read_deadline(bad, now)
