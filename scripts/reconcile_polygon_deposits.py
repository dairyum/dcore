# scripts/reconcile_polygon_deposits.py
#
# One-off / operational recovery for Polygon deposit credits.
#
# The old balance-snapshot detector could miss a deposit whenever the sweeper
# emptied the wallet before the confirmation snapshot was read, and the
# legacy-sweep guard then blocked every later native deposit outright. This
# script re-scans the immutable incoming transfer logs for one address from a
# given block and credits each transfer exactly once through the same
# idempotent path the live handler uses (`polygon_credited` on the wallet).
#
# Safe to run repeatedly: transfers already credited are never credited twice.
#
# Usage (dry run first, then apply):
#   python scripts/reconcile_polygon_deposits.py --address 0x... --since-block 0x5a6b7de
#   python scripts/reconcile_polygon_deposits.py --address 0x... --since-block 0x5a6b7de --apply
import argparse
import asyncio
import os
import sys
from types import SimpleNamespace

import certifi
from dotenv import load_dotenv
from pymongo import MongoClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cogs.deposit_handlers.polygon import CONFIRMATIONS, MAX_BLOCK_RANGE, PolygonDeposit  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(description="Reconcile Polygon deposit credits for one address")
    parser.add_argument("--address", required=True, help="User deposit address to reconcile")
    parser.add_argument("--since-block", required=True, type=lambda s: int(s, 0),
                        help="First block to scan (decimal or 0x-hex). Use deposit_block - 1.")
    parser.add_argument("--apply", action="store_true",
                        help="Actually credit the missing deposits (default: dry run)")
    return parser.parse_args()


def main():
    load_dotenv()
    args = parse_args()
    address = args.address.lower()

    client = MongoClient(os.getenv("MONGO_URI"), tlsCAFile=certifi.where())
    db = client[os.getenv("MONGO_DB_NAME", "tempest")]
    wallets = db["wallets"]
    sync = db["evm_sync"]

    user = wallets.find_one({"address": {"$regex": f"^{address}$", "$options": "i"}})
    if not user:
        print(f"No wallet found for address {address}")
        return 1
    uid = user["user_id"]
    wallet_id = user["_id"]

    tokens = list(db["tokens"].find({"blockchain": "polygon"}))
    native = next(
        (t for t in tokens if t.get("symbol") in ("POL", "MATIC") and not t.get("contract")),
        {"symbol": "MATIC", "precision": 18},
    )
    assets = [native] + [t for t in tokens if t.get("contract")]

    handler = PolygonDeposit(SimpleNamespace(), wallets, sync)
    loop = asyncio.new_event_loop()
    confirmed_block = loop.run_until_complete(
        loop.run_in_executor(None, lambda: handler.w3.eth.block_number)
    ) - CONFIRMATIONS + 1

    print(f"Address : {user.get('address')}")
    print(f"User    : {uid}")
    print(f"Applying: {args.apply}")
    print(f"Scanning from block {args.since_block} (0x{args.since_block:x}) to {confirmed_block}")
    print()

    grand_total = {}
    for token in assets:
        entries = []
        start = args.since_block
        while start <= confirmed_block:
            entries += loop.run_until_complete(handler._scan_asset(
                loop, uid, address, token, confirmed_block,
                notify=False, dry_run=not args.apply, from_block=start, wallet_id=wallet_id,
            ))
            start += MAX_BLOCK_RANGE
        for entry in entries:
            grand_total[entry["symbol"]] = grand_total.get(entry["symbol"], 0.0) + entry["amount"]
            print(f"  {entry['symbol']:>8} +{entry['amount']:.8f}  tx {entry['tx_hash']}")
    print()
    if not grand_total:
        print("No uncredited transfers found in that range.")
    else:
        summary = ", ".join(f"{v:.8f} {k}" for k, v in grand_total.items())
        print(f"{'Credited' if args.apply else 'Would credit'}: {summary}")

    if args.apply:
        after = wallets.find_one({"user_id": uid})
        print()
        for symbol in grand_total:
            print(f"New {symbol} balance: {after.get(symbol)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
