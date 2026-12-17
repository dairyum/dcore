import os
import time
import base64
import logging
import random
import threading
from hashlib import blake2b
from dotenv import load_dotenv
load_dotenv()

import requests
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.hash import Hash
from solders.message import Message
from solders.transaction import Transaction
from solders.system_program import transfer, TransferParams

from tools.crypto_utils import encrypt_private_key

log = logging.getLogger("solana_helper")

SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
SOLANA_SEED = os.getenv("SOLANA_SEED", "")

LAMPORTS_PER_SOL = 1_000_000_000
TX_FEE_LAMPORTS = 5000  # standard base fee for a single-signature transfer

MAIN_WALLET_INDEX = 0
_main_address_cache = None
_keypair_cache = {}

_local = threading.local()


def _get_session():
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session


class SolanaReadError(RuntimeError):
    """An unavailable RPC result must never be treated as zero SOL."""


def _rpc_call(method: str, params: list, timeout: int = 15):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    resp = _get_session().post(SOLANA_RPC_URL, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid Solana response")
    if "error" in data:
        if isinstance(data["error"], dict) and data["error"].get("code") in (-32005, -32004, -32603, 429):
            raise SolanaReadError("Solana RPC busy")
        raise Exception(f"Solana RPC error: {data['error']}")
    return data.get("result")


def _read(method, params):
    # Never replay a submitted transaction or change the configured network.
    if method not in {"getBalance", "getSignaturesForAddress", "getTransaction"}:
        raise ValueError("Expected a read-only RPC call")
    for attempt in range(3):
        delay = 0.35 * (2 ** attempt) + random.uniform(0, 0.2)
        try:
            result = _rpc_call(method, params, timeout=(3, 5))
            if result is None:
                raise SolanaReadError("Result not available yet")
            return result
        except requests.HTTPError as exc:
            response = exc.response
            code = response.status_code if response is not None else None
            reason = f"HTTP {code}"
            if code not in (408, 425, 429, 500, 502, 503, 504):
                break
            wait = response.headers.get("Retry-After")
            if wait:
                if not wait.isdigit() or len(wait) > 2 or int(wait) > 3:
                    break  # defer long waits to a subsequent scan
                delay = max(delay, int(wait))
        except (requests.Timeout, requests.ConnectionError, SolanaReadError, ValueError) as exc:
            reason = type(exc).__name__
        except Exception as exc:
            reason = type(exc).__name__
            break
        if attempt < 2:
            time.sleep(delay)
    raise SolanaReadError(f"Solana {method} unavailable ({reason}). Please try again later.") from None


def _keypair_from_seed_index(index: int) -> Keypair:
    if not SOLANA_SEED:
        raise ValueError("SOLANA_SEED not configured in .env")
    seed_bytes = bytes.fromhex(SOLANA_SEED)
    digest = blake2b(seed_bytes + index.to_bytes(4, "big"), digest_size=32).digest()
    return Keypair.from_seed(digest)


def get_main_wallet() -> Keypair:
    return _keypair_from_seed_index(MAIN_WALLET_INDEX)


def get_main_address() -> str:
    global _main_address_cache
    if _main_address_cache is None:
        _main_address_cache = str(get_main_wallet().pubkey())
    return _main_address_cache


def get_or_create_user_wallet(wallets_collection, user_id: str) -> dict:
    user_doc = wallets_collection.find_one({"user_id": user_id})
    if user_doc and user_doc.get("solana_address"):
        if user_doc.get("solana_seed_index") == MAIN_WALLET_INDEX:
            log.critical(
                f"SECURITY: user {user_id} has main wallet (index 0)! "
                f"Clearing and regenerating..."
            )
            wallets_collection.update_one(
                {"user_id": user_id},
                {"$unset": {
                    "solana_address": "",
                    "solana_seed_index": "",
                    "solana_seed_encrypted": "",
                }},
            )
        else:
            return user_doc

    if not SOLANA_SEED:
        raise ValueError("SOLANA_SEED not configured in .env")

    last_index_doc = wallets_collection.find_one({"_id": "solana_last_index"})
    next_index = (last_index_doc.get("index", -1) + 1) if last_index_doc else 1

    if next_index <= MAIN_WALLET_INDEX:
        next_index = MAIN_WALLET_INDEX + 1

    keypair = _keypair_from_seed_index(next_index)
    address = str(keypair.pubkey())

    main_addr = get_main_address()
    if main_addr and address == main_addr:
        log.critical(
            f"SECURITY: Generated address matches main wallet for user {user_id}! "
            f"Skipping to next index."
        )
        next_index += 1
        keypair = _keypair_from_seed_index(next_index)
        address = str(keypair.pubkey())

    encrypted_seed = encrypt_private_key(SOLANA_SEED)

    wallets_collection.update_one(
        {"user_id": user_id},
        {"$set": {
            "solana_address": address,
            "solana_seed_index": next_index,
            "solana_seed_encrypted": encrypted_seed,
        }},
        upsert=True,
    )
    wallets_collection.update_one(
        {"_id": "solana_last_index"},
        {"$set": {"index": next_index}},
        upsert=True,
    )

    log.info(f"Solana wallet created for user {user_id}: {address} (index {next_index})")
    return wallets_collection.find_one({"user_id": user_id})


def get_user_keypair(wallets_collection, user_id: str):
    user_doc = wallets_collection.find_one({"user_id": user_id})
    if not user_doc or not user_doc.get("solana_address"):
        return None, None

    index = user_doc.get("solana_seed_index", 0)
    if index == MAIN_WALLET_INDEX:
        log.critical(
            f"SECURITY: get_user_keypair called for user {user_id} with main "
            f"wallet index 0! Refusing to return main wallet instance."
        )
        return user_doc, None

    if index in _keypair_cache:
        return user_doc, _keypair_cache[index]

    keypair = _keypair_from_seed_index(index)
    _keypair_cache[index] = keypair
    return user_doc, keypair


def check_balance(address: str) -> float:
    result = _read("getBalance", [address])
    lamports = result.get("value") if isinstance(result, dict) else None
    if type(lamports) is not int or lamports < 0:
        raise SolanaReadError("Invalid Solana balance response")
    return round(lamports / LAMPORTS_PER_SOL, 9)


def get_new_signatures(address: str, until_signature: str = None, limit: int = 50) -> list:
    """Newest-first list of confirmed signatures for an address, stopping at
    until_signature if given (i.e. only signatures newer than that one)."""
    opts = {"limit": limit, "commitment": "finalized"}
    if until_signature:
        opts["until"] = until_signature
    result = _read("getSignaturesForAddress", [address, opts])
    if not isinstance(result, list) or any(not isinstance(row, dict) or not row.get("signature") for row in result):
        raise SolanaReadError("Invalid Solana signature response")
    return result


def get_incoming_amount(signature: str, address: str) -> float:
    """Net SOL received by address in this transaction, computed from the
    transaction's own pre/post balances — not a balance snapshot, so it can't
    be missed by RPC read lag the way a balance-diff check can."""
    result = _read("getTransaction", [signature, {
        "encoding": "json", "maxSupportedTransactionVersion": 0, "commitment": "finalized",
    }])
    try:
        meta = result["meta"]
        if meta["err"] is not None:
            return 0.0
        loaded = meta.get("loadedAddresses") or {}
        keys = result["transaction"]["message"]["accountKeys"] + loaded.get("writable", []) + loaded.get("readonly", [])
        idx = keys.index(address)
        delta = meta["postBalances"][idx] - meta["preBalances"][idx]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SolanaReadError("Incomplete Solana transaction. Will retry on next scan.") from exc
    return round(max(0, delta) / LAMPORTS_PER_SOL, 9)


def _get_latest_blockhash() -> Hash:
    result = _rpc_call("getLatestBlockhash", [{"commitment": "confirmed"}])
    blockhash_str = result["value"]["blockhash"]
    return Hash.from_string(blockhash_str)


def send_sol(keypair: Keypair, to_address: str, amount: float) -> dict:
    try:
        lamports = int(round(amount * LAMPORTS_PER_SOL))
        if lamports <= 0:
            return {"success": False, "error": "Amount too small"}

        to_pubkey = Pubkey.from_string(to_address)
        blockhash = _get_latest_blockhash()

        ix = transfer(TransferParams(
            from_pubkey=keypair.pubkey(), to_pubkey=to_pubkey, lamports=lamports,
        ))
        msg = Message.new_with_blockhash([ix], keypair.pubkey(), blockhash)
        tx = Transaction.new_unsigned(msg)
        tx.sign([keypair], blockhash)

        raw_b64 = base64.b64encode(bytes(tx)).decode()
        signature = _rpc_call("sendTransaction", [raw_b64, {
            "encoding": "base64", "skipPreflight": False, "maxRetries": 3,
        }])

        # sendTransaction returns as soon as the node accepts it into the
        # mempool, not once it's actually confirmed — poll briefly for finality.
        for _ in range(20):
            time.sleep(1.5)
            status = _rpc_call("getSignatureStatuses", [[signature], {"searchTransactionHistory": True}])
            entries = status.get("value", []) if status else []
            info = entries[0] if entries else None
            if info is None:
                continue
            if info.get("err"):
                return {"success": False, "error": str(info["err"])}
            conf = info.get("confirmationStatus")
            if conf in ("confirmed", "finalized"):
                return {"success": True, "hash": signature}

        # Not confirmed within the poll window — caller should treat as
        # unresolved rather than a clean failure (the tx may still land).
        return {"success": False, "error": "Timed out waiting for confirmation", "hash": signature, "pending": True}
    except Exception as e:
        log.error(f"Error sending Solana: {e}")
        return {"success": False, "error": str(e)}


def sweep_user_wallet_to_main(wallets_collection, user_id: str) -> dict:
    """Sweep almost all SOL from a user wallet to the main wallet, leaving
    enough behind to cover this transaction's own network fee."""
    try:
        user_doc, keypair = get_user_keypair(wallets_collection, user_id)
        if not user_doc or not keypair:
            return {"success": False, "error": "No wallet found for user"}

        address = user_doc.get("solana_address", "")
        current_bal = check_balance(address)
        fee_sol = TX_FEE_LAMPORTS / LAMPORTS_PER_SOL

        if current_bal <= fee_sol:
            return {"success": False, "error": "Balance too low to sweep", "balance": current_bal, "address": address}

        sweep_amount = round(current_bal - fee_sol, 9)
        main_address = get_main_address()
        result = send_sol(keypair, main_address, sweep_amount)

        if result.get("success"):
            idx = user_doc.get("solana_seed_index", "?")
            log.info(f"Swept {sweep_amount:.9f} SOL from user {user_id} (idx {idx}) to main wallet")
            return {"success": True, "amount": sweep_amount, "hash": result["hash"], "address": address}
        return {"success": False, "error": result.get("error", "Send failed"), "balance": current_bal, "address": address}
    except SolanaReadError as exc:
        log.warning("Solana sweep deferred: %s", exc)
        return {"success": False, "error": str(exc), "address": address, "pending": True}
    except Exception as e:
        log.error(f"Sweep error for user {user_id}: {e}")
        return {"success": False, "error": str(e), "address": ""}


def sweep_all_wallets(wallets_collection) -> list:
    """Backstop sweep for any user address left with a balance after the
    per-deposit sweep (e.g. a transient failure on the first attempt)."""
    results = []
    users = list(wallets_collection.find({
        "solana_address": {"$exists": True, "$ne": ""},
        "user_id": {"$ne": "bot"},
    }))
    for user_doc in users:
        uid = user_doc.get("user_id")
        idx = user_doc.get("solana_seed_index")
        if idx is None or idx == MAIN_WALLET_INDEX:
            continue
        result = sweep_user_wallet_to_main(wallets_collection, uid)
        result["user_id"] = uid
        result["seed_index"] = idx
        results.append(result)
    return results
