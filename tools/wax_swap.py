"""Alcor's exact-input AMM quoting and WAX token transfers."""

import os
import logging
import asyncio
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from json import JSONDecodeError
import re

import aiohttp

from tools.provider_access import provider_request

logger = logging.getLogger("wax_swap")

ALCOR_ROUTE_API = "https://wax.alcor.exchange/api/v2/swapRouter/getRoute"
SWAP_CONTRACT = "swap.alcor"
SLIPPAGE_TOLERANCE = Decimal("0.015")

WAX_RPC = os.getenv("WAX_HTTP_ENDPOINT", "https://wax.greymass.com")

class SwapQuoteError(ValueError):
    pass


@dataclass(frozen=True)
class RouteQuote:
    pools: tuple[int, ...]
    expected: Decimal
    minimum: Decimal
    quantity: str
    memo: str
    path: tuple[str, ...]
    fee_tiers: tuple[str, ...]


def wax_contract(token):
    contract = token.get("contract") or token.get("contract_address")
    if not isinstance(contract, str) or not re.fullmatch(r"[a-z1-5.]{1,12}", contract):
        raise SwapQuoteError("A token is missing a valid WAX contract.")
    return contract


def token_precision(token):
    raw = token.get("precision", 8)
    try:
        precision = int(raw)
    except (TypeError, ValueError) as exc:
        raise SwapQuoteError("A token has an invalid WAX precision.") from exc
    if isinstance(raw, float) and raw != precision:
        raise SwapQuoteError("A token has an invalid WAX precision.")
    if not 0 <= precision <= 18:
        raise SwapQuoteError("A token has an invalid WAX precision.")
    return precision


def _decimal(raw, precision):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,19}(?:\.[0-9]{1,18})?", raw):
        raise ValueError("Invalid asset amount.")
    value = Decimal(raw)
    smallest_unit = Decimal(1).scaleb(-precision)
    if not 0 < value <= ((1 << 62) - 1) * smallest_unit or value != value.quantize(smallest_unit):
        raise ValueError("Asset amount is outside the supported precision or range.")
    return value


