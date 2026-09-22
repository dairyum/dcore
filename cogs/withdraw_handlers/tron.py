# cogs/withdraw_handlers/tron.py - Retiros TRON (TRX & USDT TRC-20)
#
# Signs from the shared master wallet (tools/evm_helper.py — TRON reuses the
# same secp256k1 key as EVM, just re-encoded as a T... address), not from
# the withdrawing user's own address. See cogs/withdraw_handlers/base.py for
# the full explanation of why.
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.tron_helper import (
    is_valid_tron_address, send_trx, eth_to_tron_address, get_trx_balance
)
from tools.evm_helper import get_main_wallet_address, get_main_wallet_key

log = logging.getLogger("withdraw.tron")


class TronWithdraw:
    """Manejador de retiros TRON (TRX y USDT TRC-20)"""

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "tron"
        # Serializes sends from the shared main wallet on this chain.
        self._withdraw_lock = asyncio.Lock()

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
                "blockchain": "tron",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (withdraw tron): {e}")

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
                    "blockchain": "tron",
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })
            )

        log.info(f"TRON WITHDRAW: {amount} {symbol} -> {to_address} | User {user_id}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """Ejecuta retiro de TRX o token TRC-20"""
        debited = False
        symbol = token_info.get("symbol", "TRX").upper()
        total_deducted = amount

        if not is_valid_tron_address(to_address):
            return False, "", "Direccion TRON invalida (debe iniciar con 'T' y tener 34 caracteres)"

        try:
            main_evm_addr = get_main_wallet_address()
            if not main_evm_addr:
                return False, "", "Hot wallet not configured (EVM_SEED missing). Contact support."
            from_addr = eth_to_tron_address(main_evm_addr)

            # Reservar saldo atomicamente
            await self.debit_balance(user_id, symbol, total_deducted)
            debited = True

            async with self._withdraw_lock:
                hot_balance = await get_trx_balance(from_addr)
                if hot_balance + 1e-6 < total_deducted:
                    await self.refund_balance(user_id, symbol, total_deducted)
                    debited = False
                    log.error(f"TRON HOT WALLET INSUFFICIENT: requested={amount}, available={hot_balance}, user={user_id}")
                    return False, "", "TRON hot wallet has insufficient funds. Contact support."

                priv_key = get_main_wallet_key()
                # Transmitir pago
                success, tx_hash, err = await send_trx(from_addr, to_address, priv_key, amount)

            if success:
                await self.log_withdraw(user_id, symbol, amount, 1.0, to_address, tx_hash)
                return True, tx_hash, ""
            else:
                await self.refund_balance(user_id, symbol, total_deducted)
                debited = False
                return False, "", f"TRON broadcast failed: {err}"

        except Exception as e:
            log.error(f"TRON withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, total_deducted)
                except Exception as refund_err:
                    log.critical(f"FAILED TO REFUND {total_deducted} {symbol} to user {user_id}: {refund_err}")
            return False, "", str(e)
