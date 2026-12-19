import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from flask import Flask

from cogs.studio import Studio
from cogs.studio_extra import Reminders
from tools.studio_extras import (
    compare,
    compress,
    document,
    palette,
    reminder,
    timezones,
)
from tools.studio_links import link_routes, valid_url
from tools.studio_media import ROOT, StudioError, decode, social_card

PNG = (ROOT / "assets/help/emojis/dcore_mascot.png").read_bytes()


class ExtraTests(unittest.IsolatedAsyncioTestCase):
    def test_render(self):
        users = [("Pilot", PNG)]
        for name in ("passport", "superpower", "arrest", "duelpic"):
            result = social_card(name, users * (2 if name == "duelpic" else 1), 243)
            self.assertEqual(decode(result).size, (1536, 1024))
        self.assertIn("#", palette(PNG))
        self.assertLess(len(compress(PNG, ".png")[1]), len(PNG))

    def test_time(self):
        now = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
        self.assertIn("08:00", timezones("12:00 | UTC America/New_York", now))
        self.assertEqual(
            reminder("tomorrow at 5pm team call", now),
            (now.timestamp() + 29 * 3600, "team call"),
        )
        self.assertEqual(
            reminder("in 10 minutes to play", now), (now.timestamp() + 600, "play")
        )
        with self.assertRaises(StudioError):
            reminder("in 0 minutes sleep", now)
        with self.assertRaises(StudioError):
            timezones("2026-03-08 02:30 | America/New_York UTC", now)

    def test_links(self):
        for bad in (
            "http://example.com",
            "https://localhost",
            "https://127.0.0.1",
            "https://user@example.org",
            "javascript:foo",
        ):
            self.assertFalse(valid_url(bad))
        db = Mock()
        db.find_one.return_value = {"url": "https://example.org"}
        app = Flask(__name__)
        app.register_blueprint(link_routes({"studio_links": db}))
        client = app.test_client()
        self.assertEqual(client.get("/s/abc").status_code, 200)
        db.update_one.assert_not_called()
        self.assertEqual(client.post("/s/abc").status_code, 303)
        db.update_one.assert_called_once()
        db.find_one.return_value = None
        self.assertEqual(client.post("/s/abc").status_code, 404)

    async def test_commands(self):
        db = Mock()
        bot = NS(
            db={"studio_reminders": db, "studio_faq": db},
            get_user=Mock(),
            get_cog=lambda n: None,
        )
        ctx = NS(
            bot=bot,
            channel=NS(id=1),
            guild=NS(id=5),
            author=NS(id=4, guild_permissions=NS(manage_guild=False)),
            message=NS(attachments=[], reference=None),
        )
        studio = Studio(bot)
        for name, arg in (
            ("remind", "channel in 1 hour call"),
            ("short", "https://example.org"),
            ("faqbot", "add rules"),
        ):
            with self.assertRaises(StudioError):
                await studio.process(ctx, name, arg)
        await studio.process(ctx, "remind", "in 1 hour call")
        row = {"_id": 1, **db.insert_one.call_args.args[0]}
        self.assertIsNone(row["channel"])
        db.find_one_and_update.side_effect = [row, None]
        bot.get_user.return_value.send = AsyncMock()
        await Reminders.deliver.coro(Reminders(bot))
        bot.get_user.return_value.send.assert_awaited_once()
        db.delete_one.assert_called_once()
        self.assertIn(
            "+two", compare(document("a.txt", b"one"), document("b.md", b"two"))
        )
        db.find.return_value.limit.return_value = [
            {"name": "rules", "text": "Be kind."}
        ]
        with patch.object(studio, "write", AsyncMock(return_value="OK")) as write:
            text, _ = await studio.process(ctx, "faqbot", "rules?")
            self.assertIn("rules", text)
            self.assertIn("Be kind", write.await_args.args[1])
            with (
                patch("cogs.studio.avatar", AsyncMock(return_value=PNG)),
                patch("tools.studio_api.illustration", AsyncMock(return_value=PNG)),
            ):
                ctx.message.attachments = [
                    NS(size=len(PNG), read=AsyncMock(return_value=PNG))
                ]
                for name in ("job", "brandkit", "mockup", "serverkit"):
                    text, data = await studio.process(ctx, name, "racing")
                    self.assertTrue(data or text)
