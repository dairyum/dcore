# cogs/deposit/bnb.py - Depositos BNB (BSC)
import asyncio
import logging
from web3 import Web3
from datetime import datetime, timezone
from discord.ext import tasks
from .base import BaseDeposit
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools.evm_helper import get_or_create_user_wallet, get_main_wallet_address

log = logging.getLogger("deposit.bnb")

BSC_RPC = "https://bsc-dataseed.binance.org/"

class BnbDeposit(BaseDeposit):
    """Manejador de depositos BNB y tokens BEP20"""
    
    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "bnb"
        self.w3 = Web3(Web3.HTTPProvider(BSC_RPC))
        self.processed_txs = set()
    
    async def load_metadata(self):
        """Carga TXs procesadas"""
        loop = asyncio.get_event_loop()
        txs = await loop.run_in_executor(
            None,
            lambda: list(self.sync_col.find({"type": "bnb_tx"}))
        )
        for tx in txs:
            self.processed_txs.add(tx.get("txid", ""))
        log.info(f"Loaded {len(self.processed_txs)} processed BNB TXs")
    
    async def check_deposits(self, users=None):
        """Loop principal para detectar depositos BNB"""
        if not self.bot.is_ready():
            return
        
        loop = asyncio.get_event_loop()
        
        # Obtener usuarios con direccion EVM
        if users is None:
            users = await loop.run_in_executor(
                None,
                lambda: list(self.wallets.find({"address": {"$exists": True, "$ne": ""}}))
            )
        
        if not users:
            return
        
        log.debug(f"BNB: Checking {len(users)} address(es) for new deposits...")
        
        # Obtener tokens BNB configurados
        bnb_tokens = [t for t in self.bot.tokens if t.get('blockchain') == 'bnb']
        
        for user_doc in users:
            addr = user_doc.get("address")
            uid = user_doc.get("user_id")
            
            if not addr or not uid:
                continue
            
            try:
                # Check BNB nativo
                await self._check_native_balance(addr, uid, user_doc)
                
                # Check tokens BEP20
                for token in bnb_tokens:
                    if token.get('contract'):
                        await self._check_token_balance(addr, uid, token, user_doc)
                
            except Exception as e:
                log.error(f"BNB check error for {addr[:12]}...: {e}")
            
            await asyncio.sleep(0.3)
    
    async def _check_native_balance(self, address: str, user_id: str, user_doc: dict):
        """Check BNB native balance"""
        loop = asyncio.get_event_loop()
        
        # Obtener balance actual
        balance_wei = await loop.run_in_executor(
            None,
            lambda: self.w3.eth.get_balance(Web3.to_checksum_address(address))
        )
        current_bal = float(self.w3.from_wei(balance_wei, 'ether'))
        
        # Obtener ultimo balance sincronizado
        sync_id = f"bnb_{address.lower()}_BNB"
        sync_doc = await loop.run_in_executor(
            None,
            lambda: self.sync_col.find_one({"_id": sync_id})
        )
        last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0
        
        if current_bal > last_bal + 0.0001:  # Threshold para evitar dust
            amount = current_bal - last_bal
            
            # Solo acreditar si ya habia un registro (no primera vez)
            if sync_doc or current_bal < 0.1:
                log.info(f"BNB DEPOSIT: +{amount:.8f} BNB | Address: {address[:12]}... | User: {user_id}")
                
                await self.credit_balance(user_id, "BNB", amount)
                
                token_info = {"symbol": "BNB", "precision": 18}
                extra = f"Network: **BNB Smart Chain**\nAddress: `{address}`\n[View on BscScan](https://bscscan.com/address/{address})"
                await self.notify_user(user_id, "BNB", amount, token_info, extra)
                await self.log_deposit(user_id, "BNB", amount, "", address)
            
            # Actualizar balance sincronizado
            await loop.run_in_executor(
                None,
                lambda: self.sync_col.update_one(
                    {"_id": sync_id},
                    {"$set": {"bal": current_bal, "last_update": datetime.now(timezone.utc)}},
                    upsert=True
                )
            )
        
        elif current_bal < last_bal:
            # Usuario retiro fondos
            await loop.run_in_executor(
                None,
                lambda: self.sync_col.update_one(
                    {"_id": sync_id},
                    {"$set": {"bal": current_bal}},
                    upsert=True
                )
            )
    
    async def _check_token_balance(self, address: str, user_id: str, token: dict, user_doc: dict):
        """Check BEP20 token balance"""
        loop = asyncio.get_event_loop()
        symbol = token['symbol']
        contract_addr = token.get('contract')
        
        if not contract_addr:
            return
        
        try:
            # ABI minimo para balanceOf
            abi = '[{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]'
            
            contract = self.w3.eth.contract(
                address=Web3.to_checksum_address(contract_addr),
                abi=abi
            )
            
            # Obtener balance
            raw_balance = await loop.run_in_executor(
                None,
                lambda: contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
            )
            
            decimals = token.get('precision', 18)
            current_bal = raw_balance / (10 ** decimals)
            
            # Obtener ultimo balance
            sync_id = f"bnb_{address.lower()}_{symbol}"
            sync_doc = await loop.run_in_executor(
                None,
                lambda: self.sync_col.find_one({"_id": sync_id})
            )
            last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0
            
            if current_bal > last_bal + 0.0001:
                amount = current_bal - last_bal
                
                if sync_doc or current_bal < 10:
                    log.info(f"{symbol} DEPOSIT: +{amount:.8f} {symbol} | Address: {address[:12]}... | User: {user_id}")
                    
                    await self.credit_balance(user_id, symbol, amount)
                    
                    token_info = {"symbol": symbol, "precision": decimals}
                    extra = f"Network: **BNB Smart Chain**\nToken: {symbol}\n[View on BscScan](https://bscscan.com/address/{address})"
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
            log.warning(f"Error checking {symbol} balance: {e}")
    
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
