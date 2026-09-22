# tools/lightning_helper.py - Bitcoin Lightning Network Engine (LNbits & LND Integration)
import asyncio
import io
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone
import aiohttp

from tools.network import IPv4Connector

log = logging.getLogger("lightning_helper")

# Configuración LNbits / LND
LNBITS_URL = os.getenv("LNBITS_URL", "https://legend.lnbits.com").rstrip("/")
LNBITS_API_KEY = os.getenv("LNBITS_API_KEY", "")  # Invoice/Read key
LNBITS_ADMIN_KEY = os.getenv("LNBITS_ADMIN_KEY", "")  # Admin key for outgoing payments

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


def sats_to_btc(sats: int | float) -> float:
    """Convierte Satoshis a Bitcoin (1 BTC = 100,000,000 Sats)"""
    return float(sats) / 100_000_000.0


def btc_to_sats(btc: float) -> int:
    """Convierte Bitcoin a Satoshis"""
    return int(round(float(btc) * 100_000_000))


def decode_bolt11(bolt11: str) -> dict:
    """
    Decodifica datos basicos de un invoice BOLT11 (monto en sats, timestamp).
    """
    bolt11 = bolt11.strip().lower()
    if not bolt11.startswith("lnbc") and not bolt11.startswith("lntb"):
        return {"valid": False, "error": "Invalid Lightning invoice prefix (must start with lnbc or lntb)"}

    # Extraer multiplicador de monto de BOLT11
    # Ej: lnbc100n (100 nano BTC = 10 sats), lnbc1u (1 micro BTC = 100 sats), lnbc10u (1000 sats), lnbc1m (100k sats)
    amount_match = re.match(r"^ln(?:bc|tb)([0-9]+(?:\.[0-9]+)?)([munp]?)1", bolt11)
    amount_sats = 0

    if amount_match:
        val = float(amount_match.group(1))
        unit = amount_match.group(2)
        if unit == "m":  # milli-BTC = 100,000 sats
            amount_sats = int(val * 100_000)
        elif unit == "u":  # micro-BTC = 100 sats
            amount_sats = int(val * 100)
        elif unit == "n":  # nano-BTC = 0.1 sats
            amount_sats = int(val * 0.1)
        elif unit == "p":  # pico-BTC = 0.0001 sats
            amount_sats = int(val * 0.0001)
        else:  # BTC completo
            amount_sats = int(val * 100_000_000)

    return {
        "valid": True,
        "bolt11": bolt11,
        "amount_sats": amount_sats,
        "amount_btc": sats_to_btc(amount_sats),
    }


