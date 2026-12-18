# tools/doge_helper.py - Dogecoin Network Engine (DOGE)
import asyncio
import hashlib
import json
import logging
import os
import secrets
from datetime import datetime, timezone
import aiohttp
from eth_keys import keys

from tools.network import IPv4Connector
from tools.crypto_utils import decrypt_if_needed

log = logging.getLogger("doge_helper")

BLOCKCYPHER_TOKEN = os.getenv("BLOCKCYPHER_TOKEN", "")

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


def eth_privkey_to_doge_address(privkey_hex: str) -> str:
    """
    Deriva una direccion Dogecoin P2PKH (D...) a partir de una clave privada secp256k1.
    """
    clean_hex = privkey_hex.replace('0x', '').strip()
    pk_bytes = bytes.fromhex(clean_hex)
    pk = keys.PrivateKey(pk_bytes)
    pub_bytes = pk.public_key.to_compressed_bytes()

    # Hash160 = RIPEMD160(SHA256(pubkey))
    sha = hashlib.sha256(pub_bytes).digest()
    rip = hashlib.new('ripemd160', sha).digest()

    # Dogecoin mainnet P2PKH prefix = 0x1e (30 decimal) -> genera direcciones 'D...'
    raw = b'\x1e' + rip
    h1 = hashlib.sha256(raw).digest()
    h2 = hashlib.sha256(h1).digest()
    checksum = h2[:4]
    return _b58encode(raw + checksum)


def is_valid_doge_address(address: str) -> bool:
    """Valida el checksum y formato de una direccion Dogecoin"""
    try:
        address = address.strip()
        if not address.startswith('D') or len(address) != 34:
            return False
        raw = _b58decode(address)
        if len(raw) != 25 or raw[0] != 0x1e:
            return False
        payload = raw[:-4]
        checksum = raw[-4:]
        h1 = hashlib.sha256(payload).digest()
        h2 = hashlib.sha256(h1).digest()
        return h2[:4] == checksum
    except Exception:
        return False


def _resolve_doge_signer(wallets_collection, user_doc, user_id: str):
    """
    Devuelve la clave privada (hex) que firma por la wallet de este usuario.

    - Wallet nueva (arquitectura EVM_SEED): la clave se re-deriva del indice
      (nunca se persiste).
    - Wallet legacy: clave privada cifrada guardada en el documento.
    Retorna None si no hay ninguna disponible.
    """
    if not user_doc:
        return None

    if user_doc.get("evm_seed_index") is not None:
        from tools import evm_helper
        try:
            return evm_helper.get_user_private_key(wallets_collection, user_id)
        except Exception as e:
            log.warning(f"Could not derive EVM key for DOGE user {user_id}: {e}")
            return None

    priv = user_doc.get("private_key")
    if priv:
        try:
            return decrypt_if_needed(priv)
        except Exception as e:
            log.warning(f"Could not decrypt legacy key for DOGE user {user_id}: {e}")
            return None
    return None


async def get_or_create_doge_wallet(wallets_collection, user_id: str) -> tuple:
    """
    Obtiene o genera la direccion Dogecoin del usuario.

    Dogecoin comparte la curva secp256k1 con EVM, asi que la MISMA wallet del
    usuario (derivada de EVM_SEED + indice, o la clave legacy guardada) sirve
    para firmar DOGE. Por eso NUNCA generamos una clave aleatoria ni tocamos
    'address': solo derivamos y guardamos 'doge_address'. El wallet principal
    (indice 0) queda reservado para el hot wallet de retiros.

    Retorna (doge_address, private_key_hex | None)
    """
    loop = asyncio.get_event_loop()
    user_doc = await loop.run_in_executor(
        None,
        lambda: wallets_collection.find_one({"user_id": user_id})
    )

    signer = _resolve_doge_signer(wallets_collection, user_doc, user_id)

    doge_addr = user_doc.get("doge_address") if user_doc else None
    if doge_addr and signer:
        return doge_addr, signer

    # Sin wallet EVM todavia -> asignarle una (indice derivado de EVM_SEED)
    # y firmar DOGE con esa misma clave.
    if not signer:
        from tools import evm_helper

        def _ensure_evm_wallet():
            evm_helper.get_or_create_user_wallet(wallets_collection, user_id)
            return evm_helper.get_user_private_key(wallets_collection, user_id)

        signer = await loop.run_in_executor(None, _ensure_evm_wallet)

    if not signer:
        raise ValueError("No EVM/DOGE signing key available for this user")

    doge_addr = eth_privkey_to_doge_address(signer)

    await loop.run_in_executor(
        None,
        lambda: wallets_collection.update_one(
            {"user_id": user_id},
            {"$set": {"doge_address": doge_addr}}
        )
    )
    return doge_addr, signer


async def get_doge_balance(address: str) -> float:
    """
    Consulta el balance de DOGE de una direccion usando BlockCypher / Blockchair.
    """
    session = await get_session()

    # 1. Intentar BlockCypher API
    try:
        token_param = f"?token={BLOCKCYPHER_TOKEN}" if BLOCKCYPHER_TOKEN else ""
        url = f"https://api.blockcypher.com/v1/doge/main/addrs/{address}/balance{token_param}"
        async with session.get(url) as r:
            if r.status == 200:
                data = await r.json()
                # Balance en Koinu (1 DOGE = 100,000,000 Koinu)
                final_balance = data["final_balance"]
                return float(final_balance) / 100_000_000.0
    except Exception as e:
        log.debug(f"BlockCypher DOGE balance error for {address}: {e}")

    # 2. Fallback: Blockchair API
    try:
        url = f"https://api.blockchair.com/dogecoin/dashboards/address/{address}"
        async with session.get(url) as r:
            if r.status == 200:
                data = await r.json()
                addr_info = data.get("data", {}).get(address, {}).get("address", {})
                bal = addr_info["balance"]
                return float(bal) / 100_000_000.0
    except Exception as e:
        log.debug(f"Blockchair DOGE balance error for {address}: {e}")

    raise RuntimeError("No reliable DOGE balance response")


async def send_doge(from_address: str, to_address: str, private_key: str, amount_doge: float) -> tuple:
    """
    Envia DOGE a una direccion externa.
    Retorna (success: bool, tx_hash: str, error: str)
    """
    if not is_valid_doge_address(to_address):
        return False, "", "Direccion Dogecoin invalida"

    # Modo simulación — solo para pruebas locales explicitas.
    if os.getenv("DOGE_MOCK", "false").lower() == "true":
        mock_tx = secrets.token_hex(32)
        return True, mock_tx, ""

    # TODO: construir, firmar (UTXO) y transmitir la transaccion real via
    # BlockCypher/Blockchair. Sin esto implementado, NO se debe fingir exito
    # — eso debitaria el saldo del usuario sin mover fondos reales.
    log.error("send_doge() called but real sending is not implemented yet")
    return False, "", "Dogecoin withdrawals are not yet available. Contact support."
