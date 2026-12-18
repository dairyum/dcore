# cogs/deposit_handlers/ltc.py - Litecoin deposits (UTXO, batched sweep)
import asyncio
import logging
from datetime import datetime, timezone
from .base import BaseDeposit
from tools.ltc_helper import (
    get_or_create_user_wallet,
    get_main_wallet_address,
    get_confirmed_utxos,
    build_sweep_tx,
    broadcast_tx,
    MAX_SWEEP_INPUTS,
)

log = logging.getLogger("deposit.ltc")

_ltc_sweep_lock = asyncio.Lock()


class LtcDeposit(BaseDeposit):

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "ltc"

    async def load_metadata(self):
        pass  # nothing to preload — processed/swept UTXO sets live per-user in MongoDB

    async def check_deposits(self):
        if not self.bot.is_ready():
            return
        if _ltc_sweep_lock.locked():
            log.debug("LTC: skipping cycle — sweep already in progress")
            return
        async with _ltc_sweep_lock:
            await self._do_check_deposits()

    async def _do_check_deposits(self):
        loop = asyncio.get_event_loop()

        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"ltc_address": {"$exists": True, "$ne": ""}})),
        )
        if not users:
            return

        log.debug(f"LTC: Checking {len(users)} address(es) for deposits...")

        sweep_candidates = []  # [{"user_id", "index", "utxo"}, ...]

        for user_doc in users:
            uid = user_doc.get("user_id")
            address = user_doc.get("ltc_address")
            index = user_doc.get("ltc_seed_index")
            if not uid or not address or uid == "bot" or not index:
                continue

            try:
                utxos = await loop.run_in_executor(None, get_confirmed_utxos, address)
            except Exception as e:
                log.warning(f"LTC check error for {address[:16]}...: {e}")
                continue

            if not utxos:
                continue

            processed = set(user_doc.get("processed_ltc_utxos", []))
            swept = set(user_doc.get("swept_ltc_utxos", []))

            new_utxos = [u for u in utxos if f"{u['txid']}:{u['vout']}" not in processed]
            if new_utxos:
                amount = sum(u["value"] for u in new_utxos) / 1e8
                new_keys = [f"{u['txid']}:{u['vout']}" for u in new_utxos]

                if len(set(new_keys)) != len(new_keys) or amount <= 0:
                    continue
                result = await asyncio.to_thread(
                    self.wallets.update_one,
                    {"_id": user_doc["_id"], "ltc_address": address, "user_id": uid,
                     "processed_ltc_utxos": {"$nin": new_keys}},
                    {"$inc": {"LTC": amount}, "$addToSet": {"processed_ltc_utxos": {"$each": new_keys}}},
                )
                if not result.modified_count:
                    continue  # An overlapping batch won. Re-read remaining outputs on the next poll.

                token_info = {"symbol": "LTC", "precision": 8}
                extra = (
                    f"Network: **Litecoin**\n"
                    f"Address: {address}\n"
                    f"[View on Litecoinspace](https://litecoinspace.org/address/{address})"
                )
                await self.notify_user(uid, "LTC", amount, token_info, extra)
                await self.log_deposit(uid, "LTC", amount, "", address)

            for u in utxos:
                key = f"{u['txid']}:{u['vout']}"
                if key not in swept:
                    sweep_candidates.append({"user_id": uid, "index": index, "utxo": u})

            await asyncio.sleep(0.3)

        if sweep_candidates:
            await self._run_batch_sweep(loop, sweep_candidates[:MAX_SWEEP_INPUTS])

    async def _run_batch_sweep(self, loop, candidates):
        dest = get_main_wallet_address()
        if not dest:
            log.error("LTC sweep skipped: main wallet address unavailable (check LTC_SEED / LTC_MAIN_WALLET)")
            return

        try:
            result = await loop.run_in_executor(None, build_sweep_tx, candidates, dest)
        except Exception as e:
            log.error(f"LTC sweep build/sign error: {e}")
            return

        if not result:
            return  # batch wasn't worth sweeping yet (fee would eat it)

        try:
            txid = await loop.run_in_executor(None, broadcast_tx, result["raw_hex"])
        except Exception as e:
            log.error(f"LTC sweep broadcast failed: {e}")
            return

        log.info(
            f"LTC sweep broadcast: {txid} | {len(candidates)} UTXO(s) from "
            f"{len(set(c['user_id'] for c in candidates))} user(s) | "
            f"swept {result['swept_litoshi'] / 1e8:.8f} LTC, fee {result['fee_litoshi'] / 1e8:.8f} LTC"
        )

        by_user = {}
        for c in candidates:
            by_user.setdefault(c["user_id"], []).append(f"{c['utxo']['txid']}:{c['utxo']['vout']}")

        for uid, keys in by_user.items():
            await loop.run_in_executor(
                None,
                lambda uid=uid, keys=keys: self.wallets.update_one(
                    {"user_id": uid},
                    {"$addToSet": {"swept_ltc_utxos": {"$each": keys}}},
                ),
            )

    async def generate_address(self, user_id: str) -> tuple:
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: get_or_create_user_wallet(self.wallets, user_id)
        )

        address = user_doc.get("ltc_address")
        if not address:
            raise ValueError(f"Failed to generate LTC address for user {user_id}")

        main_addr = get_main_wallet_address()
        if main_addr and address == main_addr:
            log.critical(f"SECURITY: generate_address returned main wallet for user {user_id}! Refusing.")
            raise ValueError("Generated address matches main wallet. Contact admin.")

        return address, ""
