# cogs/deposit_handlers/polygon.py - Polygon (PoS) deposits: native POL/MATIC + ERC20
#
# Detection is TRANSACTION-based (eth_getLogs), not balance-based.
#
# The previous balance-snapshot approach could not tell an incoming deposit
# apart from an outgoing sweep: the credited watermark was a monotonic peak of
# the on-chain balance, and every time the sweeper emptied a wallet the next
# snapshot read 0. A later deposit smaller than the historical peak produced a
# zero/negative delta and was silently dropped, and once a native sweep had
# ever been recorded the legacy-sweep guard bailed out on *every* native
# deposit. Incoming transfer logs are immutable, so each one is now credited
# exactly once no matter what happens to the balance afterwards (sweep, manual
# move, etc.).
import asyncio
import logging
import os
import re

from web3 import Web3
from web3.middleware import geth_poa_middleware

from .base import BaseDeposit
from tools.evm_helper import get_or_create_user_wallet, get_main_wallet_address

log = logging.getLogger("deposit.polygon")

POLYGON_RPC = os.getenv("POLYGON_RPC_URL", "https://polygon-bor-rpc.publicnode.com")
CONFIRMATIONS = int(os.getenv("POLYGON_CONFIRMATIONS", "128"))
# getLogs is issued at most over this many blocks per pass so a long outage
# (or a huge gap) can't produce one giant query; the cursor catches up over a
# few passes instead.
MAX_BLOCK_RANGE = int(os.getenv("POLYGON_MAX_BLOCK_RANGE", "2000"))
# Some providers cap eth_getLogs to a small block range (Alchemy free tier: 10).
# The first rejected request switches to this chunk size automatically.
LOG_CHUNK = int(os.getenv("POLYGON_LOG_CHUNK", "10"))

# Standard ERC20/721 Transfer(address,address,uint256): topics = [sig, from, to].
ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# Polygon PoS native transfers emit a Transfer log from the 0x...1010 system
# contract: topics = [sig, token(0x1010), from, to], data[0:32] = value (wei).
# Verified against mainnet receipts (e.g. tx 0xce3b2d2c...).
NATIVE_LOG_ADDRESS = "0x0000000000000000000000000000000000001010"
NATIVE_TRANSFER_TOPIC = "0xe6497e3ee548a3372136af2fcb0696db31fc6cf20260707645068bd3fe97f3c4"


def _topic_address(address: str) -> str:
    """Left-pads an address to a 32-byte topic (lowercase, no checksum)."""
    return "0x" + address.lower().replace("0x", "").rjust(64, "0")


def _word_to_int(data) -> int:
    """Reads the first 32-byte word of log data as an int (value field)."""
    if isinstance(data, (bytes, bytearray)):
        data = data.hex()
    text = data[2:] if isinstance(data, str) and data.startswith("0x") else (data or "")
    return int(text[:64], 16) if text else 0


def _hex_str(value) -> str:
    if isinstance(value, (bytes, bytearray)):
        value = value.hex()
    value = str(value)
    return value if value.startswith("0x") else "0x" + value


