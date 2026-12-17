import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image

from tools.nft_gallery import GalleryMedia, ipfs_path
from tools.nft_inventory import NFTInventoryView


def asset(i, **extra):
    return dict(asset_id=str(i), name=f'Card {i}', collection='test', mint=i,
                template_id=str(i), status='deposited', user_id='7') | extra


def interaction():
    return NS(user=NS(id=7), response=NS(defer=AsyncMock(), send_message=AsyncMock(),
              send_modal=AsyncMock()), edit_original_response=AsyncMock())


class GalleryTests(unittest.IsolatedAsyncioTestCase):
    def view(self, *rows):
        return NFTInventoryView(NS(author=NS(id=7)), list(rows), NS(gallery=GalleryMedia(None)))

    async def test_featured_card_has_only_one_menu_and_direct_sale(self):
        view = self.view(asset(1))
        embed, file = await view.payload()
        self.addCleanup(file.close)
        self.assertEqual(embed.image.url, 'attachment://' + file.filename)
        self.assertFalse(embed.fields)
        self.assertIn('Card 1', file.description)
        with Image.open(file.fp) as image:
            self.assertEqual(image.size, (1080, 608))
            self.assertEqual(image.format, 'JPEG')
        menu, = view.children
        self.assertIsInstance(menu, discord.ui.Select)
        self.assertEqual({o.value for o in menu.options}, {'sell', 'gift', 'details:1', 'keep:1', 'refresh'})
        click = interaction()
        with patch.object(type(menu), 'values', ['sell']):
            await menu.callback(click)
        self.assertEqual(click.response.send_modal.call_args.args[0].ids, ['1'])

    async def test_navigation_replaces_attachment_and_remembers_parent(self):
        view = self.view(*(asset(i) for i in range(1, 8)))
        view.render()
        self.assertEqual(len(view.cards), 6)
        menu, next_button = view.children
        self.assertEqual(next_button.label, 'Next')
        click = interaction()
        await next_button.callback(click)
        args = click.edit_original_response.call_args.kwargs
        self.assertEqual(len(args['attachments']), 1)
        self.assertIn('Page 2/2', args['embed'].footer.text)
        self.assertEqual(view.cards[0]['nft']['asset_id'], '7')
        self.assertEqual(view.children[-1].label, 'Previous')
        with patch.object(type(menu), 'values', ['group:0']):
            await view.children[0].callback(interaction())
        self.assertEqual(view.group, ('test', '7'))
        with patch.object(type(menu), 'values', ['toggle:7']):
            await view.children[0].callback(interaction())
        await view.children[-1].callback(interaction())
        self.assertEqual(view.page, 1)
        self.assertIsNone(view.group)
        self.assertEqual(view.selected, {'7'})

    async def test_mixed_copies_and_private_actions(self):
        view = self.view(asset(1), asset(2, template_id='1', keep_owner='7'),
                         asset(3, template_id='1', status='market_locked'), asset(4))
        view.render()
        self.assertEqual(view.cards[0]['available'], 1)
        self.assertEqual(view.cards[0]['copies'], 3)
        view.group = ('test', '1')
        view.selected = {'4'}
        view.render()
        picker = view.children[0]
        self.assertEqual([o.value for o in picker.options], ['1'])
        with patch.object(type(picker), 'values', ['1', '2', '3']):
            await picker.callback(interaction())
        self.assertEqual(view.selected, {'1', '4'})
        self.assertIn('bundle', [o.value for o in view.children[1].options])
        self.assertEqual([c['state'] for c in view.cards], ['Selected', 'Keep', 'Listed'])
        other = interaction()
        other.user.id = 9
        self.assertFalse(await view.interaction_check(other))
        other.response.send_message.assert_awaited_once()

    async def test_video_metadata_for_legacy_deposit_and_safe_sources(self):
        cid = 'Qm' + 'X' * 44
        self.assertEqual(ipfs_path('ipfs://' + cid), cid)
        self.assertIsNone(ipfs_path('https://localhost/video.mp4'))
        self.assertIsNone(ipfs_path(cid + '/../other'))
        view = self.view(asset(1))
        media = view.media
        media.api = AsyncMock(return_value=[{'asset_id': '1', 'data': {'video': cid, 'rarity': 'epic'}}])
        media._fetch = AsyncMock(return_value=Image.new('RGBA', (12, 12), 'purple'))
        _, file = await view.payload()
        self.addCleanup(file.close)
        media._fetch.assert_awaited_once_with((cid, True))
        self.assertEqual(view.cards[0]['rarity'], 'epic')
        await media._metadata(view.nfts)
        media.api.assert_awaited_once()

    async def test_text_fallback_and_refresh_to_empty_clear_image(self):
        view = self.view(asset(1, keep_owner='7'))
        view.media.render = AsyncMock(side_effect=OSError())
        with self.assertLogs('tools.nft_inventory', level='ERROR'):
            embed, file = await view.payload()
        self.assertIsNone(file)
        self.assertIn('Keep', embed.fields[0].value)
        self.assertNotIn('sell', [o.value for o in view.children[0].options])
        view.cog.refresh_deposits = AsyncMock(return_value=True)
        view.cog._sync_get_user_nfts = lambda uid: []
        click = interaction()
        await view.update(click, 'refresh')
        self.assertEqual(click.edit_original_response.call_args.kwargs['attachments'], [])
        self.assertEqual(len(view.children), 1)
