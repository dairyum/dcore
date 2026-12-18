if __name__ == "__main__":
    from start_all import entry, on_stop
    entry("telegram")

from tools.ratelimit import is_cooldown_exempt
# telegram_bot.py - DTEMPEST Mirror Bot & Mini-App for Telegram
import asyncio
import io
import logging
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
import certifi
from dotenv import load_dotenv

load_dotenv()

# MongoDB
from pymongo import MongoClient

# Internal tools
from tools.telegram_engine import TelegramEngine, make_inline_keyboard
from tools.service_health import start_heartbeat
from price import get_token_price

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (TelegramBot) %(message)s"
)
log = logging.getLogger("telegram_bot")

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "tempest")
DASHBOARD_URL = os.getenv("DASHBOARD_BASE_URL") or os.getenv("DASHBOARD_URL", "https://bot.dtempest.site")
TELEGRAM_MINI_APP_URL = os.getenv("TELEGRAM_MINI_APP_URL") or DASHBOARD_URL.rstrip("/") + "/telegram"
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
WAX_ACCOUNT = os.getenv("WAX_ACCOUNT", "tempestgame1")

# NOTE: there used to be a hardcoded SUPPORTED_TOKENS dict here, listing coins
# (USDT, TON, BTC, DOGE, TRX, ETH, BNB, MATIC...) that don't match what's
# actually registered in MongoDB, and missing real ones (DTEM, SHIT, AGAR,
# BGT, NOVO, TLM, RUST, SHING, NANO, XLM). Discord and the dashboard both read
# the live `tokens` collection — Telegram now does too, via get_tokens()
# below, so all three surfaces always show the same set.
TOKENS_CACHE_TTL = 60  # seconds

# Token emoji fields are stored in Discord's custom-emoji tag format
# (<:name:id> or <a:name:id> for animated), which is meaningless to Telegram.
# Worse: sending one as-is makes Telegram's HTML parser reject the ENTIRE
# message ("can't parse entities: Unsupported start tag ...") — that silent
# 400 is why /balance and /mine could stop responding for any user once a
# token with a Discord-emoji ID (DTEM, SHIT, WAX, AGAR, BGT, NOVO, TLM, RUST,
# SHING all have one) showed up in the message. Swap those for a plain
# fallback; real unicode emoji (Ӿ, ✧, ✳, ◉, ...) pass through untouched.
DISCORD_EMOJI_RE = re.compile(r"^<a?:\w+:\d+>$")


def safe_emoji(raw, fallback: str = "🪙") -> str:
    if not raw or DISCORD_EMOJI_RE.match(str(raw).strip()):
        return fallback
    return raw


