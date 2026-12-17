"""Shared WAX price parsing for the async bot and synchronous dashboard."""
import math
import re


def positive_price(value):
    try:
        price = float(value)
        return price if math.isfinite(price) and price > 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def wax_token_ids(symbol, contract, known_tokens):
    symbol = str(symbol).strip().upper()
    contract = str(contract or '').strip().lower()
    if contract in ('', 'none', 'null', 'n/a'):
        slug = known_tokens.get(symbol)
        if not slug:
            return None, None
        contract = slug.split('-', 1)[1]
    if not re.fullmatch(r'[A-Z0-9]{1,7}', symbol):
        return None, None
    if not re.fullmatch(r'[a-z1-5.]{1,12}', contract):
        return None, None
    return f'{symbol.lower()}-{contract}', f'{symbol}-wax-{contract}'


def token_price(payload):
    data = payload.get('data') if isinstance(payload, dict) else None
    attributes = data.get('attributes') if isinstance(data, dict) else None
    return positive_price(attributes.get('price_usd')) if isinstance(attributes, dict) else 0.0


def wax_cache_key(symbol, contract, known_tokens):
    slug, _ = wax_token_ids(symbol, contract, known_tokens)
    symbol = str(symbol).strip().upper()
    # Preserve existing cache keys for canonical tokens, isolate other contracts.
    if slug == known_tokens.get(symbol) or not slug:
        return f'wax:{symbol}'
    return f'wax:{symbol}:{slug}'


def pool_price(payload, address):
    """Use the most liquid matching pool; never substitute the other token's price."""
    pools = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(pools, list):
        return 0.0, None
    candidates = []
    target = f'wax_{address}'
    for pool in pools:
        try:
            attributes = pool['attributes']
            relationships = pool['relationships']
            base = relationships['base_token']['data']['id']
            quote = relationships['quote_token']['data']['id']
            if target == base:
                price = positive_price(attributes.get('base_token_price_usd'))
                change = (attributes.get('price_change_percentage') or {}).get('h24')
            elif target == quote:
                price = positive_price(attributes.get('quote_token_price_usd'))
                # Pool percentage changes describe the base token, not the quote.
                change = None
            else:
                continue
            if price:
                try:
                    change = float(change) if change is not None else None
                    if change is not None and not math.isfinite(change):
                        change = None
                except (TypeError, ValueError):
                    change = None
                candidates.append((positive_price(attributes.get('reserve_in_usd')), price, change))
        except (KeyError, TypeError, AttributeError):
            continue
    if not candidates:
        return 0.0, None
    _, price, change = max(candidates, key=lambda item: item[0])
    return price, change
