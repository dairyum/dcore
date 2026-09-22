# cogs/withdraw_handlers/ltc.py - Litecoin withdrawals (from the main/hot wallet)
import asyncio
import logging
import math
from datetime import datetime, timezone
from tools.ltc_helper import (
    build_withdraw_tx,
    broadcast_tx,
    estimate_withdraw_fee_ltc,
)

log = logging.getLogger("withdraw.ltc")

# Litecoin's hot wallet can only spend each UTXO once. Multiple simultaneous
# withdrawals selecting from the same UTXO set would double-spend the same
# input in two different unbroadcast transactions — serialize like Nano's
# hot-wallet frontier lock.
_ltc_withdraw_lock = asyncio.Lock()


class LtcWithdraw:

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection

    async def get_balance(self, user_id: str, symbol: str = "LTC") -> float:
        loop = asyncio.get_event_loop()
        wallet = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))
        return float(wallet.get(symbol, 0.0)) if wallet else 0.0

    async def refund_balance(self, user_id: str, amount: float) -> bool:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one({"user_id": user_id}, {"$inc": {"LTC": amount}}),
        )
        if result.matched_count == 0:
            log.critical(f"FAILED TO REFUND {amount} LTC: user {user_id} not found")
            return False
        return True

    async def log_withdraw(self, user_id: str, amount: float, fee: float, to_address: str, tx_hash: str):
        if hasattr(self.bot, "track_token_flow"):
            await self.bot.track_token_flow("LTC", amount, "out")

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "withdraw", {
                "user_id": user_id, "amount": amount, "symbol": "LTC",
                "to_address": to_address or "", "tx_id": tx_hash or "", "blockchain": "ltc",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (ltc withdraw): {e}")

        if hasattr(self.bot, "transactions_collection"):
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: self.bot.transactions_collection.insert_one({
                    "user_id": user_id, "type": "withdraw", "token": "LTC",
                    "amount": amount, "fee": fee, "address": to_address, "tx_id": tx_hash,
                    "blockchain": "ltc", "timestamp": datetime.now(timezone.utc).isoformat(),
                }),
            )

        if hasattr(self.bot, "log_transaction_event"):
            await self.bot.log_transaction_event(user_id, "withdraw", "LTC", amount, tx_hash=tx_hash)

        log.info(f"LTC WITHDRAW: {amount} LTC -> {to_address} | User {user_id} | TX: {tx_hash}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        debited = False
        total_deduct = 0.0
        try:
            loop = asyncio.get_running_loop()

            if not isinstance(to_address, str) or not (
                to_address.startswith("ltc1") or to_address.startswith("L") or to_address.startswith("M")
            ):
                return False, "", "Invalid Litecoin address"

            amount = float(amount)
            if not math.isfinite(amount) or amount <= 0:
                return False, "", "Withdrawal amount must be greater than zero"

            normalized_amount = round(amount, 8)
            if normalized_amount <= 0 or abs(amount - normalized_amount) > 1e-9:
                return False, "", "LTC withdrawals support a maximum of 8 decimal places"

            total_deduct = normalized_amount
            result = await loop.run_in_executor(
                None,
                lambda: self.wallets.find_one_and_update(
                    {"user_id": user_id, "LTC": {"$gte": total_deduct}},
                    {"$inc": {"LTC": -total_deduct}},
                    return_document=True,
                ),
            )
            if not result:
                return False, "", "Insufficient LTC balance"
            debited = True

            amount_litoshi = int(round(normalized_amount * 1e8))

            async with _ltc_withdraw_lock:
                try:
                    build_result = await loop.run_in_executor(None, build_withdraw_tx, to_address, amount_litoshi)
                except ValueError as e:
                    await self.refund_balance(user_id, total_deduct)
                    debited = False
                    log.error(f"LTC HOT WALLET INSUFFICIENT: user={user_id}, amount={total_deduct:.8f}: {e}")
                    return False, "", "Litecoin hot wallet has insufficient funds. Contact support."

                try:
                    txid = await loop.run_in_executor(None, broadcast_tx, build_result["raw_hex"])
                except Exception as e:
                    await self.refund_balance(user_id, total_deduct)
                    debited = False
                    return False, "", f"Broadcast failed: {e}"

            # The on-chain transfer is irreversible past this point.
            debited = False
            fee_ltc = build_result["fee_litoshi"] / 1e8
            try:
                await self.log_withdraw(user_id, total_deduct, fee_ltc, to_address, txid)
            except Exception as log_error:
                log.error(f"LTC withdrawal sent but post-send logging failed: {log_error}")

            return True, txid, ""

        except Exception as e:
            log.error(f"LTC withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, total_deduct)
                except Exception as refund_error:
                    log.critical(f"FAILED TO REFUND {total_deduct} LTC to user {user_id} after withdraw error: {refund_error}")
            return False, "", str(e)

    async def estimate_fee(self, token_info: dict = None) -> float:
        try:
            return estimate_withdraw_fee_ltc()
        except Exception as e:
            log.warning(f"LTC fee estimate failed, using conservative fallback: {e}")
            return 0.0005
