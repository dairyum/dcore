# price.py — Core Price & Cache Engine with Multi-Source Support
import aiohttp
import asyncio
import logging
import time

from tools.network import IPv4Connector
from tools.cache_utils import LRUCache
from tools.wax_prices import positive_price, wax_token_ids, token_price, pool_price, wax_cache_key
from tools.provider_access import provider_request

logger = logging.getLogger(__name__)

ALCOR_API = "https://wax.alcor.exchange/api/v2/tokens/"
COINGECKO_API = "https://api.coingecko.com/api/v3/simple/price"
COINGECKO_TOKEN_API = "https://api.coingecko.com/api/v3/simple/token_price"
GECKOTERMINAL_API = "https://api.geckoterminal.com/api/v2"

WAX_TOKENS = {
    "WAX": "wax-eosio.token",
    "SHIT": "shit-meta33matrix",
    "DTX": "dtx-tempestgame1",
    "AGAR": "agar-token.agar",
    "HAZE": "haze-kushkings.gm",
    "BGT": "bgt-genie.bx",
    "NOVO": "novo-tokens.novo",
    "DTEM": "dtem-tempestgame1",
    "CTHULHU": "cthulhu-meta33matrix",
    "TLM": "tlm-alien.worlds",
    "RUST": "rust-token.rust",
    "SHING": "shing-t.taco",
}

COINGECKO_IDS = {
    "ETH": "ethereum",
    "POLYGON": "matic-network",
    "MATIC": "matic-network",
    "BNB": "binancecoin",
    "LTC": "litecoin",
    "WAX": "wax",
    "BAN": "banano",
    "NANO": "nano",
    "XRP": "ripple",
    "XLM": "stellar",
    "SOL": "solana",
    "ARB": "arbitrum",
    "OP": "optimism",
    "AVAX": "avalanche-2",
    "S": "sonic-3",
    "FTM": "fantom",
    "BTC": "bitcoin",
    "BITCOIN": "bitcoin",
    "SATS": "bitcoin",
    "SAT": "bitcoin",
    "TRX": "tron",
    "TRON": "tron",
    "TON": "the-open-network",
    "TONCOIN": "the-open-network",
    "NOT": "notcoin",
    "DOGS": "dogs-2",
    "HMSTR": "hamster-kombat",
    "USDT": "tether",
    "BTT": "bittorrent",
    "DOGE": "dogecoin",
    "DOGECOIN": "dogecoin",
}

BLOCKCHAIN_MAPPING = {
    "ethereum": "ethereum",
    "polygon": "polygon-pos",
    "base": "base",
    "base-sepolia": "base",
    "bnb": "binance-smart-chain",
    "litecoin": "litecoin",
    "banano": "banano",
    "arbitrum": "arbitrum-one",
    "arbitrum_one": "arbitrum-one",
    "optimism": "optimistic-ethereum",
    "op": "optimistic-ethereum",
    "avalanche": "avalanche",
    "avax": "avalanche",
    "sonic": "sonic",
    "fantom": "fantom",
    "tron": "tron",
    "ton": "the-open-network",
    "doge": "dogecoin",
    "dogecoin": "dogecoin",
}

GECKOTERMINAL_NETWORKS = {
    "wax": "wax",
    "ethereum": "eth",
    "polygon": "polygon_pos",
    "base": "base",
    "bnb": "bsc",
    "binance-smart-chain": "bsc",
    "arbitrum": "arbitrum",
    "arbitrum_one": "arbitrum",
    "optimism": "optimism",
    "op": "optimism",
    "avalanche": "avax",
    "avax": "avax",
    "sonic": "sonic",
    "fantom": "fantom",
    "arbitrum_nova": "arbitrum_nova",
    "tron": "tron",
    "ton": "ton",
}

price_cache = LRUCache(max_size=1000)
CACHE_TTL = 3600
_source_status = {}
_session = None

async def get_session():
    """Get or create shared aiohttp session with IPv4 connector."""
    global _session
    if _session is None or _session.closed:
        connector = IPv4Connector(limit=100, limit_per_host=10)
        _session = aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=15)
        )
    return _session

