# cogs/withdraw_handlers/xrp.py - Retiros XRP
import asyncio
import logging
import math
from datetime import datetime, timezone
from tools.xrp_helper import send_xrp, check_balance, get_hot_address

log = logging.getLogger("withdraw.xrp")

# The XRPL only allows one transaction per account sequence number at a time.
# All withdrawals share the hot wallet, so serialize signing/submission to
# avoid sequence-number conflicts when multiple users withdraw concurrently.
_xrp_withdraw_lock = asyncio.Lock()


class XrpWithdraw:
    """Manejador de retiros XRP. No hereda de BaseWithdraw (cogs/withdraw_handlers/base.py)
    a proposito — esa clase, pese al nombre, es el handler EVM especifico de la
    cadena 'Base' (L2 de Coinbase), no una base generica."""

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "xrp"

    async def get_user_wallet(self, user_id: str) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def get_balance(self, user_id: str, symbol: str = "XRP") -> float:
        wallet = await self.get_user_wallet(user_id)
        if not wallet:
            return 0.0
        return float(wallet.get(symbol, 0.0))

    async def debit_balance(self, user_id: str, symbol: str, amount: float):
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id, symbol: {"$gte": amount}},
                {"$inc": {symbol: -amount}},
            ),
        )
        if result.modified_count == 0:
            raise ValueError(f"Insufficient {symbol} balance for user {user_id}")

    async def refund_balance(self, user_id: str, amount: float) -> bool:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id},
                {"$inc": {"XRP": amount}},
            ),
        )
        if result.matched_count == 0:
            log.critical(f"FAILED TO REFUND {amount} XRP: user {user_id} not found")
            return False
        return True

    async def log_withdraw(self, user_id: str, symbol: str, amount: float, fee: float, to_address: str, tx_hash: str):
        if hasattr(self.bot, "track_token_flow"):
            await self.bot.track_token_flow(symbol, amount, "out")

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "withdraw", {
                "user_id": user_id,
                "amount": amount,
                "symbol": symbol,
                "to_address": to_address or "",
                "tx_id": tx_hash or "",
                "blockchain": "xrp",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (xrp withdraw): {e}")

        if hasattr(self.bot, "transactions_collection"):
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
                    "tx_id": tx_hash,
                    "blockchain": "xrp",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }),
            )

        if hasattr(self.bot, "log_transaction_event"):
            await self.bot.log_transaction_event(user_id, "withdraw", symbol, amount, tx_hash=tx_hash)

        log.info(f"XRP WITHDRAW: {amount} {symbol} -> {to_address} | User {user_id} | TX: {tx_hash}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """memo, si se da, es el destination tag numerico del destino."""
        debited = False
        normalized_amount = 0.0
        try:
            loop = asyncio.get_running_loop()

            if not isinstance(to_address, str) or not to_address.startswith("r") or not (25 <= len(to_address) <= 35):
                return False, "", "Invalid XRP address"

            destination_tag = None
            if memo and str(memo).strip().lower() not in ("none", ""):
                try:
                    destination_tag = int(str(memo).strip())
                    if not (0 <= destination_tag <= 4294967295):
                        return False, "", "Destination tag must be between 0 and 4294967295"
                except ValueError:
                    return False, "", "Destination tag must be a whole number"

            amount = float(amount)
            if not math.isfinite(amount) or amount <= 0:
                return False, "", "Withdrawal amount must be greater than zero"

            normalized_amount = round(amount, 6)
            if normalized_amount <= 0 or abs(amount - normalized_amount) > 1e-9:
                return False, "", "XRP withdrawals support a maximum of 6 decimal places"

            await self.debit_balance(user_id, "XRP", normalized_amount)
            debited = True

            async with _xrp_withdraw_lock:
                hot_address = await loop.run_in_executor(None, get_hot_address)
                hot_balance = await loop.run_in_executor(None, check_balance, hot_address)

                # 1 XRP base reserve can never be sent — never let the hot
                # wallet itself get swept below that floor.
                if hot_balance - 1.0 < normalized_amount:
                    await self.refund_balance(user_id, normalized_amount)
                    debited = False
                    log.error(
                        f"XRP HOT WALLET INSUFFICIENT: requested={normalized_amount:.6f}, "
                        f"available={hot_balance:.6f}, user={user_id}"
                    )
                    return False, "", "XRP hot wallet has insufficient funds. Contact support."

                send_result = await loop.run_in_executor(
                    None, lambda: send_xrp(to_address, normalized_amount, destination_tag)
                )

            if send_result.get("success"):
                tx_hash = send_result["hash"]
                debited = False
                try:
                    await self.log_withdraw(user_id, "XRP", normalized_amount, 0.0, to_address, tx_hash)
                except Exception as log_error:
                    log.error(f"XRP withdrawal sent but post-send logging failed: {log_error}")
                return True, tx_hash, ""

            await self.refund_balance(user_id, normalized_amount)
            debited = False
            error_msg = send_result.get("error", "Unknown send error")
            return False, "", f"Transaction failed: {error_msg}"

        except Exception as e:
            log.error(f"XRP withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, normalized_amount)
                except Exception as refund_error:
                    log.critical(
                        f"FAILED TO REFUND {normalized_amount} XRP to user {user_id} "
                        f"after withdraw error: {refund_error}"
                    )
            return False, "", str(e)

    async def estimate_fee(self, token_info: dict = None) -> float:
        return 0.00001  # ~10 drops, typical XRPL network fee
