# tools/evm_helper.py - Shared master-wallet HD derivation for ALL EVM chains
# (BNB Smart Chain, Polygon, Ethereum, Arbitrum One, Optimism, Avalanche,
# Sonic) + Tron.
#
# Before this file existed, every chain's deposit handler called
# `Account.create()` independently per user, storing a fresh random key
# straight in that user's wallet document (encrypted) — meaning withdrawals
# and sweeps signed with the USER'S OWN individually-held key, and there was
# no shared hot wallet, no env var for one, and critically no way to fund
# gas on those addresses (a sweep/withdraw could only ever succeed if the
# user's own address already happened to hold native gas, which nothing in
# the bot ever provided).
#
# This mirrors the pattern already used for Nano/Banano/LTC/Solana: one
# master seed in .env, a deterministic address per user (index 0 reserved
# for the main/hot wallet), never persisting a private key — it's always
# re-derived from EVM_SEED + index. Because every EVM chain shares the same
# secp256k1 address format, ONE derived address is valid on ALL of them
# (exactly like a MetaMask account looks identical on every EVM network) —
# so this single helper covers BNB/Polygon/Arbitrum/Optimism/Avalanche/Sonic/
# Ethereum at once, instead of needing a separate seed per chain.
import os
import logging

log = logging.getLogger("evm_helper")

EVM_SEED = os.getenv("EVM_SEED", "")  # BIP39 mnemonic phrase
EVM_MAIN_WALLET = os.getenv("EVM_MAIN_WALLET", "")  # optional override for the main/hot wallet address

COIN_TYPE_PATH = "m/44'/60'/0'/0/{index}"  # SLIP-44 coin type 60 = Ethereum (shared by every EVM chain)
MAIN_WALLET_INDEX = 0

_account_module = None
_main_address_cache = None


def _Account():
    global _account_module
    if _account_module is None:
        from eth_account import Account
        Account.enable_unaudited_hdwallet_features()
        _account_module = Account
    return _account_module


def _derive_account(index: int):
    """Deterministically re-derives the account for a given index. Never
    stored — recomputed from EVM_SEED + index every time it's needed."""
    if not EVM_SEED:
        raise ValueError("EVM_SEED not configured in .env")
    return _Account().from_mnemonic(EVM_SEED, account_path=COIN_TYPE_PATH.format(index=index))


def get_main_wallet_address() -> str:
    if EVM_MAIN_WALLET:
        return EVM_MAIN_WALLET
    global _main_address_cache
    if _main_address_cache is None:
        try:
            _main_address_cache = _derive_account(MAIN_WALLET_INDEX).address
        except Exception:
            return ""
    return _main_address_cache


def get_main_wallet_key() -> str:
    return _derive_account(MAIN_WALLET_INDEX).key.hex()


def get_or_create_user_wallet(wallets_collection, user_id: str) -> dict:
    """Assigns (or returns) this user's EVM deposit address — shared across
    every EVM chain. Mirrors nano_helper.get_or_create_user_wallet's
    index-allocation pattern."""
    user_doc = wallets_collection.find_one({"user_id": user_id})

    if user_doc and user_doc.get("address"):
        index = user_doc.get("evm_seed_index")
        if index == MAIN_WALLET_INDEX:
            log.critical(f"SECURITY: user {user_id} has main EVM wallet (index 0)! Clearing and regenerating...")
            wallets_collection.update_one(
                {"user_id": user_id},
                {"$unset": {"address": "", "evm_seed_index": ""}},
            )
        elif index is not None:
            # New-architecture wallet: 'address' MUST match the key derived
            # from EVM_SEED + index, because that derived key is what signs
            # withdrawals/sweeps. If they disagree, the stored address was
            # corrupted (e.g. by the old doge_helper bug that overwrote it with
            # a random Account.create() address) — repair it to the derived
            # one so deposits, sweeps and withdrawals all use one wallet.
            try:
                expected = _derive_account(index).address
            except Exception as e:
                log.warning(f"Could not verify EVM address for user {user_id} (index {index}): {e}")
                return user_doc
            if user_doc["address"].lower() != expected.lower():
                log.critical(
                    f"SECURITY: repairing mismatched EVM address for user {user_id}: "
                    f"{user_doc['address']} -> {expected} (index {index})"
                )
                wallets_collection.update_one(
                    {"user_id": user_id},
                    {"$set": {"address": expected}},
                )
                user_doc = wallets_collection.find_one({"user_id": user_id})
            return user_doc
        else:
            # Legacy wallet (independently generated key stored on the doc) —
            # already assigned, leave it as-is.
            return user_doc

    if not EVM_SEED:
        raise ValueError("EVM_SEED not configured in .env")

    last_index_doc = wallets_collection.find_one({"_id": "evm_last_index"})
    next_index = (last_index_doc.get("index", -1) + 1) if last_index_doc else 1
    if next_index <= MAIN_WALLET_INDEX:
        next_index = MAIN_WALLET_INDEX + 1

    address = _derive_account(next_index).address

    main_addr = get_main_wallet_address()
    if main_addr and address.lower() == main_addr.lower():
        log.critical(f"SECURITY: Generated EVM address matches main wallet for user {user_id}! Skipping to next index.")
        next_index += 1
        address = _derive_account(next_index).address

    wallets_collection.update_one(
        {"user_id": user_id},
        {"$set": {"address": address, "evm_seed_index": next_index}},
        upsert=True,
    )
    wallets_collection.update_one(
        {"_id": "evm_last_index"},
        {"$set": {"index": next_index}},
        upsert=True,
    )

    log.info(f"EVM wallet created for user {user_id}: {address} (index {next_index}) — valid on every EVM chain")
    return wallets_collection.find_one({"user_id": user_id})


def get_user_private_key(wallets_collection, user_id: str) -> str | None:
    """Returns the signing key for this user's EVM address — re-derived from
    EVM_SEED + index for anyone created after this refactor, with a fallback
    to the old per-user encrypted-and-stored key for anyone created before
    it (so nothing that was already working silently breaks)."""
    user_doc = wallets_collection.find_one({"user_id": user_id})
    if not user_doc:
        return None

    index = user_doc.get("evm_seed_index")
    if index and index != MAIN_WALLET_INDEX:
        return _derive_account(index).key.hex()

    encrypted = user_doc.get("private_key")
    if encrypted:
        from tools.crypto_utils import decrypt_if_needed
        return decrypt_if_needed(encrypted)
    return None
