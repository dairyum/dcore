import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from PIL import Image

from cogs.nft import NFTWallet
from cogs.floor import Floor
from economy_fakes import Database, transaction
from tools import nft_marketplace as market, nft_exchange as exchange
from tools.nft_actions import NFTActionError


class MarketplaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = db = Database()
        self.cog = cog = NFTWallet.__new__(NFTWallet)
        self.member = NS(id=2, display_name="Collector", mention="<@2>", bot=False, send=AsyncMock())
        cog.bot = NS(db=db, tokens=[{"symbol": "WAX"}], transactions_collection=db["transactions"],
                     get_user=lambda uid: self.member)
        cog.wallets = db["wallets"]
        cog.user_nfts = db["user_nfts"]
        cog._sync_user_nft_roles = AsyncMock()
        self.ctx = NS(author=NS(id=1, display_name="Collector A", display_avatar=NS(url="https://example.org/a.png")),
                      defer=AsyncMock(), send=AsyncMock(), guild=NS(id=99))
        for uid, asset_id in (("1", "100"), ("2", "200"), ("1", "101")):
            cog.user_nfts.insert_one({"_id": asset_id, "asset_id": asset_id, "user_id": uid,
                "collection": "novopangeaio", "name": "Card", "status": "deposited", "template_id": asset_id,
                "deposited_at": asset_id})
        db["wallets"].insert_one({"user_id": "1", "WAX": 20})
        db["wallets"].insert_one({"user_id": "2", "WAX": 0})

    def listing(self):
        self.cog.user_nfts.update_one({"asset_id": "200"}, {"$set": {"status": "market_locked",
            "listing_id": "x", "listed_at": market.utc().isoformat(), "list_token": "WAX", "list_price": 10}})

    def trade(self):
        row = exchange.prepare_trade(self.cog, "1", "2", "100,101", "200", 2)
        row["confirmed_by_sender"] = market.utc().isoformat()
        self.db["nft_trades"].insert_one(row)
        return row

    async def test_exchange_requires_recipient_and_settles_once(self):
        row = self.trade()
        def settle(uid):
            return transaction(self.db, lambda s: exchange.complete_trade(self.cog, row, uid, s))
        with self.assertRaises(NFTActionError):
            await settle("3")
        await settle("2")
        with self.assertRaises(NFTActionError):
            await settle("2")
        self.assertEqual([self.cog.user_nfts.find_one({"asset_id": i})["user_id"]
                          for i in ("100", "101", "200")], ["2", "2", "1"])
        self.assertEqual(self.db["nft_trades"].find_one({})["status"], "completed")

    async def test_trade_rolls_back_when_last_item_locked(self):
        row = self.trade()
        self.cog.user_nfts.update_one({"asset_id": "200"}, {"$set": {"keep_owner": "2"}})
        with self.assertRaises(NFTActionError):
            await transaction(self.db, lambda s: exchange.complete_trade(self.cog, row, "2", s))
        self.assertEqual(self.cog.user_nfts.find_one({"asset_id": "100"})["user_id"], "1")
        self.assertEqual(self.db["nft_trades"].find_one({})["status"], "open")

    async def test_both_confirmations_and_cancel(self):
        with patch("tools.nft_exchange.confirm", side_effect=[False, True, False]):
            for _ in range(2):
                await exchange.propose(self.cog, self.ctx, self.member, "100", "200", 2)
            row = self.db["nft_trades"].find_one({})
            self.assertEqual(len(self.db["nft_trades"].docs), 1)
            self.ctx.author = self.member
            await exchange.respond(self.cog, self.ctx, row["_id"], "accept")
            self.assertEqual(self.db["nft_trades"].find_one({})["status"], "open")
            await exchange.respond(self.cog, self.ctx, row["_id"], "cancel")
            self.assertEqual(self.db["nft_trades"].find_one({})["status"], "closed")

    async def test_counteroffer_rejects_stale_terms_and_transfers_exact_price(self):
        self.listing()
        await NFTWallet.nft_offer_make.callback(self.cog, self.ctx, "200", 7, "WAX", 12)
        orders = self.db["nft_offers"]
        first = orders.find_one({})
        with self.assertRaises(NFTActionError):
            exchange.counter(orders, first, "1", 5, "WAX", 2)
        exchange.counter(orders, first, "2", 9, "WAX", 4)
        with self.assertRaises(NFTActionError):
            exchange.counter(orders, first, "2", 10, "WAX", 4)
        self.assertEqual(len(orders.find_one({})["history"]), 2)
        with patch("cogs.nft.confirm_nft_action", return_value=True), patch("cogs.nft.nft_transaction", transaction):
            await NFTWallet.nft_offer_accept.callback(self.cog, self.ctx, first["_id"])
            await NFTWallet.nft_offer_accept.callback(self.cog, self.ctx, first["_id"])
        self.assertEqual(orders.find_one({})["status"], "accepted")
        self.assertEqual(self.cog.wallets.find_one({"user_id": "1"})["WAX"], 11)
        self.assertEqual(self.cog.wallets.find_one({"user_id": "2"})["WAX"], 9)
        self.assertIn("WAX", market.sales(self.db, "200"))

    async def test_offer_expires_during_confirmation(self):
        self.listing()
        await NFTWallet.nft_offer_make.callback(self.cog, self.ctx, "200", 7, "WAX")
        self.ctx.author = self.member
        orders = self.db["nft_offers"]
        async def cancel(*args):
            orders.update_one({}, {"$set": {"expires": "2000-01-01"}})
            return True
        with patch("cogs.nft.confirm_nft_action", side_effect=cancel), patch("cogs.nft.nft_transaction", transaction):
            await NFTWallet.nft_offer_accept.callback(self.cog, self.ctx, orders.find_one({})["_id"])
        self.assertEqual(self.cog.wallets.find_one({"user_id": "1"})["WAX"], 20)

    async def test_private_pins_and_opt_in_profile(self):
        self.db["nft_favorites"].insert_one({"_id": "1", "pins": ["100"]})
        rows = self.cog._sync_get_user_nfts("1")
        self.assertEqual(rows[0]["asset_id"], "100")
        self.assertTrue(rows[0]["_pinned"])
        with self.assertRaises(NFTActionError):
            market.pin(self.db, "1", "200", True)
        await market.profile(self.cog, self.ctx, self.member, None)
        self.assertTrue(self.ctx.send.call_args.kwargs["ephemeral"])
        await market.profile(self.cog, self.ctx, None, True)
        self.assertFalse(self.ctx.send.call_args.kwargs["ephemeral"])
        self.assertIn("Collector", self.ctx.send.call_args.kwargs["embed"].fields[0].value)

    async def test_asset_filter_and_wishlist_no_repeat(self):
        self.listing()
        query = {"collection": "novopangeaio", "list_price": {"$lte": 20}}
        market.filters(query, "Epic+", 3)
        self.assertTrue(query["rarity"].match("epic+"))
        self.assertFalse(query["rarity"].match("Epic"))
        self.assertIn("$or", query)
        self.db["nft_wishes"].insert_one({"_id": "w", "uid": "1", "target": "200", "kind": "template",
            "generation": "a", "cursor": "", "tie": ""})
        await market.wish_alerts(self.cog.bot)
        await market.wish_alerts(self.cog.bot)
        self.member.send.assert_awaited_once()
        self.assertIn("10 WAX", market.sources(self.db, [{"id": "200"}])["200"])

    async def test_launch_personal_lead_time(self):
        start = market.utc() + timedelta(days=3)
        self.db["novo_launches"].insert_one({"_id": "a", "guild": 99, "starts": start.isoformat(), "cancelled": False})
        await NFTWallet.nft_remind.callback(self.cog, self.ctx, "a", 42)
        reminders = self.db["novo_launch_reminders"]
        self.assertEqual(reminders.find_one({})["due"], start.timestamp() - 42 * 60)
        await NFTWallet.nft_remind.callback(self.cog, self.ctx, "a", 0)
        self.assertFalse(reminders.find_one({})["active"])

    async def test_gift_card_attachment_and_assets(self):
        for name in ("gift", "lantern", "orbit"):
            with Image.open(market.ART / (name + ".png")) as art:
                art.verify()
        with patch("cogs.nft.confirm_nft_action", return_value=True):
            await self.cog._gift_nft(self.ctx, "100", self.member, "A surprise!", True)
        args = self.member.send.call_args.kwargs
        self.assertIn("A surprise!", args["embed"].description)
        self.assertEqual(args["file"].filename, "gift.png")
        self.assertEqual(self.cog.user_nfts.find_one({"asset_id": "100"})["user_id"], "2")

    async def test_floor_samples_per_token_and_per_day(self):
        floor = Floor(self.cog.bot)
        with patch("cogs.floor.datetime") as clock:
            clock.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
            floor.history("abc", "WAX", Decimal(3))
            floor.history("abc", "WAX", Decimal(4))
            self.assertEqual(len(self.db["nft_floor_samples"].docs), 1)
            clock.now.return_value = datetime(2026, 1, 2, tzinfo=timezone.utc)
            self.assertIn("+25.0%", floor.history("abc", "WAX", Decimal(5)))
            self.assertIn("First observation", floor.history("abc", "NOVO", Decimal(5)))
        floor.depth = AsyncMock(side_effect=[([Decimal(3)], 1, 1, False), None, RuntimeError()])
        await Floor.floor.callback(floor, self.ctx, "abc,def,ghi")
        self.assertEqual(len(self.ctx.send.call_args.kwargs["embed"].fields), 3)

    def test_limits(self):
        self.assertLessEqual(len(NFTWallet.nft_group.app_command.commands), 25)
        for value in (0, -1, 169):
            with self.assertRaises(NFTActionError):
                exchange.expiry(value)
