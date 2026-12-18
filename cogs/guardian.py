# cogs/guardian.py - Moderación/seguridad:
#   * Anti-raid  -> detecta oleadas de entradas y activa un lockdown temporal.
#   * Scam guard -> lista compartida de dominios/usuarios scam que borra sus
#                   mensajes en TODOS los servidores (alimentada por /report_scam).
#   * Impersonation -> alerta si un usuario tiene nombre/avatar casi idéntico al
#                      de un admin del servidor.
#
# Todo el estado de configuración vive en la colección `guardian_config`, la
# lista compartida en `scam_blacklist` y los lockdowns activos en
# `guardian_lockdowns`. La lista de scams se cachea en memoria (refresco cada
# 60s) para no golpear Mongo en cada mensaje.
import asyncio
import io
from PIL import Image, ImageStat
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands, tasks

logger = logging.getLogger("guardian")

URL_RE = re.compile(r"https?://[^\s<>\"']+|(?:www\.)[^\s<>\"']+|[a-z0-9-]+(?:\.[a-z0-9-]+)+")
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)

LOCK_PERMISSIONS = ("send_messages", "send_messages_in_threads", "create_public_threads", "create_private_threads")

DEFAULT_ANTIRAID = {
    "enabled": True,
    "threshold": 8,          # nº de joins
    "window_seconds": 15,    # en esta ventana
    "lockdown_seconds": 600, # duración del lockdown automático
    "alert_channel_id": None,
    "quarantine_role_id": None,
}
DEFAULT_IMPERSONATION = {"enabled": True, "threshold": 0.85, "alert_channel_id": None}
DEFAULT_SCAMGUARD = {"enabled": True}


