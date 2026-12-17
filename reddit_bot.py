# reddit_bot.py - DCORE Reddit TipBot & Microtransactions (DTEMPEST Ecosystem)
import asyncio
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
import certifi
from dotenv import load_dotenv

load_dotenv()

# MongoDB
from pymongo import MongoClient

# Internal tools
from tools.reddit_engine import RedditEngine
from tools.service_health import start_heartbeat
from price import get_token_price

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (RedditBot) %(message)s"
)
log = logging.getLogger("reddit_bot")

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "tempest")
MONITORED_SUBREDDITS = os.getenv("REDDIT_SUBREDDITS", "dcore+dtempest+dogecoin+banano+cryptocurrency").split("+")

SUPPORTED_TOKENS = {
    "DOGE": {"precision": 4, "min_tip": 0.1, "chain": "Dogecoin"},
    "BAN": {"precision": 2, "min_tip": 0.5, "chain": "Banano"},
    "USDT": {"precision": 2, "min_tip": 0.05, "chain": "TRON"},
    "TON": {"precision": 4, "min_tip": 0.01, "chain": "TON"},
    "TRX": {"precision": 4, "min_tip": 0.1, "chain": "TRON"},
    "WAX": {"precision": 4, "min_tip": 0.1, "chain": "WAX"},
    "SOL": {"precision": 4, "min_tip": 0.001, "chain": "Solana"},
    "AVAX": {"precision": 4, "min_tip": 0.001, "chain": "Avalanche"},
    "S": {"precision": 4, "min_tip": 0.01, "chain": "Sonic"},
    "ETH": {"precision": 6, "min_tip": 0.0001, "chain": "Arbitrum/Base"},
    "BNB": {"precision": 5, "min_tip": 0.0001, "chain": "BSC"},
    "MATIC": {"precision": 4, "min_tip": 0.01, "chain": "Polygon"},
    "XRP": {"precision": 4, "min_tip": 0.1, "chain": "XRP"},
}

TIP_REGEX = re.compile(
    r'(?:(?:u/|/u/)?(?:DCORE_Bot|DTEMPEST_Bot)\s+)?!tip\s+([\d\.]+)\s+([A-Za-z0-9]+)',
    re.IGNORECASE
)


