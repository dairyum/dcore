# cogs/deposit_handlers/avalanche.py - Depositos Avalanche C-Chain (AVAX & ARC20)
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from web3 import Web3

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.evm_helper import get_or_create_user_wallet, get_main_wallet_address

log = logging.getLogger("deposit.avalanche")

AVALANCHE_RPC = os.getenv("AVALANCHE_RPC_URL", "https://api.avax.network/ext/bc/C/rpc")


class AvalancheDeposit(BaseDeposit):
    """Manejador de depositos AVAX y tokens ARC20 en Avalanche C-Chain"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "avalanche"
        self.w3 = Web3(Web3.HTTPProvider(AVALANCHE_RPC))
        self.processed_txs = set()

    async def load_metadata(self):
        """Carga TXs procesadas"""
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "avalanche_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed Avalanche TXs")

    async def check_deposits(self, users=None):
        """Loop principal para detectar depositos Avalanche"""
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        if users is None:
            users = await loop.run_in_executor(
                None,
                lambda: list(self.wallets.find({"address": {"$exists": True, "$ne": ""}}))
            )

        if not users:
            return

        log.debug(f"Avalanche: Checking {len(users)} address(es) for new deposits...")
        avax_tokens = [t for t in self.bot.tokens if t.get('blockchain') in ('avalanche', 'avax')]

        for user_doc in users:
            addr = user_doc.get("address")
            uid = user_doc.get("user_id")

            if not addr or not uid:
                continue

            try:
                await self._check_native_balance(addr, uid, user_doc)

                for token in avax_tokens:
                    if token.get('contract'):
                        await self._check_token_balance(addr, uid, token, user_doc)
            except Exception as e:
                log.error(f"Avalanche check error for {addr[:12]}...: {e}")

            await asyncio.sleep(0.3)

    async def _check_native_balance(self, address: str, user_id: str, user_doc: dict):
        """Check AVAX native balance on Avalanche"""
        loop = asyncio.get_event_loop()
        balance_wei = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.get_balance(Web3.to_checksum_address(address))
        )
        current_bal = float(self.w3.from_wei(balance_wei, 'ether'))

        sync_id = f"avalanche_{address.lower()}_AVAX"
        sync_doc = await loop.run_in_executor(
            None,
            lambda: self.sync_col.find_one({"_id": sync_id})
        )
        last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

        if current_bal > last_bal + 0.0001:
            amount = current_bal - last_bal

            if sync_doc or current_bal < 0.1:
                log.info(f"AVALANCHE AVAX DEPOSIT: +{amount:.8f} AVAX | Address: {address[:12]}... | User: {user_id}")
                await self.credit_balance(user_id, "AVAX", amount)

                token_info = {"symbol": "AVAX", "precision": 18}
                extra = f"Network: **Avalanche C-Chain**\nAddress: `{address}`\n[View on Snowtrace](https://snowtrace.io/address/{address})"
                await self.notify_user(user_id, "AVAX", amount, token_info, extra)
                await self.log_deposit(user_id, "AVAX", amount, "", address)

            await loop.run_in_executor(
                None,
                lambda: self.sync_col.update_one(
                    {"_id": sync_id},
                    {"$set": {"bal": current_bal, "last_update": datetime.now(timezone.utc)}},
                    upsert=True
                )
            )
        elif current_bal < last_bal:
            await loop.run_in_executor(
                None,
                lambda: self.sync_col.update_one(
                    {"_id": sync_id},
                    {"$set": {"bal": current_bal}},
                    upsert=True
                )
            )

    async def _check_token_balance(self, address: str, user_id: str, token_info: dict, user_doc: dict):
        """Check ARC20 token balance on Avalanche"""
        loop = asyncio.get_event_loop()
        symbol = token_info.get('symbol', '')
        contract_addr = token_info.get('contract', '')
        decimals = token_info.get('precision', 18)

        if not contract_addr:
            return

        abi = '[{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]'

        try:
            contract = self.w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=abi)
            balance_wei = await loop.run_in_executor(
                None,
                lambda: contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
            )
            current_bal = float(balance_wei) / (10 ** decimals)

            sync_id = f"avalanche_{address.lower()}_{symbol}"
            sync_doc = await loop.run_in_executor(
                None,
                lambda: self.sync_col.find_one({"_id": sync_id})
            )
            last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

            if current_bal > last_bal + 0.0001:
                amount = current_bal - last_bal
                log.info(f"AVALANCHE {symbol} DEPOSIT: +{amount:.6f} {symbol} | Address: {address[:12]}... | User: {user_id}")

                await self.credit_balance(user_id, symbol, amount)
                extra = f"Network: **Avalanche C-Chain**\nAddress: `{address}`\n[View on Snowtrace](https://snowtrace.io/address/{address})"
                await self.notify_user(user_id, symbol, amount, token_info, extra)
                await self.log_deposit(user_id, symbol, amount, "", address)

                await loop.run_in_executor(
                    None,
                    lambda: self.sync_col.update_one(
                        {"_id": sync_id},
                        {"$set": {"bal": current_bal, "last_update": datetime.now(timezone.utc)}},
                        upsert=True
                    )
                )
            elif current_bal < last_bal:
                await loop.run_in_executor(
                    None,
                    lambda: self.sync_col.update_one(
                        {"_id": sync_id},
                        {"$set": {"bal": current_bal}},
                        upsert=True
                    )
                )
        except Exception as e:
            log.warning(f"Error checking Avalanche {symbol} balance: {e}")

    async def generate_address(self, user_id: str) -> tuple:
        """Genera o recupera direccion EVM (compartida entre todas las
        cadenas EVM — misma direccion sirve para BNB/Polygon/Arbitrum/etc)"""
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: get_or_create_user_wallet(self.wallets, user_id)
        )

        addr = user_doc.get("address")
        if not addr:
            raise ValueError(f"Failed to generate EVM address for user {user_id}")

        main_addr = get_main_wallet_address()
        if main_addr and addr.lower() == main_addr.lower():
            log.critical(f"SECURITY: generate_address returned main wallet for user {user_id}! Refusing.")
            raise ValueError("Generated address matches main wallet. Contact admin.")

        return addr, ""
