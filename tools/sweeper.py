import os
import asyncio
import logging
import discord
from web3 import Web3
from datetime import datetime, timezone
from tools.evm_helper import get_main_wallet_address, get_user_private_key
from price import get_token_price

log = logging.getLogger("sweep")

LOG_CHANNEL_ID = 1424262651210367066

SWEEP_THRESHOLD_NATIVE = 0.01
# Fallback only — used when USD price data for a token is unavailable, so a
# priced-out token doesn't stay stuck unswept forever with no economic check.
SWEEP_THRESHOLD_TOKEN = 0.01

# A token sweep only fires once its USD value is worth at least this many
# times the gas the sweep itself would cost — otherwise a $0.001 token
# deposit ends up costing more in gas than it's worth moving.
SWEEP_GAS_MULTIPLIER = float(os.getenv("SWEEP_GAS_MULTIPLIER", "5"))

NATIVE_SYMBOLS = {
    "polygon": "MATIC",
    "bnb": "BNB",
    "arbitrum": "ETH",
    "arbitrum_one": "ETH",
    "optimism": "ETH",
    "op": "ETH",
    "avalanche": "AVAX",
    "avax": "AVAX",
    "sonic": "S",
    "fantom": "FTM",
}

POLYGON_RPC = os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")
BSC_RPC = os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org/")
ARBITRUM_RPC = os.getenv("ARBITRUM_RPC_URL", "https://arb1.arbitrum.io/rpc")
OPTIMISM_RPC = os.getenv("OPTIMISM_RPC_URL", "https://mainnet.optimism.io")
AVALANCHE_RPC = os.getenv("AVALANCHE_RPC_URL", "https://api.avax.network/ext/bc/C/rpc")
SONIC_RPC = os.getenv("SONIC_RPC_URL", "https://rpc.soniclabs.com")

ERC20_ABI = '[{"constant":false,"inputs":[{"name":"_to","type":"address"},{"name":"_value","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"type":"function"},{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]'


