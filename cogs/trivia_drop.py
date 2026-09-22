import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View
import asyncio
import logging
import html
import re
import random
import time
import aiohttp
from datetime import datetime, timezone, timedelta
from pymongo import UpdateOne
from tools.balance_helper import get_cached_price_async

log = logging.getLogger("trivia_drop")

# Open Trivia DB — free, keyless public trivia API.
# Docs: https://opentdb.com/api_config.php
OPENTDB_API_URL      = "https://opentdb.com/api.php"
OPENTDB_TOKEN_URL    = "https://opentdb.com/api_token.php"
OPENTDB_CATEGORY_URL = "https://opentdb.com/api_category.php"

# response_code meanings (from the docs above):
#   0 Success | 1 No Results | 2 Invalid Parameter | 3 Token Not Found
#   4 Token Empty (all questions for this token/filter seen — reset it) | 5 Rate Limited
_OPENTDB_RATE_LIMIT_SECONDS = 5  # keyless API: max 1 request per 5s per IP

ANSWER_LABELS = ["A", "B", "C", "D"]

_FALLBACK_QUESTIONS = [
    {"question": "What is the native token of the Nano protocol?", "options": ["NANO", "BAN", "XRP", "XLM"], "correct_index": 0},
    {"question": "Which consensus mechanism does Nano use?", "options": ["Proof of Work", "Proof of Stake", "Block Lattice / ORV", "Proof of Authority"], "correct_index": 2},
    {"question": "What does 'HODL' originate from?", "options": ["A trading strategy acronym", "A misspelling of 'hold'", "A crypto exchange name", "A Bitcoin whitepaper term"], "correct_index": 1},
    {"question": "Which blockchain uses 'gas' to price transactions?", "options": ["Bitcoin", "Nano", "Ethereum", "Stellar"], "correct_index": 2},
    {"question": "What is a 51% attack?", "options": ["A phishing scam", "Majority control of network hash/stake power", "A wallet exploit", "A tax on large trades"], "correct_index": 1},
]

# Cached OpenTDB session token — keeps it from ever repeating a question until
# every question in a category/difficulty has been served (per the docs).
_opentdb_token: str | None = None
_opentdb_category_cache: list = []
_opentdb_last_request_ts: float = 0.0


def parse_duration(duration_str):
    pattern = r'^\d+[smh]$'
    if not re.match(pattern, duration_str):
        raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 30s, 1m, 2m).")
    unit = duration_str[-1]
    value = int(duration_str[:-1])
    return value * {'s': 1, 'm': 60, 'h': 3600}[unit]


async def _opentdb_get_token(session: aiohttp.ClientSession) -> str | None:
    global _opentdb_token
    if _opentdb_token:
        return _opentdb_token
    try:
        async with session.get(OPENTDB_TOKEN_URL, params={"command": "request"}) as r:
            if r.status == 200:
                data = await r.json()
                if data.get("response_code") == 0:
                    _opentdb_token = data.get("token")
                    return _opentdb_token
    except Exception as e:
        log.warning(f"OpenTDB token request failed: {e}")
    return None


async def _opentdb_get_categories(session: aiohttp.ClientSession) -> list:
    global _opentdb_category_cache
    if _opentdb_category_cache:
        return _opentdb_category_cache
    try:
        async with session.get(OPENTDB_CATEGORY_URL) as r:
            if r.status == 200:
                data = await r.json()
                _opentdb_category_cache = data.get("trivia_categories", [])
    except Exception as e:
        log.warning(f"OpenTDB category list failed: {e}")
    return _opentdb_category_cache


async def _opentdb_match_category(session: aiohttp.ClientSession, topic: str) -> int | None:
    """Loosely matches a free-text topic (e.g. 'crypto', 'movies') to one of
    OpenTDB's fixed category names/ids. Returns None (any category) if there's
    no reasonable match — OpenTDB has no crypto-specific category, so crypto
    topics fall through to a random category rather than a wrong match."""
    if not topic:
        return None
    categories = await _opentdb_get_categories(session)
    topic_low = topic.lower()
    for cat in categories:
        name_low = cat["name"].lower()
        if topic_low in name_low or name_low.split(": ")[-1] in topic_low:
            return cat["id"]
    return None


