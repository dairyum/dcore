# cogs/deposit_handlers/doge.py - Depositos Dogecoin (DOGE)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.doge_helper import (
    get_or_create_doge_wallet, get_doge_balance
)

log = logging.getLogger("deposit.doge")


class DogeDeposit(BaseDeposit):
    """Manejador de depositos Dogecoin (DOGE)"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "doge"
        self.processed_txs = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "doge_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed Dogecoin TXs")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"doge_address": {"$exists": True, "$ne": ""}}))
        )

        if not users:
            return

        log.debug(f"DOGE: Checking {len(users)} address(es) for new deposits...")

        for user_doc in users:
            addr = user_doc.get("doge_address")
            uid = user_doc.get("user_id")

            if not addr or not uid:
                continue

            try:
                current_bal = await get_doge_balance(addr)

                sync_id = f"doge_{addr}_DOGE"
                sync_doc = await loop.run_in_executor(
                    None,
                    lambda: self.sync_col.find_one({"_id": sync_id})
                )
                last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

                if current_bal > last_bal + 0.5:  # Umbral minimo de 0.5 DOGE
                    amount = current_bal - last_bal
                    log.info(f"DOGE DEPOSIT: +{amount:.4f} DOGE | Address: {addr[:12]}... | User: {uid}")

                    await self.credit_balance(uid, "DOGE", amount)
                    token_info = {"symbol": "DOGE", "precision": 4}
                    extra = (
                        f"Network: **Dogecoin Mainnet 🐕**\n"
                        f"Address: `{addr}`\n"
                        f"[View on DogeChain](https://dogechain.info/address/{addr})"
                    )
                    await self.notify_user(uid, "DOGE", amount, token_info, extra)
                    await self.log_deposit(uid, "DOGE", amount, "", addr)

                    await loop.run_in_executor(
                        None,
                        lambda: self.sync_col.update_one(
                            {"_id": sync_id},
                            {"$set": {"bal": current_bal, "last_update": datetime.now(timezone.utc)}},
                            upsert=True
                        )
                    )
                elif current_bal < last_bal:
                    await loop.run_in_executor(
                        None,
                        lambda: self.sync_col.update_one(
                            {"_id": sync_id},
                            {"$set": {"bal": current_bal}},
                            upsert=True
                        )
                    )
            except Exception as e:
                log.error(f"DOGE check error for {addr[:12]}...: {e}")

            await asyncio.sleep(0.3)

    async def generate_address(self, user_id: str) -> tuple:
        """Genera o recupera direccion Dogecoin para el usuario"""
        addr, _ = await get_or_create_doge_wallet(self.wallets, user_id)
        # DOGE no usa memo/tag: el segundo valor (extra_info) va vacio.
        return addr, None
