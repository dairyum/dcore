import io
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands
from PIL import Image

from cogs.imagine import parse_art, fit_size
from cogs.studio import Studio, conversation
from cogs.studio_games import PICTURES, picture, normalize, StudioGames
from tools import studio_api as api
from tools.retired_commands import unload_retired_commands
from tools.studio_media import StudioError, ROOT, transform, card
from tools.studio_catalog import TOOLS, GAMES, EXTRAS

PNG = (ROOT / "assets/help/emojis/dcore_mascot.png").read_bytes()


def context():
    member = NS(id=42, bot=False, display_name="Dairyum",
                display_avatar=discord.Asset._from_default_avatar(None, 0))
    return NS(author=member, channel=NS(id=15), guild=None, prefix=".",
              message=NS(reference=None, attachments=[], mentions=[], clean_content=".poster Science"),
              send=AsyncMock(), typing=lambda: AsyncMock(), bot=NS())


def dimensions(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.size


class StudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_english_defaults(self):
        chat = NS(get_ai_response=AsyncMock(return_value="Done"))
        studio = Studio(NS(get_cog=lambda name: chat))
        with patch.dict(os.environ, OPENCODE_API_KEY="test"):
            await studio.process(context(), "ask", "Explain WAX")
        self.assertIn("English", chat.get_ai_response.await_args.kwargs["system_prompt"])
        result = {"output": [{"content": [{"type": "output_text", "text": "Answer"}]}]}
        with patch.object(api, "post", AsyncMock(return_value=result)) as post:
            await api.response("Explain WAX")
            self.assertIn("English", post.await_args.kwargs["json"]["instructions"])
        ctx = context()
        await studio.run_tool(ctx, "pixel", "")
        self.assertIn("Working", ctx.send.await_args.args[0])
        self.assertIn("Attach a file", ctx.send.return_value.edit.await_args.kwargs["content"])
        self.assertEqual(PICTURES["mine_speed"][0], "rocket")

    async def test_extensions_and_signature(self):
        async with commands.Bot(command_prefix=".", intents=discord.Intents.none()) as bot:
            for ext in ("studio", "studio_games", "imagine", "meme"):
                await bot.load_extension("cogs." + ext)
            await unload_retired_commands(bot)
            self.assertEqual(len(TOOLS) + len(GAMES) + len(EXTRAS) + 1, 53)
            for name in {**TOOLS, **GAMES, **EXTRAS}:
                cmd = bot.get_command(name)
                self.assertIsNotNone(cmd, name)
                self.assertNotIn("ctx", cmd.clean_params)
                self.assertIsNone(bot.tree.get_command(name))
            self.assertIsNotNone(bot.tree.get_command("imagine"))
            with patch.object(bot.get_cog("Studio"), "run_tool", new_callable=AsyncMock) as run:
                ctx = context()
                await bot.get_command("ask")(ctx, arg="hello world")
                run.assert_awaited_once_with(ctx, "ask", "hello world")

    async def test_art_outputs(self):
        self.assertEqual(parse_art("[WIDE] [anime] cat"), ("cat, anime illustration", (1344, 768)))
        self.assertEqual(dimensions(fit_size(PNG, (768, 1024))), (768, 1024))
        for name, size in [("sticker", 320), ("emoji", 128)]:
            data = transform(PNG, name)
            self.assertEqual(dimensions(data), (size, size))
            self.assertLess(len(data), 256000)
            self.assertEqual(Image.open(io.BytesIO(data)).getpixel((0, 0))[3], 0)
        for name in ("wanted", "aura"):
            output = card(name, 12, "A very long user name" * 3, PNG)
            self.assertEqual(dimensions(output), (1024, 1536))
        self.assertEqual(dimensions(transform(PNG, "upscale")), tuple(x * 2 for x in dimensions(PNG)))
        with self.assertRaises(StudioError):
            transform(PNG, "pixel", "17")
        with self.assertRaises(StudioError):
            transform(b"invalid", "source")
        self.assertEqual(normalize("  CLOVER "), "clover")
        for key in PICTURES:
            self.assertEqual(dimensions(picture(key, 8).fp.read()), (320, 320))

    async def test_permissions(self):
        ctx = context()
        ctx.guild = True
        ctx.channel.permissions_for = lambda member: NS(view_channel=True, read_message_history=False)
        with self.assertRaises(StudioError):
            await conversation(ctx, "5")
        ctx.message.reference = NS(channel_id=16)
        with self.assertRaises(StudioError):
            await conversation(ctx, "")

    async def test_ask_isolation_and_quota(self):
        studio = Studio(None)
        ctx = context()
        histories = []
        async def fake(task, text, history):
            histories.append(len(history))
            return "response"
        with patch.object(studio, "write", fake), patch.dict(os.environ, STUDIO_USER_LIMIT="4"):
            await studio.process(ctx, "ask", "one")
            await studio.process(ctx, "ask", "two")
            await studio.process(ctx, "ask", "reset")
            await studio.process(ctx, "ask", "three")
            ctx.channel.id = 16
            await studio.process(ctx, "ask", "four")
            with self.assertRaises(StudioError):
                await studio.process(ctx, "ask", "five")
        self.assertEqual(histories, [0, 2, 0, 0])

    async def test_all_provider_routes_offline(self):
        studio = Studio(None)
        ctx = context()
        with (patch.dict(os.environ, REMOVE_BG_API_KEY="test", STUDIO_USER_LIMIT="100"),
              patch("cogs.studio.avatar", AsyncMock(return_value=PNG)),
              patch.object(studio, "write", AsyncMock(return_value="draft")),
              patch.object(api, "illustration", AsyncMock(return_value=PNG)),
              patch.object(api, "response", AsyncMock(return_value="answer")),
              patch.object(api, "speech", AsyncMock(return_value=b"audio")),
              patch.object(api, "cutout", AsyncMock(return_value=PNG)),
              patch.object(api, "transcribe", AsyncMock(return_value="transcript"))):
            for name in TOOLS.keys() - {"wanted", "aura"}:
                ctx.message.attachments = []
                if name in ("sticker", "removebg", "upscale", "restore", "recolor", "pixel", "remix", "ocr", "recognize"):
                    ctx.message.attachments = [NS(filename="test.png", size=len(PNG), read=AsyncMock(return_value=PNG))]
                elif name == "pdf":
                    ctx.message.attachments = [NS(filename="a.pdf", size=10, read=AsyncMock(return_value=b"%PDF-test"))]
                elif name == "transcribe":
                    ctx.message.attachments = [NS(filename="voice.ogg", size=10, read=AsyncMock(return_value=b"test"))]
                text, data = await studio.process(ctx, name, "8" if name == "pixel" else "sample")
                self.assertTrue(text or data, name)

    async def test_web_only_returns_cited_results(self):
        part = dict(type="output_text", text="answer", annotations=[])
        with patch.object(api, "post", AsyncMock(return_value={"output": [{"content": [part]}]})):
            with self.assertRaises(StudioError):
                await api.response("news", search=True)
            part["annotations"].append(dict(type="url_citation", url="https://example.org"))
            self.assertIn("Sources\n<https://example.org>", await api.response("news", search=True))

    async def test_story_and_bomb(self):
        ctx = context()
        studio = Studio(None)
        ctx.bot.get_cog = lambda name: studio
        games = StudioGames(ctx.bot)
        vote = NS(author=NS(id=25), content="a")
        ctx.bot.wait_for = AsyncMock(side_effect=[vote, TimeoutError()] * 3)
        with patch.object(studio, "write", AsyncMock(return_value="story")) as write:
            await games.story.callback(games, ctx)
            self.assertEqual(write.await_count, 4)
            self.assertIn("Decision: A", write.await_args.args[1])
        ctx.bot.wait_for = AsyncMock(side_effect=[NS(author=NS(id=25), content="+"), TimeoutError(), TimeoutError()])
        await games.bomb.callback(games, ctx)
        self.assertIn("Winner", ctx.send.await_args.args[0])