class PolygonDeposit(BaseDeposit):
    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "polygon"
        self.w3 = Web3(Web3.HTTPProvider(POLYGON_RPC, request_kwargs={"timeout": 30}))
        self.w3.middleware_onion.inject(geth_poa_middleware, layer=0)
        self._lock = asyncio.Lock()
        # Discovered eth_getLogs block-range cap of the configured RPC (None
        # until a provider rejects a wide request).
        self._log_chunk = None

    async def load_metadata(self):
        # Credited transfers and scan cursors live on the wallet document
        # (polygon_credited / polygon_deposit_cursors); nothing to preload.
        return

    def _native_token(self):
        tokens = [t for t in self.bot.tokens if t.get("blockchain") == "polygon"]
        return next(
            (t for t in tokens if t.get("symbol") in ("POL", "MATIC") and not t.get("contract")),
            {"symbol": "MATIC", "precision": 18},
        )

    async def check_deposits(self, users=None):
        if not self.bot.is_ready() or self._lock.locked():
            return
        async with self._lock:
            loop = asyncio.get_running_loop()
            try:
                block = await loop.run_in_executor(None, lambda: self.w3.eth.block_number)
            except Exception:
                log.exception("Polygon: could not fetch block number")
                return
            if block < CONFIRMATIONS:
                return
            confirmed_block = block - CONFIRMATIONS + 1
            main_address = get_main_wallet_address()
            if users is None:
                users = await loop.run_in_executor(
                    None, lambda: list(self.wallets.find({"address": {"$exists": True, "$ne": ""}}))
                )
            tokens = [self._native_token()] + [
                t for t in self.bot.tokens
                if t.get("blockchain") == "polygon" and t.get("contract")
            ]
            for user in users:
                address, uid = user.get("address"), user.get("user_id")
                if not address or not uid or uid == "bot" or (
                    main_address and address.lower() == main_address.lower()
                ):
                    continue
                wallet_id = user.get("_id")
                for token in tokens:
                    try:
                        await self._scan_asset(loop, uid, address, token, confirmed_block,
                                               wallet_id=wallet_id)
                    except Exception:
                        log.exception(
                            "Polygon deposit scan failed for user %s, token %s",
                            uid, token.get("symbol"),
                        )
                await asyncio.sleep(0.15)

    async def _scan_asset(self, loop, uid, address, token, confirmed_block,
                          notify=True, dry_run=False, from_block=None, wallet_id=None):
        symbol = token["symbol"]
        decimals = int(token.get("precision", 18))
        contract = token.get("contract") or ""
        asset = contract.lower() if contract else "native"
        addr = address.lower()
        cursor_field = f"polygon_deposit_cursors.{addr}.{asset}"

        wallet = await loop.run_in_executor(
            None, lambda: self.wallets.find_one(
                {"_id": wallet_id} if wallet_id is not None
                else {"address": {"$regex": f"^{re.escape(addr)}$", "$options": "i"}}
            )
        )
        if not wallet:
            return []
        wallet_id = wallet.get("_id", wallet_id)
        cursor = ((wallet.get("polygon_deposit_cursors") or {}).get(addr) or {}).get(asset)

        if from_block is not None:
            from_block = max(0, int(from_block))
        else:
            if cursor is None:
                # First time this address/asset is seen. By default start "now"
                # so already-credited history is never re-credited; an operator
                # can point POLYGON_DEPOSIT_START_BLOCK at a known block to
                # backfill.
                start_env = os.getenv("POLYGON_DEPOSIT_START_BLOCK")
                try:
                    cursor = max(0, int(start_env) - 1) if start_env else confirmed_block
                except (TypeError, ValueError):
                    cursor = confirmed_block
            from_block = int(cursor) + 1

        if from_block > confirmed_block:
            return []
        scan_to = min(confirmed_block, from_block + MAX_BLOCK_RANGE - 1)

        if asset == "native":
            base_filter = {
                "address": NATIVE_LOG_ADDRESS,
                "topics": [NATIVE_TRANSFER_TOPIC, None, None, _topic_address(addr)],
            }
        else:
            base_filter = {
                "address": Web3.to_checksum_address(contract),
                "topics": [ERC20_TRANSFER_TOPIC, None, _topic_address(addr)],
            }

        logs = await self._fetch_logs(loop, base_filter, from_block, scan_to)

        credited = []
        for lg in logs:
            raw = _word_to_int(lg.get("data"))
            if raw <= 0:
                continue
            tx_hash = _hex_str(lg.get("transactionHash"))
            log_index = _hex_str(lg.get("logIndex"))
            if dry_run:
                credited.append({"symbol": symbol, "amount": raw / (10 ** decimals),
                                 "tx_hash": tx_hash, "log_index": log_index})
                continue
            entry = await self._credit_transfer(
                loop, wallet_id, uid, addr, symbol, decimals, asset, raw, tx_hash, log_index, scan_to
            )
            if entry:
                credited.append(entry)

        if not dry_run:
            # Advance the cursor whether or not there were new logs; credits are
            # idempotent, so a crash before this only causes a harmless re-scan.
            await loop.run_in_executor(None, lambda: self.wallets.update_one(
                {"_id": wallet_id}, {"$set": {cursor_field: scan_to}}
            ))
            if notify:
                for entry in credited:
                    await self._notify(uid, addr, entry)
        return credited

    async def _fetch_logs(self, loop, base_filter, from_block, to_block):
        """Fetches transfer logs, adapting to the provider's block-range cap.

        Tries the whole range first; if the RPC rejects it (e.g. Alchemy free
        tier only allows eth_getLogs over a 10-block window), it splits the
        range into LOG_CHUNK-sized requests and remembers that for next time.
        """
        def _call(start, end):
            params = dict(base_filter)
            params["fromBlock"] = start
            params["toBlock"] = end
            return self.w3.eth.get_logs(params)

        if self._log_chunk is None:
            try:
                return await loop.run_in_executor(None, lambda: _call(from_block, to_block))
            except Exception:
                log.warning(
                    "Polygon RPC rejected a %d-block eth_getLogs range; "
                    "falling back to %d-block chunks (set POLYGON_LOG_CHUNK to override)",
                    to_block - from_block + 1, LOG_CHUNK,
                )
                self._log_chunk = LOG_CHUNK
        logs = []
        start = from_block
        while start <= to_block:
            end = min(to_block, start + self._log_chunk - 1)
            logs += await loop.run_in_executor(None, lambda s=start, e=end: _call(s, e))
            start = end + 1
        return logs

    async def _credit_transfer(self, loop, wallet_id, uid, addr, symbol, decimals, asset,
                               raw, tx_hash, log_index, block_number):
        """Credits one incoming transfer exactly once. The uniqueness key is the
        (tx, log index) pair, so reprocessing the same range is a no-op. The
        update is pinned to the wallet's _id: several documents can share the
        same user_id (historical upsert bug), and crediting by user_id could
        touch the wrong one."""
        credited_field = f"polygon_credited.{addr}.{asset}.{tx_hash}_{log_index}"
        amount = raw / (10 ** decimals)
        entry = {
            "symbol": symbol,
            "amount": amount,
            "raw": str(raw),
            "precision": decimals,
            "tx_hash": tx_hash,
            "log_index": log_index,
            "block": block_number,
        }

        def _do():
            return self.wallets.update_one(
                {"_id": wallet_id, credited_field: {"$exists": False}},
                {"$inc": {symbol: amount}, "$set": {credited_field: entry}},
            )

        result = await loop.run_in_executor(None, _do)
        if result.modified_count == 0:
            return None
        log.info("Polygon deposit credited: +%.8f %s -> %s (%s_%s)",
                 amount, symbol, uid, tx_hash, log_index)
        return entry

    async def _notify(self, uid, address, entry):
        extra = (
            f"Network: **Polygon**\n"
            f"TX: [{entry['tx_hash'][:12]}...](https://polygonscan.com/tx/{entry['tx_hash']})\n"
            f"[View address](https://polygonscan.com/address/{address})"
        )
        await self.notify_user(uid, entry["symbol"], entry["amount"], entry, extra, tx_id=entry["tx_hash"])
        await self.log_deposit(uid, entry["symbol"], entry["amount"], entry["tx_hash"], address)

    async def generate_address(self, user_id):
        user = await asyncio.get_running_loop().run_in_executor(
            None, lambda: get_or_create_user_wallet(self.wallets, user_id)
        )
        address = user.get("address")
        main = get_main_wallet_address()
        if not address or (main and address.lower() == main.lower()):
            raise ValueError("Invalid user deposit address. Contact support.")
        return address, ""
