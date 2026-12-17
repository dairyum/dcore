import ast
import asyncio
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from pymongo import UpdateOne


def load_tracking_functions():
    src = Path(__file__).resolve().parents[1] / "app.py"
    tree = ast.parse(src.read_text(encoding="utf-8-sig"))
    want = {"_today_utc", "track_command_usage", "track_token_flow", "flush_usage_buffers"}
    nodes = [n for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in want]
    ns = {
        "datetime": datetime,
        "timezone": timezone,
        "UpdateOne": UpdateOne,
        "logger": SimpleNamespace(error=lambda *a, **k: None),
        "threading": threading,
        "_cmd_usage_buffer": {},
        "_token_flow_buffer": {},
        "_buffer_lock": threading.Lock(),
        "bot": SimpleNamespace(
            command_usage_collection=Mock(),
            token_flow_collection=Mock(),
        ),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(src), "exec"), ns)
    return ns


class UsageBufferTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ns = load_tracking_functions()

    async def test_command_usage_is_buffered_then_bulk_flushed(self):
        track = self.ns["track_command_usage"]
        coll = self.ns["bot"].command_usage_collection

        await track("mine", "42")
        await track("mine", "42")
        await track("mine", "99")
        await track("balance", "42")
        coll.bulk_write.assert_not_called()  # todavía en memoria

        self.ns["flush_usage_buffers"]()
        coll.bulk_write.assert_called_once()
        ops = coll.bulk_write.call_args[0][0]
        self.assertEqual(len(ops), 2)  # (date, mine) y (date, balance)

    async def test_command_usage_count_and_users_accumulate(self):
        track = self.ns["track_command_usage"]
        await track("mine", "42")
        await track("mine", "42")
        with self.ns["_buffer_lock"]:
            key, data = next(iter(self.ns["_cmd_usage_buffer"].items()))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["users"]["42"], 2)

    async def test_token_flow_sums_in_and_out(self):
        track = self.ns["track_token_flow"]
        coll = self.ns["bot"].token_flow_collection
        await track("MATIC", 1.5, "in")
        await track("MATIC", 0.5, "in")
        await track("MATIC", 2.0, "out")
        coll.bulk_write.assert_not_called()

        self.ns["flush_usage_buffers"]()
        ops = coll.bulk_write.call_args[0][0]
        self.assertEqual(len(ops), 1)

    async def test_flush_clears_buffers(self):
        await self.ns["track_command_usage"]("mine", "42")
        self.ns["flush_usage_buffers"]()
        self.assertEqual(self.ns["_cmd_usage_buffer"], {})
        # segundo flush sin datos no debe escribir
        self.ns["bot"].command_usage_collection.bulk_write.reset_mock()
        self.ns["flush_usage_buffers"]()
        self.ns["bot"].command_usage_collection.bulk_write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
