import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image

from tools.levelup_ui import prepare_levelup, render_levelup_card, send_levelup


class LevelUpTests(unittest.IsolatedAsyncioTestCase):
    async def test_multi_level_card_and_long_name_fit_discord(self):
        buffer = render_levelup_card('Dairyum ' * 12, 20, 'Elite', 35, 8944, 18)
        self.assertEqual(buffer.tell(), 0)
        self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
        with Image.open(buffer) as image:
            self.assertEqual(image.size, (1200, 480))

    async def test_only_referenced_artwork_is_attached(self):
        user = SimpleNamespace(display_name='Dairyum', mention='<@123>')
        embed, files = await prepare_levelup(SimpleNamespace(), user, 10, 'Veteran', 25, 3162, 9)
        self.assertEqual(embed.image.url, 'attachment://' + files[0].filename)
        self.assertEqual(len(files), 1)
        self.assertFalse(embed.thumbnail.url)
        self.assertIn('25 / 3,162', embed.fields[1].value)
        for attachment in files:
            attachment.close()

    async def test_art_failure_preserves_level_and_xp(self):
        user = SimpleNamespace(display_name='Dairyum', mention='<@123>')
        with patch('tools.levelup_ui.render_levelup_card', side_effect=OSError('missing')):
            with self.assertLogs('tools.levelup_ui', level='ERROR'):
                embed, files = await prepare_levelup(SimpleNamespace(), user, 5, 'Miner', 12, 1118)
        self.assertFalse(files)
        self.assertFalse(embed.image.url)
        self.assertIn('Level 5', embed.description)
        self.assertEqual(embed.fields[0].value, '**Miner**')

    async def test_attachment_permission_falls_back_to_text(self):
        user = SimpleNamespace(display_name='Dairyum', mention='<@123>')
        embed, files = await prepare_levelup(SimpleNamespace(), user, 5, 'Miner', 12, 1118)
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        channel = SimpleNamespace(send=AsyncMock(side_effect=[error, None]))
        await send_levelup(channel, embed, files)
        self.assertEqual(channel.send.await_count, 2)
        self.assertFalse(embed.image.url)
        self.assertNotIn('files', channel.send.call_args.kwargs)
