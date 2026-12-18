import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from PIL import Image

from cogs.help import COMMAND_SECTIONS, TutorialView
from tools.help_ui import ModernHelpMenu, search_embed, command_prefix
from tools.help_branding import ASSETS, FALLBACKS, SUPPORT_URL, prepare_emojis, help_files
from tools.help_resume import show_resume


def context():
    bot = SimpleNamespace(get_command=lambda name: SimpleNamespace(
        app_command=None if name in ('rank', 'site', 'meme') else object()))
    return SimpleNamespace(bot=bot, author=SimpleNamespace(id=42, display_name='Dairyum'))


def interaction(user_id=42, values=None):
    return SimpleNamespace(user=SimpleNamespace(id=user_id), data={'values': values or []},
        response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()))


class HelpResumeChecklistTests(unittest.IsolatedAsyncioTestCase):
    def build_interaction(self, enabled):
        checklist = SimpleNamespace(show_for_interaction=AsyncMock())
        db = {
            "wallet_operation_receipts": SimpleNamespace(find_one=Mock(return_value=None)),
            "tickets": SimpleNamespace(find_one=Mock(return_value=None)),
            "community_checklists": SimpleNamespace(find_one=Mock(return_value={"_id": "7"} if enabled else None)),
        }
        bot = SimpleNamespace(db=db, get_cog=Mock(return_value=checklist),
                              wallets_collection=SimpleNamespace(find_one=Mock(return_value={"deposit_ready": True})))
        click = SimpleNamespace(user=SimpleNamespace(id=42), guild=SimpleNamespace(id=7), client=bot,
                                response=SimpleNamespace(defer=AsyncMock()),
                                followup=SimpleNamespace(send=AsyncMock()))
        return click, checklist

    async def test_configured_checklist_is_available_to_the_original_member(self):
        click, checklist = self.build_interaction(True)
        await show_resume(click)
        click.client.db["community_checklists"].find_one.assert_called_once_with(
            {"_id": "7", "enabled": True}, {"_id": 1})
        payload = click.followup.send.call_args.kwargs
        self.assertTrue(payload["ephemeral"])
        button = next(button for button in payload["view"].children if button.label == "Open server checklist")
        wrong = SimpleNamespace(user=SimpleNamespace(id=42), guild_id=99,
                                response=SimpleNamespace(send_message=AsyncMock()))
        await button.callback(wrong)
        checklist.show_for_interaction.assert_not_awaited()
        self.assertTrue(wrong.response.send_message.call_args.kwargs["ephemeral"])
        right = SimpleNamespace(user=SimpleNamespace(id=42), guild_id=7)
        await button.callback(right)
        checklist.show_for_interaction.assert_awaited_once_with(right)

    async def test_disabled_checklist_does_not_add_a_shortcut(self):
        click, _ = self.build_interaction(False)
        await show_resume(click)
        self.assertIsNone(click.followup.send.call_args.kwargs["view"])


class HelpMenuTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ctx = context()
        self.menu = ModernHelpMenu(self.ctx, '.', sections=COMMAND_SECTIONS)

    async def test_home_is_compact_and_uses_local_art(self):
        embed = self.menu.initial_embed
        count = sum(len(section['commands']) for section in COMMAND_SECTIONS.values())
        self.assertEqual(embed.description, f'**{len(COMMAND_SECTIONS)} categories** · **{count} command guides**')
        self.assertEqual(embed.footer.text, 'Powered by NOVODIGITAL')
        self.assertTrue(any(isinstance(item, discord.ui.Button) and item.label == 'Support'
                            and item.url == SUPPORT_URL for item in self.menu.children))
        self.assertLess(len(embed), 450)
        self.assertEqual(len(embed.fields), 3)
        self.assertEqual(embed.image.url, 'attachment://dcore-banner.jpg')
        self.assertNotIn('Features', str(embed.to_dict()))
        self.assertNotIn('Status:', str(embed.to_dict()))

    async def test_every_category_page_and_detail_fits_discord_limits(self):
        for key in COMMAND_SECTIONS:
            self.menu.current_section = key
            for page in range(self.menu._pages_for_section(key)):
                self.menu.page = page
                self.menu.detail = None
                self.menu._build_controls()
                embed = self.menu.render()
                self.assertLessEqual(len(embed.fields), 5)
                self.assertLess(len(embed), 6000)
                for field in embed.fields:
                    self.assertLessEqual(len(field.value), 1024)
                for child in self.menu.children:
                    if isinstance(child, discord.ui.Select):
                        self.assertLessEqual(len(child.options), 25)
                        for option in child.options:
                            self.assertLessEqual(len(option.label), 100)
                            self.assertLessEqual(len(option.description or ''), 100)
                for name, _ in self.menu._page_commands():
                    self.menu.detail = name
                    self.assertLess(len(self.menu.render()), 6000)
            self.menu.detail = None

    async def test_navigation_and_command_detail(self):
        event = interaction(values=['economy'])
        await self.menu._select_callback(event)
        self.assertEqual(self.menu.current_section, 'economy')
        await self.menu._next_page(interaction())
        self.assertEqual(self.menu.page, 1)
        event = interaction(values=['0'])
        await self.menu._command_callback(event)
        self.assertIsNotNone(self.menu.detail)
        self.assertIn('Usage', [field.name for field in self.menu.render().fields])
        await self.menu._home(interaction())
        self.assertIsNone(self.menu.current_section)
        self.assertIsNone(self.menu.detail)
        self.assertEqual(self.menu.page, 0)

    async def test_text_only_commands_use_the_actual_prefix(self):
        self.assertEqual(command_prefix(self.ctx.bot, 'rank [@user]', '!'), '!')
        self.assertEqual(command_prefix(self.ctx.bot, 'balance', '!'), '/')

    async def test_tipdm_detail_has_clear_options(self):
        self.menu.current_section = 'economy'
        self.menu.detail = 'tipdm [on|off|status]'
        embed = self.menu.render()
        options = next(field.value for field in embed.fields if field.name == 'Options')
        self.assertIn('/tipdm off', options)
        self.assertIn('/tipdm on', options)

    async def test_other_users_cannot_control_menu_or_tutorial(self):
        event = interaction(user_id=99)
        self.assertFalse(await self.menu.interaction_check(event))
        event.response.send_message.assert_awaited_once()
        tutorial = TutorialView(self.ctx, '.')
        self.assertFalse(await tutorial.interaction_check(interaction(user_id=99)))

    async def test_timeout_keeps_content_and_external_links(self):
        self.menu.message = SimpleNamespace(edit=AsyncMock())
        await self.menu.on_timeout()
        self.menu.message.edit.assert_awaited_once()
        for item in self.menu.children:
            self.assertEqual(item.disabled, not (isinstance(item, discord.ui.Button) and item.url))
        self.assertIn('Session ended', self.menu.message.edit.call_args.kwargs['embed'].footer.text)

    async def test_search_supports_multiple_words_and_empty_results(self):
        result = search_embed(self.ctx, COMMAND_SECTIONS, 'disable tip dms', '.')
        self.assertTrue(any('tipdm' in field.name for field in result.fields))
        self.assertIn('No matches', search_embed(self.ctx, COMMAND_SECTIONS, 'zzzz_no_match', '.').description)

    async def test_assets_are_discord_ready_and_files_close(self):
        for key in FALLBACKS:
            path = ASSETS / 'emojis' / f'dcore_{key}.png'
            self.assertTrue(path.is_file())
            self.assertLess(path.stat().st_size, 256 * 1024)
            with Image.open(path) as image:
                self.assertEqual(image.size, (128, 128))
                self.assertEqual(image.mode, 'RGBA')
        files = help_files()
        self.assertEqual(len(files), 2)
        for file in files:
            file.close()

    async def test_emoji_sync_reuses_existing_and_is_idempotent(self):
        existing = SimpleNamespace(name='dcore_mascot')
        bot = SimpleNamespace(fetch_application_emojis=AsyncMock(return_value=[existing]),
                              create_application_emoji=AsyncMock(return_value='<:dcore:123>'))
        await prepare_emojis(bot)
        self.assertEqual(bot._help_emojis['loading'], '<:dcore:123>')
        bot.create_application_emoji.assert_any_await(
            name='dcore_loading', image=(ASSETS / 'emojis' / 'dcore_loading.png').read_bytes())
        self.assertEqual(bot.create_application_emoji.await_count, len(FALLBACKS) - 1)
        await prepare_emojis(bot)
        bot.fetch_application_emojis.assert_awaited_once()
        self.assertTrue(bot._help_emojis_ready)


if __name__ == '__main__':
    unittest.main()
