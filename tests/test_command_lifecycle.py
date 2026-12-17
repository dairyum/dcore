"""Automatic registration is idempotent, preserves community commands and retries failures."""
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
import logging
from unittest.mock import AsyncMock, patch
from tools.runtime_metrics import RuntimeMetrics, show_http_request

from cogs.command_lifecycle import CommandLifecycle
from tools.command_lifecycle import same_commands, synchronize_commands, normalized


PAYLOAD = {'name': 'balance', 'type': 1, 'description': 'Your balances', 'options': [],
           'dm_permission': True, 'nsfw': False, 'default_member_permissions': None,
           'contexts': None, 'integration_types': None}


def remote(payload):
    return NS(name=payload['name'], type=NS(value=payload['type']), delete=AsyncMock(),
              default_member_permissions=None, dm_permission=payload.get('dm_permission', True), nsfw=False,
              to_dict=lambda: {**deepcopy(payload), 'id': 123, 'application_id': 456})


def bot_tree(registered=None, guild_commands=None):
    local = NS(to_dict=lambda tree: deepcopy(PAYLOAD))
    registered = [remote(PAYLOAD)] if registered is None else registered
    tree = NS(get_commands=lambda: [local], sync=AsyncMock(),
              fetch_commands=AsyncMock(side_effect=[registered, guild_commands or []]))
    return NS(tree=tree, guilds=[NS(id=1)]), local


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_failures_reach_normal_console(self):
        cog = CommandLifecycle(NS())
        metrics = RuntimeMetrics()
        with patch('cogs.command_lifecycle.runtime_metrics', metrics):
            metrics.observe('provider.wax', .4)
            metrics.depth('holder.check', 0)
            with self.assertNoLogs('cogs.command_lifecycle', 'INFO'):
                await cog.report_metrics()
            metrics.observe('provider.wax', .5, failed=True)
            with self.assertLogs('cogs.command_lifecycle', 'INFO') as messages:
                await cog.report_metrics()
            self.assertEqual(len(messages.output), 1)
            self.assertIn('provider.wax 1/1', messages.output[0])
            metrics.observe('provider.wax', .4)
            with self.assertLogs('cogs.command_lifecycle', 'DEBUG') as messages:
                await cog.report_metrics()
            self.assertIn('p95_ms', messages.output[0])

    def test_http_success_filter_keeps_errors(self):
        def record(code, level=logging.INFO):
            return logging.LogRecord('httpx', level, '', 1, 'HTTP Request: %s %s "%s %d %s"',
                                     ('POST', 'https://example.org', 'HTTP/1.1', code, 'status'), None)
        self.assertFalse(show_http_request(record(200)))
        self.assertTrue(show_http_request(record(408)))
        self.assertTrue(show_http_request(record(200, logging.WARNING)))

    async def test_startup_removes_stale_global_and_guild_tools_without_deleting_community_commands(self):
        retired = remote({**PAYLOAD, 'name': 'healthcheck'})
        community = remote({**PAYLOAD, 'name': 'nft'})
        bot, _ = bot_tree(registered=[remote({**PAYLOAD, 'name': 'code'})], guild_commands=[retired, community])
        await synchronize_commands(bot)
        bot.tree.sync.assert_awaited_once_with()
        retired.delete.assert_awaited_once()
        community.delete.assert_not_awaited()
        # Repeated ready events do not repeat registration or API requests.
        await synchronize_commands(bot)
        self.assertEqual(bot.tree.fetch_commands.await_count, 2)

    async def test_matching_global_commands_do_not_need_a_write(self):
        bot, _ = bot_tree()
        await synchronize_commands(bot)
        bot.tree.sync.assert_not_awaited()
        self.assertTrue(bot._community_commands_synced)

    async def test_changed_options_require_registration_even_with_the_same_root_name(self):
        bot, local = bot_tree()
        self.assertTrue(same_commands(bot.tree, [local], [remote(PAYLOAD)]))
        edited = {**PAYLOAD, 'options': [{'name': 'token', 'description': 'Choose a token', 'type': 3, 'required': False}]}
        self.assertFalse(same_commands(bot.tree, [local], [remote(edited)]))
        self.assertEqual(normalized({'min_value': 0, 'required': False, 'choices': []}), {'min_value': 0})

    async def test_partial_or_empty_command_tree_is_never_published(self):
        bot, _ = bot_tree()
        bot._extension_load_failures = ['cogs.nft']
        with self.assertRaises(RuntimeError):
            await synchronize_commands(bot)
        bot.tree.fetch_commands.assert_not_awaited()
        bot._extension_load_failures = []
        bot.tree.get_commands = lambda: []
        with self.assertRaises(RuntimeError):
            await synchronize_commands(bot)
        bot.tree.sync.assert_not_awaited()

    async def test_failed_registration_can_be_retried(self):
        bot, _ = bot_tree()
        bot.tree.fetch_commands.side_effect = RuntimeError('offline')
        with self.assertRaises(RuntimeError):
            await synchronize_commands(bot)
        self.assertFalse(getattr(bot, '_community_commands_synced', False))
        bot.tree.fetch_commands.side_effect = [[remote(PAYLOAD)], []]
        await synchronize_commands(bot)
        self.assertTrue(bot._community_commands_synced)

    async def test_statistics_listener_remains_available_without_diagnostic_commands(self):
        tracker = AsyncMock()
        cog = CommandLifecycle(NS(track_command_usage=tracker))
        self.assertEqual(cog.get_commands(), [])
        await cog.on_command_completion(NS(command=NS(name='mine'), author=NS(id=42)))
        tracker.assert_awaited_once_with('mine', '42')
