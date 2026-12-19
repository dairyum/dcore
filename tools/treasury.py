"""Read-only comparison of the token ledger, persisted reserves and custody wallet."""
import asyncio
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import io
import os
import re
from uuid import uuid4

import aiohttp
from bson.decimal128 import Decimal128

from tools import treasury_chain as chain


STATES = ("pending", "processing", "review", "credited", "submitted")
SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,15}\Z")
NETWORK = re.compile(r"[a-z][a-z0-9_-]{0,29}\Z")
ALIASES = {"bsc": "bnb", "binance-smart-chain": "bnb", "matic": "polygon", "eth": "ethereum",
           "arbitrum_one": "arbitrum", "op": "optimism", "avax": "avalanche", "sol": "solana",
           "trx": "tron", "ltc": "litecoin", "xlm": "stellar"}
MOVEMENT_SAMPLES_PER_NETWORK = 3


def now():
    return datetime.now(timezone.utc)


def network_name(value):
    name = str(value or "").lower()
    return ALIASES.get(name, name)


def number(value):
    if isinstance(value, Decimal128):
        value = value.to_decimal()
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Nonfinite ledger amount")
    return result


def token_specs(tokens):
    specs = {}
    for token in tokens:
        symbol, network = str(token.get("symbol", "")).upper(), network_name(token.get("blockchain"))
        if not SYMBOL.fullmatch(symbol) or not NETWORK.fullmatch(network):
            continue
        contract = str(token.get("contract") or token.get("contract_address") or "").strip().lower()
        if network == "wax" and symbol == "WAX" and not contract:
            contract = "eosio.token"
        key = (network, symbol)
        spec = {"network": network, "symbol": symbol, "contract": contract}
        if key not in specs:
            specs[key] = spec
        elif specs[key]["contract"] != contract:
            specs[key]["conflicting_contracts"] = True
    return specs


def wallet_totals(wallets, specs):
    by_token = defaultdict(lambda: defaultdict(Decimal))
    unallocated = defaultdict(Decimal)
    problems = Counter()
    for wallet in wallets:
        balances = wallet.get("balances") or {}
        if not isinstance(balances, dict):
            balances = {}
        scoped_fields = defaultdict(list)
        for field, value in balances.items():
            symbol, separator, network = field.partition("_")
            if separator:
                scoped_fields[network_name(network), symbol].append(value)
        category = "bot_balance" if wallet.get("user_id") == "bot" else "user_balances"
        for symbol, keys in specs.items():
            symbols_for_networks = {}
            try:
                # Current writes use a root key. The nested fields support wallets
                # that predate the flat ledger.
                has_global = symbol in wallet or symbol in balances
                global_amount = number(wallet.get(symbol, balances.get(symbol, 0)) or 0)
                for key in keys:
                    candidates = {number(value) for value in scoped_fields[key] if value is not None}
                    if len(candidates) > 1:
                        raise ValueError("Conflicting balances for network aliases")
                    symbols_for_networks[key] = next(iter(candidates), Decimal(0))
            except (ValueError, TypeError, ArithmeticError):
                problems[symbol] += 1
                continue
            if len(keys) > 1 and has_global and (global_amount or any(symbols_for_networks.values())):
                # Symbol-only funds cannot safely be assigned to one of several
                # networks. Legacy chain values could be mirrors of those funds.
                unallocated[symbol] += global_amount
                problems[symbol] += 1
                continue
            for key, scoped in symbols_for_networks.items():
                by_token[key][category] += global_amount if len(keys) == 1 and has_global else scoped
    return by_token, unallocated, problems