def _pool_route(values, max_hops):
    if not isinstance(values, list) or not 1 <= len(values) <= max_hops:
        raise ValueError("Unexpected Alcor route length.")
    if any(type(value) not in (int, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", str(value)) for value in values):
        raise ValueError("Invalid Alcor pool ID.")
    pools = tuple(map(int, values))
    if len(set(pools)) != len(pools) or any(pool >= (1 << 63) for pool in pools):
        raise ValueError("Invalid Alcor pool path.")
    return pools


def _pool_token(token):
    """Accept Alcor's canonical token ID while checking both identity forms."""
    symbol = token["symbol"]
    contract = token.get("contract")
    identifier = token.get("id")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z]{1,7}", symbol):
        raise ValueError("Invalid pool token symbol.")
    if identifier is not None:
        prefix = symbol.lower() + "-"
        if not isinstance(identifier, str) or not identifier.startswith(prefix):
            raise ValueError("Pool token ID does not match its symbol.")
        implied = identifier[len(prefix):]
        if contract is not None and contract != implied:
            raise ValueError("Conflicting pool token contracts.")
        contract = implied
    if not isinstance(contract, str) or not re.fullmatch(r"[a-z1-5.]{1,12}", contract):
        raise ValueError("Invalid pool token contract.")
    return symbol, contract


def _pool_details(details, pools, source, target):
    if details is None:
        return (), ()
    current, path, fees = source, [source[0]], []
    for pool in pools:
        record = details[str(pool)]
        tokens = [_pool_token(record[key]) for key in ("tokenA", "tokenB")]
        if current not in tokens or tokens[0] == tokens[1]:
            raise ValueError("Discontinuous Alcor route.")
        current = tokens[1 - tokens.index(current)]
        symbol, contract = current
        if not re.fullmatch(r"[A-Z]{1,7}", symbol) or not re.fullmatch(r"[a-z1-5.]{1,12}", contract):
            raise ValueError("Invalid intermediate asset.")
        path.append(symbol)
        rate = Decimal(str(record["fee"]))
        if not rate.is_finite() or not 0 <= rate <= 1_000_000 or rate != rate.to_integral_value():
            raise ValueError("Invalid Alcor pool fee tier.")
        fees.append(format(rate / 10_000, "f"))
    if current != target:
        raise ValueError("Alcor route has a different destination asset.")
    return tuple(path), tuple(fees)


def parse_route_quote(data, sender_token, receiver_token, amount, account, max_hops):
    """Validate the public route before creating the transfer locally."""
    source = sender_token["symbol"], wax_contract(sender_token)
    target = receiver_token["symbol"], wax_contract(receiver_token)
    from_precision, to_precision = token_precision(sender_token), token_precision(receiver_token)
    try:
        if any(not re.fullmatch(r"[A-Z]{1,7}", item[0]) for item in (source, target)):
            raise ValueError("Unable to validate the WAX token symbol.")
        if not re.fullmatch(r"[a-z1-5.]{1,12}", account):
            raise ValueError("Unable to validate the swap recipient.")
        swaps = data["swaps"]
        if not isinstance(swaps, list) or len(swaps) != 1:
            raise ValueError("The route must fit into one transfer.")
        swap = swaps[0]
        pools = _pool_route(swap["route"], max_hops)
        if "route" in data and pools != _pool_route(data["route"], max_hops):
            raise ValueError("Alcor returned conflicting pool paths.")

        input_amount, input_symbol = swap["input"].split(" ")
        output_amount, output_symbol = swap["output"].split(" ")
        expected = _decimal(data["output"], to_precision)
        minimum = _decimal(data["minReceived"], to_precision)
        bound = (expected * (1 - SLIPPAGE_TOLERANCE)).quantize(
            Decimal(1).scaleb(-to_precision), rounding=ROUND_DOWN)
        if (input_symbol != source[0] or output_symbol != target[0]
                or _decimal(input_amount, from_precision) != amount or _decimal(data["input"], from_precision) != amount
                or _decimal(output_amount, to_precision) != expected or _decimal(swap["minReceived"], to_precision) != minimum
                or not bound <= minimum <= expected):
            raise ValueError("Alcor amounts do not match the requested swap.")

        method, router_pools, receiver, minimum_asset, flags = swap["memo"].split("#")
        minimum_value, memo_target = minimum_asset.split(" ")
        if (method != "swapexactin" or _pool_route(router_pools.split(","), max_hops) != pools or flags != "0"
                or receiver != account or memo_target != f"{target[0]}@{target[1]}"
                or _decimal(minimum_value, to_precision) != minimum):
            raise ValueError("Alcor returned an unsupported transfer.")

        path, fee_tiers = _pool_details(data.get("pools"), pools, source, target)
        pool_ids = ",".join(map(str, pools))
        quantity = f"{amount:.{from_precision}f} {source[0]}"
        memo = f"swapexactin#{pool_ids}#{account}#{minimum:.{to_precision}f} {target[0]}@{target[1]}#0"
        return RouteQuote(pools, expected, minimum, quantity, memo, path, fee_tiers)
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as exc:
        raise SwapQuoteError("Alcor did not return a valid executable quote. Try again shortly.") from exc


async def get_swap_quote(sender_token, receiver_token, amount, account, *, direct=False):
    source = f'{sender_token["symbol"].lower()}-{wax_contract(sender_token)}'
    target = f'{receiver_token["symbol"].lower()}-{wax_contract(receiver_token)}'
    max_hops = 1 if direct else 3
    params = {"trade_type": "EXACT_INPUT", "input": source, "output": target,
              "amount": format(amount, "f"), "receiver": account, "maxHops": max_hops,
              "slippage": format(SLIPPAGE_TOLERANCE * 100, "f"), "includePoolDetails": "true"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
            async with provider_request(session, "get", ALCOR_ROUTE_API, params=params, allow_redirects=False) as response:
                if response.status == 404:
                    message = "No direct pool is available. Try the best route." if direct else "Alcor found no route for this pair and amount."
                    raise SwapQuoteError(message)
                if response.status != 200:
                    raise SwapQuoteError("Alcor could not quote this swap. Try another amount or try again later.")
                data = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, JSONDecodeError) as exc:
        raise SwapQuoteError("Alcor's route service is temporarily unavailable.") from exc
    return parse_route_quote(data, sender_token, receiver_token, amount, account, max_hops)


async def get_currency_balance(account: str, contract: str, symbol: str) -> float:
    """Reads an account's on-chain balance of a specific token, via the
    standard eosio.token-style get_currency_balance RPC call (works for
    any contract that follows that standard, which every token on this
    bot's WAX side does)."""
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with provider_request(session, "post",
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