async def generate_trivia_question(topic: str = "") -> dict:
    """Fetches one multiple-choice question from Open Trivia DB (opentdb.com),
    a free/keyless public trivia API. Falls back to a small built-in question
    bank on network failure or if OpenTDB returns no results, so /triviadrop
    never hard-fails on the fetch."""
    global _opentdb_last_request_ts
    try:
        # Keyless API is rate-limited to ~1 req/5s per IP — never hammer it.
        wait = _OPENTDB_RATE_LIMIT_SECONDS - (time.monotonic() - _opentdb_last_request_ts)
        if wait > 0:
            await asyncio.sleep(wait)

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            token = await _opentdb_get_token(session)
            category_id = await _opentdb_match_category(session, topic)

            params = {"amount": 1, "type": "multiple", "encode": "url3986"}
            if token:
                params["token"] = token
            if category_id:
                params["category"] = category_id

            _opentdb_last_request_ts = time.monotonic()
            async with session.get(OPENTDB_API_URL, params=params) as r:
                if r.status != 200:
                    log.warning(f"OpenTDB HTTP {r.status}")
                    return random.choice(_FALLBACK_QUESTIONS)
                data = await r.json()

            code = data.get("response_code")
            if code == 4:
                # This token has exhausted every question for that filter —
                # reset it and fall back this one time so the command doesn't stall.
                global _opentdb_token
                _opentdb_token = None
                log.info("OpenTDB token exhausted its question pool, resetting")
                return random.choice(_FALLBACK_QUESTIONS)
            if code != 0 or not data.get("results"):
                log.warning(f"OpenTDB response_code={code}, using fallback question")
                return random.choice(_FALLBACK_QUESTIONS)

            raw = data["results"][0]
            # encode=url3986 percent-encodes every field so JSON transport is
            # never broken by special characters (quotes, %, etc.) — decode
            # then unescape any leftover HTML entities from OpenTDB's source data.
            from urllib.parse import unquote
            def clean(s):
                return html.unescape(unquote(s))

            question = clean(raw["question"])
            correct = clean(raw["correct_answer"])
            options = [correct] + [clean(a) for a in raw["incorrect_answers"]]
            random.shuffle(options)
            correct_index = options.index(correct)

            return {"question": question, "options": options, "correct_index": correct_index}
    except Exception as e:
        log.warning(f"OpenTDB trivia generation failed, using fallback question: {e}")
        return random.choice(_FALLBACK_QUESTIONS)


class TriviaDropView(View):
    def __init__(self, cog, token_info, amount, duration, user_id, options):
        super().__init__(timeout=None)
        self.cog = cog
        self.token_info = token_info
        self.amount = amount
        self.duration = duration
        self.user_id = user_id
        self.answers = {}
        self.message = None

        for idx, option_text in enumerate(options):
            label = f"{ANSWER_LABELS[idx]}. {option_text}"[:80]
            btn = Button(label=label, style=discord.ButtonStyle.primary, custom_id=f"trivia_opt_{idx}")
            btn.callback = self._make_callback(idx)
            self.add_item(btn)

    def _make_callback(self, idx):
        async def callback(interaction: discord.Interaction):
            await self._on_answer(interaction, idx)
        return callback

    async def _on_answer(self, interaction: discord.Interaction, idx: int):
        user_id = str(interaction.user.id)

        if user_id == self.user_id:
            await interaction.response.send_message("❌ You can't answer your own trivia drop!", ephemeral=True)
            return

        if user_id in self.answers:
            await interaction.response.send_message("⚠️ You already locked in an answer!", ephemeral=True)
            return

        self.answers[user_id] = idx

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.cog.trivia_drops_collection.update_one(
                {"message_id": str(self.message.id)},
                {"$set": {f"answers.{user_id}": idx}}
            )
        )

        await interaction.response.send_message(
            f"✅ Locked in **{ANSWER_LABELS[idx]}**! Results reveal when the timer ends.",
            ephemeral=True
        )


class TriviaDrop(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.trivia_drops_collection = self.bot.trivia_drops_collection
        self.wallets_collection = self.bot.wallets_collection
        self.bot.loop.create_task(self.wait_for_ready())

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    async def wait_for_ready(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(2)
        await self.resume_trivia_drops()

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get('balances', {}).get(token, 0.0))

    def _fmt_amount(self, amount, token_info):
        precision = token_info.get('precision', 4)
        if amount == int(amount):
            return str(int(amount))
        return f"{amount:.{precision}f}".rstrip('0').rstrip('.')

    async def _refund_user(self, user_id, symbol, amount):
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.find_one_and_update(
                {'user_id': user_id}, {'$inc': {symbol: amount}}, return_document=True
            )
        )
        if not result:
            await loop.run_in_executor(
                None,
                lambda: self.wallets_collection.update_one(
                    {'user_id': user_id}, {'$inc': {symbol: amount}}, upsert=True
                )
            )
        log.info(f"Refunded {amount} {symbol} to user {user_id}")

    async def _notify_refund(self, user_id, symbol, amount, token_info, reason):
        try:
            user = await self.bot.fetch_user(int(user_id))
            amount_display = self._fmt_amount(amount, token_info)
            embed = discord.Embed(
                title="\U0001f4b8 Trivia Drop Refund",
                description=f"Your trivia drop was refunded: **{amount_display} {symbol}**\n**Reason:** {reason}",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_footer(text="DTEMPEST Trivia Drop System")
            await user.send(embed=embed)
        except discord.Forbidden:
            log.debug(f"Cannot DM user {user_id} about refund")
        except Exception as e:
            log.warning(f"Error notifying refund to {user_id}: {e}")

    async def resume_trivia_drops(self):
        loop = asyncio.get_event_loop()
        drops = await loop.run_in_executor(
            None,
            lambda: list(self.trivia_drops_collection.find({}))
        )
        if not drops:
            log.info("No trivia drops to resume")
            return

        log.info(f"Resuming {len(drops)} trivia drop(s)...")
        for drop in drops:
            try:
                await self._resume_single(drop)
            except Exception as e:
                log.error(f"Error resuming trivia drop {drop.get('message_id')}: {e}")

    async def _resume_single(self, drop):
        loop = asyncio.get_event_loop()

        message_id = drop['message_id']
        channel_id = drop['channel_id']
        start_time = datetime.fromisoformat(drop['start_time'].replace('Z', '+00:00'))
        duration = drop['duration']
        elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
        remaining = max(0, duration - elapsed)

        if remaining <= 0:
            await self._finish_trivia(drop)
            return

        channel = self.bot.get_channel(int(channel_id))
        if not channel:
            return

        try:
            message = await channel.fetch_message(int(message_id))
        except Exception:
            await self._finish_trivia(drop)
            return

        token_info = next((t for t in self.tokens if t['symbol'] == drop['token_symbol']), None)
        if not token_info:
            await self._refund_user(drop['user_id'], drop['token_symbol'], drop['amount'])
            await self._notify_refund(drop['user_id'], drop['token_symbol'], drop['amount'],
                                       {'symbol': drop['token_symbol'], 'precision': 4},
                                       "Token no longer supported")
            await loop.run_in_executor(
                None, lambda: self.trivia_drops_collection.delete_one({"message_id": message_id})
            )
            return

        view = TriviaDropView(self, token_info, drop['amount'], duration, drop['user_id'], drop['options'])
        view.answers = dict(drop.get('answers', {}))
        view.message = message
        self.bot.add_view(view, message_id=message.id)

        self.bot.loop.create_task(self._countdown(drop, view))

    async def _countdown(self, drop, view):
        start_time = datetime.fromisoformat(drop['start_time'].replace('Z', '+00:00'))
        duration = drop['duration']

        while True:
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            remaining = max(0, duration - elapsed)
            if remaining <= 0:
                break
            await asyncio.sleep(min(5, remaining))

        await self._finish_trivia(drop, view)

    async def _finish_trivia(self, drop, view=None):
        loop = asyncio.get_event_loop()

        message_id = drop['message_id']
        user_id = drop['user_id']
        amount = drop['amount']
        symbol = drop['token_symbol']
        correct_index = drop['correct_index']
        options = drop['options']

        drop_doc = await loop.run_in_executor(
            None, lambda: self.trivia_drops_collection.find_one({"message_id": message_id})
        )
        answers = drop_doc.get('answers', {}) if drop_doc else {}
        winners = [uid for uid, idx in answers.items() if idx == correct_index]

        token_info = next((t for t in self.tokens if t['symbol'] == symbol), None)
        correct_letter = ANSWER_LABELS[correct_index]
        correct_text = options[correct_index]

        # Token stopped being supported mid-flight — refund and bail.
        if not token_info:
            await self._refund_user(user_id, symbol, amount)
            await self._notify_refund(user_id, symbol, amount, {'symbol': symbol, 'precision': 4}, "Token no longer supported")
            if view and view.message:
                embed = discord.Embed(
                    description=f"\U0001f622 **Trivia drop cancelled** — Token {symbol} is no longer supported. Your tokens have been refunded.",
                    color=discord.Color.red()
                )
                try:
                    await view.message.edit(embed=embed, view=None)
                except Exception:
                    pass
            await loop.run_in_executor(None, lambda: self.trivia_drops_collection.delete_one({"message_id": message_id}))
            log.info(f"Trivia drop {message_id} cancelled: token {symbol} no longer supported, refunded to {user_id}")
            return

        # Nobody got it right — full refund, same as an unclaimed airdrop.
        if not winners:
            await self._refund_user(user_id, symbol, amount)
            await self._notify_refund(user_id, symbol, amount, token_info, "No one answered correctly")
            if view and view.message:
                embed = discord.Embed(
                    title="\U0001f9e0 Trivia Drop Ended",
                    description=(
                        f"**Q:** {drop['question']}\n"
                        f"**Correct answer:** {correct_letter}. {correct_text}\n\n"
                        f"\U0001f622 Nobody got it right — refunded to <@{user_id}>."
                    ),
                    color=discord.Color.orange()
                )
                try:
                    await view.message.edit(embed=embed, view=None)
                except Exception:
                    pass
            await loop.run_in_executor(None, lambda: self.trivia_drops_collection.delete_one({"message_id": message_id}))
            log.info(f"Trivia drop {message_id} ended: no correct answers, refunded {amount} {symbol} to {user_id}")
            return

        amount_per_winner = round(amount / len(winners), token_info.get('precision', 4))
        bulk_ops = [
            UpdateOne({'user_id': uid}, {'$inc': {symbol: amount_per_winner}}, upsert=True)
            for uid in winners
        ]
        await loop.run_in_executor(None, lambda: self.wallets_collection.bulk_write(bulk_ops, ordered=False))

        mentions = []
        for uid in winners[:15]:
            try:
                u = await self.bot.fetch_user(int(uid))
                mentions.append(u.mention)
            except Exception:
                mentions.append(f"<@{uid}>")
        mentions_text = " ".join(mentions)
        if len(winners) > 15:
            mentions_text += f" _...and **{len(winners) - 15}** more_"

        emoji = token_info.get('emoji', '\U0001f9e0')
        total_str = f"{emoji} {self._fmt_amount(amount, token_info)} {symbol}"
        per_user_str = f"{emoji} {self._fmt_amount(amount_per_winner, token_info)} {symbol}"

        value_str = per_user_value_str = ""
        try:
            price = await get_cached_price_async(token_info)
            if price:
                value_str = f"(≈${round(amount * price, 6):.6f})"
                per_user_value_str = f"(≈${round(amount_per_winner * price, 6):.6f})"
        except Exception:
            pass

        if view and view.message:
            embed = discord.Embed(
                title="\U0001f9e0 Trivia Drop Ended",
                description=(
                    f"**Q:** {drop['question']}\n"
                    f"**Correct answer:** {correct_letter}. {correct_text}\n\n"
                    f"<@{user_id}>'s trivia drop of **{total_str}** {value_str} was split between:\n"
                    f"{mentions_text}\n\n"
                    f"Each won **{per_user_str}** {per_user_value_str}"
                ),
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_footer(text=f"{len(answers)} answered • {len(winners)} correct")
            try:
                await view.message.edit(embed=embed, view=None)
            except Exception:
                pass

        await loop.run_in_executor(None, lambda: self.trivia_drops_collection.delete_one({"message_id": message_id}))
        log.info(f"Trivia drop {message_id} finished: {len(winners)}/{len(answers)} correct")

    @commands.hybrid_command(name="triviadrop", description="Start a trivia drop — correct answers split the pool")
    @app_commands.describe(
        amount="Token amount to give away",
        token="Token symbol",
        duration="How long users have to answer (e.g., 30s, 1m, 2m)",
        topic="Optional category (e.g. Geography, Sports, Film) — random category if omitted or no match"
    )
    async def triviadrop(self, ctx: commands.Context, amount: float, token: str, duration: str = "45s", topic: str = ""):
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)

        loop = asyncio.get_event_loop()

        if amount <= 0:
            await ctx.send("❌ Amount must be positive.", ephemeral=True)
            return

        try:
            duration_seconds = parse_duration(duration)
        except ValueError as e:
            await ctx.send(f"❌ {e}", ephemeral=True)
            return
        duration_seconds = max(10, min(duration_seconds, 600))

        token = token.upper()
        token_info = next((t for t in self.tokens if t['symbol'] == token), None)
        if not token_info:
            await ctx.send(f"❌ Token not found. Available: {', '.join([t['symbol'] for t in self.tokens])}", ephemeral=True)
            return

        user_id = str(ctx.author.id)

        # Atomic deduction — only succeeds if balance >= amount, same
        # race-condition-safe pattern as /airdrop.
        deduct_result = await loop.run_in_executor(
            None,
            lambda: self.wallets_collection.find_one_and_update(
                {'user_id': user_id, token: {'$gte': amount}},
                {'$inc': {token: -amount}},
                return_document=True
            )
        )
        if not deduct_result:
            sender_wallet = await loop.run_in_executor(None, lambda: self.wallets_collection.find_one({'user_id': user_id}))
            sender_balance = self._get_balance(sender_wallet, token)
            await ctx.send(f"❌ **Insufficient Balance**: You have {self._fmt_amount(sender_balance, token_info)} {token}", ephemeral=True)
            return

        trivia = await generate_trivia_question(topic)

        price = await get_cached_price_async(token_info)
        total_value = round(amount * price, 6) if price else None
        value_str = f"(≈${total_value:.6f})" if total_value else ""

        end_time = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)
        emoji = token_info.get('emoji', '\U0001f9e0')
        amount_str = f"{emoji} {self._fmt_amount(amount, token_info)} {token}"

        options_text = "\n".join(f"**{ANSWER_LABELS[i]}.** {opt}" for i, opt in enumerate(trivia['options']))

        embed = discord.Embed(
            title="\U0001f9e0 Trivia Drop!",
            description=(
                f"<@{ctx.author.id}> started a trivia drop of **{amount_str}** {value_str}\n\n"
                f"**{trivia['question']}**\n\n{options_text}"
            ),
            color=0x9B59B6
        )
        embed.set_footer(text=f"Answer correctly to win a share • Ends today at {end_time.strftime('%H:%M')}")

        message = await ctx.send(embed=embed)

        view = TriviaDropView(self, token_info, amount, duration_seconds, user_id, trivia['options'])
        view.message = message
        await message.edit(view=view)
        self.bot.add_view(view, message_id=message.id)

        trivia_data = {
            "message_id": str(message.id),
            "channel_id": str(ctx.channel.id),
            "token_symbol": token,
            "amount": amount,
            "duration": duration_seconds,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "question": trivia['question'],
            "options": trivia['options'],
            "correct_index": trivia['correct_index'],
            "answers": {},
            "user_id": user_id
        }
        await loop.run_in_executor(None, lambda: self.trivia_drops_collection.insert_one(trivia_data))

        self.bot.loop.create_task(self._countdown(trivia_data, view))

        log.info(f"Trivia drop started by {user_id}: {amount} {token} for {duration_seconds}s")


async def setup(bot):
    await bot.add_cog(TriviaDrop(bot))
