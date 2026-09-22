# tools/ltc_helper.py - Litecoin (UTXO) wallet, sweep and withdraw support
#
# Unlike Nano/Banano/Solana (account-based, feeless or near-feeless), Litecoin
# is UTXO-based and charges a real miner fee per transaction. The pattern here
# mirrors nano_helper.py where it can (per-user address derived from a single
# master seed + index, index 0 reserved for the main/hot wallet, address
# re-derived on demand rather than ever persisting a private key), but differs
# in two important ways discussed with the user:
#   1. No per-user encrypted seed is stored in MongoDB (nano_helper.py does this
#      — every user's wallet doc holds an encrypted copy of the SAME shared
#      seed, which is unnecessary since the seed already lives in LTC_SEED and
#      only widens the blast radius of a DB leak). Only the derivation index is
#      stored per user.
#   2. Sweeping is BATCHED: many users' UTXOs are combined into a single sweep
#      transaction (one fee for N deposits) instead of one sweep tx per user,
#      because a UTXO transaction's fee scales with input/output count, not
#      with value — batching is the standard exchange technique for this and
#      is what makes frequent sweeping of small deposits economical.
#
# Blockchain access is via litecoinspace.org's public esplora-compatible API
# (the same open-source explorer software as mempool.space/blockstream.info,
# just for Litecoin) — no local node required:
#   https://litecoinspace.org/api/address/{addr}/utxo
#   https://litecoinspace.org/api/v1/fees/recommended
#   https://litecoinspace.org/api/tx  (broadcast)
import os
import logging
import requests
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("ltc_helper")

LTC_SEED = os.getenv("LTC_SEED", "")  # BIP39 mnemonic phrase
LTC_MAIN_WALLET = os.getenv("LTC_MAIN_WALLET", "")  # optional override for the main/hot wallet address

ESPLORA_API = "https://litecoinspace.org/api"
COIN_TYPE_PATH = "m/44'/2'/0'/0/{index}"  # SLIP-44 coin type 2 = Litecoin

MAIN_WALLET_INDEX = 0
MIN_CONFIRMATIONS = 1
DUST_LIMIT_LITOSHI = 1000  # ~0.00001 LTC — below this a UTXO/output isn't worth its own fee weight
DEFAULT_FEE_RATE = 5  # sat/vByte fallback if the fee API is unreachable
MAX_SWEEP_INPUTS = 25  # cap per batch sweep tx so it stays a reasonably sized/standard transaction

_master_key_cache = None
_main_address_cache = None


def _get_master_key():
    """Derives (and caches) the master HDKey from LTC_SEED. Import is local so
    the whole bot doesn't hard-fail at startup if bitcoinlib isn't needed yet."""
    global _master_key_cache
    if _master_key_cache is None:
        if not LTC_SEED:
            raise ValueError("LTC_SEED not configured in .env")
        from bitcoinlib.keys import HDKey
        from bitcoinlib.mnemonic import Mnemonic
        seed = Mnemonic().to_seed(LTC_SEED)
        _master_key_cache = HDKey.from_seed(seed, network="litecoin")
    return _master_key_cache


def _derive_key(index: int):
    """Deterministically re-derives the HDKey for a given index. Never stored —
    recomputed from LTC_SEED + index every time it's needed."""
    master = _get_master_key()
    return master.key_for_path(COIN_TYPE_PATH.format(index=index))


def get_main_wallet_address() -> str:
    if LTC_MAIN_WALLET:
        return LTC_MAIN_WALLET
    global _main_address_cache
    if _main_address_cache is None:
        try:
            _main_address_cache = _derive_key(MAIN_WALLET_INDEX).address()
        except Exception:
            return ""
    return _main_address_cache


