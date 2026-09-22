# cogs/withdraw_handlers/lightning.py - Retiros Bitcoin Lightning Network (BOLT11)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.lightning_helper import pay_invoice, decode_bolt11, sats_to_btc, btc_to_sats

log = logging.getLogger("withdraw.lightning")

# Switch global para activar o desactivar Bitcoin Lightning
ENABLE_LIGHTNING = os.getenv("ENABLE_LIGHTNING", "false").lower() == "true"


class LightningWithdraw:
    """Manejador de retiros Bitcoin Lightning Network (pagos de invoices BOLT11)"""

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "lightning"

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
                "to_address": to_address[:24] + "..." if len(to_address) > 24 else to_address,
                "tx_id": tx_id or "",
                "blockchain": "lightning",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (withdraw lightning): {e}")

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
                    "address": to_address[:30] + "...",
                    "tx_id": tx_id,
                    "blockchain": "lightning",
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })
            )

        log.info(f"LIGHTNING WITHDRAW: {amount:.8f} {symbol} -> Invoice {tx_id} | User {user_id}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """
        Ejecuta el pago de un invoice BOLT11 en Lightning Network.
        to_address es el string del invoice (lnbc...).
        """
        if not ENABLE_LIGHTNING:
            return False, "", "⚠️ Bitcoin (Lightning) withdrawals are temporarily paused for maintenance."

        debited = False
        symbol = token_info.get("symbol", "BTC")
        total_deducted = amount

        # Validar y decodificar invoice BOLT11
        decoded = decode_bolt11(to_address)
        if not decoded.get("valid"):
            return False, "", decoded.get("error", "Invalid Lightning invoice format")

        inv_amount_sats = decoded.get("amount_sats", 0)
        inv_amount_btc = decoded.get("amount_btc", 0.0)

        # Si el invoice contiene un monto específico, usarlo o verificar concordancia
        if inv_amount_btc > 0:
            total_deducted = inv_amount_btc
            amount = inv_amount_btc

        try:
            # Reservar balance atomicamente
            await self.debit_balance(user_id, symbol, total_deducted)
            debited = True

            # Ejecutar pago Lightning
            pay_res = await pay_invoice(to_address)

            if pay_res.get("success"):
                tx_hash = pay_res.get("payment_hash", "")
                fee_sats = pay_res.get("fee_sats", 1)
                fee_btc = sats_to_btc(fee_sats)

                await self.log_withdraw(user_id, symbol, amount, fee_btc, to_address, tx_hash)
                return True, tx_hash, ""
            else:
                err_msg = pay_res.get("error", "Payment failed")
                await self.refund_balance(user_id, symbol, total_deducted)
                debited = False
                return False, "", f"Lightning payment failed: {err_msg}"

        except Exception as e:
            log.error(f"Lightning withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, total_deducted)
                except Exception as refund_err:
                    log.critical(f"FAILED TO REFUND {total_deducted} {symbol} to user {user_id}: {refund_err}")
            return False, "", str(e)
