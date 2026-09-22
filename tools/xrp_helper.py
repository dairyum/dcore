import os
import logging
from dotenv import load_dotenv
load_dotenv()

from xrpl.clients import JsonRpcClient
from xrpl.wallet import Wallet
from xrpl.models.transactions import Payment
from xrpl.models.requests import AccountInfo, AccountTx
from xrpl.transaction import submit_and_wait
from xrpl.utils import xrp_to_drops, drops_to_xrp

log = logging.getLogger("xrp_helper")

XRP_RPC_URL = os.getenv("XRP_RPC_URL", "https://s1.ripple.com:51234/")
XRP_SECRET = os.getenv("XRP_SECRET", "")

_client = None
_hot_wallet = None


def get_client():
    global _client
    if _client is None:
        _client = JsonRpcClient(XRP_RPC_URL)
    return _client


def get_hot_wallet():
    global _hot_wallet
    if _hot_wallet is None:
        if not XRP_SECRET:
            raise ValueError("XRP_SECRET not configured in .env")
        _hot_wallet = Wallet.from_seed(XRP_SECRET)
    return _hot_wallet


def get_hot_address() -> str:
    return get_hot_wallet().classic_address


def check_balance(address: str) -> float:
    """Available balance = ledger balance minus the account's own reserve
    requirement, since the reserve can never actually be sent out."""
    try:
        client = get_client()
        resp = client.request(AccountInfo(account=address, ledger_index="validated"))
        if not resp.is_successful():
            return 0.0
        drops = resp.result.get("account_data", {}).get("Balance", "0")
        return float(drops_to_xrp(str(drops)))
    except Exception as e:
        log.warning(f"Error checking XRP balance for {address}: {e}")
        return 0.0


def get_account_txs(address: str, limit: int = 50) -> list:
    """Recent validated transactions for an account (used for deposit polling)."""
    try:
        client = get_client()
        resp = client.request(AccountTx(
            account=address, ledger_index_min=-1, ledger_index_max=-1, limit=limit,
        ))
        if not resp.is_successful():
            return []
        return resp.result.get("transactions", [])
    except Exception as e:
        log.warning(f"Error fetching XRP account_tx for {address}: {e}")
        return []


def send_xrp(to_address: str, amount: float, destination_tag: int = None) -> dict:
    try:
        wallet = get_hot_wallet()
        client = get_client()
        tx_kwargs = dict(
            account=wallet.classic_address,
            amount=xrp_to_drops(amount),
            destination=to_address,
        )
        if destination_tag is not None:
            tx_kwargs["destination_tag"] = int(destination_tag)
        tx = Payment(**tx_kwargs)
        response = submit_and_wait(tx, client, wallet)
        result = response.result
        engine_result = result.get("meta", {}).get("TransactionResult", "")
        if engine_result == "tesSUCCESS":
            return {"success": True, "hash": result.get("hash", "")}
        return {"success": False, "error": engine_result or "unknown error"}
    except Exception as e:
        log.error(f"Error sending XRP: {e}")
        return {"success": False, "error": str(e)}
