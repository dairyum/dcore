import os
import runpy
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import start_all as live
from tools import shared_database


class LocalLiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=live.ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("dashboard/src", "dashboard/dist", "tools", "config", "cogs"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "config/config.json").write_text('{"Shards": 1}')
        (self.root / "app.py").write_text("print('ok')")

    def test_discord_and_dashboard_have_independent_launchers(self):
        for name in ("discord", "dashboard"):
            with self.subTest(service=name), patch.dict(os.environ, DCORE_LIVE_WORKER=""), \
                    patch.object(live, "main", return_value=0) as main, patch("sys.path", list(os.sys.path)):
                with self.assertRaises(SystemExit) as exit_status:
                    runpy.run_path(str(live.ROOT / live.SCRIPTS[name]), run_name="__main__")
                self.assertEqual(exit_status.exception.code, 0)
                main.assert_called_once_with([name])

    def test_database_uses_same_project_settings_for_both_services(self):
        self.assertEqual(shared_database.PROJECT_ENV, live.ROOT / ".env")
        for name in ("discord", "dashboard"):
            self.assertIn("tools/shared_database.py", live.dependencies(live.ROOT, live.SCRIPTS[name]))
        uri = "mongodb://localhost:27017"
        with patch.dict(os.environ, MONGO_URI=uri, MONGO_DB="custom"), \
                patch.object(shared_database, "MongoClient") as client:
            shared_database.open_database()
            client.assert_called_once_with(uri, tlsCAFile=shared_database.certifi.where())
            client.return_value.__getitem__.assert_called_once_with("custom")
            del os.environ["MONGO_DB"]
            shared_database.open_database()
            client.return_value.__getitem__.assert_called_with("tempest")
            del os.environ["MONGO_URI"]
            with self.assertRaises(RuntimeError):
                shared_database.open_database()

    def test_sources_and_routing(self):
        before = live.snapshot(self.root)
        for path in ("dashboard/src/main.jsx", "dashboard/dist/index.html", "bot.log", "trades.json",
                     "cogs/new.py", "tools/price_data.py", "dashboard/app.py", "tools/shared.py"):
            (self.root / path).write_text("")
        (self.root / "dashboard/app.py").write_text("from tools.price_data import price")
        (self.root / "tools/price_data.py").write_text("from .shared import item")
        changed = live.snapshot(self.root).keys() - before.keys()
        self.assertEqual(changed, {"dashboard/src/main.jsx", "cogs/new.py", "tools/price_data.py",
                                   "dashboard/app.py", "tools/shared.py"})
        imports = {"dashboard": live.dependencies(self.root, "dashboard/app.py")}
        self.assertEqual(live.affected(["tools/shared.py"], imports), {"dashboard", "discord"})
        self.assertEqual(live.affected(["dashboard/src/main.jsx"], imports), {"web"})
        self.assertEqual(live.affected(["dashboard/app.py"], imports), {"dashboard"})
        self.assertEqual(live.affected(["cogs/new.py"], imports), {"discord"})
        self.assertEqual(live.affected(["tg.py"], imports), {"telegram"})
        self.assertEqual(live.affected([".env"], imports), set(live.SCRIPTS))

    def test_double_launch_and_release(self):
        with live.service_lock("discord", self.root) as first:
            self.assertTrue(first)
            with live.service_lock("discord", self.root) as second:
                self.assertFalse(second)
        with live.service_lock("discord", self.root) as third:
            self.assertTrue(third)

    def test_invalid_save_does_not_stop_working_process(self):
        service = live.Service("discord", self.root)
        worker = service.process = Mock()
        (self.root / "cogs/new.py").write_text("if (")
        service.update(["cogs/new.py"])
        service.update(["app.py"])
        worker.stdin.close.assert_not_called()
        (self.root / "cogs/new.py").write_text("x = 7")
        service.update(["cogs/new.py"])
        worker.stdin.close.assert_called_once()

    def test_crash_backoff_and_manual_stop(self):
        service = live.Service("discord", self.root)
        with patch.object(live.subprocess, "Popen") as launch:
            launch.return_value.poll.return_value = 1
            service.tick(1)
            service.tick(2)
            service.tick(4)
            self.assertEqual(launch.call_count, 1)
            service.tick(5)
            self.assertEqual(launch.call_count, 2)
            service.tick(6)
            self.assertEqual(service.retry_at, 12)
            service.tick(12)
            service.stop()
            service.tick(99, shutdown=True)
            self.assertEqual(launch.call_count, 3)
            self.assertIsNone(service.process)

    def test_failed_build_and_new_assets(self):
        folder = self.root / 'dashboard'
        dist = folder / 'dist'
        (dist / 'index.html').write_text('old')
        build = live.WebBuild(self.root)
        build.requested = False
        build.stage = tempfile.TemporaryDirectory(dir=folder)
        build.process = Mock()
        build.process.poll.return_value = 1
        build.tick()
        self.assertEqual((dist / 'index.html').read_text(), 'old')
        stage = folder / 'staging'
        stage.mkdir()
        (stage / 'index.html').write_text('<head></head>')
        with self.assertRaises(ValueError):
            live.publish(stage, dist)
        self.assertEqual((dist / 'index.html').read_text(), 'old')
        (stage / 'assets').mkdir()
        (stage / 'assets/new.js').write_text('ok')
        live.publish(stage, dist)
        self.assertIn('dcore-build', (dist / 'index.html').read_text())
        self.assertEqual((dist / 'assets/new.js').read_text(), 'ok')

    def test_real_worker_restarts_only_after_stable_edit_and_exits_cleanly(self):
        # No Discord client, database, network, or live configuration.
        script = f"""
import os, sys, threading
sys.path.insert(0, {str(live.ROOT)!r})
from start_all import entry, on_stop
entry('discord')
done = threading.Event()
on_stop(done.set)
# Regression: the stop listener used to block NumPy during portfolio startup.
import numpy
def record(action):
    with open('events.txt', 'a') as file:
        print(action, os.getpid(), file=file)
record('start')
done.wait(30)
record('stop')
"""
        (self.root / 'app.py').write_text(script)
        events = self.root / 'events.txt'
        def wait_for(count):
            end = time.monotonic() + 12
            while time.monotonic() < end:
                if events.is_file() and len(events.read_text().splitlines()) >= count:
                    return
                time.sleep(.1)
            self.fail(f"Timed out waiting for {count} worker events")
        stop = threading.Event()
        thread = threading.Thread(target=live.supervise, args=(['discord'], stop, self.root))
        with patch.object(live, 'QUIET_SECONDS', 0.4):
            thread.start()
            try:
                wait_for(1)
                (self.root / 'cogs/new.py').write_text('x = 1')
                (self.root / 'cogs/new.py').write_text('x = 200')
                wait_for(3)
            finally:
                stop.set()
                thread.join(12)
        self.assertFalse(thread.is_alive())
        lines = [line.split() for line in events.read_text().splitlines()]
        self.assertEqual([line[0] for line in lines], ['start', 'stop', 'start', 'stop'])
        self.assertNotEqual(lines[0][1], lines[2][1])
        self.assertEqual(lines[0][1], lines[1][1])
        self.assertEqual(lines[2][1], lines[3][1])


if __name__ == "__main__":
    unittest.main()
