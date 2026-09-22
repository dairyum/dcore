# tools/wax_swap.py - Alcor DEX (swap.alcor) integration for WAX-to-WAX
# token swaps.
#
# Everything here was verified against the real, live chain and Alcor's
# real API before being written — not guessed:
#   - Contract confirmed via get_abi on "swap.alcor" (no direct "swap"
#     action; swaps are triggered by a token transfer to the contract).
#   - Memo format confirmed from real recent on-chain transfers to
#     swap.alcor: "swapexactin#<pool_id>#<account>#<min_out SYM@contract>#0"
#   - Pool data (including live spot prices "priceA"/"priceB" and the fee
#     tier) confirmed from Alcor's own public API.
#
# Quoting strategy: the preview shown to a user is a SPOT-PRICE ESTIMATE
# using the pool's own priceA/priceB fields — not a full Uniswap-V3
# tick-crossing simulation. That's a deliberate simplification (V3 math is
# easy to get subtly wrong, and getting it wrong with real money is a bad
# trade). Safety comes from the execution side instead: the actual amount
# credited to a user is always the REAL on-chain balance delta measured
# after the swap executes, never the pre-quote estimate — same
# debit-then-verify-then-credit pattern already used for withdrawals and
# NFT deposits elsewhere in this bot.
import os
import time
import logging
import requests

logger = logging.getLogger("wax_swap")

ALCOR_POOLS_API = "https://wax.alcor.exchange/api/v2/swap/pools"
SWAP_CONTRACT = "swap.alcor"
POOLS_CACHE_TTL = 30
SLIPPAGE_TOLERANCE = 0.015  # 1.5% — protects the on-chain swap itself; if
                            # the price moves past this the tx reverts and
                            # nothing is lost (the off-chain debit gets refunded)

WAX_RPC = os.getenv("WAX_HTTP_ENDPOINT", "https://wax.greymass.com")

_pools_cache = None
_pools_cache_at = 0


def get_pools(force: bool = False) -> list:
    global _pools_cache, _pools_cache_at
    now = time.time()
    if not force and _pools_cache is not None and (now - _pools_cache_at) < POOLS_CACHE_TTL:
        return _pools_cache
    try:
        resp = requests.get(ALCOR_POOLS_API, timeout=15)
        resp.raise_for_status()
        pools = resp.json()
        _pools_cache = pools
        _pools_cache_at = now
        return pools
    except Exception as e:
        logger.warning(f"Failed to fetch Alcor pools: {e}")
        return _pools_cache or []


def find_best_pool(from_contract: str, from_symbol: str, to_contract: str, to_symbol: str):
    """Direct-pair pools only — no multi-hop routing in this first version.
    Returns (pool_dict, direction) where direction is 'AtoB' or 'BtoA', or
    (None, None) if there's no direct pool for this pair."""
    pools = get_pools()
    candidates = []
    for p in pools:
        if not p.get("active"):
            continue
        a, b = p.get("tokenA") or {}, p.get("tokenB") or {}
        if a.get("contract") == from_contract and a.get("symbol") == from_symbol and \
           b.get("contract") == to_contract and b.get("symbol") == to_symbol:
            candidates.append((p, "AtoB"))
        elif b.get("contract") == from_contract and b.get("symbol") == from_symbol and \
             a.get("contract") == to_contract and a.get("symbol") == to_symbol:
            candidates.append((p, "BtoA"))
    if not candidates:
        return None, None
    candidates.sort(key=lambda x: x[0].get("tvlUSD", 0) or 0, reverse=True)
    return candidates[0]


def estimate_output(pool: dict, direction: str, amount: float):
    """Spot-price preview only (see module docstring) — returns
    (estimated_output, fee_rate)."""
    fee_rate = (pool.get("fee") or 0) / 1_000_000
    price = pool["priceA"] if direction == "AtoB" else pool["priceB"]
    effective_input = amount * (1 - fee_rate)
    return effective_input * price, fee_rate


async def get_currency_balance(account: str, contract: str, symbol: str) -> float:
    """Reads an account's on-chain balance of a specific token, via the
    standard eosio.token-style get_currency_balance RPC call (works for
    any contract that follows that standard, which every token on this
    bot's WAX side does)."""
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(
                f"{WAX_RPC}/v1/chain/get_currency_balance",
                json={"code": contract, "account": account, "symbol": symbol}
            ) as resp:
                if resp.status != 200:
                    return 0.0
                data = await resp.json()
                if not data:
                    return 0.0
                return float(str(data[0]).split(" ")[0])
    except Exception as e:
        logger.warning(f"get_currency_balance error for {account} {symbol}@{contract}: {e}")
        return 0.0


async def send_token_transfer(from_account: str, to_account: str, contract: str,
                               quantity_str: str, memo: str, private_key: str) -> dict:
    """Signs and broadcasts a standard eosio.token::transfer action. Shared
    by every fungible WAX token this bot moves (not NFT-specific — see
    cogs/nft.py's _transfer_nft_atomic for the AtomicAssets equivalent)."""
    try:
        import pyntelope

        net = pyntelope.WaxMainnet()
        data = [
            pyntelope.Data(name="from", value=pyntelope.types.Name(from_account)),
            pyntelope.Data(name="to", value=pyntelope.types.Name(to_account)),
            pyntelope.Data(name="quantity", value=pyntelope.types.Asset(quantity_str)),
            pyntelope.Data(name="memo", value=pyntelope.types.String(memo)),
        ]
        auth = pyntelope.Authorization(actor=from_account, permission="active")
        action = pyntelope.Action(account=contract, name="transfer", data=data, authorization=[auth])

        raw_tx = pyntelope.Transaction(actions=[action])
        linked_tx = raw_tx.link(net=net)
        signed_tx = linked_tx.sign(key=private_key)
        result = signed_tx.send()

        if result and "transaction_id" in result:
            return {"success": True, "transaction_id": result["transaction_id"], "result": result}
        return {"success": False, "error": "Transfer failed", "details": str(result)}
    except Exception as e:
        logger.error(f"send_token_transfer error: {e}")
        return {"success": False, "error": str(e)}
