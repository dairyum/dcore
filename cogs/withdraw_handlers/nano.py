import asyncio
import logging
import math
from datetime import datetime, timezone
from tools.nano_helper import (
    get_main_wallet,
    send_nano,
    check_balance,
)

log = logging.getLogger("withdraw.nano")

NANO_EXPLORER = "https://blocklattice.io/block/"

# A Nano account can only publish one new frontier at a time. All withdrawals
# use the same hot wallet, so serialize signing/sending to prevent stale-frontier
# and duplicate-previous errors when multiple users withdraw simultaneously.
_nano_withdraw_lock = asyncio.Lock()


class NanoWithdraw:

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection

    async def get_user_wallet(self, user_id: str) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def get_balance(self, user_id: str, symbol: str = "NANO") -> float:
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
        """Restore a previously reserved internal balance exactly once."""
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id},
                {"$inc": {"NANO": amount}},
            ),
        )
        if result.matched_count == 0:
            log.critical(f"FAILED TO REFUND {amount} NANO: user {user_id} not found")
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
                "blockchain": "nano",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (nano withdraw): {e}")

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
                    "blockchain": "nano",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }),
            )

        if hasattr(self.bot, "log_transaction_event"):
            await self.bot.log_transaction_event(user_id, "withdraw", symbol, amount, tx_hash=tx_hash)

        log.info(f"NANO WITHDRAW: {amount} {symbol} -> {to_address} | User {user_id} | TX: {tx_hash}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        debited = False
        try:
            loop = asyncio.get_running_loop()

            if not isinstance(to_address, str) or not (to_address.startswith("nano_") or to_address.startswith("xrb_")) or len(to_address) not in (65, 64):
                return False, "", "Invalid Nano address"

            amount = float(amount)
            if not math.isfinite(amount) or amount <= 0:
                return False, "", "Withdrawal amount must be greater than zero"

            # NANO is configured with six decimal places in this project. Reject
            # values that would otherwise be silently rounded during the send.
            normalized_amount = round(amount, 6)
            if normalized_amount <= 0 or abs(amount - normalized_amount) > 1e-9:
                return False, "", "NANO withdrawals support a maximum of 6 decimal places"

            total_deduct = normalized_amount
            result = await loop.run_in_executor(
                None,
                lambda: self.wallets.find_one_and_update(
                    {"user_id": user_id, "NANO": {"$gte": total_deduct}},
                    {"$inc": {"NANO": -total_deduct}},
                    return_document=True,
                ),
            )

            if not result:
                return False, "", "Insufficient NANO balance"
            debited = True

            # Deposits are swept into index 0, therefore withdrawals must be
            # funded and signed by that same main/hot wallet. The user's MongoDB
            # NANO field remains the source of truth for their available balance.
            async with _nano_withdraw_lock:
                main_wallet = await loop.run_in_executor(None, get_main_wallet)
                main_address = await loop.run_in_executor(None, main_wallet.get_address)
                hot_balance = await loop.run_in_executor(None, check_balance, main_address)

                if hot_balance + 1e-9 < total_deduct:
                    await self.refund_balance(user_id, total_deduct)
                    debited = False
                    log.error(
                        f"NANO HOT WALLET INSUFFICIENT: requested={total_deduct:.6f}, "
                        f"available={hot_balance:.6f}, user={user_id}"
                    )
                    return False, "", "Nano hot wallet has insufficient funds. Contact support."

                amount_str = f"{total_deduct:.6f}"
                send_result = await loop.run_in_executor(
                    None, lambda: send_nano(main_wallet, to_address, amount_str)
                )

            if send_result.get("success"):
                tx_hash = send_result["hash"]
                # The on-chain transfer is irreversible. Mark the reservation as
                # consumed before non-critical logging so a logging failure can
                # never refund an already successful withdrawal.
                debited = False
                try:
                    await self.log_withdraw(user_id, "NANO", total_deduct, 0.0, to_address, tx_hash)
                except Exception as log_error:
                    log.error(f"Nano withdrawal sent but post-send logging failed: {log_error}")
                return True, tx_hash, ""

            await self.refund_balance(user_id, total_deduct)
            debited = False
            error_msg = send_result.get("error", "Unknown send error")
            return False, "", f"Transaction failed: {error_msg}"

        except Exception as e:
            log.error(f"Nano withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, total_deduct)
                except Exception as refund_error:
                    log.critical(
                        f"FAILED TO REFUND {total_deduct} NANO to user {user_id} "
                        f"after withdraw error: {refund_error}"
                    )
            return False, "", str(e)

    async def estimate_fee(self, token_info: dict = None) -> float:
        return 0.0
