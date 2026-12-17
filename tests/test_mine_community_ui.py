import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from discord.ext import commands

from cogs.earns import Earns, EARN_SERVERS, SERVERS_PER_PAGE
from cogs.mine import MiningResultView


class MineCommunityTests(unittest.IsolatedAsyncioTestCase):
    async def test_earns_button_opens_existing_curated_communities(self):
        bot = commands.Bot(command_prefix=',', intents=discord.Intents.none())
        bot.tokens = []
        await bot.add_cog(Earns(bot))
        ctx = SimpleNamespace(author=None, send=AsyncMock())
        bot.get_context = AsyncMock(return_value=ctx)
        user = SimpleNamespace(id=123)
        interaction = SimpleNamespace(user=user, message=object(),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()))
        try:
            view = MiningResultView(bot, user.id)
            await view.earns.callback(interaction)
            self.assertIs(ctx.author, user)
            embed = ctx.send.call_args.kwargs['embed']
            for community in EARN_SERVERS[:SERVERS_PER_PAGE]:
                self.assertTrue(any(community['name'] in field.name and
                                    community['invite'] in field.value for field in embed.fields))
            self.assertIn('view', ctx.send.call_args.kwargs)
            interaction.followup.send.assert_not_awaited()
            view.stop()
        finally:
            await bot.close()

    async def test_result_buttons_use_custom_emojis_without_unicode_labels(self):
        keys = ('mining', 'mine_upgrades', 'vote', 'mine_earns', 'mine_changelog')
        registry = {key: f'<:dcore_{key}:{100000000000000000 + i}>' for i, key in enumerate(keys)}
        view = MiningResultView(SimpleNamespace(_help_emojis=registry), 123)
        try:
            self.assertEqual([b.label for b in view.children],
                             ['Mine Again', 'Hardware', 'Vote', 'Earns', 'Changelog'])
            self.assertEqual([str(b.emoji) for b in view.children], list(registry.values()))
        finally:
            view.stop()

    async def test_someone_else_cannot_open_session_earns(self):
        bot = SimpleNamespace(get_context=AsyncMock())
        view = MiningResultView(bot, 123)
        interaction = SimpleNamespace(user=SimpleNamespace(id=456),
            response=SimpleNamespace(send_message=AsyncMock()))
        try:
            await view.earns.callback(interaction)
            bot.get_context.assert_not_awaited()
            self.assertTrue(interaction.response.send_message.call_args.kwargs['ephemeral'])
        finally:
            view.stop()
