import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from cogs.deposit_handlers.wax import WaxDeposit
from cogs.withdraw import Withdraw
from cogs.withdraw_handlers.wax import WaxWithdraw
from tools.wallet_channel_log import WALLET_LOG_CHANNEL_ID, send_wallet_log


class WalletChannelLogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = NS(send=AsyncMock())
        self.bot = NS(get_channel=Mock(return_value=self.channel),
                      fetch_channel=AsyncMock(return_value=self.channel), db=MagicMock())

    def fields(self):
        embed = self.channel.send.await_args.kwargs["embed"]
        return {field.name: field.value for field in embed.fields}

    async def test_deposit_keeps_credit_log_in_the_requested_channel(self):
        handler = WaxDeposit(self.bot, Mock(), Mock(), "wallet")
        with patch("tools.event_webhooks.dispatch_event", new_callable=AsyncMock):
            await handler.log_deposit("42", "NOVO", 1.25, "deposit-tx", "waxwallet")
        self.bot.get_channel.assert_called_once_with(1424262651210367066)
        self.assertEqual(self.fields()["Status"], "Credited")
        self.assertEqual(self.fields()["TXID"], "deposit-tx")

    async def test_router_logs_only_submitted_non_wax_withdrawals(self):
        handler = NS(estimate_fee=AsyncMock(return_value=0), execute_withdraw=AsyncMock())
        self.bot.tokens = [{"symbol": "DOGE", "blockchain": "doge"}, {"symbol": "NOVO", "blockchain": "wax"}]
        messenger = NS(edit=AsyncMock())
        ctx = NS(author=NS(id=42), send=AsyncMock(return_value=messenger))
        cog = object.__new__(Withdraw)
        cog.bot = self.bot
        cog.wallets = Mock()
        cog.get_val = Mock(return_value=10)
        cog.handlers = {"doge": handler, "wax": handler}
        with (
            patch("cogs.withdraw.WithdrawConfirmView", return_value=NS(value=True, wait=AsyncMock())),
            patch("cogs.withdraw.record_operation", new_callable=AsyncMock, return_value="receipt-1"),
            patch("cogs.withdraw.receipt_view"),
        ):
            handler.execute_withdraw.return_value = (False, None, "Cannot verify")
            await cog.process_withdraw(ctx, "DOGE", 2, "dogewallet")
            handler.execute_withdraw.return_value = (None, "pending-tx", "Pending")
            await cog.process_withdraw(ctx, "NOVO", 2, "waxwallet")
            handler.execute_withdraw.return_value = (True, "wax-tx", "")
            await cog.process_withdraw(ctx, "NOVO", 2, "waxwallet")
            self.channel.send.assert_not_awaited()

            handler.execute_withdraw.return_value = (True, "doge-tx", "")
            await cog.process_withdraw(ctx, "DOGE", 2, "dogewallet")
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.fields()["Receipt"], "receipt-1")
        self.assertEqual(self.fields()["TXID"], "doge-tx")
        self.assertEqual(self.fields()["Status"], "Submitted")

    async def test_wax_notification_logs_the_journal_receipt(self):
        handler = WaxWithdraw(self.bot, Mock())
        handler.log_withdraw = AsyncMock()
        await handler.notify({"user_id": "42", "token": "NOVO", "amount": "0.00000001",
                              "address": "waxwallet", "_id": "wax-tx", "reference": "receipt-2"})
        self.assertEqual(self.fields()["Amount"], "0.00000001 NOVO")
        self.assertEqual(self.fields()["Receipt"], "receipt-2")
        handler.log_withdraw.assert_awaited_once()

    async def test_discord_failure_does_not_break_transaction_flow(self):
        self.bot.get_channel.return_value = None
        self.channel.send.side_effect = RuntimeError("Discord unavailable")
        with self.assertLogs("tools.wallet_channel_log", level="WARNING"):
            await send_wallet_log(self.bot, "withdraw", "42", "WAX", 1, network="wax")
        self.bot.fetch_channel.assert_awaited_once_with(WALLET_LOG_CHANNEL_ID)