def get_or_create_user_wallet(wallets_collection, user_id: str) -> dict:
    """Assigns (or returns) this user's Litecoin deposit address. Mirrors
    nano_helper.get_or_create_user_wallet's index-allocation pattern."""
    user_doc = wallets_collection.find_one({"user_id": user_id})
    if user_doc and user_doc.get("ltc_address"):
        if user_doc.get("ltc_seed_index") == MAIN_WALLET_INDEX:
            log.critical(f"SECURITY: user {user_id} has main wallet (index 0)! Clearing and regenerating...")
            wallets_collection.update_one(
                {"user_id": user_id},
                {"$unset": {"ltc_address": "", "ltc_seed_index": ""}},
            )
        else:
            return user_doc

    if not LTC_SEED:
        raise ValueError("LTC_SEED not configured in .env")

    last_index_doc = wallets_collection.find_one({"_id": "ltc_last_index"})
    next_index = (last_index_doc.get("index", -1) + 1) if last_index_doc else 1
    if next_index <= MAIN_WALLET_INDEX:
        next_index = MAIN_WALLET_INDEX + 1

    address = _derive_key(next_index).address()

    main_addr = get_main_wallet_address()
    if main_addr and address == main_addr:
        log.critical(f"SECURITY: Generated LTC address matches main wallet for user {user_id}! Skipping to next index.")
        next_index += 1
        address = _derive_key(next_index).address()

    wallets_collection.update_one(
        {"user_id": user_id},
        {"$set": {"ltc_address": address, "ltc_seed_index": next_index}},
        upsert=True,
    )
    wallets_collection.update_one(
        {"_id": "ltc_last_index"},
        {"$set": {"index": next_index}},
        upsert=True,
    )

    log.info(f"LTC wallet created for user {user_id}: {address} (index {next_index})")
    return wallets_collection.find_one({"user_id": user_id})


# ================== ESPLORA (litecoinspace.org) CLIENT ==================

def get_utxos(address: str) -> list:
    try:
        r = requests.get(f"{ESPLORA_API}/address/{address}/utxo", timeout=15)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning(f"Error fetching UTXOs for {address}: {e}")
        return []


def get_confirmed_utxos(address: str) -> list:
    return [u for u in get_utxos(address) if u.get("status", {}).get("confirmed")]


def check_balance(address: str) -> float:
    """Confirmed balance only, in whole LTC."""
    total_litoshi = sum(u.get("value", 0) for u in get_confirmed_utxos(address))
    return total_litoshi / 1e8


def get_fee_rate() -> int:
    """sat/vByte, from litecoinspace.org's recommended-fees endpoint.
    Falls back to DEFAULT_FEE_RATE if the API is unreachable."""
    try:
        r = requests.get(f"{ESPLORA_API}/v1/fees/recommended", timeout=10)
        r.raise_for_status()
        data = r.json()
        rate = data.get("halfHourFee") or data.get("economyFee") or DEFAULT_FEE_RATE
        return max(1, int(rate))
    except Exception as e:
        log.warning(f"Error fetching LTC fee rate, using default {DEFAULT_FEE_RATE} sat/vB: {e}")
        return DEFAULT_FEE_RATE


def broadcast_tx(raw_hex: str) -> str:
    """Broadcasts a raw signed transaction. Returns the txid, raises on failure."""
    r = requests.post(f"{ESPLORA_API}/tx", data=raw_hex, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"Broadcast failed ({r.status_code}): {r.text}")
    return r.text.strip()


def estimate_vsize(n_inputs: int, n_outputs: int) -> float:
    """Standard approximation for a native segwit P2WPKH transaction, with a
    10% safety buffer so an estimate-before-fee-selection never ends up
    slightly underpaying (better to overpay a fraction of a cent than have a
    withdrawal get stuck unconfirmed)."""
    base = 10.5 + 68 * n_inputs + 31 * n_outputs
    return base * 1.10


# ================== TRANSACTION BUILDING ==================

def build_sweep_tx(candidates: list, dest_address: str) -> dict:
    """Batches multiple users' deposit UTXOs into ONE sweep transaction to the
    main wallet — one network fee shared across every deposit in the batch,
    instead of one fee per user. `candidates` is a list of
    {"utxo": <esplora utxo dict>, "index": <derivation index>} entries
    (already capped to MAX_SWEEP_INPUTS by the caller).

    Returns {"raw_hex", "txid_inputs" (for marking as swept), "fee_litoshi",
    "swept_litoshi"} or None if there was nothing worth sweeping (e.g. the fee
    would consume the entire batch).
    """
    from bitcoinlib.transactions import Transaction

    if not candidates:
        return None

    total_in = sum(c["utxo"]["value"] for c in candidates)
    fee_rate = get_fee_rate()
    vsize = estimate_vsize(len(candidates), 1)
    fee = int(vsize * fee_rate)

    swept = total_in - fee
    if swept <= DUST_LIMIT_LITOSHI:
        log.info(f"Sweep batch skipped: {total_in} litoshi in, fee {fee} litoshi — not worth sweeping yet")
        return None

    t = Transaction(network="litecoin", witness_type="segwit")
    keys_by_index = {}
    for c in candidates:
        idx = c["index"]
        if idx not in keys_by_index:
            keys_by_index[idx] = _derive_key(idx)
        key = keys_by_index[idx]
        utxo = c["utxo"]
        t.add_input(prev_txid=utxo["txid"], output_n=utxo["vout"], keys=key.public_hex, value=utxo["value"], witness_type="segwit")

    t.add_output(swept, dest_address)

    for i, c in enumerate(candidates):
        key = keys_by_index[c["index"]]
        t.sign(key.private_hex, index_n=i)

    if not t.verify():
        raise RuntimeError("Sweep transaction failed signature verification — refusing to broadcast")

    return {
        "raw_hex": t.raw_hex(),
        "utxo_keys": [f"{c['utxo']['txid']}:{c['utxo']['vout']}" for c in candidates],
        "fee_litoshi": fee,
        "swept_litoshi": swept,
    }


def build_withdraw_tx(to_address: str, amount_litoshi: int, change_address: str = None) -> dict:
    """Builds and signs a withdrawal transaction spending from the main/hot
    wallet's own UTXOs. Simple oldest-first coin selection; sends change back
    to the main wallet if there's a meaningful amount left over.

    Returns {"raw_hex", "fee_litoshi", "actual_amount_litoshi"} or raises
    ValueError if the hot wallet doesn't have enough confirmed balance.
    """
    from bitcoinlib.transactions import Transaction

    main_index = MAIN_WALLET_INDEX
    main_key = _derive_key(main_index)
    main_address = main_key.address()
    change_address = change_address or main_address

    utxos = get_confirmed_utxos(main_address)
    utxos.sort(key=lambda u: u.get("status", {}).get("block_height", 0))  # oldest first

    fee_rate = get_fee_rate()
    selected = []
    total_selected = 0

    for utxo in utxos:
        selected.append(utxo)
        total_selected += utxo["value"]
        # Recompute the fee assuming one change output — if we already cover
        # amount + fee, stop selecting more inputs than necessary.
        vsize = estimate_vsize(len(selected), 2)
        fee = int(vsize * fee_rate)
        if total_selected >= amount_litoshi + fee:
            break

    vsize_final = estimate_vsize(len(selected), 2)
    fee = int(vsize_final * fee_rate)

    if total_selected < amount_litoshi + fee:
        raise ValueError(
            f"Hot wallet has insufficient confirmed LTC: need {(amount_litoshi + fee) / 1e8:.8f}, "
            f"have {total_selected / 1e8:.8f}"
        )

    change = total_selected - amount_litoshi - fee

    t = Transaction(network="litecoin", witness_type="segwit")
    for utxo in selected:
        t.add_input(prev_txid=utxo["txid"], output_n=utxo["vout"], keys=main_key.public_hex, value=utxo["value"], witness_type="segwit")

    t.add_output(amount_litoshi, to_address)

    if change > DUST_LIMIT_LITOSHI:
        t.add_output(change, change_address)
    else:
        # Dust change isn't worth its own output weight — fold it into the fee.
        fee += change
        change = 0

    for i in range(len(selected)):
        t.sign(main_key.private_hex, index_n=i)

    if not t.verify():
        raise RuntimeError("Withdrawal transaction failed signature verification — refusing to broadcast")

    return {"raw_hex": t.raw_hex(), "fee_litoshi": fee, "actual_amount_litoshi": amount_litoshi}


def estimate_withdraw_fee_ltc() -> float:
    """Rough fee estimate in LTC for a typical 1-input-2-output withdrawal,
    used to show the user an upfront estimate before they confirm."""
    fee_rate = get_fee_rate()
    vsize = estimate_vsize(1, 2)
    return (vsize * fee_rate) / 1e8
