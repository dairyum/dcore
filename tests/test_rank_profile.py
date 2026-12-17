import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image
from cogs.rank import Rank, RankProfileView
from tools.rank_card_gen import generate_rank_card, _fetch_avatar


class RankProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=123, display_name='Dairyum', mention='<@123>',
                                    display_avatar=SimpleNamespace(url='https://cdn.discordapp.com/embed/avatars/0.png'))

    async def test_avatar_failure_still_renders_extreme_progress_and_long_names(self):
        with patch('tools.rank_card_gen._fetch_avatar', side_effect=OSError('offline')):
            for xp, maximum in ((0, 0), (-10, 100), (200, 100)):
                buffer = generate_rank_card('Dairyum ' * 20, 30, xp, maximum,
                                            1000000, '', rank_name='Legend')
                self.assertEqual(buffer.tell(), 0)
                self.assertLess(len(buffer.getvalue()), 8 * 1024 * 1024)
                with Image.open(buffer) as image:
                    self.assertEqual(image.size, (1200, 480))

    async def test_avatar_only_uses_discord_cdn(self):
        with patch('tools.rank_card_gen.requests.get') as get:
            for url in ('http://cdn.discordapp.com/test', 'https://localhost/test',
                        'https://example.com/test', 'https://cdn.discordapp.com.evil.test/a'):
                with self.assertRaises(ValueError):
                    _fetch_avatar(url, 100)
            get.assert_not_called()

    async def test_rank_render_failure_keeps_actual_profile_data(self):
        wallets = SimpleNamespace(find_one=lambda query: {'level': 20, 'xp': 1250})
        bot = SimpleNamespace(wallets_collection=wallets, calculate_xp_for_level=lambda level: 8944)
        cog = Rank(bot)
        cog._get_rank_position = AsyncMock(return_value=3)
        ctx = SimpleNamespace(author=self.user, defer=AsyncMock(), send=AsyncMock())
        with patch('cogs.rank.generate_rank_card', side_effect=OSError('missing artwork')):
            with self.assertLogs('rank', level='ERROR'):
                await Rank.rank.callback(cog, ctx)
        result = ctx.send.call_args.kwargs
        self.assertFalse(result['embed'].image.url)
        self.assertIn('Elite', result['embed'].description)
        self.assertEqual(result['embed'].fields[1].name, 'Global position')
        self.assertEqual(result['embed'].fields[1].value, '**#3**')
        self.assertIn('1,250 / 8,944', result['embed'].fields[2].value)
        self.assertNotIn('file', result)
        result['view'].stop()

    async def test_view_disables_expired_action_but_keeps_dashboard(self):
        view = RankProfileView(SimpleNamespace())
        view.message = SimpleNamespace(edit=AsyncMock())
        await view.on_timeout()
        self.assertTrue(view.children[0].disabled)
        self.assertFalse(view.children[1].disabled)
        view.message.edit.assert_awaited_once_with(view=view)
        view.stop()