def read_snapshot(db, specs, since):
    by_symbol = defaultdict(list)
    for key in specs:
        by_symbol[key[1]].append(key)
    projection = {"_id": 0, "user_id": 1, "balances": 1, **dict.fromkeys(by_symbol, 1)}
    unmatched = []
    reserve_refs = []
    pending_by_asset = Counter()
    with db.client.start_session(snapshot=True) as session, localcontext() as precision:
        precision.prec = 100
        totals, unallocated, problems = wallet_totals(db["wallets"].find(
            {"user_id": {"$exists": True}}, projection, session=session), by_symbol)

        def reserve(symbol, raw_amount, kind, reference, network=None):
            keys = [key for key in by_symbol[symbol] if not network or key[0] == network]
            try:
                quantity = number(raw_amount)
                if quantity < 0:
                    raise ValueError("Negative reserve")
            except (ValueError, TypeError, ArithmeticError):
                keys = []
                quantity = None
            if len(keys) != 1:
                problems[symbol] += 1
                unmatched.append({"symbol": symbol, "kind": kind, "reference": str(reference), "amount": str(quantity) if quantity is not None else ""})
                return
            totals[keys[0]]["reserved"] += quantity
            if len(reserve_refs) < 500:
                reserve_refs.append({"network": keys[0][0], "symbol": symbol, "amount": str(quantity),
                                     "kind": kind, "reference": str(reference)})

        for row in db["wax_withdrawals"].find({"state": {"$in": ["reserved", "pending"]}},
                {"token": 1, "amount": 1, "reference": 1}, session=session):
            reserve(row["token"], row["amount"], "wax_withdrawal", row["reference"], "wax")
        for row in db["swap_operations"].find({"state": {"$in": ["reserved", "ready", "confirming", "review"]}},
                {"amount": 1, "from_token": 1, "to_token": 1, "state": 1, "tx_id": 1}, session=session):
            reserve(row["from_token"], row["amount"], "swap", row["_id"], "wax")
            if row.get("tx_id") and row["state"] in ("ready", "confirming", "review"):
                for symbol in (row["from_token"], row.get("to_token")):
                    pending_by_asset["wax", symbol] += 1
        for row in db["trivia_sessions"].find({"state": {"$in": ["ready", "open", "settling"]}, "budget_id": None},
                {"token": 1, "amount": 1}, session=session):
            reserve(row["token"], row["amount"], "trivia", row["_id"])
        for row in db["event_budgets"].find({"status": "open"}, {"available": 1, "committed": 1}, session=session):
            reserve("NOVO", number(row["available"]) + number(row["committed"]), "event_budget", row["_id"])
        for row in db["community_challenges"].find({"state": "open", "budget_id": None},
                {"remaining": 1}, session=session):
            reserve("NOVO", row["remaining"], "challenge", row["_id"])
        for row in db["token_giveaways"].find({"state": {"$in": ["funding", "open", "settling"]}},
                {"token": 1, "total_amount": 1, "state": 1, "wallet_id": 1, "payouts": 1, "settled_payouts": 1}, session=session):
            if row["state"] == "funding":
                marker = f"_giveaway_funding.{row['_id']}"
                if not db["wallets"].find_one({"_id": row["wallet_id"], marker: True}, {"_id": 1}, session=session):
                    continue
            amount = row["total_amount"]
            if row["state"] == "settling" and "payouts" in row:
                paid = row.get("settled_payouts") or {}
                amount = sum(number(payout["amount"]) for payout in row["payouts"] if payout["operation"] not in paid)
            reserve(row["token"], amount, "giveaway", row["_id"])
        for row in db["community_shop_orders"].find({"status": "pending"}, {"token": 1, "price": 1}, session=session):
            reserve(row["token"], row["price"], "shop", row["_id"])
        for row in db["nft_auctions"].find({"state": "open"}, {"token": 1, "bids": 1}, session=session):
            if row["bids"]:
                for bidder, amount in row["bids"].items():
                    reserve(row["token"], amount, "nft_auction", f"{row['_id']}:{bidder}")
        for row in db["web3_funds"].find({"state": "open"}, {"reserved": 1}, session=session):
            reserve("NOVO", row["reserved"], "web3_commitment", row["_id"])
        for row in db["trivia_drops"].find({"amount": {"$gt": 0}}, {"token_symbol": 1, "amount": 1}, session=session):
            # Older single-round trivia pays outside a transaction, so only
            # flag the budget as unverified while settlement may be in flight.
            symbol = row.get("token_symbol", "")
            problems[symbol] += 1
            unmatched.append({"symbol": symbol, "kind": "legacy_trivia", "reference": str(row["_id"]), "amount": str(row["amount"])})
        for row in db["user_nfts"].find({"status": "market_sold_pending", "purchase.id": {"$exists": True}},
                                      {"purchase": 1}, session=session):
            purchase = row["purchase"]
            identifier = purchase["id"]
            debit = db["wallets"].find_one({"_id": purchase["wallet_id"], f"_nft_purchase_debits.{identifier}": True},
                                            {"_id": 1}, session=session)
            if debit and not db["wallets"].find_one({"user_id": purchase["seller"], f"_nft_purchase_credits.{identifier}": True},
                                                   {"_id": 1}, session=session):
                reserve(purchase["token"], purchase["price"], "nft_purchase", identifier)

        receipt_col = db["wallet_operation_receipts"]
        for entry in receipt_col.aggregate([
            {"$match": {"status": {"$in": ["processing", "pending", "review"]}}},
            {"$group": {"_id": {"network": "$network", "token": "$token"}, "count": {"$sum": 1}}},
        ], session=session):
            key = network_name(entry["_id"]["network"]), str(entry["_id"]["token"]).upper()
            pending_by_asset[key] += entry["count"]

        receipts = list(receipt_col.find({"created": {"$gte": since}, "status": {"$in": list(STATES)},
                                         "reversed_by": {"$exists": False}},
            {"network": 1, "token": 1, "kind": 1, "amount": 1, "status": 1, "tx_id": 1, "user_id": 1},
            session=session).sort("created", -1).limit(250))
        for row in receipts:
            if row["kind"] == "deposit" and network_name(row["network"]) != "wax":
                wallet = db["wallets"].find_one({"user_id": row["user_id"]}, {"address": 1}, session=session)
                row["deposit_address"] = (wallet or {}).get("address") or ""
    return totals, unallocated, problems, reserve_refs, unmatched, pending_by_asset, receipts


