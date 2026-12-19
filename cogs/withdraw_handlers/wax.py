# cogs/withdraw/wax.py - Retiros WAX
import asyncio
import hashlib
import httpx
from decimal import Decimal
from tools.wax_withdrawals import WaxJournal
from tools.wallet_channel_log import send_wallet_log
import logging
import os
import pyntelope
from dotenv import load_dotenv
from .base import BaseWithdraw

log = logging.getLogger("withdraw.wax")

load_dotenv()

WAX_ACCOUNT = os.getenv("WAX_ACCOUNT", "tempestgame1")
WAX_PRIVATE_KEY = os.getenv("WAX_PRIVATE_KEY")
GREYMASS_RPC = "https://wax.greymass.com"

class WaxWithdraw(BaseWithdraw):
    """Manejador de retiros WAX"""

    def __init__(self, bot, wallets_collection):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = "wax"

        self.journal = WaxJournal(bot.db)

    @staticmethod
    def _prepare(to_address, quantity_str, contract, memo):
        with httpx.Client(timeout=15) as client:
            net_temp = pyntelope.WaxMainnet(host=GREYMASS_RPC, client=client)
            action = pyntelope.Action(
                account=contract,
                name="transfer",
                data=[
                    pyntelope.Data(name="from", value=pyntelope.types.Name(WAX_ACCOUNT)),
                    pyntelope.Data(name="to", value=pyntelope.types.Name(to_address)),
                    pyntelope.Data(name="quantity", value=pyntelope.types.Asset(quantity_str)),
                    pyntelope.Data(name="memo", value=pyntelope.types.String(memo)),
                ],
                authorization=[pyntelope.Authorization(actor=WAX_ACCOUNT, permission="active")],
            )

            raw_transaction = pyntelope.Transaction(actions=[action])
            linked_transaction = raw_transaction.link(net=net_temp)
            signed_transaction = linked_transaction.sign(key=WAX_PRIVATE_KEY)

            return signed_transaction

    async def notify(self, row):
        await send_wallet_log(self.bot, "withdraw", row["user_id"], row["token"], row["amount"],
                              network=self.blockchain, tx_id=row["_id"], reference=row["reference"])
        await self.log_withdraw(row["user_id"], row["token"], float(row["amount"]),
                                0.0, row["address"], row["_id"], persist=False)

    async def execute_withdraw(self, user_id, to_address, amount, token_info, memo=None, *, reference):
        if not WAX_PRIVATE_KEY:
            return False, "", "WAX signing is unavailable."
        symbol = token_info["symbol"]
        contract = token_info.get("contract", "eosio.token")
        precision = int(token_info.get("precision", 8))
        value = Decimal(str(amount))
        if not value.is_finite() or value <= 0 or not 0 <= precision <= 18 or value != round(value, precision):
            return False, "", "Invalid amount or token precision."
        try:
            signed = await asyncio.to_thread(self._prepare, to_address, f"{value:.{precision}f} {symbol}",
                                             contract, memo or "Withdrawal successful. Thanks for using DTEMPEST!")
            tx_id = hashlib.sha256(bytes.fromhex(signed.pack())).hexdigest()
        except Exception as exc:
            log.warning("WAX preparation failed for %s (%s)", reference, type(exc).__name__)
            return False, "", "Could not prepare the transfer. Nothing was sent."
        row = {"_id": tx_id, "reference": reference, "token": symbol, "contract": contract,
               "sender": WAX_ACCOUNT, "address": to_address, "amount": str(amount), "user_id": user_id}
        try:
            await self.journal.reserve(row)
        except Exception as exc:
            log.warning("WAX reservation unavailable for %s (%s)", reference, type(exc).__name__)
            return False, "", "Reservation could not be verified. Check the receipt before retrying."
        try:
            if await self.journal.claim(row):
                payload = {"signatures": list(signed.signatures), "compression": 0,
                           "packed_context_free_data": "", "packed_trx": signed.pack()}
                async with httpx.AsyncClient(timeout=20) as client:
                    response = await client.post(GREYMASS_RPC + "/v1/chain/push_transaction", json=payload)
                    response.raise_for_status()
                    body = response.json()
                if (body.get("transaction_id") == tx_id and
                        body.get("processed", {}).get("receipt", {}).get("status") == "executed"):
                    if await self.journal.finish(row):
                        try:
                            await self.notify(row)
                        except Exception:
                            log.exception("WAX notification failed for %s", reference)
                        return True, tx_id, ""
        except Exception as exc:
            log.warning("WAX outcome pending for %s (%s)", reference, type(exc).__name__)
        return None, tx_id, "Balance reserved. Check View status before taking any further action."

    async def estimate_fee(self, token_info: dict = None) -> float:
        """WAX no tiene fee de red para tokens"""
        return 0.0
