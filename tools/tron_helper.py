# tools/tron_helper.py - TRON Network Engine (TRX & TRC-20 USDT)
import asyncio
import hashlib
import json
import logging
import os
import secrets
import sys
from datetime import datetime, timezone
import aiohttp
from eth_account import Account

from tools.network import IPv4Connector
from tools.evm_helper import get_or_create_user_wallet, get_user_private_key, get_main_wallet_address

log = logging.getLogger("tron_helper")

TRON_API_URL = os.getenv("TRON_API_URL", "https://api.trongrid.io").rstrip("/")
TRON_API_KEY = os.getenv("TRON_API_KEY", "")

# Contratos TRC-20 conocidos en Mainnet
TRC20_CONTRACTS = {
    "USDT": "TR7NHqjekAxG56d48LDM13d742YS51MtBB",
    "USDC": "TEkxiTehnzSmSe2XqrBj4w32RUN966rdz8",
    "BTT": "TAFjKodRwBDfdPn2bA6E6qH8TrCUpbZRe8",
    "JST": "TCFLL5dxspstTwdWjhXc9SEg56Bi2JtxRe",
    "WIN": "TLa2f6VPqDgRE67v1736s7bJ8Ray5wYjU7",
}

_session = None


async def get_session():
    """Obtiene o crea una sesion aiohttp compartida (IPv4)."""
    global _session
    if _session is None or _session.closed:
        connector = IPv4Connector(limit=50, limit_per_host=5)
        _session = aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=15)
        )
    return _session


def _b58encode(v: bytes) -> str:
    """Codificacion Base58 pura sin dependencias nativas"""
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    n = int.from_bytes(v, 'big')
    chars = []
    while n > 0:
        n, r = divmod(n, 58)
        chars.append(alphabet[r])
    pad = 0
    for b in v:
        if b == 0:
            pad += 1
        else:
            break
    return '1' * pad + ''.join(reversed(chars))


