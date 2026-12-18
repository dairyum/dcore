import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from io import BytesIO

import discord
from PIL import Image, ImageChops

from tools.mine_card_gen import generate_mine_card, mining_animation, workshop_image
from tools.mine_terminal import show_mining_rig, publish_mining_result


class MineTerminalTests(unittest.IsolatedAsyncioTestCase):
    def card(self, **changes):
        args = dict(username='Dairyum', avatar_url='', block_number=1250,
                    reward_text='0.00000001 DTEM', xp_gained=35, xp_bonus_text='+5% rank',
                    streak_days=7, streak_milestone=True, level=20,
                    current_xp=1234, max_xp=8944, level_up=True, lucky=True, overclock=True)
        args.update(changes)
        return generate_mine_card(**args)

    async def test_result_is_looping_discord_sized_animation(self):
        buffer = self.card()
        self.assertEqual(buffer.tell(), 0)
        self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
        with Image.open(buffer) as image:
            self.assertEqual(image.format, 'GIF')
            self.assertEqual(image.size, (1200, 650))
            self.assertGreater(image.n_frames, 1)
            self.assertEqual(image.info['loop'], 0)

    async def test_zero_and_overflow_xp_are_safe(self):
        for xp, maximum in ((0, 0), (-1, 100), (1000, 100)):
            buffer = self.card(current_xp=xp, max_xp=maximum)
            self.assertGreater(len(buffer.getvalue()), 0)

    def test_workshop_reveals_only_installed_parts_and_updates_each_level(self):
        gpu_bay = (128, 337, 304, 439)
        cpu_bay = (384, 337, 560, 439)
        with Image.open(BytesIO(workshop_image())) as empty, \
             Image.open(BytesIO(workshop_image({'efficiency': 1}))) as installed, \
             Image.open(BytesIO(workshop_image({'efficiency': 6}))) as upgraded:
            self.assertIsNotNone(ImageChops.difference(empty.crop(gpu_bay), installed.crop(gpu_bay)).getbbox())
            self.assertIsNotNone(ImageChops.difference(installed.crop(gpu_bay), upgraded.crop(gpu_bay)).getbbox())
            self.assertIsNone(ImageChops.difference(empty.crop(cpu_bay), installed.crop(cpu_bay)).getbbox())

    async def test_live_rig_replaces_loading_with_gif_and_receipt(self):
        message = SimpleNamespace(edit=AsyncMock())
        bot = SimpleNamespace(_help_emojis={'loading': '<:dcore_loading:123>'})
        ctx = SimpleNamespace(bot=bot, send=AsyncMock(return_value=message))
        levels = {'efficiency': 3}
        with patch('tools.mine_terminal.asyncio.sleep', new_callable=AsyncMock), \
             patch('tools.mine_terminal.mining_animation', wraps=mining_animation) as render:
            self.assertIs(await show_mining_rig(ctx, 'GPU Lv 3', levels), message)
        render.assert_called_once_with(levels, ())
        ctx.send.assert_awaited_once()
        self.assertIn('<:dcore_loading:123> Starting your mining rig', ctx.send.await_args.kwargs['content'])
        message.edit.assert_awaited_once()
        payload = message.edit.await_args.kwargs
        self.assertIsNone(payload['content'])
        self.assertEqual(payload['embed'].image.url, 'attachment://dcore-rig-live.gif')
        self.assertIn('GPU Lv 3', payload['embed'].fields[0].value)
        self.assertNotIn('credited', payload['embed'].description)
        await publish_mining_result(ctx, message, [discord.Embed(title='Block credited')], [], None)
        self.assertEqual(message.edit.await_args.kwargs['embeds'][0].title, 'Block credited')

    def test_event_lighting_and_crt_animation_differ_for_rare_blocks_and_overclock(self):
        screen = (554, 92, 596, 111)
        with Image.open(self.card(lucky=True, overclock=False)) as rare, \
             Image.open(self.card(lucky=False, overclock=True)) as overclock, \
             Image.open(self.card(lucky=False, overclock=False)) as normal:
            sample = (345, 260)
            self.assertNotEqual(rare.convert('RGB').getpixel(sample), normal.convert('RGB').getpixel(sample))
            self.assertNotEqual(rare.convert('RGB').getpixel(sample), overclock.convert('RGB').getpixel(sample))
            first_frames = [image.convert('RGB').crop(screen) for image in (rare, overclock)]
            self.assertIsNotNone(ImageChops.difference(*first_frames).getbbox())
            for image, first in zip((rare, overclock), first_frames):
                image.seek(3)
                self.assertIsNotNone(ImageChops.difference(first, image.convert('RGB').crop(screen)).getbbox())

    async def test_animation_discord_failure_allows_reward_flow_to_continue(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        ctx = SimpleNamespace(send=AsyncMock(side_effect=error))
        with self.assertLogs('tools.mine_terminal', level='WARNING'):
            self.assertIsNone(await show_mining_rig(ctx, 'GPU Lv 0'))

    async def test_missing_attachment_permission_preserves_the_live_embed(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        message = SimpleNamespace(edit=AsyncMock(side_effect=[error, None]))
        ctx = SimpleNamespace(send=AsyncMock(return_value=message))
        self.assertIs(await show_mining_rig(ctx, 'GPU Lv 0'), message)
        self.assertEqual(message.edit.await_args.kwargs['attachments'], [])
        self.assertFalse(message.edit.await_args.kwargs['embed'].image.url)

    async def test_deleted_session_message_keeps_completed_receipt(self):
        error = discord.NotFound(SimpleNamespace(status=404, reason='Not Found'), 'Deleted')
        message = SimpleNamespace(edit=AsyncMock(side_effect=error))
        ctx = SimpleNamespace(send=AsyncMock(return_value='sent'))
        file = SimpleNamespace()
        embed = discord.Embed(description='Wallet credited: +0.00000001 DTEM')
        embed.set_image(url='attachment://mine.gif')
        self.assertEqual(await publish_mining_result(ctx, message, [embed], [file], None), 'sent')
        self.assertFalse(embed.image.url)
        self.assertIn('Wallet credited', ctx.send.call_args.kwargs['embeds'][0].description)
