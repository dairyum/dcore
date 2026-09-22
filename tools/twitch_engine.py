# tools/twitch_engine.py - Lightweight async Twitch IRC client
#
# Twitch chat is plain IRC (RFC1459-ish) over TLS at irc.chat.twitch.tv:6697 —
# there's no HTTP long-polling like Telegram's Bot API, no message editing,
# and no interactive buttons. This client speaks just enough IRC to read
# PRIVMSG lines (with Twitch's tag capability for user-id/display-name/mod
# status) and send messages back, while respecting Twitch's chat rate limits
# so the bot doesn't get itself globally rate-limited or banned:
#   https://dev.twitch.tv/docs/irc/#rate-limits
# A normal (non-mod, non-verified) bot account gets 20 messages / 30s per
# channel it's in; being a moderator in that channel raises it to 100 / 30s.
import asyncio
import logging
import ssl
import time
from collections import deque

log = logging.getLogger("twitch_engine")

TWITCH_IRC_HOST = "irc.chat.twitch.tv"
TWITCH_IRC_PORT = 6697
MAX_MESSAGE_LEN = 500  # Twitch truncates/rejects longer PRIVMSG bodies


class RateLimiter:
    """Simple per-channel sliding-window token bucket."""

    def __init__(self, max_messages: int = 20, window_seconds: float = 30.0):
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        self._sent: dict[str, deque] = {}

    async def acquire(self, channel: str):
        q = self._sent.setdefault(channel, deque())
        while True:
            now = time.monotonic()
            while q and now - q[0] > self.window_seconds:
                q.popleft()
            if len(q) < self.max_messages:
                q.append(now)
                return
            wait = self.window_seconds - (now - q[0]) + 0.05
            await asyncio.sleep(max(0.05, wait))


def _parse_tags(raw_tags: str) -> dict:
    tags = {}
    for pair in raw_tags.split(";"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            tags[k] = v
    return tags


def _parse_line(line: str) -> dict | None:
    """Parses a single raw IRC line into {tags, prefix, command, params, trailing}."""
    if not line:
        return None

    tags = {}
    if line.startswith("@"):
        raw_tags, _, line = line[1:].partition(" ")
        tags = _parse_tags(raw_tags)

    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")

    if " :" in line:
        head, _, trailing = line.partition(" :")
    else:
        head, trailing = line, ""

    parts = head.split()
    if not parts:
        return None
    command = parts[0]
    params = parts[1:]

    return {"tags": tags, "prefix": prefix, "command": command, "params": params, "trailing": trailing}


class TwitchEngine:
    """Minimal async Twitch chat (IRC) client: connect, join channels, read
    PRIVMSGs, send rate-limited replies. No whispers (Twitch deprecated the
    IRC whisper commands in 2023 in favor of the Helix API, which needs a
    separate OAuth user-token flow) — this bot only talks in channel chat."""

    def __init__(self, bot_username: str, oauth_token: str, rate_limit: int = 20, rate_window: float = 30.0):
        self.bot_username = bot_username.lower()
        token = oauth_token or ""
        self.oauth_token = token if token.startswith("oauth:") else f"oauth:{token}"
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.rate_limiter = RateLimiter(rate_limit, rate_window)
        self._connected = False

    async def connect(self, channels: list[str]):
        ctx = ssl.create_default_context()
        self.reader, self.writer = await asyncio.open_connection(TWITCH_IRC_HOST, TWITCH_IRC_PORT, ssl=ctx)

        await self._raw("CAP REQ :twitch.tv/tags twitch.tv/commands")
        await self._raw(f"PASS {self.oauth_token}")
        await self._raw(f"NICK {self.bot_username}")

        for channel in channels:
            await self.join_channel(channel)

        self._connected = True
        log.info(f"Connected to Twitch IRC as {self.bot_username}, joined {len(channels)} channel(s)")

    async def join_channel(self, channel: str):
        channel = channel.lower().lstrip("#")
        await self._raw(f"JOIN #{channel}")

    async def _raw(self, line: str):
        if not self.writer:
            return
        self.writer.write((line + "\r\n").encode("utf-8"))
        await self.writer.drain()

    async def send_message(self, channel: str, text: str):
        """Sends a chat message, rate-limited per channel and truncated to
        Twitch's message length cap."""
        channel = channel.lower().lstrip("#")
        text = (text or "").replace("\n", " / ").strip()
        if not text:
            return
        if len(text) > MAX_MESSAGE_LEN:
            text = text[:MAX_MESSAGE_LEN - 1] + "…"
        await self.rate_limiter.acquire(channel)
        await self._raw(f"PRIVMSG #{channel} :{text}")

    async def reply(self, channel: str, reply_to_id: str, text: str):
        """Sends a threaded reply (shows as a reply to a specific message in
        Twitch's chat UI) using the IRC @reply-parent-msg-id tag."""
        channel = channel.lower().lstrip("#")
        text = (text or "").replace("\n", " / ").strip()
        if not text:
            return
        if len(text) > MAX_MESSAGE_LEN:
            text = text[:MAX_MESSAGE_LEN - 1] + "…"
        await self.rate_limiter.acquire(channel)
        await self._raw(f"@reply-parent-msg-id={reply_to_id} PRIVMSG #{channel} :{text}")

    async def read_events(self):
        """Async generator yielding parsed PRIVMSG events:
        {"channel", "user_id", "username", "display_name", "is_mod", "is_broadcaster", "text", "msg_id"}.
        Handles PING/PONG transparently and reconnects on disconnect."""
        buffer = ""
        while True:
            try:
                if not self.reader:
                    await asyncio.sleep(1)
                    continue
                data = await self.reader.readline()
                if not data:
                    raise ConnectionError("Twitch IRC connection closed by server")
                buffer += data.decode("utf-8", errors="ignore")
                while "\r\n" in buffer:
                    raw_line, buffer = buffer.split("\r\n", 1)
                    parsed = _parse_line(raw_line)
                    if not parsed:
                        continue

                    if parsed["command"] == "PING":
                        await self._raw(f"PONG :{parsed['trailing']}")
                        continue

                    if parsed["command"] == "PRIVMSG":
                        tags = parsed["tags"]
                        channel = parsed["params"][0].lstrip("#") if parsed["params"] else ""
                        badges = tags.get("badges", "")
                        event = {
                            "channel": channel,
                            "user_id": tags.get("user-id", ""),
                            "username": parsed["prefix"].split("!")[0] if "!" in parsed["prefix"] else "",
                            "display_name": tags.get("display-name", ""),
                            "is_mod": tags.get("mod") == "1" or "moderator/" in badges,
                            "is_broadcaster": "broadcaster/" in badges,
                            "text": parsed["trailing"],
                            "msg_id": tags.get("id", ""),
                        }
                        yield event
            except (ConnectionError, asyncio.IncompleteReadError, OSError) as e:
                log.warning(f"Twitch IRC connection lost ({e}), reconnecting in 5s...")
                await self.close()
                await asyncio.sleep(5)
                raise

    async def close(self):
        self._connected = False
        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass
        self.reader = None
        self.writer = None
