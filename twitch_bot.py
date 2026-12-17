from tools.ratelimit import is_cooldown_exempt
# twitch_bot.py - DTEMPEST Mirror Bot for Twitch Chat
#
# Same idea as tg.py ("the lite version of DTEMPEST"): same MongoDB, same
# tokens, same real vault-backed mining, same airdrops collection — but
# adapted to how Twitch chat actually works, which is very different from
# Telegram/Discord:
#   - Plain IRC, no message editing, no inline buttons — every response is a
#     new chat line, and "clicking" an answer means typing a command.
#   - Chat is public and rate-limited (see tools/twitch_engine.py) — replies
#     are kept short and only one airdrop can be active per channel so a bare
#     "!join" is unambiguous instead of needing a message-specific button.
#   - No whispers (Twitch retired the IRC whisper commands) — nothing
#     sensitive is exposed here; deposits/withdrawals stay on Discord/the web,
#     where the real per-chain address flow already exists. Twitch mirrors the
#     read side (balance) and the earn/play side (mine, airdrop) and links to
#     an existing account exactly like tg.py's /link.
import asyncio
import logging
import os
import random
import re
import time
import uuid
from datetime import datetime, timezone

import certifi
from dotenv import load_dotenv

load_dotenv()

from pymongo import MongoClient, UpdateOne

from tools.twitch_engine import TwitchEngine
from tools.service_health import start_heartbeat
from price import get_token_price
from tools.social.wallet import transfer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (TwitchBot) %(message)s"
)
log = logging.getLogger("twitch_bot")

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "tempest")
TWITCH_BOT_USERNAME = os.getenv("TWITCH_BOT_USERNAME", "")
TWITCH_OAUTH_TOKEN = os.getenv("TWITCH_OAUTH_TOKEN", "")  # "oauth:xxxxx", from a chat:read+chat:edit token
TWITCH_CHANNELS = [c.strip() for c in os.getenv("TWITCH_CHANNELS", "").split(",") if c.strip()]
TWITCH_RATE_LIMIT = int(os.getenv("TWITCH_RATE_LIMIT", "20"))  # 20/30s default (non-mod bot); use 100 if the bot is modded everywhere it joins

TOKENS_CACHE_TTL = 60  # seconds
COMMAND_COOLDOWN = 3.0  # seconds, per user per command — keeps chat spam (and Twitch's own auto rate-limit) in check

ANSWER_LABELS = ["A", "B", "C", "D"]

# Same problem tg.py had with Discord's custom-emoji tag format
# (<:name:id>/<a:name:id>) — meaningless outside Discord and just noise in
# Twitch chat, so swap it for a plain fallback.
DISCORD_EMOJI_RE = re.compile(r"^<a?:\w+:\d+>$")


def safe_emoji(raw, fallback: str = "") -> str:
    if not raw or DISCORD_EMOJI_RE.match(str(raw).strip()):
        return fallback
    return raw


def parse_duration(duration_str: str) -> int:
    """Xs / Xm / Xh -> seconds, same format cogs/airdrop.py uses."""
    m = re.match(r"^(\d+)([smh])$", duration_str.strip())
    if not m:
        raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 30s, 1m, 2h).")
    value, unit = int(m.group(1)), m.group(2)
    return value * {"s": 1, "m": 60, "h": 3600}[unit]