def chain_configs():
    # Use the bot's actual withdrawal RPC and main public custody address.
    from cogs.withdraw_handlers.base import EvmWithdraw
    from cogs.withdraw_handlers.bnb import BSC_RPC
    from cogs.withdraw_handlers.polygon import POLYGON_RPC
    configs = {name: {**cfg, "native_symbols": {cfg["native_symbol"]}} for name, cfg in EvmWithdraw.NETWORKS.items()}
    configs["bnb"] = {"rpc": BSC_RPC, "chain_id": 56, "native_symbols": {"BNB"}}
    configs["polygon"] = {"rpc": POLYGON_RPC, "chain_id": 137, "native_symbols": {"MATIC", "POL"}}
    return configs


async def observe_network(session, network, assets, refs, cache, wax_accounts):
    from tools.evm_helper import get_main_wallet_address
    from tools.wax_swap import WAX_RPC

    configs = chain_configs()
    observations, precisions = {}, {}
    context = None
    address = get_main_wallet_address() if network in configs else ""
    wax_url = WAX_RPC.rstrip("/")
    try:
        if network == "wax":
            context = await chain.wax_context(session, wax_url)
        elif network in configs and chain.ADDRESS.fullmatch(address):
            context = await chain.evm_context(session, configs[network])
    except chain.NETWORK_ERRORS:
        pass

    async def read(spec):
        key = spec["symbol"]
        recorded = dict(cache.get((network, key, spec["contract"]), {}))
        if spec.get("conflicting_contracts"):
            return key, {"source_status": "ambiguous_contract"}
        if context is not None:
            try:
                if network == "wax":
                    balances = await asyncio.gather(*(chain.wax_balance(session, wax_url, account, spec)
                                                       for account in wax_accounts), return_exceptions=True)
                    # A partial wallet sum would look like a deficit.
                    if any(isinstance(value, BaseException) for value in balances):
                        if cancelled := next((value for value in balances if isinstance(value, asyncio.CancelledError)), None):
                            raise cancelled
                        raise ValueError("A WAX custody balance is unavailable")
                    with localcontext() as precision:
                        precision.prec = 100
                        balance = sum(balances, Decimal(0))
                    found = chain.observation(balance, context[0], "head")
                else:
                    balance, precisions[key] = await chain.evm_balance(session, configs[network], address, spec, context)
                    found = chain.observation(balance, context, "finalized")
                return key, {**found, "source_status": "current"}
            except chain.NETWORK_ERRORS:
                pass
        status = "stale" if recorded else ("unavailable" if network == "wax" or network in configs else "unsupported")
        return key, {**recorded, "source_status": status}

    observations.update(await asyncio.gather(*(read(spec) for spec in assets.values())))
    movement_status = []
    checked = 0
    for reference in refs:
        symbol, tx_id = reference["token"], reference["tx_id"]
        status = "unverified_format" if tx_id else "internal_only"
        if tx_id and chain.HASH.fullmatch(tx_id):
            status = "sample_limit"
            if checked < MOVEMENT_SAMPLES_PER_NETWORK:
                checked += 1
                status = "unverified"
                spec = assets.get(symbol) or {}
                try:
                    if context is not None and symbol in assets and observations[symbol]["source_status"] == "current":
                        if network == "wax":
                            host = os.getenv("WAX_HISTORY_ENDPOINT", wax_url).rstrip("/")
                            payload = await chain.post(session, host + "/v1/history/get_transaction", {"id": tx_id})
                            verified = any(chain.wax_transfer_matches(payload, reference, context[1], account, spec["contract"])
                                           for account in wax_accounts)
                        else:
                            url = configs[network]["rpc"]
                            receipt = await chain.evm_rpc(session, url, "eth_getTransactionReceipt", tx_id)
                            transaction = None if spec["contract"] else await chain.evm_rpc(session, url, "eth_getTransactionByHash", tx_id)
                            verified = chain.evm_transfer_matches(receipt, transaction, reference, context, address, spec["contract"], precisions[symbol])
                        if verified:
                            status = "confirmed_match"
                except chain.NETWORK_ERRORS:
                    pass
        movement_status.append({key: reference[key] for key in ("id", "network", "token", "kind", "amount", "tx_id", "status")} |
                               {"chain_status": status})
    return observations, movement_status


