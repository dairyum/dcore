import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image

from tools.faucet_card_gen import render_faucet_card, quantity_text
from tools.faucet_ui import FaucetRewardView, reward_embed, send_faucet_card
from tools.help_branding import FALLBACKS, prepare_emojis


class FaucetArtworkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace()
        self.user = SimpleNamespace(id=1005571216679112775, display_name='Dairyum')
        self.token = {'symbol': 'DTEM', 'precision': 8, 'blockchain': 'wax'}
        self.ctx = SimpleNamespace(author=self.user, send=AsyncMock(return_value='sent'))
        self.view = FaucetRewardView(self.bot, self.user, True,
                                    reward_data={'amount': 0.00421, 'token': self.token})
        self.embed = reward_embed(self.bot, self.user, 0.00421, self.token, 1000, True)

    async def test_card_is_discord_sized_and_amount_format_preserves_precision(self):
        buffer = render_faucet_card('Dairyum', 0.00421, 'DTEM', 'WAX Mainnet', 8, True)
        self.assertEqual(buffer.tell(), 0)
        self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
        with Image.open(buffer) as image:
            self.assertEqual(image.size, (1200, 480))
        self.assertEqual(quantity_text(100, 0), '100')
        self.assertEqual(quantity_text(0.00000001, 8), '0.00000001')
        self.assertNotIn('###', str(self.embed.to_dict()))

    async def test_send_attaches_real_card_and_sets_view_message(self):
        await send_faucet_card(self.ctx, self.embed, self.view)
        call = self.ctx.send.call_args.kwargs
        self.assertEqual(call['embed'].image.url, 'attachment://dcore-faucet-reward.png')
        self.assertEqual([file.filename for file in call['files']], ['dcore-faucet-reward.png'])
        self.assertFalse(call['embed'].thumbnail.url)
        self.assertEqual(self.view.message, 'sent')
        self.assertIn('+0.00421 DTEM', call['embed'].fields[0].value)

    async def test_render_failure_still_sends_exact_reward(self):
        with patch('tools.faucet_ui.render_faucet_card', side_effect=OSError('missing artwork')):
            with self.assertLogs('tools.faucet_ui', level='ERROR'):
                await send_faucet_card(self.ctx, self.embed, self.view)
        self.ctx.send.assert_awaited_once()
        self.assertFalse(self.embed.image.url)
        self.assertIn('+0.00421 DTEM', self.embed.fields[0].value)

    async def test_missing_attachment_permission_removes_broken_image(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
        self.ctx.send.side_effect = [error, 'text sent']
        await send_faucet_card(self.ctx, self.embed, self.view)
        self.assertFalse(self.embed.image.url)
        self.assertFalse(self.embed.thumbnail.url)
        self.assertIn('+0.00421 DTEM', self.embed.fields[0].value)
        self.assertEqual(self.view.message, 'text sent')

    async def test_existing_registry_gets_three_new_faucet_icons(self):
        keys = [key for key in FALLBACKS if not key.startswith('faucet_')]
        bot = SimpleNamespace(_help_emojis_ready=True, _help_emojis={key: 'existing' for key in keys},
            fetch_application_emojis=AsyncMock(return_value=[SimpleNamespace(name=f'dcore_{key}') for key in keys]),
            create_application_emoji=AsyncMock(return_value='<:new:123>'))
        await prepare_emojis(bot)
        self.assertEqual(bot.create_application_emoji.await_count, 3)
        view = FaucetRewardView(bot, self.user, True)
        self.assertTrue(all(str(button.emoji) == '<:new:123>' for button in view.children))
        await prepare_emojis(bot)
        bot.fetch_application_emojis.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