class TelegramBotService:
    def __init__(self):
        self.engine = TelegramEngine(BOT_TOKEN)
        try:
            self.client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
        except Exception:
            self.client = MongoClient(MONGO_URI)

        # Connect to the exact same database the Discord bot uses ('tempest')
        self.db = self.client[MONGO_DB_NAME]
        self.wallets = self.db["wallets"]
        self.users = self.db["users"]
        self.link_codes = self.db["link_codes"]
        self.transactions = self.db["transactions"]
        self.is_running = False
        self._tokens_cache = {"data": [], "ts": 0.0}

        # Airdrops (same mechanics as cogs/airdrop.py) are persisted straight
        # to self.db["airdrops"] — no in-memory dict needed, since every
        # handler re-reads/re-writes the shared Mongo doc directly.

    async def _send(self, chat_id, text, reply_markup=None):
        """send_message wrapper that logs delivery failures instead of
        swallowing them — e.g. malformed HTML (like the Discord custom-emoji
        tag bug) makes Telegram reject the whole message with ok:false, and
        without this the user just sees nothing with no trace in the logs."""
        resp = await self.engine.send_message(chat_id, text, reply_markup=reply_markup)
        if not resp.get("ok"):
            log.error(f"sendMessage failed for chat {chat_id}: {resp.get('description', resp)}")
        return resp

    def get_tokens(self) -> list[dict]:
        """Live token list from MongoDB — the same collection Discord loads
        into bot.tokens and the dashboard reads directly, so all three
        surfaces always agree on what's supported."""
        now = time.time()
        if self._tokens_cache["data"] and (now - self._tokens_cache["ts"]) < TOKENS_CACHE_TTL:
            return self._tokens_cache["data"]
        try:
            tokens = list(self.db["tokens"].find({}, {"_id": 0}))
        except Exception as e:
            log.error(f"Error fetching tokens from MongoDB: {e}")
            return self._tokens_cache["data"]  # stale cache beats nothing
        self._tokens_cache = {"data": tokens, "ts": now}
        return tokens

    def get_user_wallet(self, tg_id: int | str, username: str = "") -> dict:
        """Gets or creates the Telegram user's wallet"""
        tg_id_str = str(tg_id)

        # Prefer the Discord-linked account if one exists
        doc = self.wallets.find_one({"telegram_id": tg_id_str, "user_id": {"$exists": True}})
        if not doc:
            doc = self.wallets.find_one({"telegram_id": tg_id_str})
        if doc:
            return doc

        # If it doesn't exist, create a native Telegram account with every
        # real token at 0 — the same list Discord and the web use.
        # user_id="tg_<id>" gives this account a stable identifier that the
        # per-address deposit functions (Nano/Solana/XRP tag/etc.) can use to
        # save and re-find their own wallet — without this, those deposits
        # were saved to a document get_user_wallet() never looks up again.
        new_wallet = {
            "telegram_id": tg_id_str,
            "telegram_username": username or "",
            "user_id": f"tg_{tg_id_str}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "last_mine": 0,
        }
        for token in self.get_tokens():
            new_wallet[token["symbol"]] = 0.0
        self.wallets.insert_one(new_wallet)
        log.info(f"New Telegram user registered: TG ID {tg_id_str} (@{username})")
        return new_wallet

    def link_account(self, tg_id: int | str, code: str, username: str = "") -> tuple[bool, str]:
        """Links a Telegram account to an existing Discord account, merging balances"""
        code = code.strip().upper().replace(" ", "")

        # Exact match, then a case-insensitive regex fallback
        record = self.link_codes.find_one({"code": code, "used": False})
        if not record:
            record = self.link_codes.find_one({"code": {"$regex": f"^{re.escape(code)}$", "$options": "i"}, "used": False})
            if not record:
                return False, "❌ Invalid or expired linking code. Generate a new one in Discord with <code>/link_telegram</code>."

        discord_user_id = str(record.get("discord_user_id"))
        tg_id_str = str(tg_id)

        # 1. Check for a temporary, unlinked Telegram-native account
        #    (user_id="tg_...", see get_user_wallet) and merge its balances.
        # NOTE: this only merges token balances. If that native account had
        # already generated its own deposit address (Nano/Solana/XRP tag/etc
        # via /deposit), that address is orphaned when the document is
        # deleted — migrating it too is out of scope for this fix.
        temp_wallet = self.wallets.find_one({"telegram_id": tg_id_str, "user_id": f"tg_{tg_id_str}"})
        merge_inc = {}
        if temp_wallet:
            for token in self.get_tokens():
                sym = token["symbol"]
                val = float(temp_wallet.get(sym, 0.0))
                if val > 0:
                    merge_inc[sym] = val
            self.wallets.delete_one({"_id": temp_wallet["_id"]})

        # 2. Link the Discord wallet to this Telegram ID
        update_doc = {"$set": {"telegram_id": tg_id_str, "telegram_username": username or ""}}
        if merge_inc:
            update_doc["$inc"] = merge_inc

        res = self.wallets.update_one(
            {"user_id": discord_user_id},
            update_doc
        )

        if res.matched_count > 0 or res.modified_count > 0:
            self.link_codes.update_one(
                {"_id": record["_id"]},
                {"$set": {"used": True, "redeemed_at": datetime.now(timezone.utc), "redeemed_by_telegram": tg_id_str}}
            )
            return True, (
                f"✅ <b>Accounts linked successfully!</b>\n\n"
                f"Your Telegram account (<code>@{username or tg_id_str}</code>) is now connected to your Discord account (<code>ID: {discord_user_id}</code>).\n\n"
                f"Your balances, inventory and mining across all blockchains are 100% synced in real time."
            )

        return False, "❌ Couldn't find the associated Discord wallet. Use <code>/link_telegram</code> in Discord again."

    async def handle_start(self, chat_id: int, user: dict):
        """Interactive main menu"""
        tg_id = user.get("id")
        username = user.get("username", "")
        first_name = user.get("first_name", "Gamer")
        wallet = self.get_user_wallet(tg_id, username)

        linked_status = "🔗 <i>Linked to Discord</i>" if wallet.get("user_id") and not str(wallet.get("user_id")).startswith("tg_") else "⚠️ <i>Not linked to Discord (use /link)</i>"

        text = (
            f"⚡ <b>Welcome to DTEMPEST Multi-Chain Bot!</b> ⚡\n\n"
            f"Hi <b>{first_name}</b> (@{username}). Manage your crypto across multiple blockchains, play mini-games and earn tips.\n\n"
            f"<b>Status:</b> {linked_status}\n\n"
            f"Choose an option from the menu:"
        )

        keyboard = make_inline_keyboard([
            [
                {"text": "💼 View Balances", "callback_data": "btn_balances"},
                {"text": "📥 Deposit", "callback_data": "btn_deposit"},
            ],
            [
                {"text": "⛏️ Mining (/mine)", "callback_data": "btn_mine"},
                {"text": "🎲 Games", "callback_data": "btn_games"},
            ],
            [
                {"text": "💼 Wallet & stats", "web_app": {"url": TELEGRAM_MINI_APP_URL}}
            ],
            [
                {"text": "🔗 Link Discord", "callback_data": "btn_link_info"},
                {"text": "❓ Help", "callback_data": "btn_help"},
            ]
        ])

        if str(chat_id) != str(tg_id):
            keyboard["inline_keyboard"] = [row for row in keyboard["inline_keyboard"] if not any("web_app" in button for button in row)]
        await self.engine.send_message(chat_id, text, reply_markup=keyboard)

    async def handle_balance(self, chat_id: int, user: dict):
        """Shows real balances (same token list as Discord and the web) with live USD value"""
        tg_id = user.get("id")
        wallet = self.get_user_wallet(tg_id, user.get("username", ""))
        tokens = self.get_tokens()
        balances_obj = wallet.get("balances", {}) or {}

        lines = ["💼 <b>YOUR MULTI-CHAIN BALANCES</b> 💼\n"]
        total_usd = 0.0

        for token in tokens:
            sym = token["symbol"]
            b_key = f"{sym}_{token.get('blockchain', '')}"
            bal = wallet.get(sym, balances_obj.get(sym, balances_obj.get(b_key, 0.0)))
            bal = float(bal) if bal else 0.0

            # get_token_price() needs the token dict (symbol/blockchain/contract),
            # not the bare symbol string — passing a string crashed this on every call.
            usd_price = await get_token_price(token) or 0.0
            val_usd = bal * usd_price
            total_usd += val_usd
            prec = min(token.get("precision", 6), 6)
            emoji = safe_emoji(token.get("emoji", ""))
            chain = token.get("blockchain", "").upper()

            if bal > 0:
                lines.append(f"• {emoji} <b>{sym}</b>: <code>{bal:.{prec}f}</code> (~${val_usd:.2f} USD) | <i>{chain}</i>")
            else:
                lines.append(f"• {emoji} <b>{sym}</b>: <code>0</code> | <i>{chain}</i>")

        lines.append(f"\n💵 <b>Estimated Total Value:</b> <code>${total_usd:,.2f} USD</code>")
        lines.append(f"\n<i>Use /deposit or the button below to add funds.</i>")

        keyboard = make_inline_keyboard([
            [
                {"text": "📥 Deposit", "callback_data": "btn_deposit"},
                {"text": "📤 Withdraw", "callback_data": "btn_withdraw"},
            ],
            [{"text": "🔙 Main Menu", "callback_data": "btn_main_menu"}]
        ])

        await self._send(chat_id, "\n".join(lines), reply_markup=keyboard)

    async def handle_deposit_menu(self, chat_id: int, user: dict, selected_token: str = None):
        """Interactive menu to pick a network and deposit — same token list as Discord/the web"""
        tokens = self.get_tokens()

        if not selected_token:
            text = "📥 <b>DEPOSIT CRYPTO</b> 📥\n\nSelect the token or network you want to deposit:"
            buttons = []
            row = []
            for token in tokens:
                row.append({"text": token["symbol"], "callback_data": f"dep_{token['symbol']}"})
                if len(row) == 2:
                    buttons.append(row)
                    row = []
            if row:
                buttons.append(row)
            buttons.append([{"text": "🔙 Back", "callback_data": "btn_main_menu"}])
            await self.engine.send_message(chat_id, text, reply_markup=make_inline_keyboard(buttons))
            return

        sym = selected_token.upper()
        token = next((t for t in tokens if t["symbol"] == sym), None)
        if not token:
            await self.engine.send_message(chat_id, f"❌ Token <b>{sym}</b> not recognized.")
            return

        wallet = self.get_user_wallet(user.get("id"), user.get("username", ""))
        uid = wallet.get("user_id") or f"tg_{wallet.get('telegram_id')}"
        blockchain = token.get("blockchain", "")
        loop = asyncio.get_event_loop()

        try:
            if blockchain == "wax":
                # Shared address (WAX_ACCOUNT) + an 8-digit memo per user,
                # exactly like cogs/deposit_handlers/wax.py
                wallet_doc = self.wallets.find_one({"user_id": uid}) or {}
                memo = wallet_doc.get("wax_memo")
                if not memo or len(str(memo)) != 8 or not str(memo).isdigit():
                    memo = str(random.randint(10000000, 99999999))
                    self.wallets.update_one(
                        {"user_id": uid},
                        {"$set": {"wax_memo": memo, "wax_address": WAX_ACCOUNT}},
                        upsert=True
                    )
                text = (
                    f"📥 <b>Deposit {sym} (WAX Network)</b>\n\n"
                    f"<b>Account:</b> <code>{WAX_ACCOUNT}</code>\n"
                    f"<b>Memo:</b> <code>{memo}</code> ⚠️ <b>REQUIRED</b>\n\n"
                    f"<i>⚠️ This address is shared — without the memo your deposit cannot be credited.</i>"
                )

            elif blockchain == "banano":
                from tools.banano_helper import get_or_create_user_wallet as get_or_create_banano
                doc = await loop.run_in_executor(None, get_or_create_banano, self.wallets, uid)
                addr = doc.get("banano_address", "")
                text = (
                    f"🍌 <b>Deposit BAN (Banano)</b>\n\n"
                    f"<b>Your personal address:</b>\n<code>{addr}</code>\n\n"
                    f"Network: <b>Banano</b> · Feeless, credited in ~60s."
                )

            elif blockchain == "nano":
                from tools.nano_helper import get_or_create_user_wallet as get_or_create_nano
                doc = await loop.run_in_executor(None, get_or_create_nano, self.wallets, uid)
                addr = doc.get("nano_address", "")
                text = (
                    f"Ӿ <b>Deposit NANO</b>\n\n"
                    f"<b>Your personal address:</b>\n<code>{addr}</code>\n\n"
                    f"Network: <b>Nano</b> · Feeless, credited in ~60s."
                )

            elif blockchain == "solana":
                from tools.solana_helper import get_or_create_user_wallet as get_or_create_solana
                doc = await loop.run_in_executor(None, get_or_create_solana, self.wallets, uid)
                addr = doc.get("solana_address", "")
                text = (
                    f"◉ <b>Deposit SOL (Solana)</b>\n\n"
                    f"<b>Your personal address:</b>\n<code>{addr}</code>\n\n"
                    f"Network: <b>Solana</b> · Credited in ~60s."
                )

            elif blockchain == "xrp":
                from tools.xrp_helper import get_hot_address as get_xrp_hot_address
                wallet_doc = self.wallets.find_one({"user_id": uid}) or {}
                tag = wallet_doc.get("xrp_tag")
                if not tag:
                    tag = random.randint(100000, 999999999)
                    self.wallets.update_one({"user_id": uid}, {"$set": {"xrp_tag": tag}}, upsert=True)
                addr = await loop.run_in_executor(None, get_xrp_hot_address)
                text = (
                    f"📥 <b>Deposit XRP (XRP Ledger)</b>\n\n"
                    f"<b>Address:</b> <code>{addr}</code>\n"
                    f"<b>Destination Tag:</b> <code>{tag}</code> ⚠️ <b>REQUIRED</b>\n\n"
                    f"<i>⚠️ This address is shared — without the tag your deposit cannot be credited.</i>"
                )

            elif blockchain == "stellar":
                from tools.stellar_helper import get_hot_address as get_stellar_hot_address
                wallet_doc = self.wallets.find_one({"user_id": uid}) or {}
                memo_id = wallet_doc.get("stellar_memo")
                if not memo_id:
                    memo_id = random.randint(100000, 999999999)
                    self.wallets.update_one({"user_id": uid}, {"$set": {"stellar_memo": memo_id}}, upsert=True)
                addr = await loop.run_in_executor(None, get_stellar_hot_address)
                text = (
                    f"📥 <b>Deposit XLM (Stellar)</b>\n\n"
                    f"<b>Address:</b> <code>{addr}</code>\n"
                    f"<b>Memo ID:</b> <code>{memo_id}</code> ⚠️ <b>REQUIRED</b>\n\n"
                    f"<i>⚠️ This address is shared — without the memo your deposit cannot be credited.</i>"
                )

            elif blockchain in ("ton", "toncoin"):
                from tools.ton_helper import get_hot_address, get_user_memo
                addr = get_hot_address()
                memo = get_user_memo(uid)
                text = (
                    f"💎 <b>Deposit TON (The Open Network)</b>\n\n"
                    f"<b>Address:</b> <code>{addr}</code>\n"
                    f"<b>Comment / Memo:</b> <code>{memo}</code> ⚠️ <b>REQUIRED</b>\n\n"
                    f"<i>⚠️ If you don't include the memo, your funds cannot be credited.</i>"
                )
            elif blockchain in ("lightning", "btc", "sats", "ln"):
                from tools.lightning_helper import create_invoice
                inv = await create_invoice(amount_sats=1000, memo="Telegram Deposit", user_id=uid)
                if not inv.get("success"):
                    text = f"❌ {inv.get('error', 'Lightning deposits are not available yet.')}"
                else:
                    bolt11 = inv.get("payment_request", "")
                    text = (
                        f"⚡ <b>Bitcoin Lightning Network Deposit</b>\n\n"
                        f"<b>BOLT11 Invoice:</b>\n<code>{bolt11}</code>\n\n"
                        f"Amount: <b>1,000 Sats</b> (credited instantly once paid)."
                    )
            elif blockchain in ("doge", "dogecoin"):
                from tools.doge_helper import get_or_create_doge_wallet
                addr, _ = await get_or_create_doge_wallet(self.wallets, uid)
                text = (
                    f"🐕 <b>Deposit Dogecoin (DOGE)</b>\n\n"
                    f"<b>Your personal address:</b>\n<code>{addr}</code>\n\n"
                    f"Network: <b>Dogecoin Mainnet</b>\nConfirmations: 1-2 blocks (~2 min)."
                )
            elif blockchain == "tron":
                from tools.tron_helper import get_or_create_tron_wallet
                addr, _ = await get_or_create_tron_wallet(self.wallets, uid)
                text = (
                    f"🔴 <b>Deposit {sym} (TRON TRC-20 Network)</b>\n\n"
                    f"<b>Your personal address:</b>\n<code>{addr}</code>\n\n"
                    f"Network: <b>TRON (TRC-20)</b>\nConfirmations: ~1 min."
                )
            else:
                text = (
                    f"📥 <b>{sym}</b> doesn't have a Telegram deposit flow yet.\n\n"
                    f"Use Discord (<code>/deposit {sym}</code>) or the web dashboard in the meantime."
                )
        except ValueError as e:
            # Recognized chain but not configured yet (blank seed/secret in .env)
            log.warning(f"Deposit unavailable for {sym} ({blockchain}): {e}")
            text = f"❌ <b>{sym}</b> deposits are not available yet. Please try again later."
        except Exception as e:
            log.error(f"Deposit menu error for {sym} ({blockchain}): {e}")
            text = f"❌ An error occurred generating your <b>{sym}</b> address. Please try again."

        keyboard = make_inline_keyboard([
            [{"text": "🔙 Change Token", "callback_data": "btn_deposit"}],
            [{"text": "🏠 Main Menu", "callback_data": "btn_main_menu"}]
        ])
        await self.engine.send_message(chat_id, text, reply_markup=keyboard)

    async def handle_mine(self, chat_id: int, user: dict):
        """Mining mini-game with a cooldown.

        Uses the same reward mechanism as cogs/mine.py: the prize comes out of
        the bot's real vault (wallets.user_id == "bot"), only from tokens
        flagged is_reward_eligible=True, deducted atomically — nothing is
        "printed" out of thin air, same as Discord.

        Discord also has a per-SERVER /mine_config that pins a fixed token and
        range for that server — that has no equivalent in Telegram (there are
        no "servers" here, just 1:1 private chats with the bot), so this
        replicates the path Discord takes when there's no server config:
        pick a random token from the vault among the eligible ones.
        """
        tg_id = user.get("id")
        wallet = self.get_user_wallet(tg_id, user.get("username", ""))
        uid = wallet.get("user_id") or f"tg_{wallet.get('telegram_id')}"

        now = time.time()
        last_mine = wallet.get("last_mine", 0)

        # Same formula as UPGRADES["speed"]["effect"] in cogs/mine.py:
        # 60 min base cooldown, -5 min per speed-upgrade level, 35 min floor.
        # If this Telegram account is linked to Discord, it shares the same
        # mining_collection doc, so a speed upgrade bought in Discord applies
        # here too — not a flat 3 minutes disconnected from the real economy.
        mining_doc = self.db["mining"].find_one({"user_id": uid})
        speed_level = (mining_doc or {}).get("upgrades", {}).get("speed", 0)
        cooldown = max(2100, 3600 - (speed_level * 300))

        if now - last_mine < cooldown and not is_cooldown_exempt(uid):
            rem = int(cooldown - (now - last_mine))
            mins, secs = divmod(rem, 60)
            await self._send(chat_id, f"⏳ <b>Pickaxe overheated.</b> Wait <b>{mins}m {secs}s</b> before mining again.")
            return

        def get_val(doc, key):
            if not doc:
                return 0.0
            return doc.get(key, doc.get("balances", {}).get(key, 0.0))

        bot_wallet = self.wallets.find_one({"user_id": "bot"})
        available = [
            t for t in self.get_tokens()
            if t.get("is_reward_eligible") and get_val(bot_wallet, t["symbol"]) > 0
        ]

        if not available:
            await self.engine.send_message(chat_id, "🚫 <b>Liquidity pool dry!</b> Please wait for a refill.")
            return

        reward_token = random.choice(available)
        symbol = reward_token["symbol"]
        precision = reward_token.get("precision", 6)

        if symbol.upper() == "WAX":
            reward_amount = round(random.uniform(0.001, 0.01), precision)
        else:
            reward_amount = round(random.uniform(0.01, 0.05), precision)

        # Atomic deduction from the bot's vault — fails cleanly if it ran dry
        # between the check above and this update (race condition).
        bot_wallet_after = self.wallets.find_one_and_update(
            {"user_id": "bot", symbol: {"$gte": reward_amount}},
            {"$inc": {symbol: -reward_amount}},
        )
        if not bot_wallet_after:
            await self.engine.send_message(chat_id, f"🚫 <b>Liquidity for {symbol} is dry!</b> Try again in a moment.")
            return

        self.wallets.update_one(
            {"_id": wallet["_id"]},
            {
                "$inc": {symbol: reward_amount},
                "$set": {"last_mine": now}
            }
        )

        emoji = safe_emoji(reward_token.get("emoji", "⛏️"), "⛏️")
        cd_mins = cooldown // 60
        text = (
            f"⛏️ <b>MINING SUCCESSFUL!</b> ⛏️\n\n"
            f"You extracted valuable minerals from the cave!\n"
            f"• <b>+{reward_amount} {symbol}</b> {emoji}\n\n"
            + ("Ready to mine again — owner access." if is_cooldown_exempt(uid) else f"Come back in {cd_mins} minutes to keep mining!")
        )
        keyboard = make_inline_keyboard([
            [{"text": "💼 View Balances", "callback_data": "btn_balances"}],
            [{"text": "🔙 Menu", "callback_data": "btn_main_menu"}]
        ])
        await self._send(chat_id, text, reply_markup=keyboard)

    # ============================================================
    # AIRDROPS — same mechanics as cogs/airdrop.py (/airdrop), NOT
    # cogs/giveaway.py: anyone can start one (no admin gate), there's no
    # winners count — the pot just splits evenly among everyone who joins by
    # the time it ends, the organizer can't join their own, and if nobody
    # joins (or the token stops being supported) it's refunded in full.
    #
    # Persisted in the SAME `airdrops` MongoDB collection Discord uses (and
    # the dashboard's /api/stats already aggregates over) so it survives a
    # process restart via resume_airdrops_on_startup(), same as Discord's
    # own resume_airdrops(). Telegram-authored docs are tagged
    # platform="telegram" and use a "tg:<chat>:<message>" message_id so they
    # can never collide with Discord's plain numeric message ids — see the
    # matching skip added to cogs/airdrop.py's resume_airdrops().
    # ============================================================

    def _get_token_info(self, symbol):
        symbol = (symbol or "").upper()
        return next((t for t in self.get_tokens() if t["symbol"] == symbol), None)

    def _format_quantity(self, amount, symbol):
        t = self._get_token_info(symbol)
        prec = t.get("precision", 4) if t else 4
        emoji = safe_emoji(t.get("emoji", "")) if t else ""
        if amount == int(amount):
            formatted = str(int(amount))
        else:
            formatted = f"{amount:.{prec}f}".rstrip("0").rstrip(".")
        return f"{formatted} {emoji} {symbol}".replace("  ", " ").strip()

    async def _get_airdrop_price(self, symbol):
        try:
            t = self._get_token_info(symbol)
            return await get_token_price(t) if t else 0.0
        except Exception as e:
            log.debug(f"Airdrop price lookup failed for {symbol}: {e}")
            return 0.0

    @staticmethod
    def _parse_airdrop_duration(duration_str: str) -> int:
        """Same format cogs/airdrop.py uses: Xs, Xm or Xh -> seconds."""
        m = re.match(r"^(\d+)([smh])$", duration_str.strip())
        if not m:
            raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 10s, 5m, 2h).")
        value, unit = int(m.group(1)), m.group(2)
        return value * {"s": 1, "m": 60, "h": 3600}[unit]

    @staticmethod
    def _fmt_usd(value):
        if value >= 1:
            return f"${value:,.2f}"
        return f"${value:,.6f}".rstrip("0").rstrip(".")

    def _airdrop_display_name(self, uid: str) -> str:
        """Best-effort display for a participant — uid is whatever
        get_user_wallet()/deposit uses (a Discord id if linked, else
        "tg_<telegram_id>"), which has no direct Telegram mention syntax, so
        this falls back to their stored @username or raw id instead of a
        broken/wrong tg://user?id= link."""
        doc = self.wallets.find_one({"user_id": uid}) or {}
        uname = doc.get("telegram_username")
        if uname:
            return f"@{uname}"
        if str(uid).startswith("tg_"):
            return f"TG:{uid[3:]}"
        return f"Discord:{uid}"

    async def handle_airdrop_command(self, chat_id, user: dict, args: list[str]):
        """/airdrop <amount> <token> <duration> — same arg order as Discord's
        /airdrop. No permission check: open to anyone with enough balance,
        exactly like cogs/airdrop.py."""
        wallet = self.get_user_wallet(user.get("id"), user.get("username", ""))
        uid = wallet.get("user_id") or f"tg_{wallet.get('telegram_id')}"

        if len(args) < 3:
            await self._send(
                chat_id,
                "ℹ️ <b>Usage:</b> <code>/airdrop &lt;amount&gt; &lt;token&gt; &lt;duration&gt;</code>\n"
                "Duration is Xs, Xm or Xh (e.g. 10s, 5m, 2h).\n"
                "Example: <code>/airdrop 100 NOVO 5m</code>"
            )
            return

        try:
            amount = float(args[0])
        except ValueError:
            await self._send(chat_id, "❌ Amount must be a number.")
            return
        token = args[1].upper()
        try:
            duration_seconds = self._parse_airdrop_duration(args[2])
        except ValueError as e:
            await self._send(chat_id, f"❌ {e}")
            return

        if amount <= 0:
            await self._send(chat_id, "❌ Amount must be positive.")
            return

        token_info = self._get_token_info(token)
        if not token_info:
            available = ", ".join(t["symbol"] for t in self.get_tokens())
            await self._send(chat_id, f"❌ Token not found. Available: {available}")
            return

        # Atomic deduction — only succeeds if balance >= amount, same
        # race-condition-safe pattern as cogs/airdrop.py.
        deducted = self.wallets.find_one_and_update(
            {"user_id": uid, token: {"$gte": amount}},
            {"$inc": {token: -amount}},
        )
        if not deducted:
            balance = float(wallet.get(token, 0.0))
            await self._send(
                chat_id,
                f"❌ <b>Insufficient Balance</b>: You have {self._format_quantity(balance, token)}"
            )
            return

        price = await self._get_airdrop_price(token)
        value_str = f" (≈{self._fmt_usd(round(amount * price, 6))})" if price else ""
        end_time = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)

        text = (
            "🎁 <b>An airdrop appears</b>\n\n"
            f"{self._airdrop_display_name(uid)} started an airdrop of <b>{self._format_quantity(amount, token)}</b>{value_str}\n\n"
            f"<i>Ends today at {end_time.strftime('%H:%M UTC')}</i>"
        )
        resp = await self.engine.send_message(chat_id, text, reply_markup=make_inline_keyboard([[
            {"text": "🎁 Join", "callback_data": "adrop_join_PENDING"}
        ]]))
        if not resp.get("ok"):
            log.error(f"Failed to post airdrop message: {resp}")
            self.wallets.update_one({"user_id": uid}, {"$inc": {token: amount}})
            return

        message_id = resp["result"]["message_id"]
        composite_id = f"tg:{chat_id}:{message_id}"
        await self.engine.edit_message_text(chat_id, message_id, text, reply_markup=make_inline_keyboard([[
            {"text": "🎁 Join", "callback_data": f"adrop_join_{composite_id}"}
        ]]))

        airdrop_doc = {
            "message_id": composite_id,
            "platform": "telegram",
            "chat_id": str(chat_id),
            "token_symbol": token,
            "amount": amount,
            "duration": duration_seconds,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "participants": [],
            "user_id": uid,
        }
        self.db["airdrops"].insert_one(airdrop_doc)

        asyncio.create_task(self._airdrop_countdown(airdrop_doc))
        log.info(f"Airdrop started by {uid} in chat {chat_id}: {amount} {token} for {duration_seconds}s")

    async def handle_airdrop_join(self, chat_id, message_id, user: dict, cb_id):
        composite_id = f"tg:{chat_id}:{message_id}"
        airdrop_doc = self.db["airdrops"].find_one({"message_id": composite_id})
        if not airdrop_doc:
            await self.engine.answer_callback_query(cb_id, "This airdrop has ended.", show_alert=True)
            return

        wallet = self.get_user_wallet(user.get("id"), user.get("username", ""))
        uid = wallet.get("user_id") or f"tg_{wallet.get('telegram_id')}"

        if uid == airdrop_doc["user_id"]:
            await self.engine.answer_callback_query(cb_id, "❌ You can't join your own airdrop!", show_alert=True)
            return
        if uid in airdrop_doc.get("participants", []):
            await self.engine.answer_callback_query(cb_id, "⚠️ You're already participating!", show_alert=True)
            return

        self.db["airdrops"].update_one({"message_id": composite_id}, {"$push": {"participants": uid}})
        await self.engine.answer_callback_query(cb_id, "✅ You joined the airdrop!")

    async def _airdrop_countdown(self, airdrop_doc):
        start_time = datetime.fromisoformat(airdrop_doc["start_time"])
        duration = airdrop_doc["duration"]
        while True:
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            if elapsed >= duration:
                break
            await asyncio.sleep(min(30, duration - elapsed))
        await self._finish_airdrop(airdrop_doc["message_id"])

    async def resume_airdrops_on_startup(self):
        """Mirrors cogs/airdrop.py's resume_airdrops(): re-attach a countdown
        to every Telegram-authored airdrop still open from before a restart,
        finishing immediately if its time already ran out."""
        docs = list(self.db["airdrops"].find({"platform": "telegram"}))
        if not docs:
            return
        log.info(f"Resuming {len(docs)} Telegram airdrop(s)...")
        for doc in docs:
            try:
                start_time = datetime.fromisoformat(doc["start_time"])
                elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
                if elapsed >= doc["duration"]:
                    await self._finish_airdrop(doc["message_id"])
                else:
                    asyncio.create_task(self._airdrop_countdown(doc))
            except Exception as e:
                log.error(f"Error resuming airdrop {doc.get('message_id')}: {e}")

    async def _finish_airdrop(self, composite_id: str):
        airdrop_doc = self.db["airdrops"].find_one({"message_id": composite_id})
        if not airdrop_doc:
            return  # already finished by another path (e.g. two resumes racing)
        self.db["airdrops"].delete_one({"message_id": composite_id})

        chat_id = int(airdrop_doc["chat_id"])
        message_id = int(composite_id.split(":")[-1])
        organizer = airdrop_doc["user_id"]
        token = airdrop_doc["token_symbol"]
        amount = airdrop_doc["amount"]
        participants = airdrop_doc.get("participants", [])
        token_info = self._get_token_info(token)

        # Token stopped being supported mid-flight — refund and bail, same as Discord.
        if not token_info:
            self.wallets.update_one({"user_id": organizer}, {"$inc": {token: amount}}, upsert=True)
            try:
                await self.engine.edit_message_text(
                    chat_id, message_id,
                    f"😢 <b>Airdrop cancelled</b> — {token} is no longer supported. Funds refunded to the organizer."
                )
            except Exception:
                pass
            log.info(f"Airdrop {composite_id} cancelled: {token} no longer supported, refunded to {organizer}")
            return

        # Nobody joined — full refund, same as Discord.
        if not participants:
            self.wallets.update_one({"user_id": organizer}, {"$inc": {token: amount}}, upsert=True)
            try:
                await self.engine.edit_message_text(
                    chat_id, message_id,
                    "😢 <b>Airdrop cancelled</b> — no one joined. Your tokens have been refunded."
                )
            except Exception:
                pass
            log.info(f"Airdrop {composite_id} cancelled: no participants, refunded {amount} {token} to {organizer}")
            return

        prec = token_info.get("precision", 4)
        amount_per_user = round(amount / len(participants), prec)

        for pid in participants:
            self.wallets.update_one({"user_id": pid}, {"$inc": {token: amount_per_user}}, upsert=True)

        price = await self._get_airdrop_price(token)
        total_value = f" (≈{self._fmt_usd(round(amount * price, 6))})" if price else ""
        each_value = f" (≈{self._fmt_usd(round(amount_per_user * price, 6))})" if price else ""

        names = [self._airdrop_display_name(pid) for pid in participants[:15]]
        names_text = " ".join(names)
        if len(participants) > 15:
            names_text += f" …and {len(participants) - 15} more"

        text = (
            f"🎁 <b>Airdrop Ended</b>\n\n"
            f"{self._airdrop_display_name(organizer)}'s airdrop of <b>{self._format_quantity(amount, token)}</b>{total_value} "
            f"has been collected by:\n{names_text}\n\n"
            f"Each claimed <b>{self._format_quantity(amount_per_user, token)}</b>{each_value}\n\n"
            f"<i>{len(participants)} users joined</i>"
        )
        try:
            await self.engine.edit_message_text(chat_id, message_id, text)
        except Exception as e:
            log.error(f"Airdrop end edit failed: {e}")

        log.info(f"Airdrop {composite_id} finished: {len(participants)} participants")

    async def process_update(self, update: dict):
        """Processes each incoming Telegram message or callback"""
        try:
            # 1. Text messages
            if "message" in update:
                msg = update["message"]
                chat_id = msg.get("chat", {}).get("id")
                text = msg.get("text", "").strip()
                user = msg.get("from", {})

                if not text:
                    return

                if text.startswith("/start") or text.startswith("/help") or text.startswith("/menu"):
                    # Check for a direct-start parameter (e.g. /start link_DT-123456)
                    parts = text.split()
                    if len(parts) > 1 and parts[1].startswith("link_"):
                        code = parts[1].replace("link_", "")
                        ok, res_text = self.link_account(user.get("id"), code, user.get("username", ""))
                        await self.engine.send_message(chat_id, res_text)
                    else:
                        await self.handle_start(chat_id, user)

                elif text.startswith("/balance"):
                    await self.handle_balance(chat_id, user)

                elif text.startswith("/deposit"):
                    parts = text.split()
                    token = parts[1] if len(parts) > 1 else None
                    await self.handle_deposit_menu(chat_id, user, token)

                elif text.startswith("/mine"):
                    await self.handle_mine(chat_id, user)

                elif text.startswith("/link"):
                    parts = text.split()
                    if len(parts) < 2:
                        await self.engine.send_message(
                            chat_id,
                            "ℹ️ <b>How to link your account:</b>\n\n1. In Discord, use <code>/link_telegram</code> to get your code.\n2. Type here: <code>/link &lt;YOUR_CODE&gt;</code>"
                        )
                    else:
                        code = parts[1]
                        ok, res_text = self.link_account(user.get("id"), code, user.get("username", ""))
                        await self.engine.send_message(chat_id, res_text)

                elif text.startswith("/airdrop"):
                    args = text.split()[1:]
                    await self.handle_airdrop_command(chat_id, user, args)

            # 2. Callback queries (inline button clicks)
            elif "callback_query" in update:
                cb = update["callback_query"]
                cb_id = cb.get("id")
                chat_id = cb.get("message", {}).get("chat", {}).get("id")
                message_id = cb.get("message", {}).get("message_id")
                data = cb.get("data", "")
                user = cb.get("from", {})

                # Airdrop join callback answers the query itself (with a
                # custom toast message) — answering it again below would be
                # a no-op error and would swallow that custom message.
                if data.startswith("adrop_join_"):
                    key = data[len("adrop_join_"):]
                    if key != "PENDING":
                        # key is "tg:<chat_id>:<message_id>" — the composite
                        # message_id stored in the shared airdrops collection.
                        _, c_id, m_id = key.split(":", 2)
                        await self.handle_airdrop_join(int(c_id), int(m_id), user, cb_id)
                    return

                await self.engine.answer_callback_query(cb_id)

                if data == "btn_main_menu":
                    await self.handle_start(chat_id, user)
                elif data == "btn_balances":
                    await self.handle_balance(chat_id, user)
                elif data == "btn_deposit":
                    await self.handle_deposit_menu(chat_id, user)
                elif data.startswith("dep_"):
                    token = data.replace("dep_", "")
                    await self.handle_deposit_menu(chat_id, user, token)
                elif data == "btn_mine":
                    await self.handle_mine(chat_id, user)
                elif data == "btn_link_info":
                    await self.engine.send_message(
                        chat_id,
                        "🔗 <b>Link your account with Discord:</b>\n\n1. Join our Discord server.\n2. Run <code>/link_telegram</code> to generate your code.\n3. Type here <code>/link &lt;YOUR_CODE&gt;</code>."
                    )
                elif data == "btn_help":
                    await self.engine.send_message(
                        chat_id,
                        "📖 <b>Available Commands:</b>\n\n"
                        "• <code>/balance</code> - View multi-chain balances and USD value\n"
                        "• <code>/deposit [token]</code> - Get your deposit address\n"
                        "• <code>/mine</code> - Mine crypto (cooldown depends on your speed upgrade)\n"
                        "• <code>/airdrop &lt;amount&gt; &lt;token&gt; &lt;duration&gt;</code> - Start an airdrop (e.g. 100 NOVO 5m)\n"
                        "• <code>/link &lt;code&gt;</code> - Link with Discord\n"
                    )

        except Exception as e:
            log.error(f"Error processing Telegram update: {e}")

    async def run(self):
        """Main Telegram polling loop"""
        log.info(f"Starting DTEMPEST Telegram Bot service on database '{MONGO_DB_NAME}'...")
        self.is_running = True
        if __name__ == "__main__":
            on_stop(lambda: setattr(self, "is_running", False))
        offset = 0

        start_heartbeat(self.db, "telegram", interval=60)
        await self.resume_airdrops_on_startup()

        while self.is_running:
            try:
                updates = await self.engine.get_updates(offset=offset, timeout=20)
                for u in updates:
                    offset = u.get("update_id", offset) + 1
                    await self.process_update(u)
            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"Error in polling loop: {e}")
                await asyncio.sleep(3)

        await self.engine.close()


if __name__ == "__main__":
    bot = TelegramBotService()
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        log.info("Telegram Bot stopped by user.")
