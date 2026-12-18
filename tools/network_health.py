"""Read-only probes. Targets only come from deployment configuration."""
import asyncio
import os
import re
import time
from urllib.parse import urlsplit

import aiohttp


EVM = {
    "Polygon": "https://polygon-bor-rpc.publicnode.com",
    "Base": "https://mainnet.base.org",
    "BSC": "https://bsc-dataseed.binance.org/",
    "Arbitrum": "https://arb1.arbitrum.io/rpc",
    "Optimism": "https://mainnet.optimism.io",
    "Avalanche": "https://api.avax.network/ext/bc/C/rpc",
    "Sonic": "https://rpc.soniclabs.com",
}


def endpoints():
    get = os.getenv
    for name, default in EVM.items():
        yield name, get(name.upper()+"_RPC_URL", default), {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
    yield "WAX", get("WAX_HTTP_ENDPOINT", "https://wax.greymass.com").rstrip("/") + "/v1/chain/get_info", {}
    yield "Solana", get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"), {"jsonrpc": "2.0", "id": 1, "method": "getHealth"}
    yield "XRP", get("XRP_RPC_URL", "https://s1.ripple.com:51234/"), {"method": "server_info", "params": [{}]}
    yield "Stellar", get("STELLAR_HORIZON_URL", "https://horizon.stellar.org"), None
    yield "Litecoin", "https://litecoinspace.org/api/v1/fees/recommended", None
    yield "Tron", get("TRON_API_URL", "https://api.trongrid.io").rstrip("/") + "/wallet/getnowblock", {}
    yield "Nano", get("NANO_RPC_URL", "https://app.natrium.io/api"), {"action": "block_count"}
    yield "Banano", get("BANANO_RPC_URL", "https://kaliumapi.appditto.com/api"), {"action": "block_count"}


def valid(name, data):
    if not isinstance(data, dict) or data.get("error"):
        return False
    result = data.get("result")
    if name in EVM:
        return bool(re.fullmatch("0x[0-9a-fA-F]+", str(result)))
    if name == "Solana":
        return result == "ok"
    if name == "XRP":
        return isinstance(result, dict) and result.get("status") == "success" and bool(result.get("info"))
    field = {"WAX": "head_block_num", "Stellar": "history_latest_ledger",
             "Litecoin": "fastestFee", "Tron": "blockID"}.get(name, "count")
    return bool(data.get(field))


async def probe(session, name, url, payload):
    start = time.monotonic()
    provider = "configured RPC"
    try:
        host = urlsplit(url).hostname
        # Keep custom hostnames, paths, credentials and query strings private.
        if host in {urlsplit(v).hostname for v in EVM.values()} | {
                "wax.greymass.com", "api.mainnet-beta.solana.com", "s1.ripple.com", "horizon.stellar.org",
                "litecoinspace.org", "api.trongrid.io", "app.natrium.io", "kaliumapi.appditto.com"}:
            provider = host
        async with session.request("GET" if payload is None else "POST", url, json=payload,
                                   allow_redirects=False) as response:
            if response.status != 200:
                status = f"HTTP {response.status}"
            else:
                status = "OK" if valid(name, await response.json(content_type=None)) else "RPC error"
    except (aiohttp.ClientError, ValueError, asyncio.TimeoutError):
        status = "Unavailable"
    ms = round((time.monotonic()-start)*1000)
    if status == "OK" and ms >= 2000:
        status = "Slow"
    return f"**{name}** · {provider} · {status} · {ms} ms"


async def snapshot():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
        return await asyncio.gather(*(probe(session, *item) for item in endpoints()))
