import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cogs.nft import NFTWallet
from tools.nft_gallery import GalleryMedia
from economy_fakes import Database


class LoadingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.message = SimpleNamespace(edit=AsyncMock())
        self.ctx = SimpleNamespace(author=SimpleNamespace(id=7), send=AsyncMock(return_value=self.message))
        self.wallet = NFTWallet.__new__(NFTWallet)
        self.wallet.gallery = GalleryMedia(None)
        self.wallet.user_nfts = Database()["user_nfts"]
        self.row = dict(_id=1, asset_id="123", name="Sample", user_id="7", collection="example",
                        status="deposited", template_id="1", mint=1)

    async def test_balance_sends_before_fetch_and_replaces_with_gallery(self):
        self.ctx.bot = SimpleNamespace(_help_emojis={"loading": "<:dcore_loading:123>"})
        async def refresh():
            self.ctx.send.assert_awaited_once()
            self.message.edit.assert_not_awaited()
            return True

        self.wallet.refresh_deposits = refresh
        self.wallet._sync_get_user_nfts = Mock(return_value=[self.row])
        await NFTWallet.nft_balance.callback(self.wallet, self.ctx)
        self.ctx.send.assert_awaited_once()
        self.assertTrue(self.ctx.send.call_args.kwargs["ephemeral"])
        self.assertIn("Loading", self.ctx.send.call_args.kwargs["content"])
        self.assertTrue(self.ctx.send.call_args.kwargs["content"].startswith("-# <:dcore_loading:123> "))
        self.message.edit.assert_awaited_once()
        result = self.message.edit.call_args.kwargs
        self.assertIsNone(result["content"])
        self.assertEqual(result["attachments"][0].filename, "nft-gallery.jpg")
        self.assertTrue(result["view"].children)

    async def test_market_replaces_loading_with_public_listing(self):
        self.wallet.user_nfts.insert_one(self.row | {"status": "market_locked", "list_price": 5, "list_token": "NOVO"})
        self.wallet.user_nfts.count_documents = Mock(return_value=1)
        await NFTWallet.nft_market.callback(self.wallet, self.ctx)
        self.ctx.send.assert_awaited_once()
        self.assertFalse(self.ctx.send.call_args.kwargs["ephemeral"])
        self.assertTrue(self.ctx.send.call_args.kwargs["content"].startswith("-# Loading"))
        result = self.message.edit.call_args.kwargs
        self.assertIsNone(result["content"])
        self.assertEqual(result["attachments"][0].filename, "nft-market.jpg")

    async def test_empty_market(self):
        self.wallet.user_nfts.count_documents = Mock(return_value=0)
        await NFTWallet.nft_market.callback(self.wallet, self.ctx)
        self.ctx.send.assert_awaited_once()
        self.assertIn("No listings", self.message.edit.call_args.kwargs["content"])

    async def test_timeout_clears_loading(self):
        self.wallet.refresh_deposits = AsyncMock(side_effect=TimeoutError())
        with self.assertLogs("cogs.nft", "ERROR"):
            await NFTWallet.nft_balance.callback(self.wallet, self.ctx)
        self.ctx.send.assert_awaited_once()
        self.assertIn("try again", self.message.edit.call_args.kwargs["content"])
