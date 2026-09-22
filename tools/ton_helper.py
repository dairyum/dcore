# tools/ton_helper.py - The Open Network (TON) Engine
import asyncio
import base64
import json
import logging
import os
import secrets
from datetime import datetime, timezone
import aiohttp

from tools.network import IPv4Connector

log = logging.getLogger("ton_helper")

TON_API_URL = os.getenv("TON_API_URL", "https://toncenter.com/api/v2").rstrip("/")
TON_API_KEY = os.getenv("TON_API_KEY", "")
TON_HOT_WALLET = os.getenv("TON_HOT_WALLET", "UQDTEMPEST_TON_HOT_WALLET_ADDRESS_CHANGE_ME")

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


def get_hot_address() -> str:
    """Retorna la direccion de hot wallet de TON para depositos"""
    return TON_HOT_WALLET


def get_user_memo(user_id: str) -> str:
    """Genera el memo / comentario unico de deposito para el usuario"""
    return f"dtem_{user_id}"


def parse_user_id_from_memo(memo: str) -> str | None:
    """Extrae el user_id a partir de un comentario o memo de transaccion"""
    if not memo:
        return None
    memo = memo.strip()
    if memo.startswith("dtem_"):
        return memo.replace("dtem_", "").strip()
    if memo.isdigit():
        return memo
    return None


async def get_recent_transactions(address: str, limit: int = 50) -> list:
    """
    Obtiene las transacciones recientes de la direccion TON y extrae comentarios/memos.
    """
    if not address or "CHANGE_ME" in address:
        return []

    session = await get_session()
    headers = {"X-API-Key": TON_API_KEY} if TON_API_KEY else {}
    url = f"{TON_API_URL}/getTransactions"
    params = {"address": address, "limit": limit}

    try:
        async with session.get(url, params=params, headers=headers) as r:
            if r.status == 200:
                data = await r.json()
                if data.get("ok"):
                    results = []
                    for tx in data.get("result", []):
                        in_msg = tx.get("in_msg", {})
                        if not in_msg:
                            continue

                        # Extraer monto en nanoTON
                        value_nano = int(in_msg.get("value", 0))
                        amount_ton = value_nano / 1_000_000_000.0

                        # Extraer comentario de texto
                        msg_text = in_msg.get("message", "")
                        if not msg_text and in_msg.get("msg_data", {}).get("text"):
                            try:
                                raw_b64 = in_msg["msg_data"]["text"]
                                msg_text = base64.b64decode(raw_b64).decode("utf-8", errors="ignore")
                            except Exception:
                                pass

                        tx_id = tx.get("transaction_id", {})
                        tx_hash = tx_id.get("hash", "")

                        results.append({
                            "tx_hash": tx_hash,
                            "source": in_msg.get("source", ""),
                            "destination": in_msg.get("destination", ""),
                            "amount_ton": amount_ton,
                            "comment": msg_text.strip(),
                            "utime": tx.get("utime", 0)
                        })
                    return results
    except Exception as e:
        log.debug(f"Error fetching TON transactions for {address}: {e}")

    return []


async def send_ton(to_address: str, amount_ton: float, comment: str = "") -> tuple:
    """
    Envia TON a una direccion destino.
    Retorna (success: bool, tx_hash: str, error: str)
    """
    if not to_address or len(to_address) < 40:
        return False, "", "Invalid TON destination address"

    # Mock mode si no esta configurado — solo para pruebas locales explicitas.
    if os.getenv("TON_MOCK", "false").lower() == "true":
        mock_hash = secrets.token_hex(32)
        return True, mock_hash, ""

    # TODO: enviar realmente via Toncenter/TonAPI (deploy + firma de wallet v4).
    # Sin esto implementado, NO se debe fingir exito — eso debitaria el saldo
    # del usuario sin mover fondos reales.
    log.error("send_ton() called but real sending is not implemented yet")
    return False, "", "TON withdrawals are not yet available. Contact support."
