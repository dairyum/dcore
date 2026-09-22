# tools/event_webhooks.py — Webhooks de eventos configurables (depositos, retiros, sweeps, tips)
import asyncio
import json
import logging
import time
import aiohttp

from tools.network import IPv4Connector

log = logging.getLogger("event_webhooks")

EVENT_TYPES = ["deposit", "withdraw", "sweep", "tip", "airdrop", "swap"]

CONFIG_CACHE_TTL = 60

DEFAULT_CONFIG = {
    "enabled": True,
    "thresholds": {
        "deposit": 100.0,
        "withdraw": 50.0,
        "tip": 25.0,
        "sweep": 1.0,
        "airdrop": 10.0,
        "swap": 10.0,
    },
    "webhooks": [],
}

EVENT_COLORS = {
    "deposit": 0x00FF88,
    "withdraw": 0xFF8C00,
    "sweep": 0x00BFFF,
    "tip": 0x9B59B6,
    "airdrop": 0xFFD700,
    "swap": 0x00FFAA,
}

EVENT_ICONS = {
    "deposit": "🟢",
    "withdraw": "🟠",
    "sweep": "🔄",
    "tip": "💸",
    "airdrop": "🎁",
    "swap": "🔀",
}

EVENT_TITLES = {
    "deposit": "Deposit Received",
    "withdraw": "Withdrawal Executed",
    "sweep": "Wallet Sweep",
    "tip": "Tip Sent",
    "airdrop": "Airdrop Distributed",
    "swap": "Token Swap",
}

_session = None


async def get_session():
    """Obtiene o crea una sesion aiohttp compartida (IPv4)."""
    global _session
    if _session is None or _session.closed:
        connector = IPv4Connector(limit=50, limit_per_host=5)
        _session = aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=10)
        )
    return _session


async def close_session():
    """Cierra la sesion aiohttp compartida."""
    global _session
    if _session and not _session.closed:
        await _session.close()
        _session = None


def _default_config():
    return json.loads(json.dumps(DEFAULT_CONFIG))


async def load_webhook_config(bot, force=False):
    """Carga la configuracion de webhooks desde MongoDB con cache corto."""
    now = time.time()
    cached = getattr(bot, "_webhook_config", None)
    cached_at = getattr(bot, "_webhook_config_ts", 0)
    if not force and cached is not None and (now - cached_at) < CONFIG_CACHE_TTL:
        return cached

    cfg = None
    if getattr(bot, "config_collection", None) is not None:
        try:
            loop = asyncio.get_event_loop()
            cfg = await loop.run_in_executor(
                None,
                lambda: bot.config_collection.find_one({"_id": "event_webhooks"})
            )
        except Exception as e:
            log.warning(f"Failed loading webhook config: {e}")

    merged = _default_config()
    if cfg:
        for key in ("enabled", "thresholds", "webhooks"):
            if key in cfg:
                merged[key] = cfg[key]

    bot._webhook_config = merged
    bot._webhook_config_ts = now
    return merged


async def save_webhook_config(bot, cfg):
    """Persiste la configuracion de webhooks en MongoDB."""
    if getattr(bot, "config_collection", None) is None:
        return
    loop = asyncio.get_event_loop()
    doc = {k: v for k, v in cfg.items() if k != "_id"}
    await loop.run_in_executor(
        None,
        lambda: bot.config_collection.update_one(
            {"_id": "event_webhooks"},
            {"$set": doc},
            upsert=True
        )
    )
    bot._webhook_config = cfg
    bot._webhook_config_ts = time.time()


def _format_amount(amount, symbol):
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        amount = 0.0
    text = f"{amount:,.6f}".rstrip("0").rstrip(".")
    if not text or text == "-":
        text = "0"
    return f"{text} {symbol}"


def _shorten(value, length=16):
    value = str(value or "")
    if len(value) <= length:
        return value
    return f"{value[:length - 3]}..."