class RedditBotService:
    def __init__(self):
        self.engine = RedditEngine()
        try:
            self.client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
        except Exception:
            self.client = MongoClient(MONGO_URI)
        self.db = self.client[MONGO_DB_NAME]
        self.wallets = self.db["wallets"]
        self.transactions = self.db["transactions"]
        self.link_codes = self.db["link_codes"]
        self.processed_things = set()
        self.is_running = False

    def get_user_wallet(self, reddit_username: str) -> dict:
        """Gets or creates the Reddit user wallet"""
        username = reddit_username.lower().replace("u/", "").replace("/u/", "")
        doc = self.wallets.find_one({"reddit_username": username})
        if doc:
            return doc

        new_wallet = {
            "reddit_username": username,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "DOGE": 0.0,
            "BAN": 0.0,
            "USDT": 0.0,
            "TON": 0.0,
            "BTC": 0.0,
            "SATS": 0.0,
            "TRX": 0.0,
            "WAX": 0.0,
            "SOL": 0.0,
            "AVAX": 0.0,
            "S": 0.0,
            "ETH": 0.0,
            "BNB": 0.0,
            "MATIC": 0.0,
            "XRP": 0.0
        }
        self.wallets.insert_one(new_wallet)
        log.info(f"New user registered on Reddit: u/{username}")
        return new_wallet

    def link_account(self, reddit_username: str, code: str) -> tuple[bool, str]:
        """Links Reddit account with Discord / Telegram account, merging balances"""
        code = code.strip().upper().replace(" ", "")
        record = self.link_codes.find_one({"code": code, "used": False})
        if not record:
            record = self.link_codes.find_one({"code": {"$regex": f"^{re.escape(code)}$", "$options": "i"}, "used": False})
            if not record:
                return False, "❌ Invalid or expired linking code. Generate a new one in Discord with `/link_reddit`."

        discord_user_id = record.get("discord_user_id")
        username = reddit_username.lower().replace("u/", "").replace("/u/", "")

        temp_wallet = self.wallets.find_one({"reddit_username": username, "user_id": {"$exists": False}})
        merge_inc = {}
        if temp_wallet:
            for sym in SUPPORTED_TOKENS:
                val = float(temp_wallet.get(sym, 0.0))
                if val > 0:
                    merge_inc[sym] = val
            self.wallets.delete_one({"_id": temp_wallet["_id"]})

        update_doc = {"$set": {"reddit_username": username}}
        if merge_inc:
            update_doc["$inc"] = merge_inc

        res = self.wallets.update_one(
            {"user_id": discord_user_id},
            update_doc
        )

        if res.modified_count > 0 or res.matched_count > 0:
            self.link_codes.update_one({"_id": record["_id"]}, {"$set": {"used": True, "redeemed_at": datetime.now(timezone.utc)}})
            return True, (
                f"✅ **Accounts Linked Successfully!**\n\n"
                f"Your Reddit account (`u/{username}`) is now connected to your Discord account (`ID: {discord_user_id}`). "
                f"Your balances across all 14 blockchains and inventory are 100% synchronized in real time."
            )

        return False, "❌ Error linking accounts. Please contact DTEMPEST support."

    async def execute_tip(self, sender_username: str, recipient_username: str, amount: float, token: str, comment_id: str) -> tuple[bool, str]:
        """Executes a Reddit tip with atomic balance updates"""
        token = token.upper()
        sender_clean = sender_username.lower().replace("u/", "").replace("/u/", "")
        recipient_clean = recipient_username.lower().replace("u/", "").replace("/u/", "")

        if sender_clean == recipient_clean:
            return False, "❌ You cannot tip yourself."

        if token not in SUPPORTED_TOKENS:
            supported_str = ", ".join(SUPPORTED_TOKENS.keys())
            return False, f"❌ Token `{token}` not supported. Available tokens: `{supported_str}`."

        meta = SUPPORTED_TOKENS[token]
        if amount < meta["min_tip"]:
            return False, f"❌ Minimum tip amount for {token} is `{meta['min_tip']} {token}`."

        sender_wallet = self.get_user_wallet(sender_clean)
        sender_balance = float(sender_wallet.get(token, 0.0))

        if sender_balance < amount:
            return False, (
                f"❌ Insufficient `{token}` balance.\n"
                f"Your current balance is: `{sender_balance:.{meta['precision']}f} {token}`.\n"
                f"Send a private message to u/DTEMPEST_Bot with `deposit {token}` to top up."
            )

        recipient_wallet = self.get_user_wallet(recipient_clean)

        # Deduccion atomica: solo debita si el emisor TODAVIA tiene saldo
        # suficiente. Evita doble gasto / saldo negativo si dos tips
        # concurrentes pasan el chequeo de arriba a la vez.
        deducted = self.wallets.find_one_and_update(
            {"_id": sender_wallet["_id"], token: {"$gte": amount}},
            {"$inc": {token: -amount}}
        )
        if not deducted:
            return False, (
                f"❌ Insufficient `{token}` balance.\n"
                f"Your current balance is: `{sender_balance:.{meta['precision']}f} {token}`.\n"
                f"Send a private message to u/DTEMPEST_Bot with `deposit {token}` to top up."
            )

        # Acreditar al receptor. Si su documento desaparecio entre la lectura
        # y el credito, revertir la deduccion para no perder los fondos.
        credit = self.wallets.update_one(
            {"_id": recipient_wallet["_id"]},
            {"$inc": {token: amount}}
        )
        if credit.modified_count == 0:
            self.wallets.update_one(
                {"_id": sender_wallet["_id"]},
                {"$inc": {token: amount}}
            )
            return False, "❌ Transfer failed, please try again."

        usd_price = await get_token_price(token)
        usd_val = amount * usd_price

        self.transactions.insert_one({
            "type": "tip_reddit",
            "token": token,
            "amount": amount,
            "usd_value": usd_val,
            "sender_reddit": sender_clean,
            "recipient_reddit": recipient_clean,
            "comment_id": comment_id,
            "timestamp": datetime.now(timezone.utc).isoformat()
        })

        success_msg = (
            f"⚡ **Tip Sent Successfully!** ⚡\n\n"
            f"**u/{sender_clean}** tipped **{amount:g} {token}** (~${usd_val:.2f} USD) to **u/{recipient_clean}**.\n\n"
            f"---\n"
            f"*(Send a PM to u/DTEMPEST_Bot with `balance` to view your portfolio or `withdraw` to cash out)*"
        )
        return True, success_msg

    async def handle_comment(self, comment_data: dict):
        """Checks Reddit comments for !tip commands"""
        thing_id = comment_data.get("name")
        body = comment_data.get("body", "")
        author = comment_data.get("author", "")

        if not author or author.lower() == self.engine.username.lower():
            return

        match = TIP_REGEX.search(body)
        if not match:
            return

        amount_str, token_str = match.groups()
        try:
            amount = float(amount_str)
        except ValueError:
            return

        parent_author = comment_data.get("link_author") or comment_data.get("parent_author")
        if not parent_author or parent_author == "[deleted]":
            parent_author = "recipient"

        log.info(f"Detected !tip on Reddit: u/{author} -> u/{parent_author} ({amount} {token_str})")

        ok, reply_text = await self.execute_tip(
            sender_username=author,
            recipient_username=parent_author,
            amount=amount,
            token=token_str,
            comment_id=thing_id
        )

        await self.engine.reply_to_thing(thing_id, reply_text)

    async def handle_private_message(self, msg_data: dict):
        """Handles private messages (DMs) on Reddit"""
        msg_id = msg_data.get("name")
        author = msg_data.get("author", "")
        subject = msg_data.get("subject", "").strip().lower()
        body = msg_data.get("body", "").strip()

        if not author or author.lower() == self.engine.username.lower():
            return

        log.info(f"Private message received from u/{author}: '{subject}' - '{body}'")
        cmd = (body or subject).strip().split()
        if not cmd:
            return

        action = cmd[0].lower()
        wallet = self.get_user_wallet(author)

        if action in ("balance", "bal", "saldo"):
            lines = [f"💼 **YOUR MULTI-CHAIN BALANCES (u/{author})** 💼\n"]
            total_usd = 0.0

            for sym, meta in SUPPORTED_TOKENS.items():
                bal = float(wallet.get(sym, 0.0))
                usd_price = await get_token_price(sym)
                val = bal * usd_price
                total_usd += val
                if bal > 0:
                    lines.append(f"* **{sym}**: `{bal:.{meta['precision']}f}` (~${val:.2f} USD) | *{meta['chain']}*")
                else:
                    lines.append(f"* **{sym}**: `0.00` | *{meta['chain']}*")

            lines.append(f"\n💵 **Total Portfolio Value:** `${total_usd:,.2f} USD`")
            lines.append("\nTo deposit send `deposit <token>`. To withdraw send `withdraw <amount> <token> <address>`.")
            await self.engine.send_message(author, "Your DTEMPEST Balances", "\n".join(lines))

        elif action in ("deposit", "depositar"):
            token = cmd[1].upper() if len(cmd) > 1 else "DOGE"
            if token in ("DOGE", "DOGECOIN"):
                from tools.doge_helper import get_or_create_doge_wallet
                addr, _ = await get_or_create_doge_wallet(self.wallets, wallet.get("user_id") or wallet.get("reddit_username"))
                text = f"🐕 **Dogecoin (DOGE) Deposit**\n\nAddress:\n`{addr}`\n\nNetwork: Dogecoin Mainnet."
            elif token in ("TRX", "USDT"):
                from tools.tron_helper import get_or_create_tron_wallet
                addr, _ = await get_or_create_tron_wallet(self.wallets, wallet.get("user_id") or wallet.get("reddit_username"))
                text = f"🔴 **TRON Deposit ({token} TRC-20)**\n\nAddress:\n`{addr}`\n\nNetwork: TRON."
            elif token in ("TON", "TONCOIN"):
                from tools.ton_helper import get_hot_address, get_user_memo
                addr = get_hot_address()
                memo = get_user_memo(wallet.get("user_id") or wallet.get("reddit_username"))
                text = f"💎 **TON Deposit**\n\nAddress:\n`{addr}`\n\nRequired Memo:\n`{memo}`"
            else:
                text = f"📥 Send your {token} to your registered deposit address in DTEMPEST."

            await self.engine.send_message(author, f"Deposit Instructions ({token})", text)

        elif action in ("link", "vincular"):
            if len(cmd) < 2:
                await self.engine.send_message(
                    author,
                    "Link Account",
                    "To link your account, run `/link_reddit` in our Discord to get your code, and reply here with: `link <YOUR_CODE>`"
                )
            else:
                code = cmd[1]
                ok, res_text = self.link_account(author, code)
                await self.engine.send_message(author, "Account Linking Status", res_text)

        await self.engine.mark_as_read([msg_id])

    async def run(self):
        """Reddit main loop"""
        log.info(f"Starting DTEMPEST Reddit TipBot Service on database '{MONGO_DB_NAME}'...")
        self.is_running = True

        start_heartbeat(self.db, "reddit", interval=60, detail_fn=lambda: f"{len(MONITORED_SUBREDDITS)} subreddit(s)")

        while self.is_running:
            try:
                messages = await self.engine.get_unread_messages()
                for msg in messages:
                    data = msg.get("data", {})
                    mid = data.get("name")
                    if mid not in self.processed_things:
                        self.processed_things.add(mid)
                        await self.handle_private_message(data)

                for sub in MONITORED_SUBREDDITS:
                    comments = await self.engine.get_subreddit_comments(sub, limit=20)
                    for comment in comments:
                        cdata = comment.get("data", {})
                        cid = cdata.get("name")
                        if cid not in self.processed_things:
                            self.processed_things.add(cid)
                            await self.handle_comment(cdata)

                await asyncio.sleep(15)

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.error(f"Error in Reddit polling loop: {e}")
                await asyncio.sleep(10)

        await self.engine.close()


if __name__ == "__main__":
    bot = RedditBotService()
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        log.info("Reddit Bot stopped by user.")
