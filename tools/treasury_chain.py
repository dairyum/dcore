"""Read-only custody observations and transaction verification for reconciliation."""
import re
from decimal import Decimal
from datetime import datetime, timezone

import aiohttp

from tools.provider_access import provider_request


ADDRESS = re.compile(r"0x[a-fA-F0-9]{40}\Z")
HASH = re.compile(r"(?:0x)?[a-fA-F0-9]{64}\Z")
WAX_ACCOUNT_NAME = re.compile(r"[a-z1-5.]{1,12}\Z")
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
WAX_MAINNET = "1064487b3cd1a897ce03ae5b6a865651747e2e152090f99c1d19d44e01aea5a4"
NETWORK_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError, ArithmeticError)


def hex_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x[a-fA-F0-9]+", value):
        raise ValueError("Invalid RPC quantity")
    return int(value, 16)


async def post(session, url, payload):
    async with provider_request(session, "post", url, json=payload) as response:
        if response.status != 200:
            raise ValueError("Read provider did not return a result")
        return await response.json()


async def evm_rpc(session, url, method, *params):
    body = await post(session, url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if not isinstance(body, dict) or body.get("id") != 1 or "error" in body or "result" not in body:
        raise ValueError("Invalid EVM RPC response")
    return body["result"]


async def evm_context(session, config):
    url = config["rpc"]
    if hex_number(await evm_rpc(session, url, "eth_chainId")) != config["chain_id"]:
        raise ValueError("RPC reported a different chain")
    block = await evm_rpc(session, url, "eth_getBlockByNumber", "finalized", False)
    if not isinstance(block, dict):
        raise ValueError("Finalized block is unavailable")
    return hex_number(block["number"])


async def evm_balance(session, config, address, spec, block):
    if not ADDRESS.fullmatch(address):
        raise ValueError("Missing EVM treasury address")
    url, contract = config["rpc"], spec["contract"]
    if contract:
        if not ADDRESS.fullmatch(contract):
            raise ValueError("Invalid token contract")
        async def call(data):
            return hex_number(await evm_rpc(session, url, "eth_call", {"to": contract, "data": data}, hex(block)))

        precision = await call("0x313ce567")
        if precision > 36:
            raise ValueError("Unexpected token precision")
        raw = await call("0x70a08231" + address[2:].lower().rjust(64, "0"))
    elif spec["symbol"] in config["native_symbols"]:
        raw = hex_number(await evm_rpc(session, url, "eth_getBalance", address, hex(block)))
        precision = 18
    else:
        raise ValueError("Token contract is missing")
    return Decimal(str(raw) + f"e-{precision}"), precision


async def wax_context(session, url):
    chain = await post(session, url + "/v1/chain/get_info", {})
    if chain.get("chain_id") != WAX_MAINNET:
        raise ValueError("RPC reported a different WAX chain")
    head, lib = chain["head_block_num"], chain["last_irreversible_block_num"]
    if not isinstance(head, int) or not isinstance(lib, int) or not 0 < lib <= head:
        raise ValueError("WAX block reference is unavailable")
    return head, lib


async def wax_balance(session, url, account, spec):
    contract, symbol = spec["contract"], spec["symbol"]
    if not WAX_ACCOUNT_NAME.fullmatch(account) or not WAX_ACCOUNT_NAME.fullmatch(contract):
        raise ValueError("Missing WAX account or token contract")
    rows = await post(session, url + "/v1/chain/get_currency_balance",
                      {"account": account, "code": contract, "symbol": symbol})
    if not isinstance(rows, list) or len(rows) > 1:
        raise ValueError("Invalid WAX balance response")
    if not rows:
        return Decimal(0)
    amount, observed = rows[0].split(" ")
    value = Decimal(amount)
    if observed != symbol or not value.is_finite() or value < 0:
        raise ValueError("Invalid WAX asset")
    return value


def wax_transfer_matches(payload, reference, last_irreversible, treasury, contract):
    block = payload.get("block_num")
    if (str(payload.get("id", "")).lower() != reference["tx_id"].lower()
            or not isinstance(block, int) or not 0 < block <= last_irreversible
            or (payload.get("trx", {}).get("receipt") or {}).get("status") != "executed"):
        return False
    pending = list(payload.get("traces") or ())
    side = "to" if reference["kind"] == "deposit" else "from"
    while pending:
        trace = pending.pop()
        act, receipt = trace.get("act") or {}, trace.get("receipt") or {}
        data = act.get("data") or {}
        if (act.get("name") == "transfer" and act.get("account") == contract
                and receipt.get("receiver") == contract and data.get(side) == treasury):
            parts = str(data.get("quantity", "")).split()
            if len(parts) == 2 and parts[1] == reference["token"] and Decimal(parts[0]) == Decimal(reference["amount"]):
                return True
        pending.extend(trace.get("inline_traces") or ())
    return False


def evm_transfer_matches(receipt, transaction, reference, block, address, contract, precision):
    tx = reference["tx_id"].lower()
    if (not isinstance(receipt, dict) or str(receipt.get("transactionHash", "")).lower() != tx
            or hex_number(receipt["status"]) != 1 or not 0 < hex_number(receipt["blockNumber"]) <= block):
        return False
    # An EVM deposit is first paid into the user's own DCORE collection address.
    side = "to" if reference["kind"] == "deposit" else "from"
    expected = reference.get("deposit_address", "") if side == "to" else address
    if not ADDRESS.fullmatch(expected):
        return False
    expected = expected.lower()
    amount = Decimal(reference["amount"])
    if contract:
        topic = "0x" + expected[2:].rjust(64, "0")
        index = 2 if side == "to" else 1
        for log in receipt.get("logs") or ():
            topics = log.get("topics") or ()
            if (not log.get("removed") and str(log.get("address", "")).lower() == contract.lower()
                    and len(topics) == 3 and str(topics[0]).lower() == TRANSFER_TOPIC
                    and str(topics[index]).lower() == topic
                    and Decimal(str(hex_number(log["data"])) + f"e-{precision}") == amount):
                return True
        return False
    return (isinstance(transaction, dict) and str(transaction.get("hash", "")).lower() == tx
            and str(transaction.get(side, "")).lower() == expected
            and Decimal(str(hex_number(transaction["value"])) + f"e-{precision}") == amount)


def observation(balance, block, finality):
    return {"balance": str(balance), "block": block, "finality": finality,
            "observed_at": datetime.now(timezone.utc).isoformat()}
