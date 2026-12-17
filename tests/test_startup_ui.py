import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image
from tools.startup_ui import render_startup_card, send_startup_notice, latency_text


class StartupUITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace(tokens=[1, 2], networks=[1], latency=.107)
        self.channel = SimpleNamespace(send=AsyncMock(return_value='sent'))
        self.data = dict(version='2.1', started_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
                         servers=12, users=3000, text_commands=90, slash_commands=86)

    async def test_card_and_unknown_latency(self):
        buffer = render_startup_card('2.1', float('nan'), 12, 3000, 90, 86, 2, 1)
        self.assertEqual(buffer.tell(), 0)
        self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
        with Image.open(buffer) as image:
            self.assertEqual(image.size, (1200, 480))
        self.assertEqual(latency_text(float('inf')), 'Measuring')
        self.assertEqual(latency_text(.107), '107 ms')

    async def test_sends_only_referenced_image_with_real_metrics(self):
        await send_startup_notice(self.channel, self.bot, **self.data)
        call = self.channel.send.call_args.kwargs
        self.assertEqual(call['embed'].image.url, 'attachment://' + call['file'].filename)
        self.assertFalse(call['embed'].thumbnail.url)
        self.assertIn('90', call['embed'].fields[2].value)
        self.assertIn('86', call['embed'].fields[2].value)
        self.assertTrue(all(button.url for button in call['view'].children))

    async def test_missing_artwork_keeps_notice(self):
        with patch('tools.startup_ui.render_startup_card', side_effect=OSError('missing')):
            with self.assertLogs('tools.startup_ui', level='ERROR'):
                await send_startup_notice(self.channel, self.bot, **self.data)
        call = self.channel.send.call_args.kwargs
        self.assertNotIn('file', call)
        self.assertFalse(call['embed'].image.url)

    async def test_attachment_permission_fallback(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        self.channel.send.side_effect = [error, 'text']
        self.assertEqual(await send_startup_notice(self.channel, self.bot, **self.data), 'text')
        self.assertFalse(self.channel.send.call_args.kwargs['embed'].image.url)
        self.assertNotIn('file', self.channel.send.call_args.kwargs)

    async def test_send_failure_does_not_interrupt_startup(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        self.channel.send.side_effect = error
        with self.assertLogs('tools.startup_ui', level='ERROR'):
            await send_startup_notice(self.channel, self.bot, **self.data)
