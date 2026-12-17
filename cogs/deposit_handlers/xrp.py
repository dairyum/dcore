# cogs/deposit_handlers/xrp.py - Depositos XRP (direccion compartida + destination tag)
import asyncio
import logging
import random
from .base import BaseDeposit
from tools.xrp_helper import get_hot_address, get_account_txs

log = logging.getLogger("deposit.xrp")


class XrpDeposit(BaseDeposit):
    """Manejador de depositos XRP. Usa una unica direccion (la hot wallet) mas
    un destination tag por usuario, igual que hacen los exchanges — abrir una
    cuenta nueva en el XRPL exige inmovilizar la reserva minima (1+ XRP), asi
    que no es viable generar una direccion por usuario."""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "xrp"
        self.processed_hashes = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"processed_xrp_deposits": {"$exists": True}})),
        )
        for doc in docs:
            self.processed_hashes.update(set(doc.get("processed_xrp_deposits", [])))
        log.info(f"Loaded {len(self.processed_hashes)} processed XRP deposits")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        try:
            hot_address = await loop.run_in_executor(None, get_hot_address)
        except ValueError:
            return  # XRP_SECRET not configured — feature inactive
        except Exception as e:
            # XRP_SECRET is set but isn't a valid XRPL seed (e.g. an address
            # was pasted in instead of the secret) — same as generate_address,
            # skip this cycle instead of spamming the log every 60s.
            log.error(f"XRP hot wallet misconfigured (XRP_SECRET invalid), skipping deposit check: {e}")
            return

        txs = await loop.run_in_executor(None, get_account_txs, hot_address, 50)
        if not txs:
            return

        for entry in txs:
            try:
                await self._process_tx(loop, hot_address, entry)
            except Exception as e:
                log.warning(f"XRP tx processing error: {e}")

    async def _process_tx(self, loop, hot_address, entry):
        tx_hash = entry.get("hash", "")
        if not tx_hash or tx_hash in self.processed_hashes:
            return

        if not entry.get("validated"):
            return

        meta = entry.get("meta") or {}
        if meta.get("TransactionResult") != "tesSUCCESS":
            return

        tx_json = entry.get("tx_json") or entry.get("tx") or {}
        if tx_json.get("TransactionType") != "Payment":
            return
        if tx_json.get("Destination") != hot_address:
            return

        amount_field = tx_json.get("Amount")
        if not isinstance(amount_field, str):
            return  # issued-currency payment (not native XRP) — not supported yet

        tag = tx_json.get("DestinationTag")
        if tag is None:
            return  # can't attribute this deposit to a user without a tag

        user_doc = await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"xrp_tag": int(tag)})
        )
        if not user_doc:
            return

        uid = user_doc["user_id"]
        amount = round(float(amount_field) / 1_000_000, 6)

        self.processed_hashes.add(tx_hash)
        await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": uid},
                {"$addToSet": {"processed_xrp_deposits": tx_hash}},
            ),
        )

        await self.credit_balance(uid, "XRP", amount)

        token_info = {"symbol": "XRP", "precision": 6}
        extra = (
            f"Network: **XRP Ledger**\n"
            f"Destination Tag: {tag}\n"
            f"[View on XRPScan](https://xrpscan.com/tx/{tx_hash})"
        )
        await self.notify_user(uid, "XRP", amount, token_info, extra, tx_id=tx_hash)
        await self.log_deposit(uid, "XRP", amount, tx_hash, hot_address)

    async def generate_address(self, user_id: str) -> tuple:
        """Devuelve (direccion compartida, destination tag del usuario)."""
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

        tag = user_doc.get("xrp_tag") if user_doc else None
        if not tag:
            tag = random.randint(100000, 999999999)
            await loop.run_in_executor(
                None,
                lambda: self.wallets.update_one(
                    {"user_id": user_id},
                    {"$set": {"xrp_tag": tag}},
                    upsert=True,
                ),
            )

        try:
            hot_address = await loop.run_in_executor(None, get_hot_address)
        except ValueError:
            raise
        except Exception as e:
            # Wallet.from_seed() raises xrpl's own XRPLAddressCodecException
            # (not ValueError) when XRP_SECRET is set but isn't a valid XRPL
            # seed — e.g. an address (starts with 'r') was pasted in instead
            # of the actual secret (starts with 's'). Convert it to the same
            # ValueError the router already knows how to show cleanly,
            # instead of letting a raw exception blow up the /deposit command.
            log.error(f"XRP hot wallet misconfigured (XRP_SECRET invalid): {e}")
            raise ValueError("XRP deposits are temporarily unavailable (hot wallet misconfigured). Contact support.")

        return hot_address, str(tag)
