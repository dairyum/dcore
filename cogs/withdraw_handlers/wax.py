# cogs/withdraw/wax.py - Retiros WAX
import asyncio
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
        super().__init__(bot, wallets_collection)
        self.blockchain = "wax"

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """Ejecuta retiro WAX"""
        if not WAX_PRIVATE_KEY:
            return False, "", "Bot WAX key no configurada"

        debited = False
        symbol = token_info.get('symbol', 'WAX')
        try:
            precision = token_info.get('precision', 8)
            contract = token_info.get('contract', 'eosio.token')

            # Use provided memo or default
            if memo is None or memo == "":
                memo = "Withdrawal successful. Thanks for using DTEMPEST!"

            # Reserva el balance atomicamente ANTES de transmitir la tx, para que
            # dos retiros concurrentes no puedan pasar ambos el chequeo de saldo.
            await self.debit_balance(user_id, symbol, amount)
            debited = True

            net_temp = pyntelope.Net(host=GREYMASS_RPC)
            quantity_str = f"{amount:.{precision}f} {symbol}"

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

            loop = asyncio.get_event_loop()
            resp = await loop.run_in_executor(None, signed_transaction.send)

            if resp and 'transaction_id' in resp:
                tx_id = resp['transaction_id']
                debited = False  # confirmado; nada que reembolsar
                # Log
                await self.log_withdraw(user_id, symbol, amount, 0.0, to_address, tx_id)
                return True, tx_id, ""
            else:
                await self.refund_balance(user_id, symbol, amount)
                debited = False
                error_msg = resp.get('error', str(resp)) if resp else "Unknown error"
                return False, "", f"Transaction failed: {error_msg}"

        except Exception as e:
            log.error(f"WAX withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, amount)
                except Exception as refund_error:
                    log.critical(f"FAILED TO REFUND {amount} {symbol} to user {user_id} after withdraw error: {refund_error}")
            return False, "", str(e)
    
    async def estimate_fee(self, token_info: dict = None) -> float:
        """WAX no tiene fee de red para tokens"""
        return 0.0
