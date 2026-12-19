"""Bounded, public WAX explorer reads. No signing or wallet mutations."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import re

import aiohttp
from tools.wax_reads import AtomicMirrors
from tools.provider_access import provider_request

RPC = ("https://wax.greymass.com", "https://api.waxsweden.org")
HISTORY = ("https://api.waxsweden.org", "https://wax.hyperion.eosrio.io")
ATOMIC = ("https://wax.api.atomicassets.io/atomicassets/v1", "https://wax-atomic-api.eosphere.io/atomicassets/v1")
ACCOUNT = re.compile(r"[a-z1-5.]{1,12}")
SYMBOL = re.compile(r"[A-Z]{1,7}")
TX = re.compile(r"[a-fA-F0-9]{64}")
atomic = AtomicMirrors()


class ExplorerError(ValueError):
    pass


def account_name(raw):
    if not ACCOUNT.fullmatch(raw):
        raise ExplorerError("Enter a valid WAX account name.")
    return raw


async def read(session, roots, path, *, payload=None, params=None):
    for root in roots:
        try:
            async with provider_request(session, "post" if payload is not None else "get",
                                        root + path, json=payload, params=params,
                                        allow_redirects=False, timeout=aiohttp.ClientTimeout(total=7)) as response:
                if response.status == 200:
                    result = await response.json()
                    if isinstance(result, dict):
                        return result
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            continue
    raise ExplorerError("WAX providers could not return this data. Try again later.")


async def chain(session, action, payload=None):
    return await read(session, RPC, "/v1/chain/" + action, payload=payload or {})


async def history(session, action, **params):
    return await read(session, HISTORY, "/v2/" + action, params=params)


async def token_info(session, contract, symbol):
    account_name(contract)
    if not SYMBOL.fullmatch(symbol):
        raise ExplorerError("Invalid token symbol.")
    result = await chain(session, "get_currency_stats", {"code": contract, "symbol": symbol})
    if symbol not in result:
        raise ExplorerError("The contract did not return this token.")
    return result[symbol]


def resource_lines(row):
    lines = []
    for name, unit in (("cpu", "µs"), ("net", "bytes")):
        item = row.get(name + "_limit") or {}
        available, maximum = item.get("available"), item.get("max")
        lines.append(f"**{name.upper()}** · {available if available is not None else 'unknown'} / {maximum if maximum is not None else 'unknown'} {unit} available")
        if isinstance(available, int) and isinstance(maximum, int) and maximum > 0:
            filled = min(10, max(0, round(available / maximum * 10)))
            lines.append("▰" * filled + "▱" * (10 - filled) + f" · {max(0, min(100, available / maximum * 100)):.0f}% available")
    quota, usage = row.get("ram_quota"), row.get("ram_usage")
    available = quota - usage if isinstance(quota, int) and quota >= 0 and isinstance(usage, int) else "unknown"
    lines.append(f"**RAM** · {available} / {quota if quota is not None else 'unknown'} bytes available")
    if isinstance(available, int) and quota > 0:
        filled = min(10, max(0, round(available / quota * 10)))
        lines.append("▰" * filled + "▱" * (10 - filled) + f" · {max(0, min(100, available / quota * 100)):.0f}% available")
    return "\n".join(lines)


async def ram_reserves(session):
    data = await chain(session, "get_table_rows", {"json": True, "code": "eosio", "scope": "eosio",
                                                 "table": "rammarket", "limit": 1})
    row = data["rows"][0]
    base, base_symbol = row["base"]["balance"].split()
    quote, quote_symbol = row["quote"]["balance"].split()
    if base_symbol != "RAM" or quote_symbol != "WAX" or Decimal(base) <= 0 or Decimal(quote) <= 0:
        raise ExplorerError("Unexpected RAM market reserves.")
    return Decimal(base), Decimal(quote)


def ram_estimate(base, quote, kib):
    size = Decimal(kib) * 1024
    if not size.is_finite() or not 0 < size < base:
        raise ExplorerError("Requested size is outside the available RAM market.")
    return quote * size / (base - size), quote / base * 1024


async def holder_rows(session, kind, target, symbol=None, limit=100):
    if kind == "token":
        stats = await token_info(session, target, symbol)
        try:
            result = await history(session, "state/get_top_holders", contract=target, symbol=symbol, limit=limit)
            if not isinstance(result.get("holders"), list):
                raise ExplorerError("Holder data unavailable.")
            values, source = result["holders"], "Hyperion"
        except ExplorerError:
            result = await read(session, ("https://api.alcor.exchange",),
                                f"/wax/tokens/{symbol.lower()}-{target}/holders", params={"limit": limit})
            if not isinstance(result.get("holders"), list):
                raise ExplorerError("Holder data unavailable.")
            values, source = result["holders"], "Alcor"
        rows = [{"account": item.get("owner") or item.get("account"), "amount": str(item["amount"])}
                for item in values[:limit]]
        supply = stats["supply"]
    elif kind == "nft":
        account_name(target)
        result = await atomic.read(session, ATOMIC, "/accounts", {"collection_name": target, "limit": limit, "page": 1,
                                                               "burned": "false", "order": "desc"})
        if not result:
            raise ExplorerError("NFT holders unavailable.")
        rows = [{"account": item.get("account"), "amount": str(item.get("assets", item.get("count")))}
                for item in result["data"]]
        supply = None
        source = "AtomicAssets"
    else:
        raise ExplorerError("Choose token or nft.")
    for row in rows:
        account_name(row["account"] or "")
        amount = Decimal(row["amount"])
        if not amount.is_finite() or amount < 0:
            raise ExplorerError("Invalid holder amount from provider.")
    if len({row["account"] for row in rows}) != len(rows):
        raise ExplorerError("Provider returned duplicate holders.")
    return rows, supply, source


async def pool_rows(session, token):
    data = await read(session, ("https://api.alcor.exchange",), "/wax/pools", params={"token": token})
    rows = data.get("pools")
    if not isinstance(rows, list):
        raise ExplorerError("Pool data unavailable.")
    return [row for row in rows if token in (row.get("token_a_id"), row.get("token_b_id"))]
