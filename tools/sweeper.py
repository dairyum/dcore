import os
import asyncio
import logging
from decimal import Decimal, localcontext
import discord
from web3 import Web3
from web3.middleware import geth_poa_middleware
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

# Shared by Sweeper instances in this process; Mongo CAS is the durable lock.
_polygon_locks = {}


class Sweeper:
    def __init__(self, bot, wallets_collection, sync_col):
        self.bot = bot
        self.wallets = wallets_collection
        self.sync_col = sync_col
        self.w3_polygon = Web3(Web3.HTTPProvider(POLYGON_RPC, request_kwargs={"timeout": 30}))
        self.w3_polygon.middleware_onion.inject(geth_poa_middleware, layer=0)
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
        if blockchain.lower() == "polygon":
            return await self._sweep_polygon()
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
                                    {"$set": {"swept": True, "sweep_tx": tx_hex, "last_update": datetime.now(timezone.utc)}},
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
                                    # Submission alone does not prove the balance dropped to zero.
                                    {"$set": {"swept": True, "sweep_tx": tx_hex, "last_update": datetime.now(timezone.utc)}},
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

    async def _sweep_polygon(self):
        """Native-only post-credit sweep. Never changes credit or scan ledgers.

        A persisted signed pending is never rebroadcast automatically, including
        a crash between claim and send. Unknown outcomes require reconciliation.
        ERC20 funds stay put, with native gas reserved even before token credit.
        """
        if not self.bot.is_ready():
            return 0
        loop = asyncio.get_running_loop()

        async def io(call):
            return await loop.run_in_executor(None, call)

        hot = get_main_wallet_address()
        if not hot:
            return 0
        hot = Web3.to_checksum_address(hot)
        w3 = self.w3_polygon
        users = await io(lambda: list(self.wallets.find({
            "address": {"$exists": True, "$ne": ""},
        })))
        # Historical duplicate documents must not independently sweep one key.
        addresses = [u["address"].lower() for u in users]
        count = 0
        for wallet in users:
            addr = wallet["address"].lower()
            if (addr == hot.lower() or wallet.get("user_id") in (None, "bot")
                    or wallet.get("evm_seed_index") == 0
                    or addresses.count(addr) != 1):
                continue
            lock = _polygon_locks.setdefault(addr, asyncio.Lock())
            if lock.locked():
                continue
            async with lock:
                try:
                    wallet = await io(lambda: self.wallets.find_one({"_id": wallet["_id"]}))
                    if not wallet or wallet.get("address", "").lower() != addr:
                        continue
                    path = f"polygon_sweep.{addr}"
                    old = wallet.get("polygon_sweep", {}).get(addr)
                    state = dict(old or {})
                    query = {"_id": wallet["_id"], "address": wallet["address"],
                             path: old if old is not None else {"$exists": False}}
                    pending = state.get("pending")
                    if pending:
                        # Receipt lookup errors/timeouts leave the signed claim intact.
                        receipt = await io(lambda: w3.eth.get_transaction_receipt(pending["tx_hash"]))
                        if not receipt or receipt.get("status") not in (0, 1):
                            continue
                        if Web3.to_hex(receipt["transactionHash"]).lower() != pending["tx_hash"].lower():
                            raise ValueError("Receipt does not match pending sweep")
                        gas_used = int(receipt["gasUsed"])
                        gas_price = int(receipt["effectiveGasPrice"])
                        if not (0 <= gas_used <= pending["gas"]
                                and 0 <= gas_price <= pending["gas_price"]):
                            raise ValueError("Receipt fee exceeds signed sweep budget")
                        fee = gas_used * gas_price
                        success = receipt["status"] == 1
                        if success:
                            state["consumed_raw"] = str(int(state.get("consumed_raw", "0"))
                                                        + int(pending["value_raw"]) + fee)
                        else:
                            # Reverts consume no transferred credit, but their gas
                            # must not allow a later sweep to spend uncredited POL.
                            state["failed_fee_raw"] = str(int(state.get("failed_fee_raw", "0")) + fee)
                        state["pending"] = None
                        state["last_receipt"] = {"tx_hash": pending["tx_hash"],
                                                 "status": receipt["status"], "fee_raw": str(fee)}
                        result = await io(lambda: self.wallets.update_one(query, {"$set": {path: state}}))
                        if result.modified_count and success:
                            count += 1
                            await self._log_sweep("polygon", "POL", int(pending["value_raw"]) / 10**18,
                                                  addr, pending["tx_hash"])
                        continue

                    credits = wallet.get("polygon_credited", {}).get(addr, {})
                    total = 0
                    for entry in credits.get("native", {}).values():
                        if "raw" in entry:
                            raw = Decimal(str(entry["raw"]))
                        else:
                            precision = int(entry["precision"])
                            if precision != 18:
                                raise ValueError("Invalid native credit precision")
                            with localcontext() as ctx:
                                ctx.prec = 100
                                raw = Decimal(str(entry["amount"])) * Decimal(10)**precision
                        if not raw.is_finite() or raw < 0:
                            raise ValueError("Invalid native credit amount")
                        if "raw" in entry and raw != raw.to_integral_value():
                            raise ValueError("Native raw credit must be an integer")
                        # Legacy float amounts are rounded down, never up.
                        total += int(raw)
                    consumed = int(state.get("consumed_raw", "0"))
                    failed_fee = int(state.get("failed_fee_raw", "0"))
                    if consumed < 0 or failed_fee < 0:
                        raise ValueError("Invalid sweep debit")
                    available = total - consumed - failed_fee
                    if available <= 0:
                        continue
                    checksum = Web3.to_checksum_address(addr)
                    gas_price = int(await io(lambda: w3.eth.gas_price))
                    if gas_price <= 0:
                        continue
                    balance = int(await io(lambda: w3.eth.get_balance(checksum, "pending")))
                    contracts = {t["contract"].lower() for t in self.bot.tokens
                                 if t.get("blockchain") == "polygon" and t.get("contract")}
                    contracts.update(asset for asset in credits if asset != "native")
                    reserve = 0
                    for asset in sorted(contracts):
                        contract = w3.eth.contract(address=Web3.to_checksum_address(asset), abi=ERC20_ABI)
                        token_balance = int(await io(lambda: contract.functions.balanceOf(checksum).call(
                            block_identifier="pending")))
                        if token_balance > 0:
                            transfer = contract.functions.transfer(hot, token_balance)
                            estimate = int(await io(lambda: transfer.estimate_gas(
                                {"from": checksum, "gasPrice": gas_price}, block_identifier="pending")))
                            reserve += max(100000, estimate * 2) * gas_price
                    budget = min(available, max(0, balance - reserve))
                    if budget <= 21000 * gas_price:
                        continue
                    # Estimate against the actual destination (which may be a contract).
                    gas = max(21000, int(await io(lambda: w3.eth.estimate_gas({
                        "from": checksum, "to": hot, "value": budget - 21000 * gas_price,
                        "gasPrice": gas_price}, "pending"))))
                    value = budget - gas * gas_price
                    if value <= 0:
                        continue
                    nonce = int(await io(lambda: w3.eth.get_transaction_count(checksum, "pending")))
                    latest_nonce = int(await io(lambda: w3.eth.get_transaction_count(checksum, "latest")))
                    if nonce != latest_nonce:
                        # Another signer/unknown pending transaction owns the nonce.
                        continue
                    private_key = get_user_private_key(self.wallets, wallet["user_id"])
                    if not private_key or w3.eth.account.from_key(private_key).address.lower() != addr:
                        continue
                    tx = {"nonce": nonce, "to": hot, "value": value, "gas": gas,
                          "gasPrice": gas_price, "chainId": 137}
                    signed = w3.eth.account.sign_transaction(tx, private_key)
                    raw_tx = self._get_raw_tx(signed)
                    tx_hash = Web3.to_hex(Web3.keccak(raw_tx))
                    state["pending"] = {"asset": "native", "tx_hash": tx_hash,
                                        "raw_tx": Web3.to_hex(raw_tx), "value_raw": str(value),
                                        "budget_raw": str(budget), "nonce": nonce, "gas": gas,
                                        "gas_price": gas_price, "to": hot,
                                        "created_at": datetime.now(timezone.utc)}
                    result = await io(lambda: self.wallets.update_one(query, {"$set": {path: state}}))
                    if not result.modified_count:
                        continue
                    # Do not clear pending on *any* send error, including ambiguous nonce errors.
                    sent = await io(lambda: w3.eth.send_raw_transaction(raw_tx))
                    if Web3.to_hex(sent).lower() != tx_hash.lower():
                        raise ValueError("RPC returned a different sweep hash")
                    log.info("Polygon sweep submitted: %.8f POL from %s to %s (TX %s)",
                             value / 10**18, addr, hot, tx_hash)
                except Exception as exc:
                    log.warning("Polygon sweep held for %s: %s", addr, exc)
        return count