class TwitchBotService:
    platform = 'twitch'
    def __init__(self):
        self.engine = TwitchEngine(TWITCH_BOT_USERNAME, TWITCH_OAUTH_TOKEN, rate_limit=TWITCH_RATE_LIMIT)
        try:
            self.client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
        except Exception:
            self.client = MongoClient(MONGO_URI)

        self.db = self.client[MONGO_DB_NAME]
        self.wallets = self.db["wallets"]
        self.link_codes = self.db["link_codes"]
        self.airdrops = self.db["airdrops"]
        self.is_running = False
        self._tokens_cache = {"data": [], "ts": 0.0}
        self._last_command_at = {}  # (channel, user_id, command) -> monotonic timestamp

    # ------------------------------------------------------------------
    # Shared token/wallet helpers (mirrors tg.py so all 3 surfaces agree)
    # ------------------------------------------------------------------
    def get_tokens(self) -> list[dict]:
        now = time.time()
        if self._tokens_cache["data"] and (now - self._tokens_cache["ts"]) < TOKENS_CACHE_TTL:
            return self._tokens_cache["data"]
        try:
            tokens = list(self.db["tokens"].find({}, {"_id": 0}))
        except Exception as e:
            log.error(f"Error fetching tokens from MongoDB: {e}")
            return self._tokens_cache["data"]
        self._tokens_cache = {"data": tokens, "ts": now}
        return tokens

    def _get_token_info(self, symbol):
        symbol = (symbol or "").upper()
        return next((t for t in self.get_tokens() if t["symbol"] == symbol), None)

    def get_user_wallet(self, tw_id: str, username: str = "") -> dict:
        """Gets or creates the Twitch user's wallet, preferring a Discord-linked account."""
        tw_id_str = str(tw_id)

        doc = self.wallets.find_one({"twitch_id": tw_id_str, "user_id": {"$exists": True}})
        if not doc:
            doc = self.wallets.find_one({"twitch_id": tw_id_str})
        if doc:
            return doc

        new_wallet = {
            "twitch_id": tw_id_str,
            "twitch_username": username or "",
            "user_id": f"tw_{tw_id_str}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "last_mine": 0,
        }
        for token in self.get_tokens():
            new_wallet[token["symbol"]] = 0.0
        self.wallets.insert_one(new_wallet)
        log.info(f"New Twitch user registered: TW ID {tw_id_str} (@{username})")
        return new_wallet

    def link_account(self, tw_id: str, code: str, username: str = "") -> tuple[bool, str]:
        code = code.strip().upper().replace(" ", "")

        record = self.link_codes.find_one({"code": code, "used": False})
        if not record:
            record = self.link_codes.find_one({"code": {"$regex": f"^{re.escape(code)}$", "$options": "i"}, "used": False})
            if not record:
                return False, "Invalid or expired code. Generate a new one on Discord with /link_twitch."

        discord_user_id = str(record.get("discord_user_id"))
        tw_id_str = str(tw_id)

        temp_wallet = self.wallets.find_one({"twitch_id": tw_id_str, "user_id": f"tw_{tw_id_str}"})
        merge_inc = {}
        if temp_wallet:
            for token in self.get_tokens():
                sym = token["symbol"]
                val = float(temp_wallet.get(sym, 0.0))
                if val > 0:
                    merge_inc[sym] = val
            self.wallets.delete_one({"_id": temp_wallet["_id"]})

        update_doc = {"$set": {"twitch_id": tw_id_str, "twitch_username": username or ""}}
        if merge_inc:
            update_doc["$inc"] = merge_inc

        res = self.wallets.update_one({"user_id": discord_user_id}, update_doc)

        if res.matched_count > 0 or res.modified_count > 0:
            self.link_codes.update_one(
                {"_id": record["_id"]},
                {"$set": {"used": True, "redeemed_at": datetime.now(timezone.utc), "redeemed_by_twitch": tw_id_str}}
            )
            return True, f"Linked! @{username or tw_id_str} <-> Discord ID {discord_user_id}. Balances, mining & inventory are now synced."

        return False, "Couldn't find the associated Discord wallet. Use /link_twitch on Discord again."

    # ------------------------------------------------------------------
    # Per-user, per-command cooldown — keeps chat spam and Twitch's own
    # global rate limit from being triggered by rapid-fire command use.
    # ------------------------------------------------------------------
    def _on_cooldown(self, channel: str, user_id: str, command: str) -> float:
        linked = self.wallets.find_one({'twitch_id': str(user_id)}, {'user_id': 1})
        if linked and is_cooldown_exempt(linked.get('user_id')):
            return 0.0
        key = (channel, user_id, command)
        now = time.monotonic()
        last = self._last_command_at.get(key, 0.0)
        remaining = COMMAND_COOLDOWN - (now - last)
        if remaining > 0:
            return remaining
        self._last_command_at[key] = now
        return 0.0

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    async def handle_balance(self, channel: str, ev: dict):
        wallet = self.get_user_wallet(ev["user_id"], ev["username"])
        tokens = self.get_tokens()

        parts = []
        total_usd = 0.0
        for token in tokens:
            sym = token["symbol"]
            bal = float(wallet.get(sym, 0.0) or 0.0)
            if bal <= 0:
                continue
            price = await get_token_price(token) or 0.0
            total_usd += bal * price
            prec = min(token.get("precision", 4), 4)
            parts.append(f"{sym} {bal:.{prec}f}")

        if not parts:
            await self.engine.send_message(channel, f"@{ev['display_name'] or ev['username']} your DTEMPEST balance is empty. Type !mine to start earning.")
            return

        summary = " | ".join(parts[:6])
        if len(parts) > 6:
            summary += f" (+{len(parts) - 6} more)"

        await self.engine.send_message(
            channel,
            f"@{ev['display_name'] or ev['username']} balance: {summary} (~${total_usd:,.2f} USD). Full breakdown + deposits on Discord/Telegram."
        )

    async def handle_mine(self, channel: str, ev: dict):
        """Same real vault-backed reward mechanic as Discord's /mine and tg.py's
        /mine: pulls from the bot's own wallet, only is_reward_eligible tokens,
        atomic deduction, same speed-upgrade cooldown formula."""
        wallet = self.get_user_wallet(ev["user_id"], ev["username"])
        uid = wallet.get("user_id") or f"tw_{ev['user_id']}"
        name = ev["display_name"] or ev["username"]

        now = time.time()
        last_mine = wallet.get("last_mine", 0)

        mining_doc = self.db["mining"].find_one({"user_id": uid})
        speed_level = (mining_doc or {}).get("upgrades", {}).get("speed", 0)
        cooldown = max(2100, 3600 - (speed_level * 300))

        if now - last_mine < cooldown and not is_cooldown_exempt(uid):
            rem = int(cooldown - (now - last_mine))
            mins, secs = divmod(rem, 60)
            await self.engine.send_message(channel, f"@{name} pickaxe overheated — wait {mins}m {secs}s before mining again.")
            return

        bot_wallet = self.wallets.find_one({"user_id": "bot"})

        def get_val(doc, key):
            if not doc:
                return 0.0
            return doc.get(key, doc.get("balances", {}).get(key, 0.0))

        available = [t for t in self.get_tokens() if t.get("is_reward_eligible") and get_val(bot_wallet, t["symbol"]) > 0]
        if not available:
            await self.engine.send_message(channel, "Liquidity pool is dry right now — try again later.")
            return

        reward_token = random.choice(available)
        symbol = reward_token["symbol"]
        precision = reward_token.get("precision", 6)
        reward_amount = round(random.uniform(0.001, 0.01), precision) if symbol.upper() == "WAX" else round(random.uniform(0.01, 0.05), precision)

        bot_wallet_after = self.wallets.find_one_and_update(
            {"user_id": "bot", symbol: {"$gte": reward_amount}},
            {"$inc": {symbol: -reward_amount}},
        )
        if not bot_wallet_after:
            await self.engine.send_message(channel, f"Liquidity for {symbol} just ran dry — try again in a moment.")
            return

        self.wallets.update_one({"_id": wallet["_id"]}, {"$inc": {symbol: reward_amount}, "$set": {"last_mine": now}})

        cd_mins = cooldown // 60
        availability = 'Ready to mine again — owner access.' if is_cooldown_exempt(uid) else f'Come back in {cd_mins}m.'
        await self.engine.send_message(channel, f"@{name} ⛏️ mined +{reward_amount} {symbol}! {availability}")

    async def handle_link(self, channel: str, ev: dict, args: list[str]):
        name = ev["display_name"] or ev["username"]
        if not args:
            await self.engine.send_message(channel, f"@{name} usage: !link <code> — get a code on Discord with /twitch")
            return
        ok, msg = self.link_account(ev["user_id"], args[0], ev["username"])
        await self.engine.send_message(channel, f"@{name} {msg}")

    # ------------------------------------------------------------------
    # Airdrops — same mechanics as cogs/airdrop.py: open to anyone, no
    # winners count (pot splits evenly among everyone who joins), organizer
    # can't join their own, refunded in full if nobody joins or the token
    # stops being supported. Persisted in the SAME `airdrops` collection
    # Discord/tg.py use (tagged platform="twitch"), so it survives a restart.
    #
    # Twitch-specific adaptation: there's no message to attach a "Join"
    # button to and no way to edit a chat line, so participation is the
    # plain command "!join" — and to keep that unambiguous, only ONE airdrop
    # can be active per channel at a time.
    # ------------------------------------------------------------------
    def _fmt_amount(self, amount, token_info):
        precision = token_info.get("precision", 4) if token_info else 4
        if amount == int(amount):
            return str(int(amount))
        return f"{amount:.{precision}f}".rstrip("0").rstrip(".")

    async def _refund_organizer(self, user_id, symbol, amount):
        result = self.wallets.find_one_and_update({"user_id": user_id}, {"$inc": {symbol: amount}})
        if not result:
            self.wallets.update_one({"user_id": user_id}, {"$inc": {symbol: amount}}, upsert=True)
        log.info(f"Refunded {amount} {symbol} to {user_id}")

    async def handle_airdrop_start(self, channel: str, ev: dict, args: list[str]):
        name = ev["display_name"] or ev["username"]

        if self.airdrops.find_one({"platform": self.platform, "channel_id": channel}):
            await self.engine.send_message(channel, f"@{name} there's already an active airdrop in this channel — wait for it to finish.")
            return

        if len(args) < 3:
            await self.engine.send_message(channel, f"@{name} usage: !airdrop <amount> <token> <duration> (e.g. !airdrop 50 DTEM 1m)")
            return

        try:
            amount = float(args[0])
        except ValueError:
            await self.engine.send_message(channel, f"@{name} amount must be a number.")
            return
        token = args[1].upper()
        try:
            duration_seconds = parse_duration(args[2])
        except ValueError as e:
            await self.engine.send_message(channel, f"@{name} {e}")
            return
        duration_seconds = max(15, min(duration_seconds, 600))

        if amount <= 0:
            await self.engine.send_message(channel, f"@{name} amount must be positive.")
            return

        token_info = self._get_token_info(token)
        if not token_info:
            available = ", ".join(t["symbol"] for t in self.get_tokens())
            await self.engine.send_message(channel, f"@{name} token not found. Available: {available}")
            return

        wallet = self.get_user_wallet(ev["user_id"], ev["username"])
        uid = wallet.get("user_id") or f"tw_{ev['user_id']}"

        deducted = self.wallets.find_one_and_update(
            {"user_id": uid, token: {"$gte": amount}},
            {"$inc": {token: -amount}},
        )
        if not deducted:
            balance = float(wallet.get(token, 0.0))
            await self.engine.send_message(channel, f"@{name} insufficient balance: you have {self._fmt_amount(balance, token_info)} {token}")
            return

        message_id = f"{self.platform}:{channel}:{uuid.uuid4().hex[:10]}"
        airdrop_doc = {
            "message_id": message_id,
            "platform": self.platform,
            "channel_id": channel,
            "token_symbol": token,
            "amount": amount,
            "duration": duration_seconds,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "participants": [],
            "user_id": uid,
        }
        self.airdrops.insert_one(airdrop_doc)

        await self.engine.send_message(
            channel,
            f"🎁 @{name} started an airdrop of {self._fmt_amount(amount, token_info)} {token}! "
            f"Type !join in the next {args[2]} for a share. (Organizer can't join their own drop.)"
        )

        asyncio.create_task(self._airdrop_countdown(airdrop_doc))
        log.info(f"Twitch airdrop started by {uid} in #{channel}: {amount} {token} for {duration_seconds}s")

    async def handle_airdrop_join(self, channel: str, ev: dict):
        name = ev["display_name"] or ev["username"]
        airdrop_doc = self.airdrops.find_one({"platform": self.platform, "channel_id": channel})
        if not airdrop_doc:
            await self.engine.send_message(channel, f"@{name} there's no active airdrop in this channel right now.")
            return

        wallet = self.get_user_wallet(ev["user_id"], ev["username"])
        uid = wallet.get("user_id") or f"tw_{ev['user_id']}"

        if uid == airdrop_doc["user_id"]:
            await self.engine.send_message(channel, f"@{name} you can't join your own airdrop!")
            return
        if uid in airdrop_doc.get("participants", []):
            return  # already joined — stay quiet to avoid chat spam on repeat !join

        self.airdrops.update_one({"message_id": airdrop_doc["message_id"]}, {"$push": {"participants": uid}})
        await self.engine.send_message(channel, f"@{name} you're in! 🎉")

    async def _airdrop_countdown(self, airdrop_doc):
        start_time = datetime.fromisoformat(airdrop_doc["start_time"])
        duration = airdrop_doc["duration"]
        while True:
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            if elapsed >= duration:
                break
            await asyncio.sleep(min(15, duration - elapsed))
        await self._finish_airdrop(airdrop_doc["message_id"])

    async def resume_airdrops_on_startup(self):
        docs = list(self.airdrops.find({"platform": self.platform}))
        if not docs:
            return
        log.info(f"Resuming {len(docs)} Twitch airdrop(s)...")
        for doc in docs:
            try:
                start_time = datetime.fromisoformat(doc["start_time"])
                elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
                if elapsed >= doc["duration"]:
                    await self._finish_airdrop(doc["message_id"])
                else:
                    asyncio.create_task(self._airdrop_countdown(doc))
            except Exception as e:
                log.error(f"Error resuming Twitch airdrop {doc.get('message_id')}: {e}")

    async def _finish_airdrop(self, message_id: str):
        airdrop_doc = self.airdrops.find_one({"message_id": message_id})
        if not airdrop_doc:
            return
        self.airdrops.delete_one({"message_id": message_id})

        channel = airdrop_doc["channel_id"]
        organizer = airdrop_doc["user_id"]
        token = airdrop_doc["token_symbol"]
        amount = airdrop_doc["amount"]
        participants = airdrop_doc.get("participants", [])
        token_info = self._get_token_info(token)

        if not token_info:
            await self._refund_organizer(organizer, token, amount)
            await self.engine.send_message(channel, f"Airdrop cancelled — {token} is no longer supported, refunded to the organizer.")
            return

        if not participants:
            await self._refund_organizer(organizer, token, amount)
            await self.engine.send_message(channel, "Airdrop ended — nobody joined, refunded to the organizer.")
            return

        prec = token_info.get("precision", 4)
        amount_per_user = round(amount / len(participants), prec)

        bulk_ops = [UpdateOne({"user_id": uid}, {"$inc": {token: amount_per_user}}, upsert=True) for uid in participants]
        self.wallets.bulk_write(bulk_ops, ordered=False)

        names = []
        for uid in participants[:10]:
            doc = self.wallets.find_one({"user_id": uid}) or {}
            names.append(f"@{doc.get('twitch_username') or uid}")
        names_text = " ".join(names)
        if len(participants) > 10:
            names_text += f" +{len(participants) - 10} more"

        await self.engine.send_message(
            channel,
            f"🎁 Airdrop ended! {self._fmt_amount(amount, token_info)} {token} split {len(participants)} ways "
            f"({self._fmt_amount(amount_per_user, token_info)} {token} each): {names_text}"
        )
        log.info(f"Twitch airdrop {message_id} finished: {len(participants)} participants")

    # ------------------------------------------------------------------
    # Message routing
    # ------------------------------------------------------------------
    async def handle_tip(self, channel, ev, args):
        if len(args) != 3 or not ev.get('msg_id'):
            await self.engine.send_message(channel, 'Usage: !tip @username <amount> <token>')
            return
        username = args[0].lstrip('@').lower()
        if not re.fullmatch(r'[a-z0-9_]{1,25}', username):
            await self.engine.send_message(channel, 'Choose a valid Twitch username.')
            return
        from tools.social.live import twitch_user_id
        try:
            target_id = await twitch_user_id(username)
        except ValueError as exc:
            await self.engine.send_message(channel, str(exc))
            return
        recipient = await asyncio.to_thread(self.wallets.find_one, {'twitch_id': target_id}) if target_id else None
        token = self._get_token_info(args[2].upper())
        if not recipient or not token:
            await self.engine.send_message(channel, 'Recipient must use the DCORE bot, and the token must be supported.')
            return
        sender = self.get_user_wallet(ev['user_id'], ev['username'])
        try:
            receipt = await asyncio.to_thread(transfer, self.db, f'twitch:{ev["msg_id"]}',
                sender['user_id'], recipient['user_id'], args[1], token, platform='twitch',
                extra={'sender_name': ev['display_name'] or ev['username'], 'channel': channel})
        except ValueError as exc:
            await self.engine.send_message(channel, str(exc))
            return
        await self.engine.send_message(channel,
            f'@{ev["display_name"] or ev["username"]} tipped {receipt["amount"]:g} {token["symbol"]} to @{username}!')

    async def handle_help(self, channel: str, ev: dict):
        name = ev["display_name"] or ev["username"]
        await self.engine.send_message(
            channel,
            f"@{name} commands: !balance | !mine | !tip @user <amount> <token> | !link <code> | !airdrop <amount> <token> <duration> | !join | !help"
        )

    async def process_message(self, ev: dict):
        text = (ev["text"] or "").strip()
        if not text.startswith("!"):
            return

        parts = text.split()
        command = parts[0][1:].lower()
        args = parts[1:]
        channel = ev["channel"]
        user_id = ev["user_id"]

        if not user_id:
            return  # tags capability failed to negotiate — can't safely identify the user

        routes = {"balance": "balance", "bal": "balance", "mine": "mine", "link": "link",
                  "airdrop": "airdrop", "join": "join", "help": "help", "commands": "help", "tip": "tip"}
        route = routes.get(command)
        if not route:
            return

        cooldown_left = self._on_cooldown(channel, user_id, route)
        if cooldown_left > 0:
            return  # silently drop — an error message per spam attempt would itself be spam

        try:
            if route == "balance":
                await self.handle_balance(channel, ev)
            elif route == "mine":
                await self.handle_mine(channel, ev)
            elif route == "tip":
                await self.handle_tip(channel, ev, args)
            elif route == "link":
                await self.handle_link(channel, ev, args)
            elif route == "airdrop":
                await self.handle_airdrop_start(channel, ev, args)
            elif route == "join":
                await self.handle_airdrop_join(channel, ev)
            elif route == "help":
                await self.handle_help(channel, ev)
        except Exception as e:
            log.error(f"Error handling !{command} from {ev.get('username')} in #{channel}: {e}")

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    async def run(self):
        if not TWITCH_BOT_USERNAME or not TWITCH_OAUTH_TOKEN:
            log.critical("TWITCH_BOT_USERNAME / TWITCH_OAUTH_TOKEN not configured — Twitch bot cannot start.")
            return
        if not TWITCH_CHANNELS:
            log.critical("TWITCH_CHANNELS not configured (comma-separated channel names) — Twitch bot cannot start.")
            return

        log.info(f"Starting DTEMPEST Twitch Bot on database '{MONGO_DB_NAME}'...")
        self.is_running = True

        start_heartbeat(self.db, "twitch", interval=60, detail_fn=lambda: f"{len(TWITCH_CHANNELS)} channel(s)")
        await self.resume_airdrops_on_startup()

        while self.is_running:
            try:
                await self.engine.connect(TWITCH_CHANNELS)
                async for ev in self.engine.read_events():
                    asyncio.create_task(self.process_message(ev))
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"Twitch IRC loop error: {e} — reconnecting in 5s")
                await asyncio.sleep(5)

        await self.engine.close()


async def main():
    service = TwitchBotService()
    await service.run()


if __name__ == "__main__":
    asyncio.run(main())