def build_event_embed(event_type, payload):
    """Construye el embed de Discord para un evento."""
    icon = EVENT_ICONS.get(event_type, "ℹ️")
    title = EVENT_TITLES.get(event_type, event_type.capitalize())
    embed = {
        "title": f"{icon} {title}",
        "color": EVENT_COLORS.get(event_type, 0x5865F2),
        "timestamp": payload.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "footer": {"text": "DTEMPEST Event Webhook"},
    }
    fields = []

    if event_type == "deposit":
        fields.append({"name": "User", "value": f"`{payload.get('user_id', '?')}`", "inline": True})
        fields.append({"name": "Amount", "value": f"**{_format_amount(payload.get('amount'), payload.get('symbol'))}**", "inline": True})
        fields.append({"name": "Network", "value": str(payload.get('blockchain', 'wax')).upper(), "inline": True})
        tx_id = payload.get('tx_id')
        if tx_id:
            fields.append({"name": "TX", "value": f"`{_shorten(tx_id, 24)}`", "inline": False})

    elif event_type == "withdraw":
        fields.append({"name": "User", "value": f"`{payload.get('user_id', '?')}`", "inline": True})
        fields.append({"name": "Amount", "value": f"**{_format_amount(payload.get('amount'), payload.get('symbol'))}**", "inline": True})
        fields.append({"name": "Network", "value": str(payload.get('blockchain', 'evm')).upper(), "inline": True})
        to_address = payload.get('to_address')
        if to_address:
            fields.append({"name": "To", "value": f"`{_shorten(to_address, 20)}`", "inline": False})
        tx_id = payload.get('tx_id')
        if tx_id:
            fields.append({"name": "TX", "value": f"`{_shorten(tx_id, 24)}`", "inline": False})

    elif event_type == "sweep":
        fields.append({"name": "Network", "value": str(payload.get('blockchain', 'evm')).upper(), "inline": True})
        fields.append({"name": "Amount", "value": f"**{_format_amount(payload.get('amount'), payload.get('symbol'))}**", "inline": True})
        from_addr = payload.get('from')
        if from_addr:
            fields.append({"name": "From", "value": f"`{_shorten(from_addr, 20)}`", "inline": True})
        tx_id = payload.get('tx_id')
        if tx_id:
            fields.append({"name": "TX", "value": f"`{_shorten(tx_id, 24)}`", "inline": False})

    elif event_type == "tip":
        fields.append({"name": "Sender", "value": f"`{payload.get('sender_id', '?')}`", "inline": True})
        fields.append({"name": "Recipients", "value": str(payload.get('recipient_count', 0)), "inline": True})
        fields.append({"name": "Amount", "value": f"**{_format_amount(payload.get('amount'), payload.get('symbol'))}**", "inline": True})
        if payload.get('anonymous'):
            fields.append({"name": "Anon", "value": "🎭 Yes", "inline": True})
        tx_id = payload.get('tx_id')
        if tx_id:
            fields.append({"name": "TX", "value": f"`{_shorten(tx_id, 24)}`", "inline": False})

    elif event_type == "airdrop":
        fields.append({"name": "Host", "value": f"`{payload.get('user_id', '?')}`", "inline": True})
        fields.append({"name": "Participants", "value": str(payload.get('participant_count', 0)), "inline": True})
        fields.append({"name": "Amount", "value": f"**{_format_amount(payload.get('amount'), payload.get('symbol'))}**", "inline": True})

    elif event_type == "swap":
        fields.append({"name": "User", "value": f"`{payload.get('user_id', '?')}`", "inline": True})
        fields.append({"name": "Sent", "value": f"**{_format_amount(payload.get('from_amount'), payload.get('from_symbol'))}**", "inline": True})
        fields.append({"name": "Received", "value": f"**{_format_amount(payload.get('to_amount'), payload.get('to_symbol'))}**", "inline": True})
        tx_id = payload.get('tx_id')
        if tx_id:
            fields.append({"name": "TX", "value": f"`{_shorten(tx_id, 24)}`", "inline": False})

    embed["fields"] = fields
    return embed


async def _post_webhook(session, url, payload):
    try:
        async with session.post(url, json=payload) as resp:
            if resp.status not in (200, 204):
                text = await resp.text()
                log.warning(f"Webhook POST {resp.status}: {text[:200]}")
                return False
            return True
    except Exception as e:
        log.warning(f"Webhook send failed ({_shorten(url, 40)}): {e}")
        return False


_background_tasks = set()

# activity_tape: a permanent, always-on record of every event (deposit,
# withdraw, sweep, tip, airdrop) regardless of the Discord webhook config's
# enabled/threshold settings — those only gate the Discord notification, not
# whether the event happened. This is what powers the dashboard's live
# "economic tape" feed and its day-rewind playback (both just query this
# collection by timestamp_epoch), and it's a pure side effect of the same
# dispatch_event() call every deposit/withdraw/sweep/tip/airdrop handler
# already makes — no per-handler changes needed to wire a new event type in.
TAPE_COLLECTION = "activity_tape"
_tape_indexed = False


async def _persist_to_tape(bot, event_type, payload):
    db = getattr(bot, "db", None)
    if db is None:
        return
    try:
        loop = asyncio.get_event_loop()
        global _tape_indexed
        if not _tape_indexed:
            await loop.run_in_executor(None, lambda: db[TAPE_COLLECTION].create_index([("timestamp_epoch", -1)]))
            _tape_indexed = True

        now = time.time()
        doc = dict(payload)
        doc["type"] = event_type
        doc["timestamp_epoch"] = now
        doc.setdefault("timestamp", payload.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)))
        await loop.run_in_executor(None, lambda: db[TAPE_COLLECTION].insert_one(doc))
    except Exception as e:
        log.warning(f"activity_tape persist failed ({event_type}): {e}")


async def _dispatch_async(bot, event_type, payload):
    """Ejecuta la notificacion en segundo plano sin bloquear el flujo del bot."""
    if event_type not in EVENT_TYPES:
        return
    if getattr(bot, "config_collection", None) is None:
        return

    try:
        cfg = await load_webhook_config(bot)
        if not cfg.get("enabled", True):
            return

        amount = float(payload.get("amount") or 0)
        threshold = float((cfg.get("thresholds") or {}).get(event_type, 0))
        if threshold > 0 and amount < threshold:
            return

        targets = [
            w for w in cfg.get("webhooks", [])
            if w.get("enabled", True)
            and w.get("url")
            and event_type in (w.get("types") or [])
        ]
        if not targets:
            return

        embed = build_event_embed(event_type, payload)
        body = {"embeds": [embed]}
        content = payload.get("content")
        if content:
            body["content"] = str(content)[:2000]

        session = await get_session()
        await asyncio.wait_for(
            asyncio.gather(
                *(_post_webhook(session, target["url"], body) for target in targets),
                return_exceptions=True
            ),
            timeout=15
        )
    except Exception as e:
        log.error(f"dispatch_event({event_type}) error: {e}")


async def dispatch_event(bot, event_type, payload):
    """Lanza la notificacion (Discord webhook, gated por config/threshold) y
    el registro en la tape (siempre, sin importar esa config) en segundo
    plano, y retorna de inmediato."""
    if event_type not in EVENT_TYPES:
        return
    try:
        for coro in (_dispatch_async(bot, event_type, payload), _persist_to_tape(bot, event_type, payload)):
            task = asyncio.create_task(coro)
            _background_tasks.add(task)
            task.add_done_callback(_background_tasks.discard)
    except RuntimeError:
        log.debug("dispatch_event: no event loop running; event skipped")
