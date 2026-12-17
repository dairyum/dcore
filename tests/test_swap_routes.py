from decimal import Decimal

import pytest

from cogs.swap import Swap
from tools.swap_journal import SwapExecution, confirmed_execution
from tools.wax_swap import SwapQuoteError, parse_route_quote


WAX = {"symbol": "WAX", "contract": "eosio.token", "precision": 8}
NOVO = {"symbol": "NOVO", "contract": "novopangeaio", "precision": 4}
USDC = {"symbol": "USDC", "contract": "wrap.alcor", "precision": 4}
ACCOUNT = "tempestgame1"


def routed_quote():
    pools = [9, 12]
    memo = "swapexactin#9,12#tempestgame1#2.4625 NOVO@novopangeaio#0"
    return {
        "input": "1.00000000", "output": "2.5000", "minReceived": "2.4625",
        "route": pools, "memo": memo,
        "swaps": [{"input": "1.00000000 WAX", "output": "2.5000 NOVO",
                   "memo": memo, "route": pools, "minReceived": "2.4625"}],
        "pools": {
            "9": {"tokenA": WAX, "tokenB": USDC, "fee": 3000},
            "12": {"tokenA": NOVO, "tokenB": USDC, "fee": 1000},
        },
    }


def parse(data, limit=3):
    return parse_route_quote(data, WAX, NOVO, Decimal("1"), ACCOUNT, limit)


def test_route_with_intermediate_token_rebuilds_one_transfer():
    quote = parse(routed_quote())
    assert quote.pools == (9, 12)
    assert quote.path == ("WAX", "USDC", "NOVO")
    assert quote.fee_tiers == ("0.3", "0.1")
    assert quote.quantity == "1.00000000 WAX"
    assert quote.memo == routed_quote()["memo"]
    assert quote.minimum == Decimal("2.4625")


@pytest.mark.parametrize("memo", [
    "swapexactin#9,12#someoneelse#2.4625 NOVO@novopangeaio#0",
    "swapexactin#9,12#tempestgame1#2.4625 NOVO@other.token#0",
    "swapexactin#9,12#tempestgame1#0.0001 NOVO@novopangeaio#0",
    "swapexactin#9,13#tempestgame1#2.4625 NOVO@novopangeaio#0",
])
def test_route_rejects_memo_that_changes_terms(memo):
    data = routed_quote()
    data["swaps"][0]["memo"] = memo
    with pytest.raises(SwapQuoteError):
        parse(data)


def test_direct_mode_and_unsafe_slippage_are_rejected():
    data = routed_quote()
    with pytest.raises(SwapQuoteError):
        parse(data, limit=1)
    data["minReceived"] = data["swaps"][0]["minReceived"] = "2.4100"
    data["swaps"][0]["memo"] = data["swaps"][0]["memo"].replace("2.4625", "2.4100")
    with pytest.raises(SwapQuoteError):
        parse(data)


def test_direct_pool_without_optional_metadata_still_quotes():
    data = routed_quote()
    del data["pools"]
    data["route"] = data["swaps"][0]["route"] = [9]
    data["memo"] = data["swaps"][0]["memo"] = data["memo"].replace("9,12", "9")
    quote = parse(data, limit=1)
    assert quote.pools == (9,)
    assert quote.fee_tiers == ()


def issue_transfer(contract, sender, receiver, quantity, sequence):
    return {"receipt": {"receiver": contract, "global_sequence": sequence}, "act": {
        "account": contract, "name": "transfer",
        "data": {"from": sender, "to": receiver, "quantity": quantity},
    }}


def test_shared_contract_verifies_symbol_and_receipt_shows_expected_vs_irreversible_result():
    contract = "tokens.novo"
    row = {"_id": "a" * 32, "tx_id": "b" * 64, "account": ACCOUNT, "from_contract": contract,
           "to_contract": contract, "from_token": "TLM", "to_token": "NOVO", "amount": "1.0000", "to_precision": 4,
           "expected_receive": "2.5000", "minimum": "2.4625", "pool_ids": [9, 12]}
    response = {"id": row["tx_id"], "block_num": 51, "last_irreversible_block": 52, "trx": {"receipt": {
        "status": "executed", "cpu_usage_us": 1500, "net_usage_words": 10,
    }}, "traces": [
        issue_transfer(contract, ACCOUNT, "swap.alcor", "1.0000 TLM", 1),
        issue_transfer(contract, "swap.alcor", ACCOUNT, "2.4800 NOVO", 2),
    ]}
    execution = confirmed_execution(row, response)
    assert execution == SwapExecution(Decimal("2.4800"), {"cpu_us": 1500, "net_bytes": 80})

    row.update(state="completed", received=str(execution.received), network_usage=execution.network_usage)
    fields = {field.name: field.value for field in Swap.status_embed(row).fields}
    assert fields["Expected at confirmation"] == "2.5000 NOVO"
    assert fields["Received on-chain"] == "2.4800 NOVO"
    assert fields["Difference"] == "-0.0200 NOVO"
    assert fields["Reported WAX resource usage"] == "1500 µs CPU · 80 bytes NET"
    assert "No separate" in fields["Actual monetary fee"]