def _normalize(text: str) -> str:
    """Normaliza un nombre para comparar: sin acentos, invisible chars, emojis,
    separadores ni mayúsculas. 'Dtem_pest |' -> 'dtempest'."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.translate(INVISIBLE).lower()
    return re.sub(r"[^a-z0-9]+", "", text)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return 1.0 - _levenshtein(a, b) / max(len(a), len(b))


def extract_domains(text: str):
    out = set()
    for raw in URL_RE.findall(text or ""):
        candidate = raw if "://" in raw else "http://" + raw
        try:
            host = (urlparse(candidate).hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        except (ValueError, UnicodeError):
            continue
        if host.startswith("www."):
            host = host[4:]
        if host and "." in host and not host.replace(".", "").isdigit():
            out.add(host)
    return out


def inspect_link(raw, blocked):
    """Never fetch user links or retain parameters, credentials or paths."""
    import ipaddress
    clean = raw.strip().lower().translate(INVISIBLE)
    parsed = urlparse(clean if "://" in clean else "https://" + clean)
    host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii")
    if parsed.scheme not in ("http", "https") or not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host:
        raise ValueError("URL")
    findings = []
    if any(host == d or host.endswith("." + d) for d in blocked):
        findings.append("Dominio bloqueado")
    if parsed.username is not None:
        findings.append("Identidad antes de @ que puede ocultar el destino")
    if "xn--" in host:
        findings.append("Dominio internacionalizado, comprueba caracteres parecidos")
    if raw.translate(INVISIBLE) != raw:
        findings.append("Caracteres invisibles")
    if host in {"bit.ly", "t.co", "tinyurl.com", "is.gd", "cutt.ly"}:
        findings.append("Acortador con destino oculto")
    try:
        ipaddress.ip_address(host)
        findings.append("IP directa")
    except ValueError:
        pass
    if any(brand in host and host != brand and not host.endswith("." + brand)
           for brand in ("discord.com", "discord.gg", "atomichub.io", "metamask.io")):
        findings.append("Nombre de un sitio conocido dentro de otro dominio")
    return host, findings


def risk(ar, events, locked, now):
    recent = [young for at, young in events if 0 <= now-at <= ar["window_seconds"]]
    count, young = len(recent), sum(recent)
    rate = min(70, round(70 * count / max(1, ar["threshold"])))
    age = min(30, young * 10)
    score = 100 if locked else min(100, rate + age)
    label = "alto" if score >= 70 else "medio" if score >= 35 else "bajo"
    return (f"Riesgo {label} · {score}/100",
            f"Entradas en {ar['window_seconds']} s · {count}/{ar['threshold']} (+{rate})\n"
            f"Cuentas menores de 24 h · {young} (+{age})\n"
            + ("Bloqueo activo o en recuperación · 100" if locked else "Sin bloqueo · +0"))


def avatar_fingerprint(data):
    """64-bit difference hash; ignore flat images to reduce false matches."""
    with Image.open(io.BytesIO(data)) as source:
        gray = source.convert("L").resize((9, 8))
        if ImageStat.Stat(gray).stddev[0] < 8:
            return None
        pixels = list(gray.getdata())
    result = 0
    for y in range(8):
        for x in range(8):
            result = (result << 1) | (pixels[y * 9 + x] > pixels[y * 9 + x + 1])
    return result


class Guardian(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._recent_joins = {}          # guild_id -> [(ts, member_id), ...]
        self._admin_cache = {}           # guild_id -> (ts, [(id, [names], avatar_key)])
        self._config_cache = {}          # guild_id -> (ts, cfg)
        self._blacklist_domains = set()
        self._blacklist_users = set()
        self._guild_locks = {}
        self._avatar_hashes = {}
        self._imp_alerts = {}
        self.refresh_blacklist.start()
        self.check_lockdowns.start()

    def cog_unload(self):
        self.refresh_blacklist.cancel()
        self.check_lockdowns.cancel()

    async def cog_check(self, ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        if not ctx.author.guild_permissions.administrator:
            raise commands.MissingPermissions(["administrator"])
        return True

    def _is_owner(self, user_id):
        return str(user_id) == str(getattr(self.bot, "admin_id", ""))

    # ------------------------------------------------------------------ DB
    @property
    def config_coll(self):
        return self.bot.db["guardian_config"]

    @property
    def blacklist_coll(self):
        return self.bot.db["scam_blacklist"]

    @property
    def lockdown_coll(self):
        return self.bot.db["guardian_lockdowns"]

    def _get_config(self, guild_id):
        doc = self.config_coll.find_one({"_id": str(guild_id)}) or {}
        return {
            "antiraid": {**DEFAULT_ANTIRAID, **(doc.get("antiraid") or {})},
            "impersonation": {**DEFAULT_IMPERSONATION, **(doc.get("impersonation") or {})},
            "scamguard": {**DEFAULT_SCAMGUARD, **(doc.get("scamguard") or {})},
        }

    def _save(self, guild_id, section, values):
        self.config_coll.update_one(
            {"_id": str(guild_id)}, {"$set": {section: values}}, upsert=True
        )
        self._config_cache.pop(guild_id, None)

    async def _get_config_async(self, guild_id):
        now = time.time()
        cached = self._config_cache.get(guild_id)
        if cached and now - cached[0] < 60:
            return cached[1]
        loop = asyncio.get_event_loop()
        cfg = await loop.run_in_executor(None, lambda: self._get_config(guild_id))
        self._config_cache[guild_id] = (now, cfg)
        return cfg

    @tasks.loop(seconds=60)
    async def refresh_blacklist(self):
        loop = asyncio.get_event_loop()
        try:
            docs = await loop.run_in_executor(
                None, lambda: list(self.blacklist_coll.find({}, {"kind": 1, "value": 1}))
            )
        except Exception as e:
            logger.error(f"scam_blacklist refresh failed: {e}")
            return
        synced_domains = set()
        # Retry approved reports after a restart or a temporary publication error.
        try:
            pending = await asyncio.to_thread(lambda: list(self.bot.db["scam_reports"].find(
                {"status": "approved", "blocked_domains": {"$exists": True}, "blacklist_synced": {"$ne": True}}).limit(100)))
            for report in pending:
                await self.publish_scam_report(report)
                synced_domains.update(report.get("blocked_domains", []))
                await asyncio.to_thread(self.bot.db["scam_reports"].update_one,
                    {"report_id": report["report_id"]}, {"$set": {"blacklist_synced": True}})
        except Exception:
            logger.exception("Could not sync approved scam reports; will retry")
        domains, users = synced_domains, set()
        for d in docs:
            if d.get("kind") == "domain" and d.get("value"):
                domains.add(str(d["value"]).lower())
            elif d.get("kind") == "user" and d.get("value"):
                users.add(str(d["value"]))
        self._blacklist_domains = domains
        self._blacklist_users = users

    @refresh_blacklist.before_loop
    async def _before_refresh(self):
        await self.bot.wait_until_ready()

    async def add_blacklist_entry(self, kind, value, source="manual"):
        loop = asyncio.get_event_loop()
        value = str(value).lower() if kind == "domain" else str(value)
        doc = {
            "_id": f"{kind}:{value}",
            "kind": kind,
            "value": value,
            "source": source,
            "added_at": datetime.now(timezone.utc).isoformat(),
        }
        await loop.run_in_executor(
            None,
            lambda: self.blacklist_coll.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True),
        )
        if kind == "domain":
            self._blacklist_domains.add(value)
        else:
            self._blacklist_users.add(value)

    async def publish_scam_report(self, report: dict):
        """Only explicitly reviewed domains are shared; evidence may link to innocent sites."""
        for domain in report.get("blocked_domains", []):
            await self.add_blacklist_entry("domain", domain, source=f"report#{report.get('report_id')}")

    # ------------------------------------------------------------- Anti-raid
    @commands.Cog.listener()
    async def on_member_join(self, member):
        if member.guild is None:
            return
        cfg = await self._get_config_async(member.guild.id)

        if not hasattr(self, "_risk_events"):
            self._risk_events = {}
        events = self._risk_events
        stamp = time.time()
        born = getattr(member, "created_at", None)
        events[member.guild.id] = [(t, y) for t, y in events.get(member.guild.id, [])
                                   if stamp-t <= cfg["antiraid"]["window_seconds"]]
        events[member.guild.id].append((stamp, bool(born and stamp-born.timestamp() < 86400)))
        if not cfg["antiraid"]["enabled"]:
            if cfg["impersonation"]["enabled"]:
                await self._check_impersonation(member, cfg)
            return
        ar = cfg["antiraid"]
        now = time.time()
        joins = [j for j in self._recent_joins.get(member.guild.id, []) if now - j[0] <= ar["window_seconds"]]
        joins.append((now, member.id))
        self._recent_joins[member.guild.id] = joins

        if len(joins) >= ar["threshold"]:
            recently = [mid for _, mid in joins]
            self._recent_joins[member.guild.id] = []
            await self._activate_lockdown(
                member.guild, f"{len(joins)} entradas en {ar['window_seconds']}s", ar, recently
            )

        if cfg["impersonation"]["enabled"]:
            try:
                await self._check_impersonation(member, cfg)
            except Exception as e:
                logger.error(f"Impersonation check failed: {e}")

    async def _activate_lockdown(self, guild, reason, ar, member_ids):
        locks = self.__dict__.setdefault("_guild_locks", {})
        async with locks.setdefault(guild.id, asyncio.Lock()):
            return await self._activate_lockdown_locked(guild, reason, ar, member_ids)

    async def _activate_lockdown_locked(self, guild, reason, ar, member_ids):
        loop = asyncio.get_event_loop()
        existing = await loop.run_in_executor(None, lambda: self.lockdown_coll.find_one({"_id": str(guild.id)}))
        if existing:
            return False  # preserve original state until recovery succeeds

        prev_level = int(guild.verification_level.value)
        until = time.time() + ar["lockdown_seconds"]
        # Persist BEFORE changing Discord so a restart can recover the original level.
        await loop.run_in_executor(None, lambda: self.lockdown_coll.update_one(
            {"_id": str(guild.id)},
            {"$set": {"until": until, "prev_level": prev_level, "reason": reason}}, upsert=True))
        try:
            await guild.edit(verification_level=discord.VerificationLevel.highest,
                             reason=f"Anti-raid: {reason}")
        except discord.HTTPException as e:
            logger.warning(f"Anti-raid: no pude subir verification_level en {guild.id}: {e}")

        # Snapshot each overwrite before editing it. Recovery also works after restart.
        failures = 0
        for channel in guild.text_channels:
            targets = {guild.default_role}
            targets.update(target for target, overwrite in channel.overwrites.items()
                           if isinstance(target, discord.Role) and not target.permissions.administrator
                           and any(getattr(overwrite, key) is True for key in LOCK_PERMISSIONS))
            for target in targets:
                overwrite = channel.overwrites_for(target)
                previous = {key: getattr(overwrite, key) for key in LOCK_PERMISSIONS}
                if all(value is False for value in previous.values()):
                    continue
                snapshot = {"channel_id": channel.id, "role_id": target.id, "previous": previous}
                await loop.run_in_executor(None, lambda snapshot=snapshot: self.lockdown_coll.update_one(
                    {"_id": str(guild.id)}, {"$push": {"overwrites": snapshot}}))
                for key in LOCK_PERMISSIONS:
                    setattr(overwrite, key, False)
                try:
                    await channel.set_permissions(target, overwrite=overwrite, reason="Anti-raid lockdown")
                except discord.HTTPException:
                    failures += 1
                    logger.warning("Cannot lock channel %s for role %s", channel.id, target.id)

        qid = ar.get("quarantine_role_id")
        if qid:
            role = guild.get_role(int(qid))
            if role:
                for mid in member_ids:
                    target = guild.get_member(mid)
                    if target and target.id != guild.owner_id and role not in target.roles:
                        try:
                            await loop.run_in_executor(None, lambda mid=mid: self.lockdown_coll.update_one(
                                {"_id": str(guild.id)}, {"$addToSet": {"quarantined": mid}, "$set": {"quarantine_role_id": str(qid)}}))
                            await target.add_roles(role, reason="Anti-raid quarantine")
                        except discord.HTTPException:
                            pass

        await self._alert(guild, ar.get("alert_channel_id"),
                          title="🚨 Anti-raid: lockdown activado",
                          description=f"{reason}.\nLockdown temporal por {ar['lockdown_seconds']}s. Cambios de canal fallidos: {failures}. Los administradores y permisos individuales explícitos pueden seguir escribiendo.",
                          color=discord.Color.red())

    @tasks.loop(seconds=60)
    async def check_lockdowns(self):
        loop = asyncio.get_event_loop()
        now = time.time()
        try:
            docs = await loop.run_in_executor(None, lambda: list(self.lockdown_coll.find({})))
        except Exception:
            logger.exception("Cannot load lockdowns; retrying on next tick")
            return
        for doc in docs:
            if doc.get("until", 0) > now:
                continue
            guild = self.bot.get_guild(int(doc["_id"]))
            if guild is None:
                continue  # Guild may be temporarily unavailable; retain recovery state.
            if guild:
                try:
                    # Respect a manual change made by administrators during the incident.
                    if guild.verification_level == discord.VerificationLevel.highest:
                        await guild.edit(verification_level=discord.VerificationLevel(doc.get("prev_level", 0)),
                                         reason="Anti-raid: fin del lockdown")
                    for snapshot in doc.get("overwrites", []):
                        channel = guild.get_channel(snapshot["channel_id"])
                        target = guild.get_role(snapshot["role_id"])
                        if channel and target:
                            overwrite = channel.overwrites_for(target)
                            for key, value in snapshot["previous"].items():
                                if getattr(overwrite, key) is False:
                                    setattr(overwrite, key, value)
                            await channel.set_permissions(target, overwrite=None if overwrite.is_empty() else overwrite,
                                                          reason="Anti-raid: fin del lockdown")
                    role = guild.get_role(int(doc["quarantine_role_id"])) if doc.get("quarantine_role_id") else None
                    for member_id in doc.get("quarantined", []):
                        member = guild.get_member(int(member_id))
                        if member and role and role in member.roles:
                            await member.remove_roles(role, reason="Anti-raid: fin de cuarentena")
                except discord.HTTPException as exc:
                    logger.warning("Lockdown restore failed for %s; will retry: %s", guild.id, exc)
                    continue
                cfg = await self._get_config_async(guild.id)
                await self._alert(guild, cfg["antiraid"].get("alert_channel_id"),
                                  title="✅ Anti-raid: lockdown finalizado",
                                  description="El servidor vuelve a la normalidad.",
                                  color=discord.Color.green())
            await loop.run_in_executor(None, lambda gid=doc["_id"]: self.lockdown_coll.delete_one({"_id": gid}))

    @check_lockdowns.before_loop
    async def _before_lockdowns(self):
        await self.bot.wait_until_ready()

    # --------------------------------------------------------- Impersonation
    async def _admin_profiles(self, guild):
        now = time.time()
        cached = self._admin_cache.get(guild.id)
        if cached and now - cached[0] < 300:
            return cached[1]
        profiles = []
        owner_id = guild.owner_id
        for m in guild.members:
            if m.bot:
                continue
            if m.id == owner_id or m.guild_permissions.administrator:
                names = [n for n in (_normalize(m.display_name), _normalize(m.name),
                                     _normalize(getattr(m, "global_name", "") or "")) if len(n) >= 4]
                avatar_key = m.display_avatar.key if m.display_avatar else None
                profiles.append((m.id, names, avatar_key))
        self._admin_cache[guild.id] = (now, profiles)
        return profiles

    async def _check_impersonation(self, member, cfg):
        if not hasattr(member, "guild_permissions") or member.bot or member.guild_permissions.administrator:
            return
        imp = cfg["impersonation"]
        admins = await self._admin_profiles(member.guild)
        target_names = [n for n in (_normalize(member.display_name), _normalize(member.name),
                                   _normalize(getattr(member, "global_name", "") or "")) if n]
        target_avatar = member.display_avatar.key if member.display_avatar else None

        for aid, names, avatar_key in admins:
            if member.id == aid:
                continue
            matched = None
            if avatar_key and target_avatar and not str(target_avatar).isdigit() and avatar_key == target_avatar:
                matched = "mismo avatar que un admin"
            if not matched:
                for a in names:
                    for t in target_names:
                        if a == t:
                            matched = f"nombre idéntico a un admin (`{a}`)"
                            break
                        if min(len(a), len(t)) >= 4 and (a in t or t in a):
                            matched = f"nombre muy parecido a un admin (`{a}`)"
                            break
                        if _similarity(a, t) >= imp["threshold"]:
                            matched = f"nombre muy parecido a un admin (`{a}`)"
                            break
                    if matched:
                        break
            if not matched:
                admin = member.guild.get_member(aid) if hasattr(member.guild, "get_member") else None
                if admin and getattr(member, "avatar", None) and getattr(admin, "avatar", None):
                    left = await self._avatar_hash(member.display_avatar)
                    right = await self._avatar_hash(admin.display_avatar)
                    if left is not None and right is not None and (left ^ right).bit_count() <= 5:
                        matched = "avatar visualmente parecido al de un admin"
            if matched:
                alerts = self.__dict__.setdefault("_imp_alerts", {})
                key = (member.guild.id, member.id, aid)
                if time.monotonic() - alerts.get(key, -1000) < 300:
                    return
                if len(alerts) > 5000:
                    alerts.clear()
                alerts[key] = time.monotonic()
                await self._alert(member.guild, imp.get("alert_channel_id"),
                                  title="👤 Posible suplantación",
                                  description=f"{member.mention} (`{member.id}`): {matched}. Admin: <@{aid}>. Revisar manualmente; no se ha sancionado al usuario.",
                                  color=discord.Color.orange())
                return

    async def _avatar_hash(self, asset):
        cache = self.__dict__.setdefault("_avatar_hashes", {})
        key = asset.key
        if key in cache:
            return cache[key]
        try:
            data = await asyncio.wait_for(asset.with_size(64).with_format("png").read(), timeout=5)
            value = await asyncio.to_thread(avatar_fingerprint, data)
        except (discord.HTTPException, asyncio.TimeoutError, OSError, ValueError):
            value = None
        if len(cache) >= 1000:
            cache.clear()
        cache[key] = value
        return value

    @commands.Cog.listener()
    async def on_user_update(self, before, after):
        if (before.name, before.global_name, before.avatar) == (after.name, after.global_name, after.avatar):
            return
        for guild in self.bot.guilds:
            member = guild.get_member(after.id)
            if member:
                self._admin_cache.pop(guild.id, None)
                cfg = await self._get_config_async(guild.id)
                if cfg["impersonation"]["enabled"]:
                    await self._check_impersonation(member, cfg)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        if after.bot or after.guild is None:
            return
        if before.display_name == after.display_name and before.display_avatar == after.display_avatar and before.guild_permissions == after.guild_permissions:
            return
        cfg = await self._get_config_async(after.guild.id)
        if cfg["impersonation"]["enabled"]:
            self._admin_cache.pop(after.guild.id, None)
            try:
                await self._check_impersonation(after, cfg)
            except Exception as e:
                logger.error(f"Impersonation re-check failed: {e}")

    # ------------------------------------------------------------ Scam guard
    @commands.Cog.listener()
    async def on_message(self, message):
        if message.guild is None or message.author.bot:
            return
        content = message.content.lower()
        if not self._blacklist_domains and not self._blacklist_users and "http" not in content:
            return
        hit = None
        if str(message.author.id) in self._blacklist_users:
            hit = f"usuario en la lista de scams (`{message.author.id}`)"
        elif self._blacklist_domains:
            hosts = extract_domains(content.translate(INVISIBLE))
            for domain in self._blacklist_domains:
                if domain in hosts or any(h == domain or h.endswith("." + domain) for h in hosts):
                    hit = f"dominio scam `{domain}`"
                    break
        if not hit:
            for url in re.findall(r"https?://[^\s<>]+", content)[:8]:
                try:
                    host, findings = inspect_link(url, self._blacklist_domains)
                except (ValueError, UnicodeError):
                    continue
                if not findings:
                    continue
                cfg = await self._get_config_async(message.guild.id)
                target = cfg["antiraid"].get("alert_channel_id") or cfg["impersonation"].get("alert_channel_id")
                if not target or not message.guild.get_channel(int(target)):
                    return
                alerts = self.__dict__.setdefault("_link_alerts", {})
                if cfg["scamguard"]["enabled"] and time.time()-alerts.get(message.guild.id, 0) > 30:
                    alerts[message.guild.id] = time.time()
                    await self._alert(message.guild, target,
                        title="Enlace para revisar", description=f"{message.channel.mention} · {message.author.mention} · {host} · " + ", ".join(findings),
                        color=discord.Color.orange())
                break
            return

        cfg = await self._get_config_async(message.guild.id)
        if not cfg["scamguard"]["enabled"]:
            return

        try:
            await message.delete()
        except discord.HTTPException:
            return
        await self._alert(message.guild, cfg["antiraid"].get("alert_channel_id") or cfg["impersonation"].get("alert_channel_id"),
                          title="🚫 Link scam eliminado",
                          description=f"Borrado un mensaje de {message.author.mention} en {message.channel.mention} ({hit}).",
                          color=discord.Color.red())

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if before.content != after.content:
            await self.on_message(after)

    # --------------------------------------------------------------- helpers
    async def _alert(self, guild, channel_id, title, description, color):
        channel = None
        if channel_id:
            channel = guild.get_channel(int(channel_id))
        if channel is None:
            channel = guild.system_channel
        if channel is None:
            return
        try:
            await channel.send(embed=discord.Embed(title=title, description=description, color=color,
                                                   timestamp=datetime.now(timezone.utc)), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    # ------------------------------------------------------------- commands
    @commands.hybrid_group(name="antiraid", description="🛡️ Anti-raid (oleadas de entradas + lockdown)",
                           fallback="status")
    async def antiraid(self, ctx):
        await self.antiraid_status(ctx)

    async def antiraid_status(self, ctx):
        await ctx.defer(ephemeral=True)
        cfg = await asyncio.get_event_loop().run_in_executor(None, lambda: self._get_config(ctx.guild.id))
        ar = cfg["antiraid"]
        embed = discord.Embed(title="🛡️ Anti-raid")
        embed.add_field(name="Estado", value="ON" if ar["enabled"] else "OFF", inline=True)
        locked = await asyncio.to_thread(self.lockdown_coll.find_one, {"_id": str(ctx.guild.id)})
        label, reasons = risk(ar, getattr(self, "_risk_events", {}).get(ctx.guild.id, []), locked, time.time())
        embed.color = discord.Color.red() if "alto" in label else discord.Color.orange() if "medio" in label else discord.Color.green()
        embed.add_field(name=label, value=reasons, inline=False)
        embed.set_footer(text="Instantánea de entradas observadas desde el arranque · La puntuación es orientativa")
        embed.add_field(name="Umbral", value=f"{ar['threshold']} joins / {ar['window_seconds']}s", inline=True)
        embed.add_field(name="Lockdown", value=f"{ar['lockdown_seconds']}s", inline=True)
        embed.add_field(name="Canal de avisos", value=f"<#{ar['alert_channel_id']}>" if ar["alert_channel_id"] else "—", inline=True)
        embed.add_field(name="Rol cuarentena", value=f"<@&{ar['quarantine_role_id']}>" if ar["quarantine_role_id"] else "—", inline=True)
        await ctx.send(embed=embed, ephemeral=True)

    @antiraid.command(name="wizard", description="Choose a protection profile, preview it and validate permissions")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_wizard(self, ctx, alerts: discord.TextChannel, quarantine: discord.Role):
        from tools.antiraid_setup import PROFILES, validation_issues
        from tools.nft_actions import confirm, interaction_context
        selector = discord.ui.Select(placeholder="Choose your community profile", options=[
            discord.SelectOption(label="Small community", value="small", description="5 joins in 20s · 5-minute lockdown"),
            discord.SelectOption(label="Growing community", value="growing", description="10 joins in 15s · 10-minute lockdown"),
            discord.SelectOption(label="Busy community", value="busy", description="25 joins in 10s · 10-minute lockdown"),
        ])
        view = discord.ui.View(timeout=300)
        async def choose(interaction):
            if interaction.user.id != ctx.author.id or not interaction.user.guild_permissions.administrator:
                await interaction.response.send_message("Only the administrator who opened this assistant can use it.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            current = (await self._get_config_async(ctx.guild.id))["antiraid"]
            proposal = {**current, **PROFILES[selector.values[0]], "enabled": True,
                        "alert_channel_id": str(alerts.id), "quarantine_role_id": str(quarantine.id)}
            problems = validation_issues(ctx.guild, proposal)
            if problems:
                await interaction.followup.send("Fix these before activating:\n• " + "\n• ".join(problems), ephemeral=True)
                return
            card = discord.Embed(title="Review anti-raid configuration", description=
                f"Trigger: **{proposal['threshold']} joins in {proposal['window_seconds']} seconds**.\n"
                f"Lockdown: {proposal['lockdown_seconds']} seconds.\n"
                f"Alerts: {alerts.mention} · Quarantine: {quarantine.mention}\n\n"
                "At the threshold, DCORE raises verification, restricts messaging and attempts to quarantine the detected entrants. "
                "Use /antiraid simulate to inspect other arrival patterns.")
            adapter = interaction_context(interaction)
            if not await confirm(adapter, card):
                return
            problems = validation_issues(ctx.guild, proposal)
            member = ctx.guild.get_member(ctx.author.id)
            if problems or not member or not member.guild_permissions.administrator:
                await adapter.send("Permissions or roles changed. Reopen the assistant before activating.", ephemeral=True)
                return
            from tools.server_audit import begin_change, end_change
            try:
                change = await asyncio.to_thread(begin_change, self.bot.db, "security", ctx.guild.id)
            except ValueError as exc:
                await adapter.send(str(exc), ephemeral=True)
                return
            try:
                await asyncio.to_thread(self._save, ctx.guild.id, "antiraid", proposal)
            finally:
                await asyncio.to_thread(end_change, self.bot.db, change, member.id, member.display_name,
                                        "antiraid wizard", "discord")
            await adapter.send("Anti-raid profile saved and activated.", ephemeral=True)
        selector.callback = choose
        view.add_item(selector)
        await ctx.send("Choose a starting profile. You will review its settings before activation.", view=view, ephemeral=True)

    @antiraid.command(name="simulate", description="Preview how a join pattern would affect the current anti-raid settings")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_simulate(self, ctx, joins: int = 10, seconds: int = 15):
        from tools.antiraid_setup import simulated_peak, validation_issues
        if not 1 <= joins <= 10000 or not 1 <= seconds <= 86400:
            await ctx.send("Use 1–10,000 joins over 1–86,400 seconds.", ephemeral=True)
            return
        config = (await self._get_config_async(ctx.guild.id))["antiraid"]
        peak = simulated_peak(joins, seconds, config["window_seconds"])
        triggered = peak >= config["threshold"]
        issues = validation_issues(ctx.guild, config)
        embed = discord.Embed(title="Anti-raid simulation", description=
            f"Model: {joins} evenly spaced joins over {seconds} seconds.\n"
            f"Peak in a {config['window_seconds']}s window: **{peak}**. Threshold: **{config['threshold']}**.\n"
            + (f"The threshold would be reached. Configured lockdown: {config['lockdown_seconds']}s."
               if triggered else "The threshold would not be reached."))
        embed.add_field(name="Current protection", value="Enabled" if config["enabled"] else "Disabled")
        embed.add_field(name="Readiness", value=("\n".join(issues)[:1000] if issues else "Required permissions and roles are ready."))
        embed.set_footer(text="Simulation preview only")
        await ctx.send(embed=embed, ephemeral=True)

    @antiraid.command(name="enable", description="Activar/desactivar anti-raid")
    @app_commands.describe(on="true = activar, false = desactivar")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_enable(self, ctx, on: bool):
        cfg = await self._get_config_async(ctx.guild.id)
        if on:
            from tools.antiraid_setup import validation_issues
            issues = validation_issues(ctx.guild, cfg["antiraid"])
            if issues:
                await ctx.send("Fix these before enabling anti-raid:\n• " + "\n• ".join(issues), ephemeral=True)
                return
        cfg["antiraid"]["enabled"] = on
        await asyncio.to_thread(self._save, ctx.guild.id, "antiraid", cfg["antiraid"])
        await ctx.send(f"Anti-raid **{'activado' if on else 'desactivado'}**.", ephemeral=True)

    @antiraid.command(name="setup", description="Configura umbral/ventana/duración")
    @app_commands.describe(threshold="Nº de joins", window="Ventana en segundos", duration="Duración del lockdown en segundos")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_setup(self, ctx, threshold: int, window: int, duration: int):
        cfg = await self._get_config_async(ctx.guild.id)
        if not (2 <= threshold <= 1000 and 3 <= window <= 300 and 30 <= duration <= 86400):
            await ctx.send("Usa 2–1000 entradas, ventana de 3–300s y duración de 30–86400s.", ephemeral=True)
            return
        cfg["antiraid"].update({"threshold": threshold, "window_seconds": window, "lockdown_seconds": duration})
        await asyncio.to_thread(self._save, ctx.guild.id, "antiraid", cfg["antiraid"])
        await ctx.send(f"Anti-raid: {threshold} joins / {window}s, lockdown {duration}s.", ephemeral=True)

    @antiraid.command(name="channel", description="Canal de avisos anti-raid")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_channel(self, ctx, channel: discord.TextChannel):
        cfg = await self._get_config_async(ctx.guild.id); cfg["antiraid"]["alert_channel_id"] = str(channel.id)
        await asyncio.to_thread(self._save, ctx.guild.id, "antiraid", cfg["antiraid"])
        await ctx.send(f"Avisos anti-raid en {channel.mention}.", ephemeral=True)

    @antiraid.command(name="quarantine", description="Rol de cuarentena para los raiders")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_quarantine(self, ctx, role: discord.Role):
        if role.is_default() or role.managed or role.permissions.administrator or role >= ctx.guild.me.top_role:
            await ctx.send("Elige un rol de cuarentena sin Administrator y por debajo del bot.", ephemeral=True)
            return
        cfg = await self._get_config_async(ctx.guild.id); cfg["antiraid"]["quarantine_role_id"] = str(role.id)
        await asyncio.to_thread(self._save, ctx.guild.id, "antiraid", cfg["antiraid"])
        await ctx.send(f"Rol de cuarentena: {role.mention}.", ephemeral=True)

    @antiraid.command(name="lockdown", description="Activa el lockdown manualmente")
    @app_commands.describe(minutes="Duración en minutos", reason="Motivo")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_lockdown(self, ctx, minutes: int = 10, *, reason: str = "manual"):
        cfg = await self._get_config_async(ctx.guild.id)
        if not 1 <= minutes <= 1440:
            await ctx.send("Duración permitida: 1–1440 minutos.", ephemeral=True)
            ctx.audit_skipped = True
            return
        await ctx.defer(ephemeral=True)
        ar = dict(cfg["antiraid"]); ar["lockdown_seconds"] = minutes * 60
        await self._activate_lockdown(ctx.guild, f"lockdown manual: {reason}", ar, [])
        await ctx.send(f"🔒 Lockdown solicitado ({minutes} min). Consulta el canal de avisos y los permisos del bot.", ephemeral=True)

    @antiraid.command(name="unlock", description="Levanta el lockdown")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_unlock(self, ctx):
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(None, lambda: self.lockdown_coll.find_one({"_id": str(ctx.guild.id)}))
        if not doc:
            await ctx.send("No hay lockdown activo.", ephemeral=True)
            ctx.audit_skipped = True
            return
        await loop.run_in_executor(None, lambda: self.lockdown_coll.update_one(
            {"_id": str(ctx.guild.id)}, {"$set": {"until": 0}}))
        await self.check_lockdowns()
        remaining = await loop.run_in_executor(None, lambda: self.lockdown_coll.find_one({"_id": str(ctx.guild.id)}))
        await ctx.send("No se pudo restaurar; se reintentará automáticamente." if remaining else "🔓 Lockdown levantado.", ephemeral=True)

    @commands.hybrid_group(name="impersonation", description="👤 Detector de suplantación de admins",
                           fallback="status")
    async def impersonation(self, ctx):
        await self.impersonation_status(ctx)

    async def impersonation_status(self, ctx):
        await ctx.defer()
        imp = (await asyncio.get_event_loop().run_in_executor(None, lambda: self._get_config(ctx.guild.id)))["impersonation"]
        embed = discord.Embed(title="👤 Detector de suplantación", color=discord.Color.green())
        embed.add_field(name="Estado", value="ON" if imp["enabled"] else "OFF", inline=True)
        embed.add_field(name="Umbral", value=str(imp["threshold"]), inline=True)
        embed.add_field(name="Canal de avisos", value=f"<#{imp['alert_channel_id']}>" if imp["alert_channel_id"] else "—", inline=True)
        await ctx.send(embed=embed)

    @impersonation.command(name="enable", description="Activar/desactivar el detector")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def impersonation_enable(self, ctx, on: bool):
        cfg = await self._get_config_async(ctx.guild.id); cfg["impersonation"]["enabled"] = on
        await asyncio.to_thread(self._save, ctx.guild.id, "impersonation", cfg["impersonation"])
        await ctx.send(f"Detector de suplantación **{'activado' if on else 'desactivado'}**.", ephemeral=True)

    @impersonation.command(name="channel", description="Canal de avisos de suplantación")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def impersonation_channel(self, ctx, channel: discord.TextChannel):
        cfg = await self._get_config_async(ctx.guild.id); cfg["impersonation"]["alert_channel_id"] = str(channel.id)
        await asyncio.to_thread(self._save, ctx.guild.id, "impersonation", cfg["impersonation"])
        await ctx.send(f"Avisos de suplantación en {channel.mention}.", ephemeral=True)

    @impersonation.command(name="threshold", description="Sensibilidad (0.5 = laxa, 0.95 = estricta)")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def impersonation_threshold(self, ctx, value: float):
        value = max(0.5, min(0.99, value))
        cfg = await self._get_config_async(ctx.guild.id); cfg["impersonation"]["threshold"] = value
        await asyncio.to_thread(self._save, ctx.guild.id, "impersonation", cfg["impersonation"])
        await ctx.send(f"Umbral de similitud: {value}.", ephemeral=True)

    @commands.hybrid_group(name="scamguard", description="🚫 Lista compartida de dominios/usuarios scam",
                           fallback="status")
    async def scamguard(self, ctx):
        await self.scamguard_status(ctx)

    async def scamguard_status(self, ctx):
        await ctx.defer()
        loop = asyncio.get_event_loop()
        n_dom = await loop.run_in_executor(None, lambda: self.blacklist_coll.count_documents({"kind": "domain"}))
        n_usr = await loop.run_in_executor(None, lambda: self.blacklist_coll.count_documents({"kind": "user"}))
        cfg = await loop.run_in_executor(None, lambda: self._get_config(ctx.guild.id))
        embed = discord.Embed(title="🚫 Scam Guard (lista compartida)", color=discord.Color.green())
        embed.add_field(name="Estado", value="ON" if cfg["scamguard"]["enabled"] else "OFF", inline=True)
        embed.add_field(name="Dominios", value=str(n_dom), inline=True)
        embed.add_field(name="Usuarios", value=str(n_usr), inline=True)
        embed.set_footer(text="Se alimenta de /report_scam aprobados + add manual")
        await ctx.send(embed=embed)

    @scamguard.command(name="check", description="Revisar un enlace sin abrirlo")
    async def scam_check(self, ctx, url: str):
        if not ctx.interaction:
            return await ctx.send("Usa /scamguard check de forma privada.")
        try:
            host, reasons = inspect_link(url, self._blacklist_domains)
        except (ValueError, UnicodeError):
            return await ctx.send("Indica un dominio o enlace HTTP válido.", ephemeral=True)
        await ctx.send(host + " · " + (" · ".join(reasons) or "Sin señales conocidas. No garantiza seguridad."), ephemeral=True, suppress_embeds=True)

    @scamguard.command(name="false_positive", description="Registrar un falso positivo o consultar el historial local")
    async def false_positive(self, ctx, url: str = None):
        if not ctx.interaction:
            return await ctx.send("Usa /scamguard false_positive de forma privada.")
        col = self.bot.db["scam_reviews"]
        key = {"guild_id": str(ctx.guild.id)}
        if url:
            try:
                host, reasons = inspect_link(url, self._blacklist_domains)
            except (ValueError, UnicodeError):
                return await ctx.send("Dominio inválido.", ephemeral=True)
            await asyncio.to_thread(col.insert_one, {**key, "host": host, "signals": reasons,
                "actor": str(ctx.author.id), "at": datetime.now(timezone.utc).isoformat()})
            return await ctx.send("Registrado para revisión. La lista de bloqueo sigue igual.", ephemeral=True)
        rows = await asyncio.to_thread(lambda: list(col.find(key).sort("at", -1).limit(10)))
        await ctx.send("\n".join(f"{r['at'][:10]} · {r['host'][:120]} · {r['actor']}" for r in rows)
                       or "Sin reportes.", ephemeral=True, suppress_embeds=True)

    @scamguard.command(name="enable", description="Activar/desactivar el borrado de enlaces scam")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def scamguard_enable(self, ctx, on: bool):
        cfg = await self._get_config_async(ctx.guild.id)
        values = {**cfg["scamguard"], "enabled": on}
        await asyncio.to_thread(self._save, ctx.guild.id, "scamguard", values)
        await ctx.send(f"Scam Guard {'activado' if on else 'desactivado'}.", ephemeral=True)

    @scamguard.command(name="add", description="Añadir dominio a la lista compartida")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def scamguard_add(self, ctx, domain: str):
        if not self._is_owner(ctx.author.id):
            await ctx.send("Solo el dueño del bot puede modificar la lista global.", ephemeral=True)
            ctx.audit_skipped = True
            return
        domains = extract_domains(domain)
        if len(domains) != 1:
            await ctx.send("❌ Dominio inválido.", ephemeral=True)
            ctx.audit_skipped = True
            return
        domain = domains.pop()
        await self.add_blacklist_entry("domain", domain, source=f"manual:{ctx.author.id}")
        await ctx.send(f"✅ `{domain}` añadido a la lista compartida.", ephemeral=True)

    @scamguard.command(name="remove", description="Quitar dominio de la lista")
    @commands.has_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def scamguard_remove(self, ctx, domain: str):
        if not self._is_owner(ctx.author.id):
            await ctx.send("Solo el dueño del bot puede modificar la lista global.", ephemeral=True)
            ctx.audit_skipped = True
            return
        domains = extract_domains(domain)
        if len(domains) != 1:
            await ctx.send("Dominio inválido.", ephemeral=True)
            ctx.audit_skipped = True
            return
        domain = domains.pop()
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.blacklist_coll.delete_one({"_id": f"domain:{domain}"}))
        self._blacklist_domains.discard(domain)
        await ctx.send(f"🗑️ `{domain}` quitado.", ephemeral=True)

    @scamguard.command(name="list", description="Ver dominios en la lista")
    async def scamguard_list(self, ctx):
        await ctx.defer()
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(
            self.blacklist_coll.find({"kind": "domain"}).limit(50)))
        if not docs:
            await ctx.send("La lista está vacía.")
            return
        await ctx.send("**Dominios scams:**\n" + "\n".join(f"• `{d['value']}`" for d in docs))


async def setup(bot):
    await bot.add_cog(Guardian(bot))
