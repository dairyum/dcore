import ast
import asyncio
import logging
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, Mock

import discord


def load_tip_methods():
    # Load only notification methods, without importing blockchain services.
    source = Path(__file__).resolve().parents[1] / 'cogs' / 'tip.py'
    tree = ast.parse(source.read_text(encoding='utf-8-sig'))
    cog = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'TipSystem')
    methods = [n for n in cog.body if isinstance(n, ast.AsyncFunctionDef)
               and n.name in {'tip_dm_enabled', 'tipdm', 'send_dm_notification'}]
    for method in methods:
        method.decorator_list = []
    namespace = dict(asyncio=asyncio, discord=discord, datetime=datetime,
                     timezone=timezone, Literal=Literal, logger=logging.getLogger(__name__),
                     format_tip=lambda amount, token, usd: f'{amount} {token}')
    exec(compile(ast.Module(body=methods, type_ignores=[]), str(source), 'exec'), namespace)
    return type('TipNotifications', (), {m.name: namespace[m.name] for m in methods})


class TipDMPreferenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.documents = {}
        self.collection = Mock()
        self.collection.find_one.side_effect = lambda q: self.documents.get(q['_id'])

        def update(query, change, upsert=False):
            self.documents.setdefault(query['_id'], {}).update(change['$set'])

        self.collection.update_one.side_effect = update
        self.system = load_tip_methods()()
        self.system.bot = SimpleNamespace(db={'notification_preferences': self.collection})
        self.ctx = SimpleNamespace(author=SimpleNamespace(id=42), send=AsyncMock())
        self.recipient = SimpleNamespace(id=42, send=AsyncMock())
        self.sender = SimpleNamespace(mention='<@7>')

    async def notify(self, anonymous=False):
        await self.system.send_dm_notification(
            self.recipient, self.sender, 10, 'DTEM', None, is_anon=anonymous)

    async def test_existing_users_receive_dms_by_default(self):
        await self.notify()
        self.recipient.send.assert_awaited_once()

    async def test_opt_out_blocks_normal_and_anonymous_dms(self):
        await self.system.tipdm(self.ctx, 'off')
        await self.notify()
        await self.notify(anonymous=True)
        self.recipient.send.assert_not_awaited()
        self.collection.update_one.assert_called_once_with(
            {'_id': '42'}, {'$set': {'tip_dm': False}}, upsert=True)

    async def test_opt_in_restores_dms_after_cog_reload(self):
        await self.system.tipdm(self.ctx, 'off')
        self.system = load_tip_methods()()
        self.system.bot = SimpleNamespace(db={'notification_preferences': self.collection})
        self.assertFalse(await self.system.tip_dm_enabled(42))
        await self.system.tipdm(self.ctx, 'on')
        await self.notify(anonymous=True)
        self.recipient.send.assert_awaited_once()

    async def test_status_does_not_write_and_users_are_independent(self):
        self.documents['42'] = {'tip_dm': False}
        await self.system.tipdm(self.ctx)
        self.collection.update_one.assert_not_called()
        self.assertIn('**disabled**', self.ctx.send.call_args.args[0])
        self.assertTrue(await self.system.tip_dm_enabled(99))

    async def test_closed_dms_do_not_raise(self):
        self.recipient.send.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason='Forbidden'), 'Cannot send messages')
        await self.notify()


if __name__ == '__main__':
    unittest.main()
