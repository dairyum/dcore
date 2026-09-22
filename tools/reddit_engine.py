# tools/reddit_engine.py - Cliente Asíncrono para la API de Reddit
import asyncio
import base64
import logging
import os
import aiohttp
from datetime import datetime, timezone

from tools.network import IPv4Connector

log = logging.getLogger("reddit_engine")

REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_USERNAME = os.getenv("REDDIT_USERNAME", "DCORE_Bot")
REDDIT_PASSWORD = os.getenv("REDDIT_PASSWORD", "")
REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", "DCORE:v2.1.0 (by /u/DCORE_Bot - DTEMPEST Ecosystem)")

OAUTH_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
OAUTH_API_BASE = "https://oauth.reddit.com"


class RedditEngine:
    """Cliente asincrono y ligero para interactuar con la API OAuth2 de Reddit"""

    def __init__(self, client_id: str = None, client_secret: str = None, username: str = None, password: str = None, user_agent: str = None):
        self.client_id = client_id or REDDIT_CLIENT_ID
        self.client_secret = client_secret or REDDIT_CLIENT_SECRET
        self.username = username or REDDIT_USERNAME
        self.password = password or REDDIT_PASSWORD
        self.user_agent = user_agent or REDDIT_USER_AGENT

        self._session = None
        self._access_token = None
        self._token_expires_at = 0

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = IPv4Connector(limit=50, limit_per_host=5)
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"User-Agent": self.user_agent}
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def authenticate(self) -> bool:
        """Obtiene o renueva el token Bearer de acceso OAuth2"""
        if not self.client_id or not self.client_secret:
            log.warning("Credenciales de Reddit (REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET) no configuradas")
            return False

        session = await self.get_session()
        auth_header = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()

        payload = {
            "grant_type": "password",
            "username": self.username,
            "password": self.password
        }

        headers = {
            "Authorization": f"Basic {auth_header}",
            "User-Agent": self.user_agent
        }

        try:
            async with session.post(OAUTH_TOKEN_URL, data=payload, headers=headers) as r:
                if r.status == 200:
                    data = await r.json()
                    self._access_token = data.get("access_token")
                    expires_in = data.get("expires_in", 3600)
                    self._token_expires_at = datetime.now(timezone.utc).timestamp() + expires_in - 60
                    log.info("Autenticacion con Reddit API exitosa")
                    return True
                else:
                    err_text = await r.text()
                    log.error(f"Error autenticando con Reddit ({r.status}): {err_text}")
                    return False
        except Exception as e:
            log.error(f"Excepcion en autenticacion de Reddit: {e}")
            return False

    async def _get_auth_headers(self) -> dict:
        now = datetime.now(timezone.utc).timestamp()
        if not self._access_token or now >= self._token_expires_at:
            await self.authenticate()

        return {
            "Authorization": f"Bearer {self._access_token}",
            "User-Agent": self.user_agent
        }

    async def get_unread_messages(self) -> list:
        """Obtiene mensajes privados no leidos del inbox"""
        session = await self.get_session()
        headers = await self._get_auth_headers()
        url = f"{OAUTH_API_BASE}/message/unread?mark=false"

        try:
            async with session.get(url, headers=headers) as r:
                if r.status == 200:
                    data = await r.json()
                    return data.get("data", {}).get("children", [])
                return []
        except Exception as e:
            log.error(f"Error obteniendo mensajes de Reddit: {e}")
            return []

    async def mark_as_read(self, message_ids: list[str]) -> bool:
        """Marca una lista de mensajes o comentarios como leidos"""
        if not message_ids:
            return True
        session = await self.get_session()
        headers = await self._get_auth_headers()
        url = f"{OAUTH_API_BASE}/api/read_message"
        data = {"id": ",".join(message_ids)}

        try:
            async with session.post(url, data=data, headers=headers) as r:
                return r.status == 200
        except Exception as e:
            log.error(f"Error marcando mensajes como leidos: {e}")
            return False

    async def send_message(self, recipient: str, subject: str, text: str) -> bool:
        """Envia un mensaje privado a un usuario de Reddit"""
        session = await self.get_session()
        headers = await self._get_auth_headers()
        url = f"{OAUTH_API_BASE}/api/compose"

        data = {
            "to": recipient.replace("u/", "").replace("/u/", ""),
            "subject": subject,
            "text": text,
            "api_type": "json"
        }

        try:
            async with session.post(url, data=data, headers=headers) as r:
                return r.status == 200
        except Exception as e:
            log.error(f"Error enviando mensaje privado a {recipient}: {e}")
            return False

    async def reply_to_thing(self, thing_id: str, text: str) -> dict:
        """Responde a un comentario o post de Reddit"""
        session = await self.get_session()
        headers = await self._get_auth_headers()
        url = f"{OAUTH_API_BASE}/api/comment"

        # Asegurar prefijo t1_ para comentarios o t3_ para posts
        parent = thing_id if thing_id.startswith("t") else f"t1_{thing_id}"
        data = {
            "thing_id": parent,
            "text": text,
            "api_type": "json"
        }

        try:
            async with session.post(url, data=data, headers=headers) as r:
                if r.status == 200:
                    return await r.json()
                return {"error": await r.text()}
        except Exception as e:
            log.error(f"Error respondiendo a thing {thing_id}: {e}")
            return {"error": str(e)}

    async def get_subreddit_comments(self, subreddit: str = "all", limit: int = 25) -> list:
        """Obtiene los comentarios mas recientes de un subreddit o de r/all"""
        session = await self.get_session()
        headers = await self._get_auth_headers()
        url = f"{OAUTH_API_BASE}/r/{subreddit}/comments?limit={limit}"

        try:
            async with session.get(url, headers=headers) as r:
                if r.status == 200:
                    data = await r.json()
                    return data.get("data", {}).get("children", [])
                return []
        except Exception as e:
            log.error(f"Error obteniendo comentarios de r/{subreddit}: {e}")
            return []
