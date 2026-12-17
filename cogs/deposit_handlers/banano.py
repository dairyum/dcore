import asyncio
import logging
from datetime import datetime, timezone
from .base import BaseDeposit
from tools.banano_helper import (
    get_main_wallet_address,
    get_or_create_user_wallet,
    get_user_wallet_instance,
    check_balance,
    check_receivable,
    receive_pending,
    get_rpc,
    sweep_user_wallet_to_main,
)

log = logging.getLogger("deposit.banano")

_banano_lock = asyncio.Lock()


class BananoDeposit(BaseDeposit):

    def __init__(self, bot, wallets_collection, sync_col):
        super().__init__(bot, wallets_collection, sync_col)
        self.blockchain = "banano"
        self.processed_hashes = set()

    async def load_metadata(self):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"processed_banano_deposits": {"$exists": True}})),
        )
        for doc in docs:
            self.processed_hashes.update(set(doc.get("processed_banano_deposits", [])))
        log.info(f"Loaded {len(self.processed_hashes)} processed Banano deposits")

    async def check_deposits(self):
        if not self.bot.is_ready():
            return

        if _banano_lock.locked():
            log.debug("Banano: skipping check_deposits — sweep in progress")
            return

        async with _banano_lock:
            await self._do_check_deposits()

    async def _do_check_deposits(self):
        loop = asyncio.get_event_loop()

        users = await loop.run_in_executor(
            None,
            lambda: list(self.wallets.find({"banano_address": {"$exists": True, "$ne": ""}})),
        )

        if not users:
            return

        log.debug(f"Banano: Checking {len(users)} address(es) for deposits...")

        for user_doc in users:
            uid = user_doc.get("user_id")
            address = user_doc.get("banano_address")

            if not uid or not address or uid == "bot":
                continue

            try:
                await self._check_and_sweep_user(loop, uid, address, user_doc)
            except Exception as e:
                log.warning(f"Banano check error for {address[:16]}...: {e}")

            await asyncio.sleep(0.5)

    async def _check_and_sweep_user(self, loop, uid, address, user_doc):
        sync_id = f"banano_{address}"
        event_field = "banano_deposit_event"
        # Credit and this recovery event are one atomic wallet update.
        fresh_doc = await self.get_user_wallet(uid)
        event = fresh_doc.get(event_field) if fresh_doc else None
        if event:
            await self._finish_deposit(loop, uid, address, sync_id, event_field, event)
            return
        sync_doc = await loop.run_in_executor(
            None, lambda: self.sync_col.find_one({"_id": sync_id})
        ) or {}
        _, wallet_inst = await loop.run_in_executor(
            None, lambda: get_user_wallet_instance(self.wallets, uid)
        )

        received_hashes, received_amount = [], 0.0
        if wallet_inst:
            received_hashes, received_amount = await loop.run_in_executor(None, receive_pending, wallet_inst)
            if received_hashes:
                log.info(f"Received {len(received_hashes)} pending Banano block(s) totalling {received_amount:.4f} BAN for user {uid}")

        current_bal = await loop.run_in_executor(None, check_balance, address)

        last_bal = sync_doc.get("observed_bal", sync_doc.get("bal", 0.0))

        # Primary signal: the amount actually pulled in by receive_pending() this
        # cycle — computed from each pending block's own amount, so it can't be
        # missed by a balance read that hasn't caught up with the receive yet.
        # Fallback: any balance increase not explained by that receive (e.g. the
        # bot restarted mid-cycle and current_bal is already ahead of sync).
        from decimal import Decimal, ROUND_DOWN
        amount = float(Decimal(str(max(0, received_amount))).quantize(Decimal("0.0001"), rounding=ROUND_DOWN))
        # After a sweep, an old balance must not appear to be another deposit.
        # Use one account_info snapshot, and verify its frontier follows our send.
        if sync_doc.get("sweep_inflight"):
            # Keep receiving new deposits, but an ambiguous prior send cannot
            # authorize balance-difference recovery or another sweep.
            current_bal = last_bal
        elif sync_doc.get("last_sweep_hash"):
            def confirmed_snapshot():
                info = wallet_inst.get_account_info()
                sweep = wallet_inst.rpc.get_block_info(sync_doc["last_sweep_hash"])
                frontier = wallet_inst.rpc.get_block_info(info["frontier"])
                if (sweep.get("block_account") != address or frontier.get("block_account") != address
                        or int(frontier["height"]) < int(sweep["height"])):
                    raise ValueError("Snapshot does not follow last sweep")
                from bananopie.util import raw_to_whole
                return float(raw_to_whole(int(info["balance"]), precision=10))
            try:
                current_bal = await loop.run_in_executor(None, confirmed_snapshot)
            except Exception:
                current_bal = last_bal
        unexplained_gap = Decimal(str(current_bal)) - Decimal(str(last_bal)) - Decimal(str(amount))
        if unexplained_gap >= Decimal("0.0001"):
            amount = float((Decimal(str(amount)) + unexplained_gap).quantize(Decimal("0.0001"), rounding=ROUND_DOWN))

        if amount > 0:
            log.info(f"BANANO DEPOSIT: +{amount:.4f} BAN | Address: {address[:16]}... | User: {uid}")

            event = {"amount": amount, "observed_bal": last_bal + amount,
                     "credited_bal": sync_doc.get("credited_bal", 0.0) + amount}
            result = await loop.run_in_executor(None, lambda: self.wallets.update_one(
                {"user_id": uid, event_field: {"$exists": False}},
                {"$inc": {"BAN": amount}, "$set": {event_field: event}},
            ))
            if not result.modified_count:
                return
            await self._finish_deposit(loop, uid, address, sync_id, event_field, event)

        if uid != "bot" and user_doc.get("banano_seed_index", 0) != 0:
            try:
                sweep_result = await loop.run_in_executor(
                    None,
                    lambda: sweep_user_wallet_to_main(
                        self.wallets, uid,
                        sync_col=self.sync_col,
                        skip_deposit_detect=True,
                    ),
                )
                if sweep_result.get("success"):
                    amt = sweep_result["amount"]
                    log.info(f"Swept {amt:.4f} BAN from user {uid} to main wallet")
                elif sweep_result.get("error") not in (
                    "Balance too low to sweep",
                    "Balance too low after receive",
                ):
                    log.debug(f"Sweep skipped for {uid}: {sweep_result.get('error')}")
            except Exception as sweep_err:
                log.warning(f"Sweep error for user {uid}: {sweep_err}")

    async def _finish_deposit(self, loop, uid, address, sync_id, event_field, event):
        await loop.run_in_executor(None, lambda: self.sync_col.update_one(
            {"_id": sync_id}, {"$set": {
                "bal": event["observed_bal"], "observed_bal": event["observed_bal"],
                "credited_bal": event["credited_bal"], "last_update": datetime.now(timezone.utc),
            }}, upsert=True,
        ))
        extra = (f"Network: **Banano**\nAddress: {address}\n"
                 f"[View on Banano Explorer](https://creeper.banano.cc/explorer/account/{address})")
        await self.notify_user(uid, "BAN", event["amount"], {"symbol": "BAN", "precision": 4}, extra)
        await self.log_deposit(uid, "BAN", event["amount"], "", address)
        await loop.run_in_executor(None, lambda: self.wallets.update_one(
            {"user_id": uid, event_field: event}, {"$unset": {event_field: ""}},
        ))

    async def generate_address(self, user_id: str) -> tuple:
        loop = asyncio.get_event_loop()
        user_doc = await loop.run_in_executor(
            None, lambda: get_or_create_user_wallet(self.wallets, user_id)
        )

        address = user_doc.get("banano_address")
        if not address:
            raise ValueError(f"Failed to generate Banano address for user {user_id}")

        main_addr = get_main_wallet_address()
        if main_addr and address == main_addr:
            log.critical(
                f"SECURITY: generate_address returned main wallet for user {user_id}! "
                f"Refusing to return main wallet address."
            )
            raise ValueError("Generated address matches main wallet. Contact admin.")

        return address, ""
