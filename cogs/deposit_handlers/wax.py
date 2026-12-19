# cogs/deposit/wax.py - Depositos WAX
import asyncio
import aiohttp
import logging
import random
import math
import re
from datetime import datetime, timezone
from discord.ext import tasks
from .base import BaseDeposit

log = logging.getLogger("deposit.wax")

class WaxDeposit(BaseDeposit):
    """Manejador de depositos WAX"""
    
    def __init__(self, bot, wallets_collection, sync_col, wax_account="tempestgame1"):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "wax"
        self.wax_account = wax_account
        self.processed_txs = set()
        self.endpoints = [
            "https://wax.greymass.com/v1/history/get_actions",
            "https://api.waxsweden.org/v1/history/get_actions"
        ]
    
    async def load_metadata(self):
        """Carga TXs procesadas"""
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"processed_deposits": {"$exists": True}}, {"processed_deposits": 1}))
        )
        for doc in docs:
            self.processed_txs.update(set(doc.get("processed_deposits", [])))
        log.info(f"Loaded {len(self.processed_txs)} processed WAX TXs")
    
    async def check_deposits(self):
        """Loop principal para detectar depositos WAX"""
        if not self.bot.is_ready():
            return
        
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            for endpoint in self.endpoints:
                try:
                    payload = {"account_name": self.wax_account, "pos": -1, "offset": -50}
                    async with session.post(endpoint, json=payload) as resp:
                        if resp.status != 200:
                            continue
                        
                        data = await resp.json()
                        actions = data.get("actions", [])
                        
                        for act in actions:
                            trace = act.get("action_trace", {})
                            action = trace.get("act", {})
                            
                            if action.get("name") != "transfer":
                                continue
                            
                            data_act = action.get("data", {})
                            if data_act.get("to") != self.wax_account:
                                continue
                            
                            tx_id = str(trace.get("trx_id") or "").lower()
                            memo = str(data_act.get("memo") or "").strip().lower()
                            if not memo or tx_id in self.processed_txs or not re.fullmatch(r"[a-f0-9]{64}", tx_id):
                                continue
                            match = re.fullmatch(r"(\d+(?:\.\d+)?) ([A-Z]{1,7})", str(data_act.get("quantity")))
                            if not match:
                                continue
                            quantity, symbol = match.groups()
                            amount = float(quantity)
                            if not math.isfinite(amount) or amount <= 0:
                                continue
                            token_info = next((t for t in self.bot.tokens
                                               if t.get("blockchain") == "wax" and t.get("symbol") == symbol
                                               and action.get("account") and action["account"] == (
                                                   t.get("contract") or t.get("contract_address")
                                                   or ("eosio.token" if symbol == "WAX" else None))), None)
                            if not token_info:
                                continue
                            owners = await asyncio.to_thread(
                                lambda: list(self.wallets.find({"wax_memo": memo}, {"user_id": 1}).limit(2)))
                            if len(owners) != 1:
                                if owners:
                                    log.error("Ambiguous WAX deposit memo, review transaction %s", tx_id)
                                    try:
                                        await asyncio.to_thread(self.bot.db["wallet_deposit_reviews"].update_one,
                                            {"_id": f"wax:{tx_id}"}, {"$setOnInsert": {
                                                "tx_id": tx_id, "network": "wax", "status": "review",
                                                "error": "Ambiguous deposit memo", "created": datetime.now(timezone.utc),
                                            }}, upsert=True)
                                    except Exception:
                                        log.warning("Could not record WAX deposit review for %s", tx_id)
                                continue
                            uid = owners[0]["user_id"]
                            reference = await self.credit_transfer(
                                "wax", uid, symbol, amount, tx_id, marker="processed_deposits",
                                owner={"_id": owners[0]["_id"], "wax_memo": memo})
                            self.processed_txs.add(tx_id)
                            if not reference:
                                continue
                            try:
                                await asyncio.to_thread(self.bot.db["wallet_deposit_reviews"].update_one,
                                    {"_id": f"wax:{tx_id}", "status": "review"},
                                    {"$set": {"status": "resolved", "reference": reference}})
                            except Exception:
                                log.warning("Could not close WAX deposit review for %s", tx_id)

                            extra = f"Network: **WAX**\nTX: [View on Waxblock](https://waxblock.io/transaction/{tx_id})"
                            await self.notify_user(uid, symbol, amount, token_info, extra, tx_id=tx_id, reference=reference)
                            
                            # Log
                            await self.log_deposit(uid, symbol, amount, tx_id, self.wax_account)
                            
                        break
                except Exception as e:
                    log.warning(f"WAX endpoint error: {e}")
                    continue
    
    async def generate_address(self, user_id: str) -> tuple:
        """Genera memo para WAX. Retorna (account, memo)"""
        loop = asyncio.get_event_loop()
        user_doc = await self.get_user_wallet(user_id)
        
        memo = user_doc.get("wax_memo") if user_doc else None
        
        if not memo or len(str(memo)) != 8 or not str(memo).isdigit():
            memo = str(random.randint(10000000, 99999999))
            await loop.run_in_executor(
                None,
                lambda: self.wallets.update_one(
                    {"user_id": user_id},
                    {"$set": {"wax_memo": memo}},
                    upsert=True
                )
            )
        
        return self.wax_account, memo