# ================== GECKOTERMINAL API ==================
async def get_geckoterminal_price(network: str, contract_address: str):
    """
    Get token price from GeckoTerminal API.
    
    Args:
        network: Blockchain network (ethereum, polygon, base, bsc, etc.)
        contract_address: Token contract address
    
    Returns:
        float: Price in USD or 0.0 if failed
    """
    now = time.time()
    cache_key = f"geckoterminal:{network}:{contract_address}"
    
    # Check cache
    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        if now - timestamp < CACHE_TTL:
            return val
    
    # Map network name
    gt_network = GECKOTERMINAL_NETWORKS.get(network.lower(), network.lower())
    
    try:
        session = await get_session()
        url = f"{GECKOTERMINAL_API}/networks/{gt_network}/tokens/{contract_address}"
        
        price = 0.0
        try:
            async with provider_request(session, 'get', url) as r:
                if r.status == 200:
                    price = token_price(await r.json())
        except Exception as e:
            logger.debug(f"GeckoTerminal token lookup failed: {e}")

        # WAX's token endpoint can return null despite priced pools.
        if not price and gt_network == 'wax':
            async with provider_request(session, 'get', f"{url}/pools") as pools_response:
                if pools_response.status == 200:
                    price, _ = pool_price(await pools_response.json(), contract_address)

        if price > 0:
            price_cache[cache_key] = (price, time.time())
            _source_status[f"geckoterminal:{network}"] = "online"
            logger.debug(f"GeckoTerminal: ${price:.8f} for {contract_address[:10]}...")
        else:
            _source_status[f"geckoterminal:{network}"] = "error"
        return price
            
    except Exception as e:
        logger.debug(f"GeckoTerminal error: {e}")
        _source_status[f"geckoterminal:{network}"] = "error"
        return 0.0

async def get_geckoterminal_token_info(network: str, contract_address: str):
    """
    Get detailed token info from GeckoTerminal.
    
    Returns:
        dict: Token info including price, volume, market cap, etc.
    """
    gt_network = GECKOTERMINAL_NETWORKS.get(network.lower(), network.lower())
    
    try:
        session = await get_session()
        url = f"{GECKOTERMINAL_API}/networks/{gt_network}/tokens/{contract_address}"
        
        async with provider_request(session, 'get', url) as r:
            if r.status != 200:
                return None
            
            data = await r.json()
            return data.get("data", {}).get("attributes", {})
            
    except Exception as e:
        logger.debug(f"GeckoTerminal token info error: {e}")
        return None

# ================== ALCOR API (WAX) ==================
async def get_wax_price(symbol: str, contract: str | None = None):
    """Get a valid USD price from Alcor, then GeckoTerminal token/pools."""
    symbol = symbol.upper()
    now = time.time()
    cache_key = wax_cache_key(symbol, contract, WAX_TOKENS)

    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        ttl = CACHE_TTL if positive_price(val) else NEGATIVE_CACHE_TTL
        if now - timestamp < ttl:
            return val

    mid, address = wax_token_ids(symbol, contract, WAX_TOKENS)
    if not mid:
        return 0.0

    try:
        session = await get_session()
        async with provider_request(session, 'get', f"{ALCOR_API}{mid}") as r:
            if r.status == 200:
                data = await r.json()
                price = positive_price(data.get("usd_price"))
                if price:
                    price_cache[cache_key] = (price, time.time())
                    _source_status["alcor"] = "online"
                    return price
            _source_status["alcor"] = "error"
    except Exception as e:
        logger.debug(f"Alcor error for {symbol}: {e}")
        _source_status["alcor"] = "error"

    price = await get_geckoterminal_price('wax', address)
    price = positive_price(price)
    # Remember failures briefly, rather than hiding recovery for a full hour.
    price_cache[cache_key] = (price, time.time())
    return price

# ================== COINGECKO API ==================
async def get_coingecko_simple_price(coin_id: str):
    """Get price from CoinGecko simple price endpoint."""
    now = time.time()
    cache_key = f"coingecko:{coin_id}"

    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        if now - timestamp < CACHE_TTL:
            return val

    session = await get_session()
    params = {"ids": coin_id, "vs_currencies": "usd"}
    try:
        async with provider_request(session, 'get', COINGECKO_API, params=params) as r:
            if r.status != 200:
                return 0.0
            data = await r.json()
            price = data.get(coin_id, {}).get("usd", 0.0)
            price_cache[cache_key] = (price, now)
            _source_status["coingecko"] = "online"
            return price
    except Exception as e:
        logger.debug(f"CoinGecko error for {coin_id}: {e}")
        _source_status["coingecko"] = "error"
        return 0.0

NEGATIVE_CACHE_TTL = 45  # seconds — how long a failed/zero lookup is remembered before retrying live

def _is_real_contract(contract_address) -> bool:
    """MongoDB has at least one token doc with contract stored as the literal
    string "None" instead of real null (BAN) — that's truthy in Python, so it
    was slipping through and wasting a GeckoTerminal + CoinGecko-by-contract
    round trip on a garbage address before ever reaching the by-symbol lookup
    that actually works, on every single price request."""
    if not contract_address:
        return False
    return str(contract_address).strip().lower() not in ("", "none", "null", "n/a")


