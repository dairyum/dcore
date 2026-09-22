# cogs/withdraw/bnb.py - Retiros BNB (BSC)
#
# Signs from the shared master wallet (tools/evm_helper.py), not from the
# withdrawing user's own address — see cogs/withdraw_handlers/base.py for
# the full explanation of why.
import asyncio
import logging
from web3 import Web3
from .base import BaseWithdraw
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.evm_helper import get_main_wallet_address, get_main_wallet_key
from tools.fee_helper import native_fee_to_token

log = logging.getLogger("withdraw.bnb")

BSC_RPC = "https://bsc-dataseed.binance.org/"

class BnbWithdraw(BaseWithdraw):
    """Manejador de retiros BNB y tokens BEP20"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection)
        # BaseWithdraw's __init__ hardcodes blockchain="base" (it's the Base
        # chain's own handler) — override it so withdraw logs/transactions
        # are correctly tagged "bnb" instead of inheriting "base".
        self.blockchain = "bnb"
        self.w3 = Web3(Web3.HTTPProvider(BSC_RPC))
        self._withdraw_lock = asyncio.Lock()

    async def _get_token_balance(self, address: str, contract_addr: str, token_info: dict) -> float:
        loop = asyncio.get_event_loop()
        abi = '[{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]'
        contract = self.w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=abi)
        balance_raw = await loop.run_in_executor(
            None, lambda: contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
        )
        decimals = token_info.get('precision', 18)
        return float(balance_raw) / (10 ** decimals)

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """Ejecuta retiro BNB o BEP20 desde la wallet principal"""
        debited = False
        symbol = None
        total_deducted = 0.0
        try:
            if not Web3.is_address(to_address):
                return False, "", "Direccion invalida"
            to_address = Web3.to_checksum_address(to_address)

            main_address = get_main_wallet_address()
            if not main_address:
                return False, "", "Hot wallet not configured (EVM_SEED missing). Contact support."
            main_address = Web3.to_checksum_address(main_address)

            symbol = token_info.get('symbol', 'BNB')
            contract_addr = token_info.get('contract')

            # Estimar fee
            fee = await self.estimate_fee(token_info)
            if fee is None:
                return False, "", "Could not price the network fee right now (price data unavailable). Try again shortly."
            total_deducted = amount + fee

            # Reserva el balance atomicamente ANTES de transmitir la tx, para que
            # dos retiros concurrentes no puedan pasar ambos el chequeo de saldo.
            await self.debit_balance(user_id, symbol, total_deducted)
            debited = True

            loop = asyncio.get_event_loop()
            async with self._withdraw_lock:
                if contract_addr:
                    hot_balance = await self._get_token_balance(main_address, contract_addr, token_info)
                else:
                    balance_wei = await loop.run_in_executor(None, lambda: self.w3.eth.get_balance(main_address))
                    hot_balance = float(Web3.from_wei(balance_wei, 'ether'))

                if hot_balance + 1e-9 < (amount if contract_addr else total_deducted):
                    await self.refund_balance(user_id, symbol, total_deducted)
                    debited = False
                    log.error(f"BNB HOT WALLET INSUFFICIENT: requested={amount}, available={hot_balance}, user={user_id}")
                    return False, "", "BNB hot wallet has insufficient funds. Contact support."

                private_key = get_main_wallet_key()
                if contract_addr:
                    # Retiro de token BEP20
                    tx_hash = await self._send_token(main_address, to_address, private_key, contract_addr, amount, token_info)
                else:
                    # Retiro de BNB nativo
                    tx_hash = await self._send_native(main_address, to_address, private_key, amount)

            if tx_hash:
                debited = False  # confirmado; nada que reembolsar
                # Log
                await self.log_withdraw(user_id, symbol, amount, fee, to_address, tx_hash)

                return True, tx_hash, ""
            else:
                await self.refund_balance(user_id, symbol, total_deducted)
                debited = False
                return False, "", "Error al enviar transaccion"

        except Exception as e:
            log.error(f"BNB withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, total_deducted)
                except Exception as refund_error:
                    log.critical(f"FAILED TO REFUND {total_deducted} {symbol} to user {user_id} after withdraw error: {refund_error}")
            return False, "", str(e)
    
    async def estimate_fee(self, token_info: dict = None):
        """Estima el fee de red EN VIVO (gas price actual de BSC), y si
        token_info es un token con contrato (no BNB nativo), lo convierte a
        unidades de ESE token via precio USD en vivo. Devuelve None si no se
        pudo convertir con seguridad (sin datos de precio)."""
        loop = asyncio.get_event_loop()
        contract_addr = token_info.get('contract') if token_info else None
        gas_limit = 100000 if contract_addr else 21000  # matches _send_token/_send_native

        try:
            gas_price = await loop.run_in_executor(None, lambda: self.w3.eth.gas_price)
            fee_wei = gas_price * gas_limit
            fee_bnb = float(Web3.from_wei(fee_wei, 'ether'))
            if fee_bnb == 0:
                fee_bnb = 0.001
        except Exception:
            fee_bnb = 0.001

        if not contract_addr:
            return fee_bnb

        return await native_fee_to_token(self.bot, "BNB", fee_bnb, token_info)
    
    async def _send_native(self, from_address: str, to_address: str, private_key: str, amount: float) -> str:
        """Envia BNB nativo"""
        loop = asyncio.get_event_loop()
        
        # Obtener nonce
        nonce = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.get_transaction_count(from_address)
        )
        gas_price = await loop.run_in_executor(None, lambda: self.w3.eth.gas_price)

        # Construir transaccion
        tx = {
            'nonce': nonce,
            'to': to_address,
            'value': self.w3.to_wei(amount, 'ether'),
            'gas': 21000,
            'gasPrice': gas_price,
            'chainId': 56  # BSC Mainnet
        }
        
        # Firmar y enviar
        signed_tx = self.w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        )
        
        return self.w3.to_hex(tx_hash)
    
    async def _send_token(self, from_address: str, to_address: str, private_key: str, contract_addr: str, amount: float, token_info: dict) -> str:
        """Envia token BEP20"""
        loop = asyncio.get_event_loop()
        
        # ABI para transfer
        abi = '''[
            {"constant":false,"inputs":[{"name":"_to","type":"address"},{"name":"_value","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"type":"function"},
            {"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}
        ]'''
        
        contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(contract_addr),
            abi=abi
        )
        
        decimals = token_info.get('precision', 18)
        amount_wei = int(amount * (10 ** decimals))
        
        gas_price = await loop.run_in_executor(None, lambda: self.w3.eth.gas_price)

        # Construir data de transfer
        transfer_data = contract.functions.transfer(to_address, amount_wei).build_transaction({
            'from': from_address,
            'gas': 100000,
            'gasPrice': gas_price,
            'nonce': await loop.run_in_executor(None, lambda: self.w3.eth.get_transaction_count(from_address)),
            'chainId': 56
        })
        
        # Firmar y enviar
        signed_tx = self.w3.eth.account.sign_transaction(transfer_data, private_key)
        tx_hash = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        )
        
        return self.w3.to_hex(tx_hash)
