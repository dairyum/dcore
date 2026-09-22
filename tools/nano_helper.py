import os
import asyncio
import logging
from dotenv import load_dotenv
load_dotenv()
from datetime import datetime, timezone
from tools.crypto_utils import encrypt_private_key, decrypt_if_needed, is_encrypted

log = logging.getLogger("nano_helper")

NANO_RPC_URL = os.getenv("NANO_RPC_URL", "https://app.natrium.io/api")
NANO_SEED = os.getenv("NANO_SEED", "")
NANO_REP = os.getenv("NANO_REP", "")
NANO_MAIN_WALLET = os.getenv("NANO_MAIN_WALLET", "")

MAIN_WALLET_INDEX = 0
_main_address_cache = None

_rpc_instance = None
_wallet_cache = {}


def get_rpc():
    global _rpc_instance
    if _rpc_instance is None:
        try:
            from nanohakase import RPC
            _rpc_instance = RPC(NANO_RPC_URL)
        except ImportError:
            log.error("nanohakase not installed. Run: pip install nanohakase")
            raise
    return _rpc_instance


def _get_wallet_for_index(index: int):
    from nanohakase import Wallet
    rpc = get_rpc()
    return Wallet(rpc, seed=NANO_SEED, index=index)


def get_main_wallet_address() -> str:
    if NANO_MAIN_WALLET:
        return NANO_MAIN_WALLET
    global _main_address_cache
    if _main_address_cache is None:
        try:
            _main_address_cache = _get_wallet_for_index(MAIN_WALLET_INDEX).get_address()
        except Exception:
            return ""
    return _main_address_cache


def get_or_create_user_wallet(wallets_collection, user_id: str) -> dict:
    user_doc = wallets_collection.find_one({"user_id": user_id})
    if user_doc and user_doc.get("nano_address"):
        if user_doc.get("nano_seed_index") == MAIN_WALLET_INDEX:
            log.critical(
                f"SECURITY: user {user_id} has main wallet (index 0)! "
                f"Clearing and regenerating..."
            )
            wallets_collection.update_one(
                {"user_id": user_id},
                {"$unset": {
                    "nano_address": "",
                    "nano_seed_index": "",
                    "nano_seed_encrypted": "",
                }},
            )
        else:
            return user_doc

    if not NANO_SEED:
        raise ValueError("NANO_SEED not configured in .env")
    if not NANO_REP:
        raise ValueError("NANO_REP not configured in .env — pick a representative at https://nanocharts.info or https://blocklattice.io/representatives")

    last_index_doc = wallets_collection.find_one({"_id": "nano_last_index"})
    next_index = (last_index_doc.get("index", -1) + 1) if last_index_doc else 1

    if next_index <= MAIN_WALLET_INDEX:
        next_index = MAIN_WALLET_INDEX + 1
        log.warning(
            f"Corrected wallet index to {next_index} (index 0 reserved for main wallet)"
        )

    wallet = _get_wallet_for_index(next_index)
    address = wallet.get_address()

    main_addr = get_main_wallet_address()
    if main_addr and address == main_addr:
        log.critical(
            f"SECURITY: Generated address matches main wallet for user {user_id}! "
            f"Skipping to next index."
        )
        next_index += 1
        wallet = _get_wallet_for_index(next_index)
        address = wallet.get_address()

    encrypted_seed = encrypt_private_key(NANO_SEED)

    wallets_collection.update_one(
        {"user_id": user_id},
        {"$set": {
            "nano_address": address,
            "nano_seed_index": next_index,
            "nano_seed_encrypted": encrypted_seed,
        }},
        upsert=True,
    )

    wallets_collection.update_one(
        {"_id": "nano_last_index"},
        {"$set": {"index": next_index}},
        upsert=True,
    )

    log.info(f"Nano wallet created for user {user_id}: {address} (index {next_index})")

    return wallets_collection.find_one({"user_id": user_id})


def get_user_wallet_instance(wallets_collection, user_id: str):
    from nanohakase import Wallet

    user_doc = wallets_collection.find_one({"user_id": user_id})
    if not user_doc or not user_doc.get("nano_address"):
        return None, None

    index = user_doc.get("nano_seed_index", 0)

    if index == MAIN_WALLET_INDEX:
        log.critical(
            f"SECURITY: get_user_wallet_instance called for user {user_id} with "
            f"main wallet index 0! Refusing to return main wallet instance."
        )
        return user_doc, None

    if index in _wallet_cache:
        return user_doc, _wallet_cache[index]

    wallet = _get_wallet_for_index(index)
    _wallet_cache[index] = wallet
    return user_doc, wallet