# ================== MULTI-SOURCE EVM PRICE ==================
async def get_erc20_price(symbol: str, contract_address: str | None = None, blockchain: str = "ethereum", coingecko_id: str | None = None):
    """
    Get EVM (or other non-WAX chain) token price with fallback sources.

    Priority:
    1. GeckoTerminal (better for new/meme tokens) — only if there's a real contract address
    2. CoinGecko by contract — only if there's a real contract address
    3. CoinGecko by symbol — using the token's own `coingecko_id` if the
       caller provided one, else the static COINGECKO_IDS map, else a guess
    """
    symbol = symbol.upper()
    blockchain = blockchain.lower()
    now = time.time()
    cache_key = f"evm:{blockchain}:{symbol}:{contract_address}"
    has_contract = _is_real_contract(contract_address)

    # Check cache (successes live for CACHE_TTL, failures only for
    # NEGATIVE_CACHE_TTL so a transient API hiccup doesn't show a blank price
    # for a full hour, but also doesn't hammer the API on every call).
    if cache_key in price_cache:
        val, timestamp = price_cache[cache_key]
        ttl = CACHE_TTL if val > 0 else NEGATIVE_CACHE_TTL
        if now - timestamp < ttl:
            return val

    session = await get_session()
    price = 0.0

    # Try GeckoTerminal first (better for DEX tokens)
    if has_contract:
        price = await get_geckoterminal_price(blockchain, contract_address)

        if price > 0:
            price_cache[cache_key] = (price, now)
            return price

    # Fallback to CoinGecko
    if has_contract:
        platform = BLOCKCHAIN_MAPPING.get(blockchain, "ethereum")
        url = f"{COINGECKO_TOKEN_API}/{platform}"
        params = {"contract_addresses": contract_address.lower(), "vs_currencies": "usd"}
        try:
            async with provider_request(session, 'get', url, params=params) as r:
                if r.status == 200:
                    data = await r.json()
                    price = data.get(contract_address.lower(), {}).get("usd", 0.0)
                    if price > 0:
                        price_cache[cache_key] = (price, now)
                        _source_status["coingecko"] = "online"
                        return price
        except Exception as e:
            logger.debug(f"CoinGecko token error: {e}")

    # Final fallback: try by symbol — prefer the token's own coingecko_id
    # (set in MongoDB per-token) over the static guess table.
    coin_id = coingecko_id or COINGECKO_IDS.get(symbol) or symbol.lower()
    params = {"ids": coin_id, "vs_currencies": "usd"}
    try:
        async with provider_request(session, 'get', COINGECKO_API, params=params) as r:
            if r.status == 200:
                data = await r.json()
                price = data.get(coin_id, {}).get("usd", 0.0)
                if price > 0:
                    price_cache[cache_key] = (price, now)
                    return price
    except:
        pass

    price_cache[cache_key] = (0.0, now)  # remember the miss so we don't retry-storm the API

    return 0.0

# ================== MAIN ENTRY POINT ==================
async def get_token_price(token_input):
    """
    Entry point for all price queries.
    
    Args:
        token_input: Dict with 'blockchain', 'symbol', 'contract_address'/'contract',
                     or a string symbol (e.g. 'ARB', 'AVAX', 'WAX').
    
    Returns:
        float: Price in USD
    """
    if not token_input:
        return 0.0
    
    if isinstance(token_input, str):
        symbol = token_input.upper()
        if symbol in WAX_TOKENS:
            return await get_wax_price(symbol)
        coin_id = COINGECKO_IDS.get(symbol)
        if coin_id:
            p = await get_coingecko_simple_price(coin_id)
            if symbol in ("SATS", "SAT"):
                return p / 100_000_000.0
            return p
        return await get_erc20_price(symbol)
    
    blockchain = token_input.get('blockchain', 'wax').lower()
    symbol = token_input.get('symbol', '').upper()
    contract = token_input.get('contract_address') or token_input.get('contract')
    coingecko_id = token_input.get('coingecko_id')

    if blockchain == 'wax':
        return await get_wax_price(symbol, contract)
    else:
        return await get_erc20_price(symbol, contract, blockchain, coingecko_id)

# ================== SOURCE STATUS ==================
def get_source_status():
    """Get status of all price APIs."""
    return _source_status.copy()

# ================== PRICE PREFETCHER ==================
import os
import json

def load_tokens():
    """Load token list from config."""
    try:
        config_path = os.path.join("config", "config.json")
        with open(config_path, "r") as f:
            config = json.load(f)
        return config.get("Tokens", [])
    except:
        return []

async def prefetch_all_prices():
    """Pre-fetch all token prices to populate cache."""
    tokens = load_tokens()
    logger.info(f"Prefetching prices for {len(tokens)} tokens...")

    for token in tokens:
        try:
            price = await get_token_price(token)
            if price > 0:
                logger.info(f"  {token.get('symbol')}: ${price:.6f}")
        except Exception as e:
            logger.warning(f"  {token.get('symbol')}: {e}")

    logger.info("Price prefetch complete!")

# ================== CLEANUP ==================
async def close_session():
    """Close the shared aiohttp session."""
    global _session
    if _session and not _session.closed:
        await _session.close()
        _session = None
