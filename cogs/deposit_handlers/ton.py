# cogs/deposit_handlers/ton.py - Depositos The Open Network (TON & Jettons con Memo)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.ton_helper import (
    get_hot_address, get_user_memo, parse_user_id_from_memo, get_recent_transactions
)

log = logging.getLogger("deposit.ton")


class TonDeposit(BaseDeposit):
    """Manejador de depositos TON (direccion compartida + memo unico por usuario)"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "ton"
        self.processed_txs = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "ton_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed TON TXs")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        hot_address = get_hot_address()
        if not hot_address or "CHANGE_ME" in hot_address:
            return

        loop = asyncio.get_event_loop()
        txs = await get_recent_transactions(hot_address, limit=50)

        if not txs:
            return

        for tx in txs:
            tx_hash = tx.get("tx_hash", "")
            if not tx_hash or tx_hash in self.processed_txs:
                continue

            memo = tx.get("comment", "")
            user_id = parse_user_id_from_memo(memo)

            if not user_id:
                continue

            amount_ton = tx.get("amount_ton", 0.0)
            if amount_ton <= 0:
                continue

            try:
                log.info(f"TON DEPOSIT CONFIRMED: +{amount_ton:.4f} TON -> User {user_id} | Memo: {memo}")

                await self.credit_balance(user_id, "TON", amount_ton)

                token_info = {"symbol": "TON", "precision": 4}
                extra = (
                    f"Network: **The Open Network (TON) 💎**\n"
                    f"Memo: `{memo}`\n"
                    f"[View on Tonviewer](https://tonviewer.com/transaction/{tx_hash})"
                )
                await self.notify_user(user_id, "TON", amount_ton, token_info, extra, tx_id=tx_hash)
                await self.log_deposit(user_id, "TON", amount_ton, tx_hash, hot_address)

                self.processed_txs.add(tx_hash)
                await loop.run_in_executor(
                    None,
                    lambda: self.sync_col.insert_one({
                        "type": "ton_tx",
                        "txid": tx_hash,
                        "user_id": user_id,
                        "amount": amount_ton,
                        "timestamp": datetime.now(timezone.utc).isoformat()
                    })
                )
            except Exception as e:
                log.error(f"Error processing TON tx {tx_hash}: {e}")

    async def generate_address(self, user_id: str) -> tuple:
        """
        Retorna la direccion de hot wallet y el memo requerido para el usuario.
        Retorna (hot_address, memo)
        """
        hot_addr = get_hot_address()
        memo = get_user_memo(user_id)
        return hot_addr, memo
