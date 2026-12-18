import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from discord.ext.commands.view import StringView
from cogs.tip import TipSystem


class PrefixTipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.wallets = Mock()
        self.bot = SimpleNamespace(tokens=[{"symbol": "NOVO"}, {"symbol": "BGT", "precision": 8}],
                                   wallets_collection=self.wallets,
                                   transactions_collection=Mock())
        self.system = TipSystem(self.bot)
        self.system.send_dm_notification = AsyncMock()
        self.system.send_log_message = AsyncMock()

    async def parse(self, command, text):
        ctx = SimpleNamespace(message=SimpleNamespace(attachments=[]), view=StringView(text),
                              interaction=None, command=command, bot=self.bot, send=AsyncMock(),
                              author=Mock(id=1, bot=False, mention="<@1>"), guild=Mock(id=3), channel=Mock(id=4))
        await command._parse_arguments(ctx)
        return ctx

    async def test_prefix_and_slash_parameters(self):
        for command in (TipSystem.tip, TipSystem.tipa):
            ctx = await self.parse(command, "active $5 NOVO gracias a todos")
            self.assertEqual(ctx.args[1:], ["active", "$5", "NOVO"])
            self.assertEqual(ctx.kwargs, {"message": "gracias a todos"})
            self.assertEqual([p.name for p in command.app_command.parameters][-4:],
                             ["user2", "user3", "user4", "user5"])

    async def test_active_splits_total_once(self):
        ctx = await self.parse(TipSystem.tip, "active 5 novo")
        one, two = [Mock(id=i, bot=False, mention=f"<@{i}>") for i in (2, 3)]

        async def history(limit):
            now = datetime.now(timezone.utc)
            for user in (one, two, one, ctx.author, Mock(id=4, bot=True)):
                yield SimpleNamespace(author=user, created_at=now)
            yield SimpleNamespace(author=Mock(id=5, bot=False), created_at=now - timedelta(hours=2))

        ctx.channel.history = history
        with patch("cogs.tip.get_token_price", new_callable=AsyncMock, return_value=0), \
             patch("cogs.tip.create_onchain_tx", new_callable=AsyncMock, return_value="receipt"), \
             patch("tools.event_webhooks.dispatch_event", new_callable=AsyncMock):
            await TipSystem.tip.callback(self.system, *ctx.args, **ctx.kwargs)
        self.wallets.find_one_and_update.assert_called_once_with(
            {"user_id": "1", "NOVO": {"$gte": 5}}, {"$inc": {"NOVO": -5}}, return_document=True)
        ops = self.wallets.bulk_write.call_args.args[0]
        self.assertCountEqual([(op._filter["user_id"], op._doc["$inc"]["NOVO"]) for op in ops],
                              [("2", 2.5), ("3", 2.5)])

    async def test_missing_or_unknown_token_never_charges(self):
        for text in ("active", "active 5", "active 5 UNKNOWN"):
            ctx = await self.parse(TipSystem.tip, text)
            await TipSystem.tip.callback(self.system, *ctx.args, **ctx.kwargs)
            ctx.send.assert_awaited_once()
        self.wallets.find_one_and_update.assert_not_called()

    async def test_named_bgt_tip_credits_exact_user(self):
        ctx = await self.parse(TipSystem.tip, "**@Ramza** 100 BGT")
        ramza = SimpleNamespace(id=340712591351480332, name="ramza",
                                display_name="Ramza", global_name=None, bot=False,
                                mention="<@340712591351480332>")
        ctx.guild = SimpleNamespace(id=3, members=[], chunked=False,
                                    query_members=AsyncMock(return_value=[ramza]))
        with patch("cogs.tip.get_token_price", new_callable=AsyncMock, return_value=0), \
             patch("cogs.tip.create_onchain_tx", new_callable=AsyncMock, return_value="receipt"), \
             patch("tools.event_webhooks.dispatch_event", new_callable=AsyncMock):
            await TipSystem.tip.callback(self.system, *ctx.args, **ctx.kwargs)
        ctx.guild.query_members.assert_awaited_once_with(query="Ramza", limit=100)
        self.wallets.find_one_and_update.assert_called_once_with(
            {"user_id": "1", "BGT": {"$gte": 100}}, {"$inc": {"BGT": -100}}, return_document=True)
        (op,) = self.wallets.bulk_write.call_args.args[0]
        self.assertEqual(op._filter, {"user_id": str(ramza.id)})
        self.assertEqual(op._doc, {"$inc": {"BGT": 100}})

    async def test_ambiguous_name_does_not_charge_and_native_mention_is_exact(self):
        ctx = await self.parse(TipSystem.tip, "@Ramza 100 BGT")
        members = [SimpleNamespace(id=100000000000000000 + i, name=f"player{i}",
                                   display_name="Ramza", global_name=None, bot=False) for i in (2, 3)]
        ctx.guild = SimpleNamespace(id=3, chunked=True, members=members,
                                    get_member=lambda uid: next(m for m in members if m.id == uid))
        await TipSystem.tip.callback(self.system, *ctx.args, **ctx.kwargs)
        self.wallets.find_one_and_update.assert_not_called()
        ctx.send.assert_awaited_once()
        self.assertEqual(await self.system._resolve_recipients(ctx, f"<@{members[1].id}>"), [members[1]])
