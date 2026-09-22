# cogs/withdraw_handlers/doge.py - Retiros Dogecoin (DOGE)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.doge_helper import (
    is_valid_doge_address, send_doge, get_or_create_doge_wallet
)

log = logging.getLogger("withdraw.doge")


class DogeWithdraw:
    """Manejador de retiros Dogecoin (DOGE)"""

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "doge"

    async def get_user_wallet(self, user_id: str) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def debit_balance(self, user_id: str, symbol: str, amount: float):
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id, symbol: {"$gte": amount}},
                {"$inc": {symbol: -amount}}
            )
        )
        if result.modified_count == 0:
            raise ValueError(f"Insufficient {symbol} balance for user {user_id}")

    async def refund_balance(self, user_id: str, symbol: str, amount: float):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id},
                {"$inc": {symbol: amount}}
            )
        )

    async def log_withdraw(self, user_id: str, symbol: str, amount: float, fee: float, to_address: str, tx_id: str):
        if hasattr(self.bot, 'track_token_flow'):
            await self.bot.track_token_flow(symbol, amount, "out")

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "withdraw", {
                "user_id": user_id,
                "amount": amount,
                "symbol": symbol,
                "to_address": to_address,
                "tx_id": tx_id or "",
                "blockchain": "doge",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (withdraw doge): {e}")

        if hasattr(self.bot, 'transactions_collection'):
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: self.bot.transactions_collection.insert_one({
                    "user_id": user_id,
                    "type": "withdraw",
                    "token": symbol,
                    "amount": amount,
                    "fee": fee,
                    "address": to_address,
                    "tx_id": tx_id,
                    "blockchain": "doge",
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })
            )

        log.info(f"DOGE WITHDRAW: {amount} {symbol} -> {to_address} | User {user_id}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """Ejecuta retiro de Dogecoin"""
        debited = False
        symbol = token_info.get("symbol", "DOGE").upper()
        total_deducted = amount

        if not is_valid_doge_address(to_address):
            return False, "", "Direccion Dogecoin invalida (debe iniciar con 'D' y tener 34 caracteres)"

        try:
            from_addr, priv_key = await get_or_create_doge_wallet(self.wallets, user_id)
            if not priv_key or not from_addr:
                return False, "", "No tienes wallet Dogecoin inicializada. Usa /deposit primero"

            # Reservar saldo atomicamente
            await self.debit_balance(user_id, symbol, total_deducted)
            debited = True

            # Transmitir pago
            success, tx_hash, err = await send_doge(from_addr, to_address, priv_key, amount)

            if success:
                await self.log_withdraw(user_id, symbol, amount, 1.0, to_address, tx_hash)
                return True, tx_hash, ""
            else:
                await self.refund_balance(user_id, symbol, total_deducted)
                debited = False
                return False, "", f"Dogecoin broadcast failed: {err}"

        except Exception as e:
            log.error(f"Dogecoin withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, total_deducted)
                except Exception as refund_err:
                    log.critical(f"FAILED TO REFUND {total_deducted} {symbol} to user {user_id}: {refund_err}")
            return False, "", str(e)
