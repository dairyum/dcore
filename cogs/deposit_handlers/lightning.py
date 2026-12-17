# cogs/deposit_handlers/lightning.py - Depositos Bitcoin Lightning Network (BTC / Sats)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.lightning_helper import create_invoice, check_invoice_status, sats_to_btc, btc_to_sats

log = logging.getLogger("deposit.lightning")

# Switch global para activar o desactivar Bitcoin Lightning
ENABLE_LIGHTNING = os.getenv("ENABLE_LIGHTNING", "false").lower() == "true"


class LightningDeposit(BaseDeposit):
    """Manejador de depositos Bitcoin Lightning Network"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "lightning"
        self.invoices_col = bot.db["lightning_invoices"] if hasattr(bot, "db") else None
        self.processed_hashes = set()

    def _ensure_col(self):
        if self.invoices_col is None and hasattr(self.bot, "db"):
            self.invoices_col = self.bot.db["lightning_invoices"]
        return self.invoices_col

    async def load_metadata(self):
        """Carga hashes de invoices ya procesados"""
        if not ENABLE_LIGHTNING:
            return
        col = self._ensure_col()
        if col is None:
            return
        loop = asyncio.get_event_loop()
        paid_docs = await loop.run_in_executor(
            None,
            lambda: list(col.find({"status": "paid"}, {"payment_hash": 1}))
        )
        for doc in paid_docs:
            self.processed_hashes.add(doc.get("payment_hash", ""))
        log.info(f"Loaded {len(self.processed_hashes)} settled Lightning invoices")

    async def check_deposits(self):
        """Loop principal para verificar invoices de Lightning pendientes"""
        if not ENABLE_LIGHTNING or not self.bot.is_ready():
            return

        col = self._ensure_col()
        if col is None:
            return

        loop = asyncio.get_event_loop()
        pending_invoices = await loop.run_in_executor(
            None,
            lambda: list(col.find({"status": "pending"}).limit(50))
        )

        if not pending_invoices:
            return

        for inv in pending_invoices:
            checking_id = inv.get("checking_id") or inv.get("payment_hash")
            payment_hash = inv.get("payment_hash")
            user_id = inv.get("user_id")
            amount_btc = inv.get("amount_btc", 0.0)
            amount_sats = inv.get("amount_sats", 0)

            if not checking_id or payment_hash in self.processed_hashes:
                continue

            try:
                status = await check_invoice_status(checking_id)
                if status.get("paid"):
                    log.info(f"LIGHTNING DEPOSIT CONFIRMED: +{amount_btc:.8f} BTC ({amount_sats} Sats) -> User {user_id}")

                    # Acreditar balance en BTC
                    await self.credit_balance(user_id, "BTC", amount_btc)

                    # Notificar al usuario
                    token_info = {"symbol": "BTC", "precision": 8}
                    extra = (
                        f"Network: **Bitcoin Lightning Network ⚡**\n"
                        f"Amount: **{amount_sats:,} Sats** (`{amount_btc:.8f} BTC`)\n"
                        f"Payment Hash: `{payment_hash}`"
                    )
                    await self.notify_user(user_id, "BTC", amount_btc, token_info, extra, tx_id=payment_hash)
                    await self.log_deposit(user_id, "BTC", amount_btc, payment_hash, "Lightning Network")

                    # Marcar invoice como pagado
                    self.processed_hashes.add(payment_hash)
                    await loop.run_in_executor(
                        None,
                        lambda: col.update_one(
                            {"payment_hash": payment_hash},
                            {"$set": {
                                "status": "paid",
                                "paid_at": datetime.now(timezone.utc).isoformat(),
                                "preimage": status.get("preimage", "")
                            }}
                        )
                    )
            except Exception as e:
                log.warning(f"Error checking Lightning invoice {checking_id[:12]}: {e}")

    async def generate_address(self, user_id: str, amount_sats: int = 1000) -> tuple:
        """
        Genera un nuevo invoice Lightning BOLT11 para el usuario.
        Retorna (payment_request, payment_hash)
        """
        if not ENABLE_LIGHTNING:
            return "⚠️ Bitcoin (Lightning) deposits are temporarily paused for maintenance. Please check back later!", ""

        col = self._ensure_col()
        loop = asyncio.get_event_loop()

        res = await create_invoice(amount_sats=amount_sats, memo=f"DCORE Deposit", user_id=user_id)
        if res.get("success"):
            payment_request = res.get("payment_request")
            payment_hash = res.get("payment_hash")
            checking_id = res.get("checking_id")

            if col is not None:
                await loop.run_in_executor(
                    None,
                    lambda: col.insert_one({
                        "user_id": user_id,
                        "payment_hash": payment_hash,
                        "payment_request": payment_request,
                        "checking_id": checking_id,
                        "amount_sats": amount_sats,
                        "amount_btc": sats_to_btc(amount_sats),
                        "status": "pending",
                        "created_at": datetime.now(timezone.utc).isoformat()
                    })
                )

            return payment_request, payment_hash

        return "Error creating Lightning invoice", ""
