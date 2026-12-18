import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from PIL import Image

from cogs.nft import NFTWallet, NFTMarketPaginationView
from economy_fakes import Database
from tools.nft_actions import StoreBuy
from tools.nft_gallery import GalleryMedia, listing_price


def click():
    return NS(user=NS(id=93), guild=NS(id=1), channel=NS(id=12), followup=NS(send=AsyncMock()),
              response=NS(defer=AsyncMock(), send_message=AsyncMock()), edit_original_response=AsyncMock())


class StoreGallery(unittest.IsolatedAsyncioTestCase):
    async def test_market_gallery_paging_and_text_fallback(self):
        for i in range(1, 8):
            self.add(i)
        view = NFTMarketPaginationView(self.rows, {"status": "market_locked"}, 7,
                                       gallery=self.wallet.gallery)
        embed, file = await view.market_page(0)
        self.addCleanup(file.close)
        self.assertEqual(embed.image.url, "attachment://nft-market.jpg")
        self.assertIn("7.25 NOVO", embed.fields[0].value)
        self.assertIn("ID 7", file.description)
        with Image.open(file.fp) as image:
            self.assertEqual(image.size, (1080, 1171))
        interaction = click()
        await view.next_page(interaction)
        args = interaction.edit_original_response.call_args.kwargs
        self.assertEqual(args["attachments"][0].filename, "nft-market.jpg")
        self.assertIn("1.25 NOVO", args["embed"].fields[0].value)
        self.wallet.gallery.render = AsyncMock(side_effect=OSError())
        with self.assertLogs("cogs.nft", level="ERROR"):
            await view.prev_page(interaction)
        args = interaction.edit_original_response.call_args.kwargs
        self.assertEqual(args["attachments"], [])
        self.assertIn("7.25 NOVO", args["embed"].fields[0].value)

    def setUp(self):
        self.wallet = NFTWallet.__new__(NFTWallet)
        db = Database()
        self.wallet.bot = NS(db=db)
        self.wallet.user_nfts = self.rows = db['user_nfts']
        self.rows.count_documents = lambda q: len(self.rows.find(q))
        db['nft_stores'].insert_one(dict(_id='1', name='Test store', collections=['featured'],
                                          banner='https://example.org/banner.png'))
        self.wallet.gallery = GalleryMedia(None)
        self.ctx = NS(send=AsyncMock(), guild=NS(id=1), author=NS(id=93))

    def add(self, i, **changes):
        row = dict(_id=i, asset_id=str(i), listing_id='listing-' + str(i), listed_at='2026-12-01',
                   status='market_locked', user_id='42', mint=i, template_id='1', name='Crystal',
                   collection='example', store_guild='1', list_price=i+.25, list_token='NOVO')
        self.rows.insert_one(row | changes)

    async def test_server_catalog_pages_and_empty_result_after_sale(self):
        for i in range(1, 7):
            self.add(i)
        self.add(7, collection='featured', store_guild='2')
        self.add(8, store_guild='2')
        self.add(9, status='deposited')
        await self.wallet._show_nft_store(self.ctx)
        args = self.ctx.send.call_args.kwargs
        self.assertTrue(args['ephemeral'])
        embed, view = args['embed'], args['view']
        self.assertEqual(embed.title, 'Test store')
        self.assertIn('featured', embed.description)
        self.assertEqual(embed.thumbnail.url, 'https://example.org/banner.png')
        self.assertEqual(embed.image.url, 'attachment://' + args['file'].filename)
        self.assertIn('7.25 NOVO', args['file'].description)
        menu, forward = view.children
        self.assertIsInstance(menu, StoreBuy)
        self.assertEqual([o.value for o in menu.options], ['7', '6', '5', '4', '3', '2'])
        self.assertEqual(forward.label, 'Next')
        self.assertEqual(embed.footer.text, 'Page 1/2')
        hit = click()
        await forward.callback(hit)
        edit = hit.edit_original_response.call_args.kwargs
        self.assertEqual(len(edit['attachments']), 1)
        self.assertEqual(edit['embed'].footer.text, 'Page 2/2')
        menu, back = view.children
        self.assertEqual(menu.options[0].value, '1')
        self.assertEqual(back.label, 'Previous')
        self.rows.delete_many({})
        await back.callback(hit)
        edit = hit.edit_original_response.call_args.kwargs
        self.assertIsNone(edit['view'])
        self.assertEqual(edit['attachments'], [])
        self.assertIn('No NFTs', edit['embed'].description)

    async def test_creator_preview_and_stale_listing(self):
        self.add(1, store_guild='2')
        self.add(2, user_id='70')
        await self.wallet._show_nft_store(self.ctx, NS(id=42, display_name='Artist'))
        args = self.ctx.send.call_args.kwargs
        self.assertIn('Artist', args['embed'].title)
        menu, = args['view'].children
        self.assertEqual(len(menu.options), 1)
        self.assertIn('1.25 NOVO', menu.options[0].description)
        user = click()
        with patch.object(StoreBuy, 'values', ['1']):
            await menu.callback(user)
        preview = user.followup.send.call_args.kwargs
        self.assertTrue(preview['ephemeral'])
        self.assertIn('<@42>', preview['embed'].description)
        self.assertEqual(preview['embed'].image.url, 'attachment://' + preview['file'].filename)
        buy, = preview['view'].children
        other = click()
        other.user.id = 100
        await buy.callback(other)
        other.response.send_message.assert_awaited_once()
        self.rows.update_one({'_id': 1}, {'$set': {'list_price': 2.75}})
        await buy.callback(user)
        self.assertIn('listing changed', user.followup.send.call_args.args[0])

    async def test_single_and_grid_render_and_text_fallback(self):
        for i in range(1, 7):
            self.add(i)
        rows = list(self.rows.find({}))
        for count, size in [(1, (1080, 608)), (6, (1080, 1171))]:
            embed, file = await self.wallet._store_payload(rows[:count], dict(name='Test'))
            self.addCleanup(file.close)
            with Image.open(file.fp) as pic:
                self.assertEqual(pic.size, size)
            self.assertFalse(embed.fields)
        self.wallet.gallery.render = AsyncMock(side_effect=OSError())
        with self.assertLogs('cogs.nft', level='ERROR'):
            embed, file = await self.wallet._store_payload(rows, dict(name='Test'))
        self.assertIsNone(file)
        self.assertIn('1.25 NOVO', embed.fields[0].value)
        self.assertEqual(listing_price({'list_price': 125.0, 'list_token': 'NOVO'}), '125 NOVO')
