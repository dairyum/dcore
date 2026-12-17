# cogs/withdraw/base.py - EVM Withdraw Handler (Generic for Base, Ethereum, etc.)
#
# Withdrawals sign and send from the shared master wallet (tools/evm_helper.py,
# index 0 — same one deposits get swept into), not from the withdrawing
# user's own individually-derived address. That address is just a deposit
# collection point; it's never expected to hold funds to send from once
# swept, so signing from there for withdrawals never actually worked once
# real sweeping was in place. This matches the same "withdraw from the hot
# wallet" pattern already used for Nano/Banano/LTC.
import asyncio
import logging
from web3 import Web3
from web3.middleware import geth_poa_middleware
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.evm_helper import get_main_wallet_address, get_main_wallet_key
from tools.fee_helper import native_fee_to_token

log = logging.getLogger("withdraw.evm")


class EvmWithdraw:
    """Manejador generico de retiros EVM (Base, Ethereum, Arbitrum, etc.)"""

    NETWORKS = {
        "base": {
            # Base's own free public RPC — was hardcoded to require a paid
            # Alchemy key (ALCHEMY_BASE_KEY, never configured) with no
            # fallback, silently disabling Base withdrawals entirely. Every
            # other EVM chain here uses a free public endpoint by default.
            "rpc": os.getenv("BASE_RPC_URL", "https://mainnet.base.org"),
            "chain_id": 8453,
            "native_symbol": "ETH",
            "explorer": "https://basescan.org/tx/{}",
            "gas_price": 0.001,
        },
        "ethereum": {
            "rpc": "https://eth.llamarpc.com",
            "chain_id": 1,
            "native_symbol": "ETH",
            "explorer": "https://etherscan.io/tx/{}",
            "gas_price": 20
        },
        "base-sepolia": {
            "rpc": "https://sepolia.base.org",
            "chain_id": 84532,
            "native_symbol": "ETH",
            "explorer": "https://sepolia.basescan.org/tx/{}",
            "gas_price": 0.001
        },
        "arbitrum": {
            "rpc": "https://arb1.arbitrum.io/rpc",
            "chain_id": 42161,
            "native_symbol": "ETH",
            "explorer": "https://arbiscan.io/tx/{}",
            "gas_price": 0.1
        },
        "optimism": {
            "rpc": "https://mainnet.optimism.io",
            "chain_id": 10,
            "native_symbol": "ETH",
            "explorer": "https://optimistic.etherscan.io/tx/{}",
            "gas_price": 0.001
        },
        "avalanche": {
            "rpc": "https://api.avax.network/ext/bc/C/rpc",
            "chain_id": 43114,
            "native_symbol": "AVAX",
            "explorer": "https://snowtrace.io/tx/{}",
            "gas_price": 25
        },
        "sonic": {
            "rpc": "https://rpc.soniclabs.com",
            "chain_id": 146,
            "native_symbol": "S",
            "explorer": "https://sonicscan.org/tx/{}",
            "gas_price": 1
        },
        "fantom": {
            "rpc": "https://rpc.ftm.tools/",
            "chain_id": 250,
            "native_symbol": "FTM",
            "explorer": "https://ftmscan.com/tx/{}",
            "gas_price": 20
        }
    }

    def __init__(self, bot, wallets_collection, blockchain="base"):
        self.bot = bot
        self.wallets = wallets_collection
        self.blockchain = blockchain.lower()

        if self.blockchain not in self.NETWORKS:
            raise ValueError(f"Blockchain {blockchain} not supported. Supported: {list(self.NETWORKS.keys())}")

        self.config = self.NETWORKS[self.blockchain]
        self.w3 = self._init_web3()
        # The main wallet can only have one pending nonce at a time — serialize
        # sends on this chain so concurrent withdrawals can't reuse a nonce.
        self._withdraw_lock = asyncio.Lock()

    def _init_web3(self):
        """Inicializa conexion Web3"""
        rpc_url = self.config["rpc"]

        if "{}" in rpc_url:
            key_env = self.config.get("alchemy_key_env", "ALCHEMY_BASE_KEY")
            key = os.getenv(key_env, "")
            rpc_url = rpc_url.format(key)

        w3 = Web3(Web3.HTTPProvider(rpc_url))

        if self.config["chain_id"] not in [1, 43114]:
            w3.middleware_onion.inject(geth_poa_middleware, layer=0)

        return w3

    async def get_user_wallet(self, user_id: str) -> dict:
        """Obtiene el documento de wallet del usuario"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def get_balance(self, user_id: str, symbol: str) -> float:
        """Obtiene el balance de un token del usuario"""
        wallet = await self.get_user_wallet(user_id)
        if not wallet:
            return 0.0
        return float(wallet.get(symbol, 0.0))

    async def debit_balance(self, user_id: str, symbol: str, amount: float):
        """Descuenta balance del usuario atomicamente (previene saldo negativo).
        Debe llamarse ANTES de transmitir la transaccion, para reservar el saldo
        y evitar que dos retiros concurrentes pasen ambos el chequeo de balance."""
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id, symbol: {"$gte": amount}},
                {"$inc": {symbol: -amount}}
            )
        )
        if result.modified_count == 0:
            raise ValueError(f"Insufficient {symbol} balance for user {user_id}")

    async def refund_balance(self, user_id: str, symbol: str, amount: float):
        """Restaura un balance previamente reservado por debit_balance cuando el
        envio on-chain falla o nunca llega a ejecutarse."""
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.wallets.update_one(
                {"user_id": user_id},
                {"$inc": {symbol: amount}}
            )
        )
        if result.matched_count == 0:
            log.critical(f"FAILED TO REFUND {amount} {symbol}: user {user_id} not found")
        return result.matched_count > 0

    async def log_withdraw(self, user_id: str, symbol: str, amount: float, fee: float, to_address: str, tx_id: str, *, persist=True):
        """Registra el retiro en logs"""
        from datetime import datetime, timezone

        if hasattr(self.bot, 'track_token_flow'):
            await self.bot.track_token_flow(symbol, amount, "out")

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "withdraw", {
                "user_id": user_id,
                "amount": amount,
                "symbol": symbol,
                "to_address": to_address or "",
                "tx_id": tx_id or "",
                "blockchain": getattr(self, "blockchain", "evm"),
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (withdraw): {e}")

        if persist and hasattr(self.bot, 'transactions_collection'):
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
                    "tx_id": tx_id,
                    "blockchain": self.blockchain,
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })
            )

        log.info(f"{self.blockchain.upper()} WITHDRAW: {amount} {symbol} + fee {fee} -> {to_address} | User {user_id}")

    async def execute_withdraw(self, user_id: str, to_address: str, amount: float, token_info: dict, memo: str = None) -> tuple:
        """Ejecuta retiro en la blockchain EVM, firmado desde la wallet
        principal (no desde la direccion individual del usuario)."""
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

            symbol = token_info.get('symbol', self.config['native_symbol'])
            contract_addr = token_info.get('contract')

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
                # Verify the hot wallet can actually cover this before signing —
                # same "fail with a clear message, don't just throw" pattern
                # used for the Nano/LTC hot wallets.
                if contract_addr:
                    hot_balance = await self._get_token_balance(main_address, contract_addr, token_info)
                else:
                    balance_wei = await loop.run_in_executor(None, lambda: self.w3.eth.get_balance(main_address))
                    hot_balance = float(Web3.from_wei(balance_wei, 'ether'))

                if hot_balance + 1e-9 < (amount if contract_addr else total_deducted):
                    await self.refund_balance(user_id, symbol, total_deducted)
                    debited = False
                    log.error(
                        f"{self.blockchain.upper()} HOT WALLET INSUFFICIENT: requested={amount}, "
                        f"available={hot_balance}, user={user_id}"
                    )
                    return False, "", f"{self.blockchain.upper()} hot wallet has insufficient funds. Contact support."

                private_key = get_main_wallet_key()
                if contract_addr:
                    tx_hash = await self._send_token(main_address, to_address, private_key, contract_addr, amount, token_info)
                else:
                    tx_hash = await self._send_native(main_address, to_address, private_key, amount)

            if tx_hash:
                debited = False  # confirmado; nada que reembolsar
                await self.log_withdraw(user_id, symbol, amount, fee, to_address, tx_hash)
                return True, tx_hash, ""
            else:
                await self.refund_balance(user_id, symbol, total_deducted)
                debited = False
                return False, "", "Error al enviar transaccion"

        except Exception as e:
            log.error(f"{self.blockchain.upper()} withdraw error: {e}")
            if debited:
                try:
                    await self.refund_balance(user_id, symbol, total_deducted)
                except Exception as refund_error:
                    log.critical(f"FAILED TO REFUND {total_deducted} {symbol} to user {user_id} after withdraw error: {refund_error}")
            return False, "", str(e)

    async def _get_token_balance(self, address: str, contract_addr: str, token_info: dict) -> float:
        loop = asyncio.get_event_loop()
        abi = '[{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]'
        contract = self.w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=abi)
        balance_raw = await loop.run_in_executor(
            None, lambda: contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
        )
        decimals = token_info.get('precision', 18)
        return float(balance_raw) / (10 ** decimals)

    async def estimate_fee(self, token_info: dict = None):
        """Estima el fee de red EN VIVO (gas price actual de la cadena), y si
        token_info es un token con contrato (no el coin nativo), lo convierte
        a unidades de ESE token via precio USD en vivo — es lo que realmente
        se le cobra al usuario. Devuelve None si no se pudo convertir con
        seguridad (sin datos de precio), nunca un numero en la unidad
        equivocada."""
        loop = asyncio.get_event_loop()
        contract_addr = token_info.get('contract') if token_info else None
        gas_limit = 100000 if contract_addr else 21000  # matches _send_token/_send_native

        try:
            gas_price = await loop.run_in_executor(None, lambda: self.w3.eth.gas_price)
            fee_wei = gas_price * gas_limit
            fee_native = float(Web3.from_wei(fee_wei, 'ether'))
            if fee_native == 0:
                fee_native = self.config.get("gas_price", 0.001)
        except Exception:
            fee_native = self.config.get("gas_price", 0.001)

        if not contract_addr:
            return fee_native

        return await native_fee_to_token(self.bot, self.config['native_symbol'], fee_native, token_info)

    async def _send_native(self, from_address: str, to_address: str, private_key: str, amount: float) -> str:
        """Envia token nativo (ETH, AVAX, etc.)"""
        loop = asyncio.get_event_loop()

        nonce = await loop.run_in_executor(
            None, lambda: self.w3.eth.get_transaction_count(from_address)
        )

        gas_price = await loop.run_in_executor(
            None, lambda: self.w3.eth.gas_price
        )

        tx = {
            'nonce': nonce,
            'to': to_address,
            'value': self.w3.to_wei(amount, 'ether'),
            'gas': 21000,
            'gasPrice': gas_price,
            'chainId': self.config['chain_id']
        }

        signed_tx = self.w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = await loop.run_in_executor(
            None, lambda: self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        )

        return self.w3.to_hex(tx_hash)

    async def _send_token(self, from_address: str, to_address: str, private_key: str, contract_addr: str, amount: float, token_info: dict) -> str:
        """Envia token ERC20"""
        loop = asyncio.get_event_loop()

        abi = '''[
        {"constant":false,"inputs":[{"name":"_to","type":"address"},{"name":"_value","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"type":"function"},
        {"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"},
        {"constant":true,"inputs":[],"name":"decimals","outputs":[{"name":"","type":"uint8"}],"type":"function"}
        ]'''

        contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(contract_addr),
            abi=abi
        )

        decimals = token_info.get('precision', 18)
        amount_wei = int(amount * (10 ** decimals))

        gas_price = await loop.run_in_executor(
            None, lambda: self.w3.eth.gas_price
        )

        transfer_data = contract.functions.transfer(to_address, amount_wei).build_transaction({
            'from': from_address,
            'gas': 100000,
            'gasPrice': gas_price,
            'nonce': await loop.run_in_executor(None, lambda: self.w3.eth.get_transaction_count(from_address)),
            'chainId': self.config['chain_id']
        })

        signed_tx = self.w3.eth.account.sign_transaction(transfer_data, private_key)
        tx_hash = await loop.run_in_executor(
            None, lambda: self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        )

        return self.w3.to_hex(tx_hash)

    def get_explorer_url(self, tx_hash: str) -> str:
        """Retorna URL del explorer para la transaccion"""
        return self.config.get("explorer", "").format(tx_hash)


class BaseWithdraw(EvmWithdraw):
    """Handler especifico para Base"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="base")


class EthereumWithdraw(EvmWithdraw):
    """Handler especifico para Ethereum"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="ethereum")


class ArbitrumWithdraw(EvmWithdraw):
    """Handler especifico para Arbitrum"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="arbitrum")


class OptimismWithdraw(EvmWithdraw):
    """Handler especifico para Optimism"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="optimism")


class AvalancheWithdraw(EvmWithdraw):
    """Handler especifico para Avalanche"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="avalanche")


class SonicWithdraw(EvmWithdraw):
    """Handler especifico para Sonic"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="sonic")


class FantomWithdraw(EvmWithdraw):
    """Handler especifico para Fantom"""

    def __init__(self, bot, wallets_collection):
        super().__init__(bot, wallets_collection, blockchain="fantom")