def make_comparison(spec, ledger, onchain, *, unresolved, pending):
    spendable = ledger["user_balances"] + ledger["bot_balance"]
    reserved = ledger["reserved"]
    expected = spendable + reserved
    difference = None
    status = "needs_review" if unresolved or pending else onchain["source_status"]
    if onchain["source_status"] == "current" and not unresolved:
        difference = number(onchain["balance"]) - expected
        if not pending:
            status = "difference" if abs(difference) > Decimal("0.00000001") else "matched"
    return {**spec, **onchain, "status": status, "users": str(ledger["user_balances"]),
            "bot": str(ledger["bot_balance"]), "reserved": str(reserved), "expected": str(expected),
            "difference": str(difference) if difference is not None else "", "pending": pending,
            "unresolved": int(unresolved)}


class Treasury:
    def __init__(self, bot):
        self.bot, self.reports = bot, bot.db["treasury_reconciliations"]
        self.running = asyncio.Lock()

    async def latest(self):
        return await asyncio.to_thread(self.reports.find_one, {}, sort=[("started", -1)])

    def wax_accounts(self):
        from cogs.swap import WAX_ACCOUNT as swap_account
        deposit = self.bot.get_cog("Deposit")
        handler = deposit.handlers.get("wax") if deposit else None
        return tuple(dict.fromkeys((getattr(handler, "wax_account", "tempestgame1"),
                                   os.getenv("WAX_ACCOUNT") or "tempestgame1", swap_account)))

    async def reconcile(self):
        async with self.running:
            started = now()
            specs = token_specs(tuple(self.bot.tokens))
            if not specs:
                return None
            previous = await self.latest() or {}
            cache = {(row["network"], row["symbol"], row["contract"]):
                     {field: row[field] for field in ("balance", "block", "finality", "observed_at")}
                     for row in previous.get("assets", ()) if row.get("observed_at") and "balance" in row}
            totals, unallocated, problems, reserves, unmatched, pending, raw_refs = await asyncio.to_thread(
                read_snapshot, self.bot.db, specs, started - timedelta(hours=24))
            groups, refs = defaultdict(dict), defaultdict(list)
            for (network, symbol), row in sorted(specs.items()):
                groups[network][symbol] = row
            for row in raw_refs:
                network, symbol = network_name(row["network"]), str(row["token"]).upper()
                refs[network].append({"id": str(row["_id"]), "network": network, "token": symbol, "kind": row["kind"],
                    "amount": str(row["amount"]), "tx_id": str(row.get("tx_id") or ""),
                    "status": row["status"], "deposit_address": row.get("deposit_address", "")})

            networks = list(dict.fromkeys([*groups, *refs]))
            wax_accounts = self.wax_accounts() if "wax" in networks else ()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=9)) as session:
                results = await asyncio.gather(*(observe_network(session, network, groups[network], refs[network], cache, wax_accounts)
                                                 for network in networks))
            assets, movements = [], []
            with localcontext() as precision:
                precision.prec = 100
                for network, (observed, references) in zip(networks, results):
                    movements.extend(references)
                    for symbol, spec in groups[network].items():
                        assets.append(make_comparison(spec, totals[network, symbol], observed[symbol],
                                                      unresolved=problems[symbol], pending=pending[network, symbol]))
            report = {"_id": uuid4().hex, "started": started, "expires": started + timedelta(days=35),
                      "assets": assets, "movements": movements, "reserves": reserves,
                      "unallocated": {symbol: str(value) for symbol, value in unallocated.items()},
                      "unmatched": unmatched[:500]}
            await asyncio.to_thread(self.reports.insert_one, report)
            return report


def csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        try:
            number(value)
        except (ValueError, ArithmeticError):
            return "'" + value
    return value


def report_file(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["report", report["_id"], "started_utc", report["started"].isoformat()])
    writer.writerow(["scope", "Hot custody addresses, persisted reserves and a sample of receipts from the last 24 h",
                     "WAX balance is at head. EVM balance is at finalized block. Hot balance can exclude per-user collection or cold addresses."])
    writer.writerow(["network", "symbol", "contract", "status", "source_status", "users", "bot", "reserved", "expected",
                     "balance", "difference", "pending", "unresolved", "block", "finality", "observed_at"])
    for row in report["assets"]:
        writer.writerow([csv_value(row.get(key, "")) for key in ("network", "symbol", "contract", "status", "source_status",
                            "users", "bot", "reserved", "expected", "balance", "difference", "pending", "unresolved",
                            "block", "finality", "observed_at")])
    for section, fields in (
        ("movements", ("id", "network", "token", "kind", "amount", "tx_id", "status", "chain_status")),
        ("reserves", ("reference", "network", "symbol", "kind", "amount")),
        ("unmatched", ("reference", "symbol", "kind", "amount")),
    ):
        writer.writerow([])
        writer.writerow([section, *fields])
        for row in report[section]:
            writer.writerow(["", *(csv_value(row[field]) for field in fields)])
    for symbol, value in report["unallocated"].items():
        writer.writerow(["unallocated", symbol, value])
    return io.BytesIO(output.getvalue().encode("utf-8-sig"))