def _b58decode(s: str) -> bytes:
    """Decodificacion Base58 pura"""
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    n = 0
    for c in s:
        n = n * 58 + alphabet.index(c)
    full = n.to_bytes((n.bit_length() + 7) // 8, 'big')
    pad = 0
    for c in s:
        if c == '1':
            pad += 1
        else:
            break
    return b'\x00' * pad + full


def eth_to_tron_address(eth_addr: str) -> str:
    """
    Convierte una direccion Ethereum (0x...) a direccion TRON Base58Check (T...).
    """
    hex_addr = eth_addr[2:] if eth_addr.startswith('0x') else eth_addr
    raw = bytes.fromhex('41' + hex_addr)
    h1 = hashlib.sha256(raw).digest()
    h2 = hashlib.sha256(h1).digest()
    checksum = h2[:4]
    return _b58encode(raw + checksum)


def tron_to_hex_address(tron_addr: str) -> str:
    """
    Convierte una direccion TRON (T...) a formato Hexadecimal (41...).
    """
    raw = _b58decode(tron_addr)
    # 21 bytes payload (41 + 20 bytes) + 4 bytes checksum = 25 bytes
    return raw[:-4].hex()


def is_valid_tron_address(address: str) -> bool:
    """Valida el checksum y formato de una direccion TRON"""
    try:
        address = address.strip()
        if not address.startswith('T') or len(address) != 34:
            return False
        raw = _b58decode(address)
        if len(raw) != 25 or raw[0] != 0x41:
            return False
        payload = raw[:-4]
        checksum = raw[-4:]
        h1 = hashlib.sha256(payload).digest()
        h2 = hashlib.sha256(h1).digest()
        return h2[:4] == checksum
    except Exception:
        return False


async def get_or_create_tron_wallet(wallets_collection, user_id: str) -> tuple:
    """
    Obtiene o genera la direccion TRON del usuario. TRON usa la misma curva
    secp256k1 que EVM, asi que su direccion es solo una re-codificacion en
    Base58Check de la MISMA direccion/llave EVM que ya administra
    tools/evm_helper.py (misma EVM_SEED maestra) — no hace falta un seed ni
    una wallet principal separada solo para TRON.

    Retorna (tron_address, extra_vacio) — la llave nunca se persiste, se
    re-deriva bajo demanda (ver get_user_private_key).
    """
    loop = asyncio.get_event_loop()
    user_doc = await loop.run_in_executor(
        None,
        lambda: get_or_create_user_wallet(wallets_collection, user_id)
    )

    tron_addr = user_doc.get("tron_address")
    eth_addr = user_doc.get("address")
    if not eth_addr:
        raise ValueError(f"Failed to generate EVM/TRON address for user {user_id}")

    if not tron_addr:
        tron_addr = eth_to_tron_address(eth_addr)
        await loop.run_in_executor(
            None,
            lambda: wallets_collection.update_one(
                {"user_id": user_id},
                {"$set": {"tron_address": tron_addr}}
            )
        )

    return tron_addr, ""


async def get_trx_balance(address: str, *, strict=False) -> float:
    """
    Consulta el balance de TRX de una direccion en Trongrid.
    """
    session = await get_session()
    headers = {"TRON-PRO-API-KEY": TRON_API_KEY} if TRON_API_KEY else {}
    url = f"{TRON_API_URL}/v1/accounts/{address}"

    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                if data.get("data"):
                    raw_bal = data["data"][0].get("balance", 0)
                    return float(raw_bal) / 1_000_000.0  # 1 TRX = 1,000,000 SUN
    except Exception as e:
        log.debug(f"Error querying TRX balance for {address}: {e}")

    if strict:
        raise RuntimeError("No reliable TRX balance response")
    return 0.0


async def get_trc20_balance(address: str, contract_address: str, decimals: int = 6) -> float:
    """
    Consulta el balance de un token TRC-20 (ej: USDT) para una direccion.
    """
    session = await get_session()
    headers = {"TRON-PRO-API-KEY": TRON_API_KEY} if TRON_API_KEY else {}
    url = f"{TRON_API_URL}/v1/accounts/{address}"

    try:
        async with session.get(url, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                if data.get("data"):
                    trc20_list = data["data"][0].get("trc20", [])
                    for item in trc20_list:
                        if contract_address in item:
                            raw_val = int(item[contract_address])
                            return float(raw_val) / (10 ** decimals)
                    return 0.0
    except Exception as e:
        log.debug(f"Error querying TRC20 balance for {address}: {e}")

    raise RuntimeError("No reliable TRC20 balance response")


async def send_trx(from_address: str, to_address: str, private_key: str, amount_trx: float) -> tuple:
    """
    Envia TRX a una direccion destino.
    Retorna (success: bool, tx_hash: str, error: str)
    """
    if not is_valid_tron_address(to_address):
        return False, "", "Invalid TRON destination address"

    # Mock mode si no hay clave de API o en modo de prueba
    if not TRON_API_KEY and os.getenv("TRON_MOCK", "false").lower() == "true":
        mock_tx = secrets.token_hex(32)
        return True, mock_tx, ""

    session = await get_session()
    headers = {"TRON-PRO-API-KEY": TRON_API_KEY, "Content-Type": "application/json"} if TRON_API_KEY else {"Content-Type": "application/json"}

    try:
        # 1. Crear transaccion
        amount_sun = int(amount_trx * 1_000_000)
        payload = {
            "to_address": tron_to_hex_address(to_address),
            "owner_address": tron_to_hex_address(from_address),
            "amount": amount_sun
        }
        async with session.post(f"{TRON_API_URL}/wallet/createtransaction", json=payload, headers=headers) as r:
            if r.status != 200:
                return False, "", "Failed to create TRON transaction"
            tx_data = await r.json()
            if "txID" not in tx_data:
                return False, "", tx_data.get("Error", "Error creating TRON tx")

        # 2. Firmar localmente con eth_account / secp256k1
        tx_id = tx_data["txID"]
        tx_bytes = bytes.fromhex(tx_id)
        acct = Account.from_key(private_key)
        signed = acct.unsafe_sign_hash(tx_bytes)
        signature_hex = signed.signature.hex()

        # 3. Transmitir transaccion firmada
        tx_data["signature"] = [signature_hex]
        async with session.post(f"{TRON_API_URL}/wallet/broadcasttransaction", json=tx_data, headers=headers) as r:
            res = await r.json()
            if res.get("result"):
                return True, tx_id, ""
            return False, "", res.get("message", "Broadcast failed")

    except Exception as e:
        log.error(f"TRON send error: {e}")
        return False, "", str(e)