def check_balance(address: str) -> float:
    from nanohakase.util import raw_to_whole
    rpc = get_rpc()
    try:
        resp = rpc.get_account_balance(address)
        raw_balance = int(resp.get("balance", 0))
        # raw_to_whole() defaults to precision=2 (floor-truncates!) — always pass an
        # explicit precision or deposits with more than 2 decimals get silently
        # under-credited and the remainder is left stranded on-chain.
        return float(raw_to_whole(raw_balance, precision=10))
    except Exception as e:
        log.warning(f"Error checking Nano balance for {address}: {e}")
        return 0.0


def check_receivable(address: str, count: int = 20) -> list:
    rpc = get_rpc()
    try:
        resp = rpc.get_receivable(address, count=count)
        blocks = resp.get("blocks") if resp else None
        if not blocks:
            return []
        # Without a threshold, "receivable" returns a plain list of hashes;
        # with one it returns a {hash: amount} map — handle both shapes.
        return list(blocks) if isinstance(blocks, list) else list(blocks.keys())
    except Exception as e:
        log.warning(f"Error checking receivable for {address}: {e}")
        return []


def receive_pending(wallet) -> tuple:
    """Receive all pending blocks for wallet.

    Returns (hashes, total_amount) where total_amount is computed from each
    pending send block's own on-chain amount — NOT from a balance snapshot
    taken after receiving. A balance read immediately after receive_all() can
    still reflect the pre-receive value on some RPC backends (read-after-write
    lag), which previously caused freshly-received deposits to be missed by
    the balance-diff check in the deposit handler."""
    from nanohakase.util import raw_to_whole

    try:
        pending = wallet.get_receivable().get("blocks") or []
        hashes = list(pending) if isinstance(pending, list) else list(pending.keys())
        if not hashes:
            return [], 0.0

        total_raw = 0
        for h in hashes:
            try:
                info = wallet.rpc.get_block_info(h)
                total_raw += int(info.get("amount", 0))
            except Exception as e:
                log.warning(f"Could not read amount for pending Nano block {h}: {e}")

        wallet.receive_all()

        total_amount = float(raw_to_whole(total_raw, precision=10)) if total_raw else 0.0
        return hashes, total_amount
    except Exception as e:
        log.error(f"Error receiving pending Nano: {e}")
        return [], 0.0


def send_nano(wallet, to_address: str, amount: str) -> dict:
    try:
        result = wallet.send(to_address, amount)
        if result and "hash" in result:
            return {"success": True, "hash": result["hash"]}
        return {"success": False, "error": str(result)}
    except Exception as e:
        log.error(f"Error sending Nano: {e}")
        return {"success": False, "error": str(e)}


def get_main_wallet():
    return _get_wallet_for_index(MAIN_WALLET_INDEX)


def get_main_address() -> str:
    return get_main_wallet_address()


