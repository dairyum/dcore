# cogs/deposit_handlers/solana.py - Depositos Solana (direccion derivada por usuario)
import asyncio
import logging
from .base import BaseDeposit
from tools.solana_helper import (
    get_main_address,
    get_or_create_user_wallet,
    get_user_keypair,
    get_new_signatures,
    get_incoming_amount,
    sweep_user_wallet_to_main,
)

log = logging.getLogger("deposit.solana")


class SolanaDeposit(BaseDeposit):

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "solana"

    async def load_metadata(self):
        pass  # signature cursor is tracked per-user in the wallet doc itself

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"solana_address": {"$exists": True, "$ne": ""}})),
        )
        if not users:
            return

        for user_doc in users:
            uid = user_doc.get("user_id")
            address = user_doc.get("solana_address")
            if not uid or not address or uid == "bot":
                continue
            try:
                await self._check_and_sweep_user(loop, uid, address, user_doc)
            except Exception as e:
                log.warning(f"Solana check error for {address[:16]}...: {e}")
            await asyncio.sleep(0.3)

    async def _check_and_sweep_user(self, loop, uid, address, user_doc):
        last_sig = user_doc.get("solana_last_sig")

        entries = await loop.run_in_executor(None, get_new_signatures, address, last_sig, 50)
        # Newest-first from the RPC — process oldest-to-newest for stable ordering.
        entries = list(reversed(entries))

        credited_total = 0.0
        newest_sig = last_sig
        for entry in entries:
            sig = entry.get("signature")
            if not sig or entry.get("err") is not None:
                newest_sig = sig or newest_sig
                continue
            amount = await loop.run_in_executor(None, get_incoming_amount, sig, address)
            if amount > 0:
                credited_total += amount
            newest_sig = sig

        if entries and newest_sig != last_sig:
            # Either both writes happen, or the same batch can be read again.
            change = {"$set": {"solana_last_sig": newest_sig}}
            if credited_total > 0:
                change["$inc"] = {"SOL": round(credited_total, 9)}
            updated = await asyncio.to_thread(
                self.wallets.update_one,
                {"user_id": uid, "solana_address": address, "solana_last_sig": last_sig},
                change,
            )
            if not updated.modified_count:
                return
        else:
            return

        # The ten-minute sweep loop retries leftovers. An idle or outgoing
        # account does not need an additional getBalance on every scan.
        if credited_total <= 0:
            return
        amount = round(credited_total, 9)
        log.info(f"SOLANA DEPOSIT: +{amount:.9f} SOL | Address: {address[:16]}... | User: {uid}")

        token_info = {"symbol": "SOL", "precision": 9}
        extra = (
            f"Network: **Solana**\n"
            f"Address: {address}\n"
            f"[View on Solscan](https://solscan.io/account/{address})"
        )
        await self.notify_user(uid, "SOL", amount, token_info, extra)
        await self.log_deposit(uid, "SOL", amount, "", address)

        if uid != "bot" and user_doc.get("solana_seed_index", 0) != 0:
            try:
                sweep_result = await loop.run_in_executor(
                    None, sweep_user_wallet_to_main, self.wallets, uid,
                )
                if sweep_result.get("success"):
                    amt = sweep_result["amount"]
                    log.info(f"Swept {amt:.9f} SOL from user {uid} to main wallet")
                elif sweep_result.get("error") != "Balance too low to sweep":
                    log.debug(f"Sweep skipped for {uid}: {sweep_result.get('error')}")
            except Exception as sweep_err:
                log.warning(f"Sweep error for user {uid}: {sweep_err}")

    async def generate_address(self, user_id: str) -> tuple:
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: get_or_create_user_wallet(self.wallets, user_id)
        )

        address = user_doc.get("solana_address")
        if not address:
            raise ValueError(f"Failed to generate Solana address for user {user_id}")

        main_addr = await loop.run_in_executor(None, get_main_address)
        if main_addr and address == main_addr:
            log.critical(
                f"SECURITY: generate_address returned main wallet for user {user_id}! "
                f"Refusing to return main wallet address."
            )
            raise ValueError("Generated address matches main wallet. Contact admin.")

        return address, ""
