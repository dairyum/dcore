"""Short channel games with deadlines, no stakes and no persistent player data."""
import asyncio
import io
import random
import time
import unicodedata

import discord
from discord.ext import commands
from PIL import Image

from tools.ratelimit import owner_cooldown
from tools.studio_media import ROOT, StudioError, encode

PICTURES = {
    "mining": ("pickaxe", "pick axe"),
    "mine_speed": ("rocket", "spaceship"),
    "home": ("home", "house"),
    "search": ("magnifying glass", "magnifier"),
    "ai": ("chip", "processor"),
    "tickets": ("ticket", "stub"),
    "mine_luck": ("clover", "shamrock"),
    "mine_efficiency": ("lightning", "bolt"),
    "support": ("shield", "shield icon"),
    "mine_xp": ("chart", "graph"),
    "rain": ("cloud", "storm"),
    "tokens": ("coin", "token"),
}


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.lower().strip())
                   if not unicodedata.combining(c))


def picture(key, resolution):
    with Image.open(ROOT / f"assets/help/emojis/dcore_{key}.png") as im:
        im = im.convert("RGBA")
        im.thumbnail((resolution, resolution))
        return discord.File(io.BytesIO(encode(im.resize((320, 320), Image.Resampling.NEAREST))),
                            filename="guess.png")


async def listen(ctx, seconds, match, collect=False):
    end = time.monotonic() + seconds

    def check(m):
        return m.channel.id == ctx.channel.id and not m.author.bot and match(m)

    while time.monotonic() < end:
        try:
            msg = await ctx.bot.wait_for("message", check=check, timeout=end - time.monotonic())
        except asyncio.TimeoutError:
            return
        yield msg
        if not collect:
            return


class StudioGames(commands.Cog):
    def __init__(self, bot):
        self.rooms = set()

    async def cog_before_invoke(self, ctx):
        if ctx.channel.id in self.rooms:
            await ctx.send("A game is already running in this channel.")
            raise commands.CheckFailure("Game active")
        self.rooms.add(ctx.channel.id)

    async def cog_after_invoke(self, ctx):
        self.rooms.discard(ctx.channel.id)

    @commands.command(name="bomb")
    @commands.guild_only()
    @owner_cooldown(1, 30, commands.BucketType.user)
    async def bomb(self, ctx):
        players = [ctx.author.id]
        await ctx.send("**Bomb** · Type `+` within 15 seconds to join. Up to 8 players. Solve the sum before the bomb goes off!")
        async for msg in listen(ctx, 15, lambda m: m.content.strip() == "+", True):
            if msg.author.id not in players:
                players.append(msg.author.id)
            if len(players) == 8:
                break
        if len(players) < 2:
            return await ctx.send("At least two players are needed to pass the bomb.")
        random.shuffle(players)
        for turn in range(24):
            player = players.pop(0)
            a, b = random.randint(3, 30), random.randint(2, 10)
            seconds = max(4, 10 - turn // 3)
            await ctx.send(f"**Bomb** · <@{player}> · {a} + {b} = ? · {seconds} s")
            async for _ in listen(ctx, seconds, lambda m: m.author.id == player and m.content.strip() == str(a + b)):
                players.append(player)
            if player not in players:
                await ctx.send(f"Boom! <@{player}> is out. The answer was **{a + b}**.")
                if len(players) == 1:
                    return await ctx.send(f"**Winner** · <@{players[0]}>")
        await ctx.send("Bomb defused! Survivors · " + ", ".join(f"<@{p}>" for p in players))

    @commands.command(name="pixelguess")
    @commands.guild_only()
    @owner_cooldown(1, 15, commands.BucketType.user)
    async def pixelguess(self, ctx):
        key = random.choice(list(PICTURES))
        answers = PICTURES[key]
        for i, size in enumerate((5, 9, 16, 32, 96), start=1):
            file = await asyncio.to_thread(picture, key, size)
            title = f"**Pixelguess** · What do you see? · Clue {i}/5 · Type your guess"
            if i == 1:
                panel = await ctx.send(title, file=file)
            else:
                await panel.edit(content=title, attachments=[file])
            async for msg in listen(ctx, 6, lambda m: normalize(m.content) in answers):
                return await ctx.send(f"Correct, {msg.author.mention}! **{answers[0]}** · {6-i} {'point' if i == 5 else 'points'}",
                                      file=await asyncio.to_thread(picture, key, 128))
        await ctx.send(f"Time's up! The answer was **{answers[0]}**.")

    @commands.command(name="story")
    @commands.guild_only()
    @owner_cooldown(1, 90, commands.BucketType.user)
    async def story(self, ctx, *, theme: str = "An expedition to a lost moon"):
        studio = ctx.bot.get_cog("Studio")
        if not studio:
            return await ctx.send("Studio is unavailable.")
        log = theme[:500]
        for turn in range(4):
            instruction = ("Finish the story with the consequences of all choices. No new choices." if turn == 3
                           else "Continue the adventure with consequences. End with two distinct choices labeled A and B.")
            try:
                studio.reserve(ctx.author.id)
                async with ctx.typing():
                    scene = await studio.write("Narrate a group adventure in under 120 words. " + instruction, log)
            except StudioError as exc:
                return await ctx.send(str(exc))
            except Exception:
                return await ctx.send("The narrator lost connection. The game has ended.")
            await ctx.send(f"**{'Finale' if turn == 3 else f'Chapter {turn+1}'}**\n{scene[:1800]}",
                           allowed_mentions=discord.AllowedMentions.none())
            if turn == 3:
                return
            await ctx.send("Vote **A** or **B** within 20 seconds. Your last vote counts. Ties are broken at random.")
            votes = {}
            async for msg in listen(ctx, 20, lambda m: normalize(m.content) in ("a", "b"), True):
                votes[msg.author.id] = normalize(msg.content)
            if not votes:
                return await ctx.send("No votes came in. The adventure has ended.")
            a = list(votes.values()).count("a")
            b = len(votes) - a
            choice = random.choice("AB") if a == b else ("A" if a > b else "B")
            await ctx.send(f"A · {a}   /   B · {b}   →   **{choice}**")
            log += f"\n{scene[:1800]}\nDecision: {choice}"


async def setup(bot):
    await bot.add_cog(StudioGames(bot))