def sweep_user_wallet_to_main(wallets_collection, user_id: str, sync_col=None, skip_deposit_detect=False) -> dict:
    """Sweep all NANO from a user wallet to the main wallet (index 0).

    If sync_col is provided and skip_deposit_detect is False:
        detects and credits any pending deposit BEFORE sweeping.
    If skip_deposit_detect is True:
        assumes deposits were already credited by check_deposits — skips deposit detection.

    Returns dict with success, amount, hash, error, deposit_amount, address keys."""
    try:
        user_doc, wallet_inst = get_user_wallet_instance(wallets_collection, user_id)
        if not user_doc or not wallet_inst:
            return {"success": False, "error": "No wallet found for user"}

        address = user_doc.get("nano_address", "")

        received_hashes, received_amount = receive_pending(wallet_inst)
        if received_hashes:
            log.info(f"Received {len(received_hashes)} pending block(s) totalling {received_amount:.6f} NANO before sweep for user {user_id}")

        current_bal = check_balance(address)

        deposit_amount = 0.0
        if sync_col is not None and not skip_deposit_detect:
            sync_id = f"nano_{address}"
            sync_doc = sync_col.find_one({"_id": sync_id})
            last_bal = sync_doc.get("bal", 0.0) if sync_doc else 0.0

            if current_bal > last_bal + 0.000001:
                deposit_amount = round(current_bal - last_bal, 6)
                wallets_collection.update_one(
                    {"user_id": user_id},
                    {"$inc": {"NANO": deposit_amount}},
                )
                log.info(f"Sweep credited deposit: +{deposit_amount:.6f} NANO to user {user_id} internal balance")

            sync_col.update_one(
                {"_id": sync_id},
                {"$set": {"bal": current_bal, "last_update": datetime.now(timezone.utc)}},
                upsert=True,
            )

        if current_bal < 0.00001:
            return {"success": False, "error": "Balance too low to sweep", "balance": current_bal, "deposit_amount": deposit_amount, "address": address}

        main_wallet = get_main_wallet()
        main_address = main_wallet.get_address()

        # Floor (never round up) and shave a hair of dust off the top, so a
        # send never asks for more than what's actually on-chain if current_bal
        # is nudged by a same-instant representative/change block elsewhere.
        import math
        safe_bal = max(0.0, math.floor((current_bal - 0.000001) * 1000000) / 1000000)
        if safe_bal < 0.00001:
            return {"success": False, "error": "Balance too low to sweep", "balance": current_bal, "deposit_amount": deposit_amount, "address": address}
        amount_str = f"{safe_bal:.6f}"
        result = send_nano(wallet_inst, main_address, amount_str)

        if result.get("success"):
            idx = user_doc.get("nano_seed_index", "?")
            log.info(f"Swept {safe_bal:.6f} NANO from user {user_id} (idx {idx}) to main wallet")
            if sync_col is not None:
                sync_col.update_one({"_id": f"nano_{address}"}, {"$unset": {"sweep_fail_notified": ""}})
            return {"success": True, "amount": safe_bal, "hash": result["hash"], "deposit_amount": deposit_amount, "address": address}
        else:
            err = result.get("error", "unknown")
            # Insufficient-balance sweep failures are almost always a benign,
            # self-resolving race (a deposit/withdraw landed between our
            # balance read and the send) rather than something actionable, so
            # only log it once per address until a sweep actually succeeds
            # again — otherwise every retry cycle re-spams the same error.
            already_notified = False
            if sync_col is not None:
                sync_doc = sync_col.find_one({"_id": f"nano_{address}"}) or {}
                already_notified = sync_doc.get("sweep_fail_notified", False)
                if not already_notified:
                    sync_col.update_one(
                        {"_id": f"nano_{address}"},
                        {"$set": {"sweep_fail_notified": True}},
                        upsert=True,
                    )
            if not already_notified:
                log.warning(f"Sweep send failed for user {user_id} (will retry silently): {err}")
            return {"success": False, "error": result.get("error", "Send failed"), "balance": current_bal, "deposit_amount": deposit_amount, "address": address}

    except Exception as e:
        log.error(f"Sweep error for user {user_id}: {e}")
        return {"success": False, "error": str(e), "deposit_amount": 0.0, "address": ""}


def sweep_all_wallets(wallets_collection, sync_col=None, skip_deposit_detect=False) -> list:
    """Sweep all user wallets to main.

    If skip_deposit_detect is True: assumes check_deposits already credited deposits —
    only sweeps on-chain balance without re-detecting.
    If skip_deposit_detect is False (legacy mode): detects and credits deposits before sweeping.

    Returns list of results with user_id, seed_index, deposit_amount, address keys."""
    results = []
    users = list(wallets_collection.find({
        "nano_address": {"$exists": True, "$ne": ""},
        "user_id": {"$ne": "bot"},
    }))

    for user_doc in users:
        uid = user_doc.get("user_id")
        idx = user_doc.get("nano_seed_index")
        if idx is None or idx == MAIN_WALLET_INDEX:
            continue

        result = sweep_user_wallet_to_main(
            wallets_collection, uid, sync_col=sync_col,
            skip_deposit_detect=skip_deposit_detect,
        )
        result["user_id"] = uid
        result["seed_index"] = idx
        results.append(result)

    return results


def get_account_history(address: str, count: int = 10) -> list:
    rpc = get_rpc()
    try:
        resp = rpc.get_account_history(address, count=count)
        return resp.get("history", [])
    except Exception as e:
        log.warning(f"Error getting Nano history for {address}: {e}")
        return []
