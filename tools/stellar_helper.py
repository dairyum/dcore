import os
import logging
from dotenv import load_dotenv
load_dotenv()

from stellar_sdk import Server, Keypair, TransactionBuilder, Network, Asset
from stellar_sdk.memo import IdMemo
from stellar_sdk.exceptions import NotFoundError, BadRequestError

log = logging.getLogger("stellar_helper")

STELLAR_HORIZON_URL = os.getenv("STELLAR_HORIZON_URL", "https://horizon.stellar.org")
STELLAR_SECRET = os.getenv("STELLAR_SECRET", "")
STELLAR_BASE_FEE = 100  # stroops, standard minimum network fee

_server = None
_hot_keypair = None


def get_server():
    global _server
    if _server is None:
        _server = Server(STELLAR_HORIZON_URL)
    return _server


def get_hot_keypair():
    global _hot_keypair
    if _hot_keypair is None:
        if not STELLAR_SECRET:
            raise ValueError("STELLAR_SECRET not configured in .env")
        _hot_keypair = Keypair.from_secret(STELLAR_SECRET)
    return _hot_keypair


def get_hot_address() -> str:
    return get_hot_keypair().public_key


def check_balance(address: str) -> float:
    try:
        server = get_server()
        account = server.accounts().account_id(address).call()
        for bal in account.get("balances", []):
            if bal.get("asset_type") == "native":
                return float(bal.get("balance", "0"))
        return 0.0
    except NotFoundError:
        return 0.0
    except Exception as e:
        log.warning(f"Error checking Stellar balance for {address}: {e}")
        return 0.0


def get_recent_payments(address: str, limit: int = 50) -> list:
    """Recent native-XLM payments received by an account (used for deposit polling)."""
    try:
        server = get_server()
        resp = server.payments().for_account(address).order(desc=True).limit(limit).call()
        return resp.get("_embedded", {}).get("records", [])
    except NotFoundError:
        # Stellar accounts don't exist on the ledger until their first
        # incoming payment activates them (funds the minimum XLM reserve) —
        # Horizon 404s any query about them until then. That's the normal
        # state for a freshly-generated deposit address with $0 received so
        # far, not a real error, so it shouldn't spam the log every poll.
        return []
    except Exception as e:
        log.warning(f"Error fetching Stellar payments for {address}: {e}")
        return []


def get_transaction_memo(tx_hash: str):
    """Returns (memo_type, memo) for a transaction, or (None, None) on failure."""
    try:
        server = get_server()
        tx = server.transactions().transaction(tx_hash).call()
        return tx.get("memo_type"), tx.get("memo")
    except Exception as e:
        log.warning(f"Error fetching Stellar tx memo for {tx_hash}: {e}")
        return None, None


def send_xlm(to_address: str, amount: float, memo_id: int = None) -> dict:
    try:
        keypair = get_hot_keypair()
        server = get_server()
        source_account = server.load_account(keypair.public_key)

        builder = TransactionBuilder(
            source_account=source_account,
            network_passphrase=Network.PUBLIC_NETWORK_PASSPHRASE,
            base_fee=STELLAR_BASE_FEE,
        ).append_payment_op(
            destination=to_address,
            amount=f"{amount:.7f}",
            asset=Asset.native(),
        ).set_timeout(60)

        if memo_id is not None:
            builder = builder.add_memo(IdMemo(int(memo_id)))

        transaction = builder.build()
        transaction.sign(keypair)
        response = server.submit_transaction(transaction)

        if response.get("successful"):
            return {"success": True, "hash": response.get("hash", "")}
        return {"success": False, "error": "Transaction not successful"}
    except BadRequestError as e:
        log.error(f"Error sending XLM (bad request): {e}")
        return {"success": False, "error": str(e.extras.get("result_codes", e)) if hasattr(e, "extras") else str(e)}
    except Exception as e:
        log.error(f"Error sending XLM: {e}")
        return {"success": False, "error": str(e)}
