import csv
import io
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bson.decimal128 import Decimal128

from tools.history_ui import FilteredHistoryView, HistoryExportTooLarge, history_csv, history_query


class HistoryExportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = [
            {"_id": "entry", "type": "withdraw", "token": {"symbol": "NOVO"}, "blockchain": "wax",
             "amount": Decimal128("0.000000000000000001"), "tx_id": "=SUM(1,2)", "address": "private-address",
             "__history_at": datetime(2026, 11, 20)},
            {"_id": "swap:reference", "type": "swap", "pool_id": 8, "from_token": "WAX", "to_token": "NOVO",
             "from_amount": "10.0000", "to_amount": "2.5", "operation_id": "reference",
             "__history_at": datetime(2026, 11, 19, tzinfo=timezone.utc)},
        ]
        self.collection = SimpleNamespace(aggregate=Mock(side_effect=lambda *_, **__: nullcontext(iter(self.rows))))

    async def test_export_reuses_filters_and_preserves_legacy_amounts_and_references(self):
        query = history_query(42, token="NOVO", since="2026-11-01")
        data, count = history_csv(self.collection, query, 4096)
        rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(count, 2)
        self.assertEqual(self.collection.aggregate.call_args.args[0][0], {"$match": query})
        self.assertIn({"to_token": "NOVO"}, query["$or"])
        self.assertEqual(rows[0]["timestamp_utc"], "2026-11-20T00:00:00+00:00")
        self.assertEqual(rows[0]["amount"], "1E-18")
        self.assertEqual(rows[0]["transaction_id"], "'=SUM(1,2)")
        self.assertEqual(rows[0]["operation_reference"], "entry")
        self.assertNotIn(b"private-address", data)
        self.assertEqual(rows[1]["network"], "wax")
        self.assertEqual(rows[1]["received_token"], "NOVO")
        self.assertEqual(rows[1]["received_amount"], "2.5")
        self.assertEqual(rows[1]["operation_reference"], "reference")

    async def test_export_refuses_to_return_incomplete_results(self):
        with self.assertRaises(HistoryExportTooLarge):
            history_csv(self.collection, history_query(42), max_bytes=4096, max_rows=1)
        with self.assertRaises(HistoryExportTooLarge):
            history_csv(self.collection, history_query(42), max_bytes=32)

    async def test_button_attachments_are_private_and_only_the_owner_can_export(self):
        view = FilteredHistoryView(SimpleNamespace(author=SimpleNamespace(id=42)),
                                   SimpleNamespace(transactions_collection=self.collection), history_query(42))
        defer = AsyncMock()
        send_message = AsyncMock()
        downloads = []

        async def upload(message, file, ephemeral):
            downloads.append((file.fp.read(), ephemeral))

        click = SimpleNamespace(user=SimpleNamespace(id=99), filesize_limit=4096,
                                response=SimpleNamespace(defer=defer, send_message=send_message),
                                followup=SimpleNamespace(send=upload))
        await view.download_csv(click)
        self.collection.aggregate.assert_not_called()
        send_message.assert_awaited_once_with("Open your own /balance_history.", ephemeral=True)
        click.user.id = 42
        await view.download_csv(click)
        defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        self.assertIn(b"reference", downloads[0][0])
        self.assertTrue(downloads[0][1])
