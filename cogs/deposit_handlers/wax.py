# cogs/deposit/wax.py - Depositos WAX
import asyncio
import aiohttp
import logging
import random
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
            lambda: list(self.wallets.find({"processed_deposits": {"$exists": True}}))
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
                        loop = asyncio.get_event_loop()
                        
                        for act in actions:
                            trace = act.get("action_trace", {})
                            action = trace.get("act", {})
                            
                            if action.get("name") != "transfer":
                                continue
                            
                            data_act = action.get("data", {})
                            if data_act.get("to") != self.wax_account:
                                continue
                            
                            quantity = data_act.get("quantity", "")
                            if " " not in quantity:
                                continue
                            
                            amount_str, symbol = quantity.split()
                            amount = float(amount_str)
                            memo = data_act.get("memo", "").strip().lower()
                            tx_id = trace.get("trx_id", "")
                            
                            if not tx_id or tx_id in self.processed_txs:
                                continue
                            
                            user_doc = await loop.run_in_executor(
                                None,
                                lambda: self.wallets.find_one({"wax_memo": memo})
                            )
                            
                            if not user_doc:
                                continue
                            
                            uid = user_doc["user_id"]
                            
                            # Acreditar
                            await self.credit_balance(uid, symbol, amount)
                            
                            # Actualizar TXs procesadas
                            await loop.run_in_executor(
                                None,
                                lambda: self.wallets.update_one(
                                    {"user_id": uid},
                                    {"$addToSet": {"processed_deposits": tx_id}}
                                )
                            )
                            self.processed_txs.add(tx_id)
                            
                            # Notificar
                            token_info = {"symbol": symbol, "precision": 8}
                            extra = f"Network: **WAX**\nTX: [View on Waxblock](https://waxblock.io/transaction/{tx_id})"
                            await self.notify_user(uid, symbol, amount, token_info, extra)
                            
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
                    {"$set": {"wax_memo": memo, "wax_address": self.wax_account}},
                    upsert=True
                )
            )
        
        return self.wax_account, memo