class Sweeper:
    def __init__(self, bot, wallets_collection, sync_col):
        self.bot = bot
        self.wallets = wallets_collection
        self.sync_col = sync_col
        self.w3_polygon = Web3(Web3.HTTPProvider(POLYGON_RPC))
        self.w3_bsc = Web3(Web3.HTTPProvider(BSC_RPC))
        self.w3_arbitrum = Web3(Web3.HTTPProvider(ARBITRUM_RPC))
        self.w3_optimism = Web3(Web3.HTTPProvider(OPTIMISM_RPC))
        self.w3_avalanche = Web3(Web3.HTTPProvider(AVALANCHE_RPC))
        self.w3_sonic = Web3(Web3.HTTPProvider(SONIC_RPC))

    def _get_w3(self, blockchain):
        b = blockchain.lower()
        if b == "polygon":
            return self.w3_polygon, 137
        elif b == "bnb":
            return self.w3_bsc, 56
        elif b in ("arbitrum", "arbitrum_one"):
            return self.w3_arbitrum, 42161
        elif b in ("optimism", "op"):
            return self.w3_optimism, 10
        elif b in ("avalanche", "avax"):
            return self.w3_avalanche, 43114
        elif b in ("sonic", "fantom"):
            return self.w3_sonic, 146
        return None, None

    def _get_raw_tx(self, signed):
        if hasattr(signed, 'rawTransaction'):
            return signed.rawTransaction
        return signed.raw_transaction

    async def _log_sweep(self, blockchain, symbol, amount, from_addr, tx_hex):
        channel = self.bot.get_channel(LOG_CHANNEL_ID)
        if not channel:
            return
        try:
            b = blockchain.lower()
            embed = discord.Embed(
                title=f"🔄 Sweep: {symbol}",
                color=0x00bfff,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="Network", value=blockchain.upper(), inline=True)
            embed.add_field(name="Amount", value=f"{amount:.6f} {symbol}", inline=True)
            embed.add_field(name="From", value=f"`{from_addr[:12]}...`", inline=True)
            if b == "polygon":
                embed.add_field(name="TX", value=f"[View](https://polygonscan.com/tx/{tx_hex})", inline=False)
            elif b == "bnb":
                embed.add_field(name="TX", value=f"[View](https://bscscan.com/tx/{tx_hex})", inline=False)
            elif b in ("arbitrum", "arbitrum_one"):
                embed.add_field(name="TX", value=f"[View](https://arbiscan.io/tx/{tx_hex})", inline=False)
            elif b in ("optimism", "op"):
                embed.add_field(name="TX", value=f"[View](https://optimistic.etherscan.io/tx/{tx_hex})", inline=False)
            elif b in ("avalanche", "avax"):
                embed.add_field(name="TX", value=f"[View](https://snowtrace.io/tx/{tx_hex})", inline=False)
            elif b in ("sonic", "fantom"):
                embed.add_field(name="TX", value=f"[View](https://sonicscan.org/tx/{tx_hex})", inline=False)
            else:
                embed.add_field(name="TX", value=f"`{tx_hex}`", inline=False)
            embed.set_footer(text="DTEMPEST Auto Sweep")
            await channel.send(embed=embed)
        except Exception as e:
            log.warning(f"Could not send sweep log to channel: {e}")

    async def sweep_all(self, blockchain="polygon"):
        if not self.bot.is_ready():
            return 0

        loop = asyncio.get_event_loop()
        w3, chain_id = self._get_w3(blockchain)
        if not w3:
            return 0

        hot_wallet = get_main_wallet_address()
        if not hot_wallet:
            log.warning(f"EVM_SEED not configured — can't determine hot wallet for {blockchain} sweep")
            return 0

        hot_wallet = Web3.to_checksum_address(hot_wallet)

        # Matches users created either the new way (evm_seed_index, key
        # re-derived from EVM_SEED on demand — see get_user_private_key) or
        # the old way (an encrypted key stored directly on the wallet doc,
        # from before this chain moved to the shared master-wallet pattern).
        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({
                "address": {"$exists": True, "$ne": ""},
                "$or": [
                    {"evm_seed_index": {"$exists": True}},
                    {"private_key": {"$exists": True, "$ne": ""}},
                ],
            }))
        )

        chain_tokens = [t for t in self.bot.tokens if t.get('blockchain') == blockchain]
        swept_count = 0

        # Fetch once per pass — gas price and USD prices don't change per-user
        # and this avoids hammering the price APIs once per wallet checked.
        try:
            est_gas_price = await loop.run_in_executor(None, lambda: w3.eth.gas_price)
        except Exception as e:
            log.warning(f"Could not fetch gas price for {blockchain} sweep: {e}")
            est_gas_price = 0

        native_symbol = NATIVE_SYMBOLS.get(blockchain, "")
        native_price_usd = await get_token_price({"symbol": native_symbol, "blockchain": blockchain}) or 0.0

        token_prices_usd = {}
        for t in chain_tokens:
            token_prices_usd[t['symbol']] = await get_token_price(t) or 0.0

        log.info(f"Sweep {blockchain}: checking {len(users)} wallet(s), {len(chain_tokens)} token(s)")

        for user_doc in users:
            addr = user_doc.get("address")
            uid = user_doc.get("user_id")

            if not addr or not uid or uid == "bot":
                continue

            try:
                checksum_addr = Web3.to_checksum_address(addr)

                balance_wei = await loop.run_in_executor(
                    None, lambda a=checksum_addr: w3.eth.get_balance(a)
                )
                native_bal = float(w3.from_wei(balance_wei, 'ether'))

                if native_bal > SWEEP_THRESHOLD_NATIVE:
                    gas_price = await loop.run_in_executor(None, lambda: w3.eth.gas_price)
                    gas_cost = gas_price * 21000
                    gas_reserve = gas_cost * 2

                    if balance_wei > gas_cost + gas_reserve:
                        send_amount = balance_wei - gas_cost
                        send_float = float(w3.from_wei(send_amount, 'ether'))
                        reserve_float = float(w3.from_wei(gas_reserve, 'ether'))

                        if send_float > reserve_float:
                            private_key = get_user_private_key(self.wallets, uid)
                            if not private_key:
                                log.warning(f"No signing key resolvable for {addr[:12]}... (user {uid}) — skipping native sweep")
                                continue
                            nonce = await loop.run_in_executor(
                                None, lambda a=checksum_addr: w3.eth.get_transaction_count(a)
                            )

                            tx = {
                                'nonce': nonce,
                                'to': hot_wallet,
                                'value': send_amount,
                                'gas': 21000,
                                'gasPrice': gas_price,
                                'chainId': chain_id
                            }

                            signed = w3.eth.account.sign_transaction(tx, private_key)
                            raw = self._get_raw_tx(signed)
                            tx_hash = await loop.run_in_executor(
                                None, lambda r=raw: w3.eth.send_raw_transaction(r)
                            )
                            tx_hex = w3.to_hex(tx_hash)

                            native_symbol = "MATIC" if blockchain == "polygon" else "BNB"
                            log.info(f"SWEEP {blockchain.upper()}: {send_float:.6f} {native_symbol} -> hot wallet | From: {addr[:12]}... | TX: {tx_hex}")
                            swept_count += 1
                            await self._log_sweep(blockchain, native_symbol, send_float, addr, tx_hex)

                            try:
                                from tools.event_webhooks import dispatch_event
                                await dispatch_event(self.bot, "sweep", {
                                    "blockchain": blockchain,
                                    "amount": send_float,
                                    "symbol": native_symbol,
                                    "from": addr,
                                    "tx_id": tx_hex,
                                })
                            except Exception as we:
                                log.warning(f"Webhook dispatch error (sweep native): {we}")

                            await loop.run_in_executor(
                                None,
                                lambda: self.sync_col.update_one(
                                    {"_id": f"{blockchain}_{addr.lower()}_NATIVE"},
                                    {"$set": {"bal": 0, "swept": True, "sweep_tx": tx_hex, "last_update": datetime.now(timezone.utc)}},
                                    upsert=True
                                )
                            )

                            await asyncio.sleep(3)

                for token in chain_tokens:
                    contract_addr = token.get('contract')
                    if not contract_addr:
                        continue

                    symbol = token['symbol']
                    decimals = token.get('precision', 18)

                    try:
                        contract = w3.eth.contract(
                            address=Web3.to_checksum_address(contract_addr),
                            abi=ERC20_ABI
                        )

                        raw_balance = await loop.run_in_executor(
                            None,
                            lambda c=contract, a=checksum_addr: c.functions.balanceOf(a).call()
                        )
                        token_bal = raw_balance / (10 ** decimals)

                        reserve_float = float(w3.from_wei(gas_price * 21000 * 2, 'ether')) if native_bal > SWEEP_THRESHOLD_NATIVE else 0.001

                        # Token transfer sweep uses ~100000 gas (see build_transaction below) —
                        # only bother if the token is worth enough vs. what moving it costs.
                        token_price = token_prices_usd.get(symbol, 0.0)
                        if token_price > 0 and native_price_usd > 0:
                            token_gas_cost_usd = float(w3.from_wei(est_gas_price * 100000, 'ether')) * native_price_usd
                            economical = (token_bal * token_price) >= (token_gas_cost_usd * SWEEP_GAS_MULTIPLIER)
                        else:
                            # No price data — fall back to the raw-unit threshold rather
                            # than silently blocking this token's sweep forever.
                            economical = token_bal > SWEEP_THRESHOLD_TOKEN

                        if economical and native_bal > reserve_float:
                            private_key = get_user_private_key(self.wallets, uid)
                            if not private_key:
                                log.warning(f"No signing key resolvable for {addr[:12]}... (user {uid}) — skipping {symbol} sweep")
                                continue

                            current_gas_price = await loop.run_in_executor(None, lambda: w3.eth.gas_price)
                            nonce = await loop.run_in_executor(
                                None, lambda a=checksum_addr: w3.eth.get_transaction_count(a)
                            )

                            transfer_tx = contract.functions.transfer(
                                hot_wallet, raw_balance
                            ).build_transaction({
                                'from': checksum_addr,
                                'gas': 100000,
                                'gasPrice': current_gas_price,
                                'nonce': nonce,
                                'chainId': chain_id
                            })

                            signed = w3.eth.account.sign_transaction(transfer_tx, private_key)
                            raw = self._get_raw_tx(signed)
                            tx_hash = await loop.run_in_executor(
                                None, lambda r=raw: w3.eth.send_raw_transaction(r)
                            )
                            tx_hex = w3.to_hex(tx_hash)

                            log.info(f"SWEEP {symbol}: {token_bal:.6f} -> hot wallet | From: {addr[:12]}... | TX: {tx_hex}")
                            swept_count += 1
                            await self._log_sweep(blockchain, symbol, token_bal, addr, tx_hex)

                            try:
                                from tools.event_webhooks import dispatch_event
                                await dispatch_event(self.bot, "sweep", {
                                    "blockchain": blockchain,
                                    "amount": token_bal,
                                    "symbol": symbol,
                                    "from": addr,
                                    "tx_id": tx_hex,
                                })
                            except Exception as we:
                                log.warning(f"Webhook dispatch error (sweep token): {we}")

                            await loop.run_in_executor(
                                None,
                                lambda: self.sync_col.update_one(
                                    {"_id": f"{blockchain}_{addr.lower()}_{symbol}"},
                                    {"$set": {"bal": 0, "swept": True, "sweep_tx": tx_hex, "last_update": datetime.now(timezone.utc)}},
                                    upsert=True
                                )
                            )

                            await asyncio.sleep(3)

                    except Exception as e:
                        log.warning(f"Token sweep error {symbol} for {addr[:12]}...: {e}")

            except Exception as e:
                log.error(f"Sweep error for {addr[:12]}...: {e}")

            await asyncio.sleep(0.5)

        log.info(f"Sweep {blockchain} complete: {swept_count} transfer(s) to hot wallet")
        return swept_count
