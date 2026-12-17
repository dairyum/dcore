# cogs/deposit_handlers/stellar.py - Depositos Stellar (direccion compartida + memo ID)
import asyncio
import logging
import random
from .base import BaseDeposit
from tools.stellar_helper import get_hot_address, get_recent_payments, get_transaction_memo

log = logging.getLogger("deposit.stellar")


class StellarDeposit(BaseDeposit):
    """Manejador de depositos Stellar. Usa una unica direccion (la hot wallet)
    mas un memo ID por usuario — igual que XRP, abrir una cuenta nueva en
    Stellar exige inmovilizar la reserva minima (1+ XLM), asi que no es
    viable generar una direccion por usuario."""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "stellar"
        self.processed_hashes = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"processed_stellar_deposits": {"$exists": True}})),
        )
        for doc in docs:
            self.processed_hashes.update(set(doc.get("processed_stellar_deposits", [])))
        log.info(f"Loaded {len(self.processed_hashes)} processed Stellar deposits")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        try:
            hot_address = await loop.run_in_executor(None, get_hot_address)
        except ValueError:
            return  # STELLAR_SECRET not configured — feature inactive

        payments = await loop.run_in_executor(None, get_recent_payments, hot_address, 50)
        if not payments:
            return

        for record in payments:
            try:
                await self._process_payment(loop, hot_address, record)
            except Exception as e:
                log.warning(f"Stellar payment processing error: {e}")

    async def _process_payment(self, loop, hot_address, record):
        tx_hash = record.get("transaction_hash", "")
        if not tx_hash or tx_hash in self.processed_hashes:
            return

        if record.get("type") != "payment":
            return
        if record.get("asset_type") != "native":
            return  # issued asset payment — not supported yet
        if record.get("to") != hot_address:
            return

        memo_type, memo = await loop.run_in_executor(None, get_transaction_memo, tx_hash)
        if memo_type != "id" or memo is None:
            return  # can't attribute this deposit to a user without an ID memo

        try:
            memo_id = int(memo)
        except (TypeError, ValueError):
            return

        user_doc = await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"stellar_memo": memo_id})
        )
        if not user_doc:
            return

        uid = user_doc["user_id"]
        amount = round(float(record.get("amount", "0")), 7)
        if amount <= 0:
            return

        self.processed_hashes.add(tx_hash)
        await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": uid},
                {"$addToSet": {"processed_stellar_deposits": tx_hash}},
            ),
        )

        await self.credit_balance(uid, "XLM", amount)

        token_info = {"symbol": "XLM", "precision": 7}
        extra = (
            f"Network: **Stellar**\n"
            f"Memo ID: {memo_id}\n"
            f"[View on StellarExpert](https://stellar.expert/explorer/public/tx/{tx_hash})"
        )
        await self.notify_user(uid, "XLM", amount, token_info, extra, tx_id=tx_hash)
        await self.log_deposit(uid, "XLM", amount, tx_hash, hot_address)

    async def generate_address(self, user_id: str) -> tuple:
        """Devuelve (direccion compartida, memo ID del usuario)."""
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

        memo_id = user_doc.get("stellar_memo") if user_doc else None
        if not memo_id:
            memo_id = random.randint(100000, 999999999)
            await loop.run_in_executor(
                None,
                lambda: self.wallets.update_one(
                    {"user_id": user_id},
                    {"$set": {"stellar_memo": memo_id}},
                    upsert=True,
                ),
            )

        hot_address = await loop.run_in_executor(None, get_hot_address)
        return hot_address, str(memo_id)
