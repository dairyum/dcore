import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands
from pymongo.errors import OperationFailure

from cogs.nft import NFTMarketPaginationView
from cogs.nft_cart import NFTCart, setup
from economy_fakes import Database, transaction
from test_web_market import Assets
from tools.nft_cart import CartChanged, buy_cart, change_cart, inspect_cart, parse_assets
from tools.nft_web_market import MarketError


class CartTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.db["user_nfts"] = Assets()
        for token in ("NOVO", "WAX"):
            self.db["tokens"].insert_one({"symbol": token})
        for uid, amount in (("42", 0.3), ("51", 0), ("52", 0)):
            self.db["wallets"].insert_one({"user_id": uid, "NOVO": amount, "WAX": 0})
        self.add_listing("100", "51", 0.1)
        self.add_listing("101", "52", 0.2)

    def add_listing(self, asset, seller, amount, token="NOVO"):
        self.db["user_nfts"].insert_one({"_id": asset, "asset_id": asset, "listing_id": f"listing-{asset}",
                                       "status": "market_locked", "user_id": seller, "collection": "sample",
                                       "list_token": token, "list_price": amount})

    def balance(self, uid):
        return self.db["wallets"].find_one({"user_id": uid})["NOVO"]

    def quote(self):
        return inspect_cart(self.db, "42")[2]

    async def test_all_or_nothing_multi_seller_and_idempotence(self):
        change_cart(self.db, "42", "add", parse_assets("100,101"))
        quote = self.quote()
        result = await transaction(self.db, lambda session: buy_cart(self.db, quote, session))
        retry = await transaction(self.db, lambda session: buy_cart(self.db, quote, session))
        self.assertEqual(result, retry)
        self.assertEqual(result["total"], "0.3")
        self.assertEqual([self.balance(uid) for uid in ("42", "51", "52")], [0, 0.1, 0.2])
        self.assertEqual(self.db["transactions"].count_documents({"source": "discord_cart"}), 2)
        self.assertEqual(self.db["user_nfts"].count_documents({"user_id": "42"}), 2)

    async def test_last_seller_failure_rolls_back_funds_assets_and_cart(self):
        change_cart(self.db, "42", "add", ["100", "101"])
        quote = self.quote()
        insert = self.db["transactions"].insert_one

        def write(row, **kwargs):
            if row["to"] == "52":
                raise OperationFailure("receipt unavailable")
            return insert(row, **kwargs)

        with patch.object(self.db["transactions"], "insert_one", side_effect=write):
            with self.assertRaises(OperationFailure):
                await transaction(self.db, lambda session: buy_cart(self.db, quote, session))
        self.assertEqual([self.balance(uid) for uid in ("42", "51", "52")], [0.3, 0, 0])
        self.assertEqual(self.db["user_nfts"].count_documents({"status": "market_locked"}), 2)
        self.assertEqual(self.db["transactions"].count_documents({}), 0)
        self.assertEqual(self.quote(), quote)

    async def test_reprice_and_sale_invalidate_old_confirmation(self):
        change_cart(self.db, "42", "add", ["100", "101"])
        quote = self.quote()
        self.db["user_nfts"].update_one({"_id": "101"}, {"$set": {"list_price": 0.15}})
        with self.assertRaises(CartChanged):
            await transaction(self.db, lambda session: buy_cart(self.db, quote, session))
        new = self.quote()
        self.assertNotEqual(quote, new)
        self.db["user_nfts"].update_one({"_id": "101"}, {"$set": {"status": "deposited"}})
        with self.assertRaises(CartChanged):
            await transaction(self.db, lambda session: buy_cart(self.db, new, session))
        self.assertEqual(inspect_cart(self.db, "42")[1], ["101"])
        self.assertEqual(self.balance("42"), 0.3)

    def test_currency_limit_and_self_purchase(self):
        self.add_listing("102", "51", 1, "WAX")
        self.add_listing("103", "42", 1)
        for ids in (["100", "102"], ["103"]):
            with self.assertRaises(MarketError):
                change_cart(self.db, "42", "add", ids)
        with self.assertRaises(MarketError):
            parse_assets("1 2 3 4 5 6")

    async def test_market_picker_is_scoped_to_the_clicking_user(self):
        bot = NS(db=self.db)
        cog = NFTCart(bot)
        bot.get_cog = lambda name: cog
        view = NFTMarketPaginationView(self.db["user_nfts"], {"status": "market_locked"}, 2)
        await view.market_page(0)
        picker = view.cart_picker
        interaction = NS(client=bot, user=NS(id=42), response=NS(defer=AsyncMock()), followup=NS(send=AsyncMock()))
        with patch.object(type(picker), "values", ["100"]):
            await picker.callback(interaction)
        self.assertEqual(self.db["nft_carts"].find_one({"_id": "42"})["items"], ["100"])

    async def test_preview_is_private_and_excludes_hidden_showcase(self):
        bot = NS(db=self.db, get_cog=lambda name: NS(passport_card=AsyncMock(return_value=None)))
        cog = NFTCart(bot)
        user = NS(id=42, display_name="Server nickname", global_name="Public name", name="account",
                  send=AsyncMock())
        ctx = NS(author=user, guild=NS(id=4), send=AsyncMock(), clean_prefix=".")
        with patch("cogs.nft_cart.showcase") as showcase:
            await NFTCart.preview.callback(cog, ctx, "outside")
            showcase.assert_not_called()
        ctx.send.assert_not_awaited()
        payload = user.send.await_args.kwargs
        self.assertIn("Public name", payload["embed"].description)
        self.assertNotIn("Server nickname", payload["embed"].description)
        self.assertIn("Private", payload["embed"].fields[0].value)
        self.assertEqual(payload["file"].filename, "dcore-profile-preview.jpg")

    async def test_text_commands_leave_slash_tree_empty(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            await setup(bot)
            self.assertTrue(bot.get_command("cart add"))
            self.assertTrue(bot.get_command("preview"))
            self.assertEqual(bot.tree.get_commands(), [])
