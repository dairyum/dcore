# cogs/withdraw_handlers/solana.py - Retiros Solana
import asyncio
import logging
import math
from datetime import datetime, timezone
from tools.solana_helper import get_main_wallet, get_main_address, send_sol, check_balance, TX_FEE_LAMPORTS, LAMPORTS_PER_SOL

log = logging.getLogger("withdraw.solana")

_solana_withdraw_lock = asyncio.Lock()


class SolanaWithdraw:

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "solana"

    async def get_user_wallet(self, user_id: str) -> dict:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def get_balance(self, user_id: str, symbol: str = "SOL") -> float:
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
                {"$inc": {"SOL": amount}},
            ),
        )
        if result.matched_count == 0:
            log.critical(f"FAILED TO REFUND {amount} SOL: user {user_id} not found")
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
                "blockchain": "solana",
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (solana withdraw): {e}")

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
                    "blockchain": "solana",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }),
            )

        if hasattr(self.bot, "log_transaction_event"):
            await self.bot.log_transaction_event(user_id, "withdraw", symbol, amount, tx_hash=tx_hash)

        log.info(f"SOLANA WITHDRAW: {amount} {symbol} -> {to_address} | User {user_id} | TX: {tx_hash}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        debited = False
        normalized_amount = 0.0
        try:
            loop = asyncio.get_running_loop()

            if not isinstance(to_address, str) or not (32 <= len(to_address) <= 44):
                return False, "", "Invalid Solana address"
            try:
                from solders.pubkey import Pubkey
                Pubkey.from_string(to_address)
            except Exception:
                return False, "", "Invalid Solana address"

            amount = float(amount)
            if not math.isfinite(amount) or amount <= 0:
                return False, "", "Withdrawal amount must be greater than zero"

            normalized_amount = round(amount, 9)
            if normalized_amount <= 0 or abs(amount - normalized_amount) > 1e-12:
                return False, "", "SOL withdrawals support a maximum of 9 decimal places"

            fee = TX_FEE_LAMPORTS / LAMPORTS_PER_SOL
            total_deduct = round(normalized_amount, 9)

            await self.debit_balance(user_id, "SOL", total_deduct)
            debited = True

            async with _solana_withdraw_lock:
                main_wallet = await loop.run_in_executor(None, get_main_wallet)
                main_address = await loop.run_in_executor(None, get_main_address)
                hot_balance = await loop.run_in_executor(None, check_balance, main_address)

                if hot_balance - fee < total_deduct:
                    await self.refund_balance(user_id, total_deduct)
                    debited = False
                    log.error(
                        f"SOLANA HOT WALLET INSUFFICIENT: requested={total_deduct:.9f}, "
                        f"available={hot_balance:.9f}, user={user_id}"
                    )
                    return False, "", "Solana hot wallet has insufficient funds. Contact support."

                send_result = await loop.run_in_executor(
                    None, lambda: send_sol(main_wallet, to_address, total_deduct)
                )

            if send_result.get("success"):
                tx_hash = send_result["hash"]
                debited = False
                try:
                    await self.log_withdraw(user_id, "SOL", total_deduct, fee, to_address, tx_hash)
                except Exception as log_error:
                    log.error(f"Solana withdrawal sent but post-send logging failed: {log_error}")
                return True, tx_hash, ""

            if send_result.get("pending"):
                # Submitted but confirmation timed out — don't refund blindly,
                # it may still land; surface it for manual/admin follow-up.
                log.critical(
                    f"SOLANA WITHDRAW UNCONFIRMED: user={user_id}, amount={total_deduct}, "
                    f"sig={send_result.get('hash')}. NOT auto-refunding — verify on-chain first."
                )
                debited = False
                return False, send_result.get("hash", ""), "Transaction submitted but confirmation timed out. Contact support before retrying."

            await self.refund_balance(user_id, total_deduct)
            debited = False
            error_msg = send_result.get("error", "Unknown send error")
            return False, "", f"Transaction failed: {error_msg}"

        except Exception as e:
            log.error(f"Solana withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, total_deduct)
                except Exception as refund_error:
                    log.critical(
                        f"FAILED TO REFUND {total_deduct} SOL to user {user_id} "
                        f"after withdraw error: {refund_error}"
                    )
            return False, "", str(e)

    async def estimate_fee(self, token_info: dict = None) -> float:
        return TX_FEE_LAMPORTS / LAMPORTS_PER_SOL
