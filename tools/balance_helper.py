import asyncio
import logging
from price import price_cache, get_token_price, CACHE_TTL, NEGATIVE_CACHE_TTL, WAX_TOKENS
from tools.wax_prices import wax_cache_key
import time

logger = logging.getLogger(__name__)

_pending_fetches = {}

async def get_cached_price_async(token_dict):
    """Get token price from cache, fetching if missing/expired."""
    if not token_dict:
        return 0.0

    blockchain = token_dict.get('blockchain', 'wax').lower()
    symbol = token_dict.get('symbol', '').upper()
    contract = token_dict.get('contract_address') or token_dict.get('contract')

    if blockchain == 'wax':
        cache_key = wax_cache_key(symbol, contract, WAX_TOKENS)
    else:
        cache_key = f"evm:{blockchain}:{symbol}:{contract}"

    now = time.time()

    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        # A cached 0.0 is a remembered *failure*, not a confirmed $0 price —
        # only trust it for NEGATIVE_CACHE_TTL, not the full hour a real
        # price gets, so a transient API miss doesn't show "no price" for
        # up to an hour after the source recovers.
        ttl = CACHE_TTL if val > 0 else NEGATIVE_CACHE_TTL
        if now - timestamp < ttl:
            return val

    if cache_key in _pending_fetches:
        try:
            return await _pending_fetches[cache_key]
        except:
            return 0.0

    fetch_task = asyncio.create_task(get_token_price(token_dict))
    _pending_fetches[cache_key] = fetch_task

    try:
        price = await fetch_task
        return price if price else 0.0
    except Exception as e:
        logger.warning(f"Failed to fetch price for {symbol}: {e}")
        return 0.0
    finally:
        _pending_fetches.pop(cache_key, None)

def get_cached_price(token_dict):
    """Synchronous wrapper - returns 0.0 if cache empty (use get_cached_price_async for real prices)."""
    if not token_dict:
        return 0.0

    blockchain = token_dict.get('blockchain', 'wax').lower()
    symbol = token_dict.get('symbol', '').upper()
    contract = token_dict.get('contract_address') or token_dict.get('contract')

    if blockchain == 'wax':
        cache_key = wax_cache_key(symbol, contract, WAX_TOKENS)
    else:
        cache_key = f"evm:{blockchain}:{symbol}:{contract}"

    now = time.time()
    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        ttl = CACHE_TTL if val > 0 else NEGATIVE_CACHE_TTL
        if now - timestamp < ttl:
            return val

    return 0.0

async def ensure_wallet(bot, user_id):
    """
    Ensure a user has a wallet document with all supported tokens at 0.
    - New users: creates the full wallet with all tokens set to 0.0
    - Existing users: backfills any missing tokens to 0.0 (never overwrites existing balances)
    Safe for concurrent calls (uses upsert + $setOnInsert / conditional $set).
    """
    user_id = str(user_id)
    tokens = getattr(bot, 'tokens', [])
    if not tokens:
        return await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: bot.wallets_collection.find_one({'user_id': user_id})
        )

    loop = asyncio.get_event_loop()

    user_wallet = await loop.run_in_executor(
        None,
        lambda: bot.wallets_collection.find_one({'user_id': user_id})
    )

    if not user_wallet:
        new_wallet = {'user_id': user_id, 'balances': {}, 'xp': 0, 'level': 1}
        for token in tokens:
            new_wallet[token['symbol']] = 0.0
            new_wallet['balances'][token['symbol']] = 0.0
        await loop.run_in_executor(
            None,
            lambda: bot.wallets_collection.insert_one(new_wallet)
        )
        logger.info(f"Wallet created for new user {user_id} with {len(tokens)} tokens")
        return await loop.run_in_executor(
            None,
            lambda: bot.wallets_collection.find_one({'user_id': user_id})
        )

    missing_fields = {}
    balances_obj = user_wallet.get('balances', {})

    for token in tokens:
        symbol = token['symbol']
        if symbol not in user_wallet and symbol not in balances_obj:
            missing_fields[symbol] = 0.0
            missing_fields[f'balances.{symbol}'] = 0.0

    if missing_fields:
        await loop.run_in_executor(
            None,
            lambda: bot.wallets_collection.update_one(
                {'user_id': user_id},
                {'$set': missing_fields}
            )
        )
        logger.info(f"Backfilled {len(missing_fields) // 2} missing tokens for user {user_id}")
        user_wallet.update(missing_fields)
        if 'balances' not in user_wallet:
            user_wallet['balances'] = {}
        for k, v in missing_fields.items():
            if k.startswith('balances.'):
                user_wallet['balances'][k.split('.', 1)[1]] = v

    return user_wallet


_balance_quote_slots = asyncio.Semaphore(6)


async def get_user_balance(bot, user_id, token_symbol=None):
    """
    Shared helper to get user balances.
    Returns dict with per-token balances, USD values, and total.
    Uses price cache to avoid HTTP calls.

    Args:
        bot: The bot instance (needs .tokens and .wallets_collection)
        user_id: Discord user ID (int or str)
        token_symbol: Optional specific token to query. None = all tokens.

    Returns:
        {
            'balances': [
                {'symbol': 'DTEM', 'name': '...', 'amount': 100.0,
                 'price': 0.5, 'usd_value': 50.0, 'emoji': '',
                 'precision': 6, 'blockchain': 'wax', 'is_reward_eligible': False}
            ],
            'total_usd': 50.0,
            'raw_wallet': { ... }
        }
    """
    user_id = str(user_id)
    loop = asyncio.get_event_loop()

    user_wallet = await loop.run_in_executor(
        None,
        lambda: bot.wallets_collection.find_one({'user_id': user_id})
    )

    if not user_wallet:
        return {'balances': [], 'total_usd': 0.0, 'raw_wallet': None}

    tokens = getattr(bot, 'tokens', [])
    if token_symbol:
        tokens = [t for t in tokens if t['symbol'] == token_symbol.upper()]

    balances_obj = user_wallet.get('balances', {})

    async def load_token(token):
        symbol = token['symbol']
        b_key = f"{symbol}_{token['blockchain']}"

        amt = user_wallet.get(
            symbol,
            balances_obj.get(symbol, balances_obj.get(b_key, 0.0))
        )
        amt = float(amt) if amt else 0.0

        price = 0.0
        if amt or token_symbol:
            async with _balance_quote_slots:
                price = await get_cached_price_async(token)
        usd_v = amt * price if price else 0.0

        return {
            'symbol': symbol,
            'name': token['name'],
            'amount': amt,
            'price': price,
            'usd_value': usd_v,
            'emoji': token.get('emoji', ''),
            'precision': token.get('precision', 6),
            'blockchain': token['blockchain'],
            'is_reward_eligible': token.get('is_reward_eligible', False)
        }

    processed = await asyncio.gather(*(load_token(token) for token in tokens))
    total_usd = sum(row['usd_value'] for row in processed)

    processed.sort(key=lambda x: x['usd_value'], reverse=True)

    return {
        'balances': processed,
        'total_usd': total_usd,
        'raw_wallet': user_wallet
    }
