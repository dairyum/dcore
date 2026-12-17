"""Retired developer commands cannot load, survive reloads or reappear in catalogs."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

import discord
from discord.ext import commands

from cogs.help import COMMAND_SECTIONS
from tools.retired_commands import RETIRED_COMMAND_ROOTS, is_retired_command, unload_retired_commands

ROOT = Path(__file__).resolve().parents[1]


def dashboard_sections():
    tree = ast.parse((ROOT / 'dashboard/app.py').read_text(encoding='utf-8-sig'))
    assignment = next(node for node in tree.body if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id == 'COMMAND_SECTIONS' for target in node.targets))
    return ast.literal_eval(assignment.value), tree


class RemovedCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_reload_removes_legacy_cogs_tasks_and_local_slash_copies(self):
        class LegacyTools(commands.Cog):
            stopped = False

            @commands.hybrid_group(name='code')
            async def code(self, ctx):
                pass

            @commands.Cog.listener()
            async def on_message(self, message):
                pass

            async def cog_unload(self):
                self.stopped = True

        LegacyTools.__module__ = 'cogs.devtools.encoding'
        async with commands.Bot(command_prefix='.', intents=discord.Intents.none()) as bot:
            legacy = LegacyTools()
            await bot.add_cog(legacy)
            await bot.load_extension('cogs.protection')
            guild = discord.Object(id=123)
            bot._connection._guilds[guild.id] = guild
            bot.tree.copy_global_to(guild=guild)
            self.assertIsNotNone(bot.tree.get_command('code', guild=guild))
            await unload_retired_commands(bot)
            self.assertTrue(legacy.stopped)
            self.assertIsNone(bot.get_command('code'))
            self.assertIsNone(bot.tree.get_command('code'))
            self.assertIsNone(bot.tree.get_command('code', guild=guild))
            self.assertIsNone(bot.get_cog('LegacyTools'))
            self.assertIsNotNone(bot.get_command('protect'))
            self.assertIsNotNone(bot.tree.get_command('protect_stats'))
            self.assertIsNone(bot.get_command('license'))
            self.assertEqual(len(bot.extra_events['on_message']), 1)

    def test_no_developer_modules_or_commands_remain_in_startup_or_help(self):
        for path in (ROOT / 'cogs').rglob('*.py'):
            self.assertNotIn('devtools', path.parts)
            self.assertNotEqual(path.name, 'devtools_loader.py')
            self.assertNotEqual(path.name, 'search.py')
            self.assertNotIn(path.name, ('healthcheck.py', 'admin_stats.py', 'sync_commands.py'))
        for path in [ROOT / 'app.py', *(ROOT / 'cogs').rglob('*.py')]:
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                        continue
                    if ast.unparse(decorator.func.value) not in ('commands', 'bot', 'app_commands', 'discord.app_commands'):
                        continue
                    if decorator.func.attr not in ('command', 'hybrid_command', 'group', 'hybrid_group'):
                        continue
                    name = next((kw.value.value for kw in decorator.keywords if kw.arg == 'name' and isinstance(kw.value, ast.Constant)), node.name)
                    self.assertFalse(is_retired_command(name), f'{path.name}: {name}')
        self.assertNotIn('dev', COMMAND_SECTIONS)
        sections, _ = dashboard_sections()
        self.assertNotIn('dev', sections)
        for catalog in (COMMAND_SECTIONS, sections):
            for category in catalog.values():
                for name in category['commands']:
                    self.assertFalse(is_retired_command(name), name)
        self.assertIn('protect', COMMAND_SECTIONS['community']['commands'])
        self.assertIn('protect', sections['moderation']['commands'])

    def test_historical_usage_cannot_reintroduce_retired_catalog_entries(self):
        sections, tree = dashboard_sections()
        api = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'api_commands')
        api.decorator_list = []
        records = [{'_id': 'code hash', 'total': 1000}, {'_id': 'github', 'total': 900},
                   {'_id': 'balance', 'total': 10}, {'_id': 'protect', 'total': 5}]
        def aggregate(pipeline):
            return [] if any(stage.get('$group', {}).get('_id') == '$date' for stage in pipeline) else records
        namespace = {'db': {'command_usage': SimpleNamespace(aggregate=aggregate)}, 'COMMAND_SECTIONS': sections,
                     'datetime': datetime, 'timedelta': timedelta, 'timezone': timezone, 'jsonify': lambda payload: payload}
        exec(compile(ast.Module(body=[api], type_ignores=[]), 'dashboard-command-catalog', 'exec'), namespace)
        result = namespace['api_commands']()
        for key in ('top_commands', 'popular_missing'):
            self.assertTrue(all(not is_retired_command(row['command']) for row in result[key]))
        self.assertIn('balance', [row['command'] for row in result['top_commands']])
        community = result['sections']['community']['commands']
        self.assertEqual(community['feedback mine']['example'], '/feedback mine')
        self.assertEqual(community['checklist view']['example'], '/checklist view')
        self.assertEqual(community['showcase browse']['example'], '/showcase browse')

    def test_only_retired_roots_are_filtered(self):
        for root in RETIRED_COMMAND_ROOTS:
            self.assertTrue(is_retired_command('/' + root.upper() + ' example'))
        for name in ('exchange', 'help_search', 'ticket search', 'protect', 'protect_stats', 'nft', 'health', 'antiraid', 'rolemenu'):
            self.assertFalse(is_retired_command(name))

    def test_dashboard_has_no_developer_console_or_retired_maintenance_routes(self):
        source = (ROOT / 'dashboard/src/pages/Admin.jsx').read_text(encoding='utf-8-sig')
        for text in ('handleCustomAction', 'CUSTOM API CALL', "id: 'reload_cogs'", "id: 'sync_commands'", "id: 'health_check'"):
            self.assertNotIn(text, source)
        _, tree = dashboard_sections()
        names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertFalse({'admin_reload_cogs', 'admin_sync_commands', 'admin_health_check'} & names)