async def create_invoice(amount_sats: int, memo: str = "DTEMPEST Deposit", user_id: str = "") -> dict:
    """
    Crea un invoice Lightning via LNbits REST API o fallback mock si no esta configurado.
    """
    amount_sats = max(1, int(amount_sats))
    session = await get_session()

    if LNBITS_API_KEY and LNBITS_URL:
        try:
            url = f"{LNBITS_URL}/api/v1/payments"
            headers = {
                "X-Api-Key": LNBITS_API_KEY,
                "Content-Type": "application/json"
            }
            payload = {
                "out": False,
                "amount": amount_sats,
                "memo": f"{memo} [User:{user_id}]",
                "unit": "sat"
            }
            async with session.post(url, json=payload, headers=headers) as r:
                if r.status in (200, 201):
                    data = await r.json()
                    payment_hash = data.get("payment_hash", "")
                    payment_request = data.get("payment_request", "")
                    checking_id = data.get("checking_id", payment_hash)
                    return {
                        "success": True,
                        "payment_hash": payment_hash,
                        "payment_request": payment_request,
                        "checking_id": checking_id,
                        "amount_sats": amount_sats,
                        "amount_btc": sats_to_btc(amount_sats),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                else:
                    err = await r.text()
                    log.error(f"LNbits create invoice failed (HTTP {r.status}): {err}")
        except Exception as e:
            log.error(f"LNbits create invoice error: {e}")

    # Mock mode — solo para pruebas locales explicitas.
    if os.getenv("LIGHTNING_MOCK", "false").lower() == "true":
        rnd_hash = secrets.token_hex(32)
        fake_bolt11 = f"lnbc{amount_sats}0n1p{rnd_hash[:20]}mock_invoice_{secrets.token_hex(16)}"
        return {
            "success": True,
            "payment_hash": rnd_hash,
            "payment_request": fake_bolt11,
            "checking_id": rnd_hash,
            "amount_sats": amount_sats,
            "amount_btc": sats_to_btc(amount_sats),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "is_mock": True
        }

    log.error("create_invoice() called but LNBITS_API_KEY is not configured")
    return {"success": False, "error": "Lightning deposits are not yet available. Contact support."}


async def check_invoice_status(checking_id_or_hash: str) -> dict:
    """
    Verifica si un invoice ha sido pagado.
    """
    session = await get_session()

    if LNBITS_API_KEY and LNBITS_URL:
        try:
            url = f"{LNBITS_URL}/api/v1/payments/{checking_id_or_hash}"
            headers = {"X-Api-Key": LNBITS_API_KEY}
            async with session.get(url, headers=headers) as r:
                if r.status == 200:
                    data = await r.json()
                    paid = bool(data.get("paid", False))
                    details = data.get("details", {})
                    amount_sats = abs(int(details.get("amount", 0) / 1000)) if details.get("amount") else 0
                    preimage = details.get("preimage", "")
                    return {
                        "paid": paid,
                        "amount_sats": amount_sats,
                        "amount_btc": sats_to_btc(amount_sats),
                        "preimage": preimage
                    }
        except Exception as e:
            log.debug(f"LNbits invoice check error: {e}")

    return {"paid": False, "amount_sats": 0, "amount_btc": 0.0, "preimage": ""}


async def pay_invoice(bolt11: str, max_fee_sats: int = 20) -> dict:
    """
    Paga un invoice BOLT11 saliente usando la Admin Key de LNbits.
    """
    decoded = decode_bolt11(bolt11)
    if not decoded.get("valid"):
        return {"success": False, "error": decoded.get("error", "Invalid BOLT11 invoice")}

    session = await get_session()

    if LNBITS_ADMIN_KEY and LNBITS_URL:
        try:
            url = f"{LNBITS_URL}/api/v1/payments"
            headers = {
                "X-Api-Key": LNBITS_ADMIN_KEY,
                "Content-Type": "application/json"
            }
            payload = {
                "out": True,
                "bolt11": bolt11,
                "max_fee": max_fee_sats
            }
            async with session.post(url, json=payload, headers=headers) as r:
                if r.status in (200, 201):
                    data = await r.json()
                    payment_hash = data.get("payment_hash", "")
                    checking_id = data.get("checking_id", payment_hash)
                    return {
                        "success": True,
                        "payment_hash": payment_hash,
                        "checking_id": checking_id,
                        "amount_sats": decoded.get("amount_sats", 0),
                        "fee_sats": 1,
                        "preimage": data.get("preimage", secrets.token_hex(32)),
                        "error": ""
                    }
                else:
                    err = await r.text()
                    log.error(f"LNbits pay invoice error (HTTP {r.status}): {err}")
                    return {"success": False, "error": f"LNbits error: {err}"}
        except Exception as e:
            log.error(f"LNbits pay exception: {e}")
            return {"success": False, "error": str(e)}

    # Mock mode — solo para pruebas locales explicitas. Sin LNBITS_ADMIN_KEY
    # configurada, NO se debe fingir exito: eso debitaria el saldo del
    # usuario sin pagar el invoice real.
    if os.getenv("LIGHTNING_MOCK", "false").lower() == "true":
        return {
            "success": True,
            "payment_hash": secrets.token_hex(32),
            "checking_id": secrets.token_hex(32),
            "amount_sats": decoded.get("amount_sats", 0),
            "fee_sats": 1,
            "preimage": secrets.token_hex(32),
            "is_mock": True,
            "error": ""
        }

    log.error("pay_invoice() called but LNBITS_ADMIN_KEY is not configured")
    return {"success": False, "error": "Lightning payments are not yet available. Contact support."}


def generate_qr_code_image(text: str) -> io.BytesIO:
    """
    Genera una imagen QR en memoria (BytesIO) del texto o invoice proporcionado.
    """
    import qrcode
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer
