import discord
from discord.ext import commands, tasks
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
from pymongo.errors import AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError
from tools.balance_helper import get_cached_price_async
from typing import Literal
from decimal import Decimal
import math
from tools.nft_actions import NFTActionError, confirm
from tools.trivia_sessions import TriviaSessions, TriviaAnswer
from tools.ratelimit import owner_cooldown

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
_question_lock = asyncio.Lock()


async def generate_trivia_set(topic, difficulty, rounds):
    """Fetch the complete requested set before charging. Never silently change its category."""
    global _opentdb_last_request_ts, _opentdb_token
    async with _question_lock:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                token = await _opentdb_get_token(session)
                category = await _opentdb_match_category(session, topic)
                if topic and category is None:
                    raise NFTActionError('No matching Open Trivia DB category. Use a name such as Geography, Sports or Film, or leave topic empty.')
                wait = _OPENTDB_RATE_LIMIT_SECONDS - (time.monotonic() - _opentdb_last_request_ts)
                if wait > 0:
                    await asyncio.sleep(wait)
                params = {'amount': rounds, 'type': 'multiple', 'encode': 'url3986'}
                if token:
                    params['token'] = token
                if category:
                    params['category'] = category
                if difficulty != 'any':
                    params['difficulty'] = difficulty
                _opentdb_last_request_ts = time.monotonic()
                async with session.get(OPENTDB_API_URL, params=params) as response:
                    response.raise_for_status()
                    data = await response.json()
                if data.get('response_code') in (3, 4):
                    _opentdb_token = None
                if data.get('response_code') != 0 or len(data.get('results') or []) != rounds:
                    raise NFTActionError('The requested question set is unavailable. Try fewer rounds or another category. No tokens were charged.')
                from urllib.parse import unquote
                clean = lambda text: html.unescape(unquote(text))
                result, seen = [], set()
                for raw in data['results']:
                    question, correct = clean(raw['question']), clean(raw['correct_answer'])
                    options = [correct] + [clean(value) for value in raw['incorrect_answers']]
                    if (len(options) != 4 or len(set(options)) != 4 or question.casefold() in seen
                            or len(question) > 1000 or any(len(option) > 500 for option in options)):
                        raise NFTActionError('The question set contains repeated or incomplete questions. No tokens were charged.')
                    if difficulty != 'any' and raw.get('difficulty') != difficulty:
                        raise NFTActionError('The API returned a different difficulty. No tokens were charged.')
                    seen.add(question.casefold())
                    random.SystemRandom().shuffle(options)
                    result.append({'question': question, 'options': options, 'correct_index': options.index(correct),
                        'category': clean(raw['category']), 'difficulty': raw['difficulty'], 'source': 'Open Trivia DB · CC BY-SA 4.0'})
                return result
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as exc:
            raise NFTActionError('The trivia question service is unavailable. No tokens were charged; try again later.') from exc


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
        self.sessions = TriviaSessions(bot)
        self.bot.loop.create_task(self.wait_for_ready())

    async def cog_load(self):
        await asyncio.to_thread(self.sessions.rows.create_index, [('state', 1), ('announced', 1), ('next_check', 1)])
        self.bot.add_dynamic_items(TriviaAnswer)
        self.session_tick.add_exception_type(AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError)
        self.session_tick.start()

    async def cog_unload(self):
        self.session_tick.cancel()
        self.bot.remove_dynamic_items(TriviaAnswer)

    @tasks.loop(seconds=3)
    async def session_tick(self):
        if self.bot.is_ready():
            await self.sessions.tick()

    @session_tick.before_loop
    async def before_session_tick(self):
        await self.bot.wait_until_ready()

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

    @commands.hybrid_command(name="triviadrop", description="Run a trivia tournament with a fixed total budget")
    @owner_cooldown(1, 30, commands.BucketType.user)
    @app_commands.describe(amount="Total tournament budget, charged once", token="Token symbol",
        duration="Answer time per round, e.g. 30s or 1m", topic="Open Trivia DB category, e.g. Geography or Film",
        difficulty="Question difficulty", rounds="Number of rounds: 1–10", budget_id="Optional NOVO event budget from /budget list")
    async def triviadrop(self, ctx: commands.Context, amount: float, token: str, duration: str = "45s", topic: str = "",
                         difficulty: Literal['any', 'easy', 'medium', 'hard'] = 'any', rounds: int = 1, budget_id: str = None):
        await ctx.defer(ephemeral=True)
        token = token.upper()
        token_info = next((item for item in self.tokens if item['symbol'] == token), None)
        if not token_info or not re.fullmatch(r'[A-Z0-9]{1,12}', token):
            await ctx.send('Choose a supported token.', ephemeral=True)
            return
        precision = int(token_info.get('precision', 8))
        if (not math.isfinite(amount) or not 0 < amount <= 1_000_000 or not 1 <= rounds <= 10
                or Decimal(str(amount)) != Decimal(str(amount)).quantize(Decimal(1).scaleb(-precision))):
            await ctx.send('Use a positive budget up to 1,000,000 within token precision, and 1–10 rounds.', ephemeral=True)
            return
        try:
            duration_seconds = parse_duration(duration)
            if not 10 <= duration_seconds <= 600:
                raise ValueError('Each round must allow 10–600 seconds to answer.')
            if budget_id:
                from tools.community_budget import REFERENCE, organizer_access, prize_amount
                if not ctx.guild or token != 'NOVO' or not REFERENCE.fullmatch(budget_id):
                    raise NFTActionError('Choose NOVO and a valid budget ID from /budget list in this server.')
                prize_amount(self.bot, amount)
                budget = await asyncio.to_thread(self.bot.db['event_budgets'].find_one,
                    {'_id': budget_id, 'guild_id': str(ctx.guild.id), 'status': 'open'})
                if not budget or not organizer_access(budget, ctx.author) or budget['available'].to_decimal() < Decimal(str(amount)):
                    raise NFTActionError('The selected budget is unavailable or has insufficient NOVO.')
            else:
                wallet = await asyncio.to_thread(self.wallets_collection.find_one, {'user_id': str(ctx.author.id)})
                if self._get_balance(wallet, token) < amount:
                    raise NFTActionError('Insufficient balance for this tournament budget.')
            questions = await generate_trivia_set(topic, difficulty, rounds)
        except (NFTActionError, ValueError) as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        card = discord.Embed(title='Review trivia tournament', color=0x5865F2,
            description=f"Total budget: **{amount:g} {token}** reserved from "
                        f"{f'event budget `{budget_id}`' if budget_id else 'your wallet'}.\n"
                        f"Rounds: **{rounds}** · **{duration_seconds} seconds** each.\n"
                        f"Category: **{topic or 'Mixed categories'}** · Difficulty: **{difficulty}**.\n\n"
                        'Each correct answer earns one point. The final budget is shared proportionally to points, '
                        'within token precision. The organizer cannot play. With no correct answers or if the tournament cannot continue, the budget is returned.')
        if not await confirm(ctx, card):
            return
        try:
            session = await self.sessions.create(ctx, token_info, amount, duration_seconds, questions, budget_id=budget_id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Tournament funded. Receipt: `{session['_id']}`. Round 1 will appear in this channel shortly.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(TriviaDrop(bot))
