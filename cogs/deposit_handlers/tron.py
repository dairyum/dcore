# cogs/deposit_handlers/tron.py - Depositos TRON (TRX & USDT TRC-20)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.tron_helper import (
    get_or_create_tron_wallet, get_trx_balance, get_trc20_balance,
    TRC20_CONTRACTS
)

log = logging.getLogger("deposit.tron")


class TronDeposit(BaseDeposit):
    """Manejador de depositos TRX y tokens TRC-20 (USDT) en TRON"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "tron"
        self.processed_txs = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "tron_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed TRON TXs")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"tron_address": {"$exists": True, "$ne": ""}}))
        )

        if not users:
            return

        log.debug(f"TRON: Checking {len(users)} address(es) for new deposits...")

        tron_tokens = [t for t in self.bot.tokens if t.get('blockchain') in ('tron', 'trx')]

        for user_doc in users:
            addr = user_doc.get("tron_address")
            uid = user_doc.get("user_id")

            if not addr or not uid:
                continue

            try:
                # 1. Chequear TRX nativo
                await self._check_native_balance(addr, uid, user_doc)

                # 2. Chequear tokens TRC-20 (USDT, etc.)
                for token in tron_tokens:
                    symbol = token.get("symbol", "").upper()
                    contract = token.get("contract") or TRC20_CONTRACTS.get(symbol)
                    if contract:
                        await self._check_trc20_balance(addr, uid, symbol, contract, token)

            except Exception as e:
                log.error(f"TRON check error for {addr[:12]}...: {e}")

            await asyncio.sleep(0.3)

    async def _check_native_balance(self, address: str, user_id: str, user_doc: dict):
        loop = asyncio.get_event_loop()
        current_bal = await get_trx_balance(address)

        sync_id = f"tron_{address}_TRX"
        sync_doc = await loop.run_in_executor(
            None,
            lambda: self.sync_col.find_one({"_id": sync_id})
        )
        last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

        if current_bal > last_bal + 0.1:  # Umbral minimo de 0.1 TRX
            amount = current_bal - last_bal
            log.info(f"TRX DEPOSIT: +{amount:.6f} TRX | Address: {address[:12]}... | User: {user_id}")

            await self.credit_balance(user_id, "TRX", amount)
            token_info = {"symbol": "TRX", "precision": 6}
            extra = f"Network: **TRON Mainnet**\nAddress: `{address}`\n[View on TronScan](https://tronscan.org/#/address/{address})"
            await self.notify_user(user_id, "TRX", amount, token_info, extra)
            await self.log_deposit(user_id, "TRX", amount, "", address)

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

    async def _check_trc20_balance(self, address: str, user_id: str, symbol: str, contract_addr: str, token_info: dict):
        loop = asyncio.get_event_loop()
        decimals = token_info.get("precision", 6)
        current_bal = await get_trc20_balance(address, contract_addr, decimals)

        sync_id = f"tron_{address}_{symbol}"
        sync_doc = await loop.run_in_executor(
            None,
            lambda: self.sync_col.find_one({"_id": sync_id})
        )
        last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

        if current_bal > last_bal + 0.01:
            amount = current_bal - last_bal
            log.info(f"TRC-20 {symbol} DEPOSIT: +{amount:.4f} {symbol} | Address: {address[:12]}... | User: {user_id}")

            await self.credit_balance(user_id, symbol, amount)
            extra = f"Network: **TRON Network (TRC-20)**\nAddress: `{address}`\n[View on TronScan](https://tronscan.org/#/address/{address})"
            await self.notify_user(user_id, symbol, amount, token_info, extra)
            await self.log_deposit(user_id, symbol, amount, "", address)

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

    async def generate_address(self, user_id: str) -> tuple:
        """Genera o recupera direccion TRON para el usuario"""
        addr, priv_enc = await get_or_create_tron_wallet(self.wallets, user_id)
        return addr, priv_enc
