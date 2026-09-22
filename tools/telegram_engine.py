# tools/telegram_engine.py - Cliente Asíncrono para Telegram Bot API
import asyncio
import io
import json
import logging
import os
import aiohttp

from tools.network import IPv4Connector

log = logging.getLogger("telegram_engine")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
API_BASE = "https://api.telegram.org/bot"


class TelegramEngine:
    """Cliente asincrono y ligero para interactuar con la API de Bots de Telegram"""

    def __init__(self, token: str = None):
        self.token = token or TELEGRAM_BOT_TOKEN
        self.api_url = f"{API_BASE}{self.token}"
        self._session = None

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = IPv4Connector(limit=50, limit_per_host=10)
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=35)
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _post(self, method: str, payload: dict = None, data: aiohttp.FormData = None) -> dict:
        if not self.token:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN not configured"}

        session = await self.get_session()
        url = f"{self.api_url}/{method}"

        try:
            if data is not None:
                async with session.post(url, data=data) as r:
                    return await r.json()
            else:
                async with session.post(url, json=payload or {}) as r:
                    return await r.json()
        except Exception as e:
            log.error(f"Telegram API request failed ({method}): {e}")
            return {"ok": False, "error": str(e)}

    async def get_me(self) -> dict:
        """Obtiene la informacion del bot"""
        return await self._post("getMe")

    async def get_updates(self, offset: int = 0, timeout: int = 25) -> list:
        """Recupera updates de Telegram mediante long polling"""
        res = await self._post("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]})
        if res.get("ok"):
            return res.get("result", [])
        return []

    async def send_message(self, chat_id: int | str, text: str, reply_markup: dict = None, parse_mode: str = "HTML") -> dict:
        """Envia un mensaje de texto"""
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self._post("sendMessage", payload)

    async def edit_message_text(self, chat_id: int | str, message_id: int, text: str, reply_markup: dict = None, parse_mode: str = "HTML") -> dict:
        """Edita un mensaje existente"""
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return await self._post("editMessageText", payload)

    async def send_photo(self, chat_id: int | str, photo_bytes: io.BytesIO | bytes, caption: str = "", reply_markup: dict = None, parse_mode: str = "HTML") -> dict:
        """Envia una foto/imagen adjunta (ej: codigo QR)"""
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        form.add_field("caption", caption)
        form.add_field("parse_mode", parse_mode)

        if reply_markup:
            form.add_field("reply_markup", json.dumps(reply_markup))

        if isinstance(photo_bytes, io.BytesIO):
            photo_bytes.seek(0)
            form.add_field("photo", photo_bytes, filename="qr.png", content_type="image/png")
        else:
            form.add_field("photo", photo_bytes, filename="qr.png", content_type="image/png")

        return await self._post("sendPhoto", data=form)

    async def answer_callback_query(self, callback_query_id: str, text: str = "", show_alert: bool = False) -> dict:
        """Responde a un click de boton inline"""
        return await self._post("answerCallbackQuery", {
            "callback_query_id": callback_query_id,
            "text": text,
            "show_alert": show_alert
        })


def make_inline_keyboard(rows: list[list[dict]]) -> dict:
    """Helper para crear la estructura de un teclado Inline"""
    return {"inline_keyboard": rows}
