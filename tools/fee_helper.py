# tools/fee_helper.py - Converts a chain's native gas fee into the
# withdrawn token's own units, via live USD prices.
#
# The hot wallet always pays real network fees in the chain's NATIVE coin
# (ETH, MATIC, BNB, ...), even when a user withdraws an ERC20/BEP20 token —
# but a user withdrawing e.g. USDC has no reason to hold any native ETH
# balance to be charged from. So the fee the USER pays is billed in the
# SAME token they're withdrawing, converted at the current native/token USD
# price ratio — the standard pattern exchanges use for token withdrawal fees.
import logging

log = logging.getLogger("fee_helper")


async def native_fee_to_token(bot, native_symbol: str, native_fee: float, token_info: dict):
    """Converts native_fee (denominated in native_symbol) into an equivalent
    amount of token_info's own token. Returns None if it can't be safely
    converted (missing price data) — callers must treat None as "can't
    charge the correct fee right now", not as a free withdrawal."""
    symbol = token_info.get('symbol', '')
    if symbol == native_symbol:
        return native_fee

    from tools.balance_helper import get_cached_price_async

    native_token = next((t for t in getattr(bot, 'tokens', []) if t['symbol'] == native_symbol), None)
    if not native_token:
        log.warning(f"No token entry for native symbol {native_symbol}; can't price-convert fee")
        return None

    native_usd = await get_cached_price_async(native_token)
    token_usd = await get_cached_price_async(token_info)
    if not native_usd or not token_usd:
        log.warning(f"Missing USD price for {native_symbol} or {symbol}; can't price-convert fee")
        return None

    return (native_fee * native_usd) / token_usd
