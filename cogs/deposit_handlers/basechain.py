# cogs/deposit_handlers/basechain.py - Depositos Base (ETH & ERC20)
#
# Named basechain.py, not base.py, to avoid colliding with the abstract
# BaseDeposit class file (cogs/deposit_handlers/base.py) also in this folder.
#
# withdraw_handlers/base.py already had a NETWORKS["base"] config and a
# BaseWithdraw class ready to go, but nothing on the deposit side and
# neither router actually imported/wired it — Base deposits/withdrawals were
# dormant until now.
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from web3 import Web3

from .base import BaseDeposit

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.evm_helper import get_or_create_user_wallet, get_main_wallet_address

log = logging.getLogger("deposit.base")

BASE_RPC = os.getenv("BASE_RPC_URL", "https://mainnet.base.org")


class BasechainDeposit(BaseDeposit):
    """Manejador de depositos ETH y tokens ERC20 en Base"""

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "base"
        self.w3 = Web3(Web3.HTTPProvider(BASE_RPC))
        self.processed_txs = set()

    async def load_metadata(self):
        """Carga TXs procesadas"""
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "base_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed Base TXs")

    async def check_deposits(self, users=None):
        """Loop principal para detectar depositos Base"""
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

        log.debug(f"Base: Checking {len(users)} address(es) for new deposits...")
        base_tokens = [t for t in self.bot.tokens if t.get('blockchain') == 'base']

        for user_doc in users:
            addr = user_doc.get("address")
            uid = user_doc.get("user_id")

            if not addr or not uid:
                continue

            try:
                await self._check_native_balance(addr, uid, user_doc)

                for token in base_tokens:
                    if token.get('contract'):
                        await self._check_token_balance(addr, uid, token, user_doc)
            except Exception as e:
                log.error(f"Base check error for {addr[:12]}...: {e}")

            await asyncio.sleep(0.3)

    async def _check_native_balance(self, address: str, user_id: str, user_doc: dict):
        """Check ETH native balance on Base"""
        loop = asyncio.get_event_loop()
        balance_wei = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.get_balance(Web3.to_checksum_address(address))
        )
        current_bal = float(self.w3.from_wei(balance_wei, 'ether'))

        sync_id = f"base_{address.lower()}_ETH"
        sync_doc = await loop.run_in_executor(
            None,
            lambda: self.sync_col.find_one({"_id": sync_id})
        )
        last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

        if current_bal > last_bal + 0.00005:
            amount = current_bal - last_bal

            if sync_doc or current_bal < 0.1:
                log.info(f"BASE ETH DEPOSIT: +{amount:.8f} ETH | Address: {address[:12]}... | User: {user_id}")
                await self.credit_balance(user_id, "ETH", amount)

                token_info = {"symbol": "ETH", "precision": 18}
                extra = f"Network: **Base**\nAddress: `{address}`\n[View on Basescan](https://basescan.org/address/{address})"
                await self.notify_user(user_id, "ETH", amount, token_info, extra)
                await self.log_deposit(user_id, "ETH", amount, "", address)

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
        """Check ERC20 token balance on Base"""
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

            sync_id = f"base_{address.lower()}_{symbol}"
            sync_doc = await loop.run_in_executor(
                None,
                lambda: self.sync_col.find_one({"_id": sync_id})
            )
            last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

            if current_bal > last_bal + 0.00005:
                amount = current_bal - last_bal
                log.info(f"BASE {symbol} DEPOSIT: +{amount:.6f} {symbol} | Address: {address[:12]}... | User: {user_id}")

                await self.credit_balance(user_id, symbol, amount)
                extra = f"Network: **Base**\nAddress: `{address}`\n[View on Basescan](https://basescan.org/address/{address})"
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
            log.warning(f"Error checking Base {symbol} balance: {e}")

    async def generate_address(self, user_id: str) -> tuple:
        """Genera o recupera direccion EVM (compartida entre todas las
        cadenas EVM — misma direccion sirve para BNB/Polygon/Arbitrum/Base/etc)"""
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
