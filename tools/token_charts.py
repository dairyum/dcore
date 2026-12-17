"""Resolve WAX token history by verified pool relationships, never by ticker-ID guesses."""
import asyncio
from copy import deepcopy
import math
import time
from urllib.parse import quote
from weakref import WeakValueDictionary

import aiohttp
from tools.wax_prices import positive_price, wax_token_ids
from tools.provider_access import provider_request

ROOT = 'https://api.geckoterminal.com/api/v2'
HEADERS = {'Accept': 'application/json;version=20230203'}
_pool_cache, _chart_cache = {}, {}
_pool_locks = WeakValueDictionary()


def matching_pools(payload, address):
    pools = payload.get('data') if isinstance(payload, dict) else None
    if not isinstance(pools, list):
        return []
    target, matches = 'wax_' + address, []
    for pool in pools:
        try:
            attrs, relationships = pool['attributes'], pool['relationships']
            side = next((side for side in ('base', 'quote')
                         if relationships[side + '_token']['data']['id'] == target), None)
            if not side or not attrs.get('address') or pool.get('id') != 'wax_' + attrs['address']:
                continue
            matches.append({'address': attrs['address'], 'side': side,
                'name': str(attrs.get('name') or attrs['address'])[:100],
                'liquidity': positive_price(attrs.get('reserve_in_usd')),
                'price': positive_price(attrs.get(side + '_token_price_usd')) or positive_price(attrs.get('token_price_usd')),
                'volume': positive_price((attrs.get('volume_usd') or {}).get('h24')),
                # Pool percentage changes refer to the base token only.
                'change24': (attrs.get('price_change_percentage') or {}).get('h24') if side == 'base' else None})
        except (KeyError, TypeError, AttributeError):
            continue
    return sorted(matches, key=lambda item: (item['liquidity'], item['volume']), reverse=True)


def clean_points(timestamps, prices, hours, now_ms=None):
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    points = {}
    for timestamp, price in zip(timestamps or [], prices or []):
        try:
            timestamp, price = float(timestamp), float(price)
            if (math.isfinite(timestamp) and math.isfinite(price) and price > 0
                    and now_ms - hours * 3600000 <= timestamp <= now_ms):
                points[int(timestamp)] = price
        except (TypeError, ValueError, OverflowError):
            continue
    ordered = sorted(points.items())
    return [item[0] for item in ordered], [item[1] for item in ordered]


async def wax_chart(session, symbol, contract, known_tokens, hours):
    _, address = wax_token_ids(symbol, contract, known_tokens)
    if not address:
        return None
    key = (address, hours)
    lock = _pool_locks.setdefault(address, asyncio.Lock())
    async with lock:
        cached = _chart_cache.get(key)
        if cached and time.monotonic() - cached[0] < 60:
            return deepcopy(cached[1])
        try:
            cached_pools = _pool_cache.get(address)
            if cached_pools and time.monotonic() - cached_pools[0] < 180:
                pools, price_time = cached_pools[1:]
            else:
                url = f'{ROOT}/networks/wax/tokens/{quote(address, safe="")}/pools'
                async with provider_request(session, 'get', url, headers=HEADERS) as response:
                    if response.status != 200:
                        return None
                    pools = matching_pools(await response.json(), address)
                price_time = int(time.time())
                _pool_cache[address] = (time.monotonic(), pools, price_time)
            for pool in pools[:3]:
                timeframe = 'minute' if hours == 1 else 'hour'
                url = f'{ROOT}/networks/wax/pools/{quote(pool["address"], safe="")}/ohlcv/{timeframe}'
                params = {'aggregate': 1, 'limit': 61 if hours == 1 else hours + 1,
                          'currency': 'usd', 'token': pool['side'], 'include_empty_intervals': 'false'}
                async with provider_request(session, 'get', url, params=params, headers=HEADERS) as response:
                    if response.status != 200:
                        continue
                    payload = await response.json()
                # Validate optional response metadata as well as pool discovery.
                metadata = (payload.get('meta') or {}).get(pool['side']) or {}
                if metadata.get('address') and metadata['address'] != address:
                    continue
                candles = ((payload.get('data') or {}).get('attributes') or {}).get('ohlcv_list') or []
                if not isinstance(candles, list):
                    continue
                rows = []
                for candle in candles:
                    try:
                        if isinstance(candle, list) and len(candle) >= 5:
                            rows.append((float(candle[0]) * 1000, candle[4]))
                    except (ValueError, TypeError, OverflowError):
                        continue
                ts, prices = clean_points([row[0] for row in rows], [row[1] for row in rows], hours)
                if len(ts) < 2:
                    continue
                result = {'timestamps': ts, 'prices': prices, 'currency': 'USD', 'source': 'geckoterminal.com',
                    'market': pool['name'], 'url': 'https://www.geckoterminal.com/wax/pools/' + quote(pool['address'], safe=':'),
                    'price': pool['price'], 'change24': pool['change24'], 'volume': pool['volume'],
                    'price_time': price_time, 'pool_address': pool['address'], 'token_side': pool['side']}
                if len(_chart_cache) > 500:
                    _chart_cache.clear()
                if len(_pool_cache) > 500:
                    _pool_cache.clear()
                _chart_cache[key] = (time.monotonic(), result)
                return deepcopy(result)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return None
    return None
