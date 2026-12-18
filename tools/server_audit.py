"""Allowlisted configuration history. Runtime balances, counters and secrets are never snapshots."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from bson import ObjectId
from pymongo.errors import DuplicateKeyError


# collection, configurable fields, permission needed to restore
KINDS = {
    "nft": ("nft_guild_roles", "collection role_id min_count template_id source", "manage_roles"),
    "lp": ("alcor_guild_roles", "pool_id role_id min_usd in_range_only pair", "manage_roles"),
    "mining": ("config_mine", "token_symbol min_reward max_reward", "administrator"),
    "prefix": ("server_prefixes", "prefix", "manage_guild"),
    "tickets": ("ticket_config", "category_id support_role_id log_channel_id sla_minutes enabled", "manage_guild"),
    "security": ("guardian_config", "enabled threshold window_seconds lockdown_seconds alert_channel_id quarantine_role_id", "administrator"),
    "welcome": ("welcome_config", "enabled channel_id message image_url message_es message_en", "manage_guild"),
    "store": ("nft_stores", "name channel banner collections", "manage_guild"),
    "rolemenu": ("role_menus", "menu_number title description style roles approval", "manage_roles"),
    "rain": ("rain_schedules", "token_symbol amount_per_event winners_count window_minutes interval_minutes notify_role_id reminder_enabled reminder_minutes_before active paused", "administrator"),
}
COMMAND_KINDS = {
    "nft role": "nft", "lp_role": "lp", "mine_config": "mining", "mine_config_reset": "mining",
    "prefix": "prefix", "ticket setup": "tickets", "ticket sla": "tickets", "antiraid": "security",
    "welcome": "welcome", "nft store setup": "store", "rolemenu": "rolemenu", "rain_schedule": "rain",
}


def kind_for(command):
    if command.split(" ")[-1] in ("list", "show", "check", "status", "calendar", "simulate", "test", "preview", "preferences", "wizard", "review", "applications"):
        return None
    return next((kind for prefix, kind in COMMAND_KINDS.items()
                 if command == prefix or command.startswith(prefix + " ")), None)


def begin_change(db, kind, guild_id):
    """Serialize configuration writers across the Flask and Discord processes."""
    key, token, now = f"{guild_id}:{kind}", uuid4().hex, datetime.now(timezone.utc)
    locks = db["server_config_locks"]
    try:
        locks.update_one({"_id": key, "$or": [{"expires": {"$lt": now}}, {"owner": token}]},
                         {"$set": {"owner": token, "expires": now + timedelta(minutes=10)}}, upsert=True)
    except DuplicateKeyError:
        raise ValueError("Another administrator is changing these settings. Wait for that action to finish and refresh.") from None
    try:
        return {"kind": kind, "guild_id": str(guild_id), "token": token, "before": snapshot(db, kind, guild_id)}
    except Exception:
        locks.delete_one({"_id": key, "owner": token})
        raise


def end_change(db, change, actor_id, actor_name, action, source, reference=None):
    try:
        return record_changes(db, change["kind"], change["guild_id"], change["before"],
                              actor_id, actor_name, action, source, reference)
    finally:
        db["server_config_locks"].delete_one({"_id": f"{change['guild_id']}:{change['kind']}", "owner": change["token"]})


def query_for(kind, guild_id, key=None):
    if kind in ("security", "store"):
        return {"_id": str(guild_id)}
    query = {"guild_id": str(guild_id)}
    if key is not None and kind in ("nft", "lp", "rain", "rolemenu"):
        query["_id"] = ObjectId(key) if kind == "rolemenu" and ObjectId.is_valid(key) else key
    return query


def snapshot(db, kind, guild_id):
    collection, fields, _ = KINDS[kind]
    result = {}
    for raw in db[collection].find(query_for(kind, guild_id)):
        row = raw.get("antiraid") or {} if kind == "security" else raw
        key = str(raw["_id"]) if kind in ("nft", "lp", "rain", "rolemenu") else str(guild_id)
        result[key] = {name: deepcopy(row.get(name)) for name in fields.split()}
    return result


def record_changes(db, kind, guild_id, before, actor_id, actor_name, action, source, reference=None):
    after = snapshot(db, kind, guild_id)
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        # Creating/cancelling a funded schedule or deleting a posted menu has
        # external effects. Only reversible settings receive a restore button.
        restorable = not (kind == "rain" and (old is None or new is None
                           or old.get("active") != new.get("active")))
        restorable &= not (kind == "rolemenu" and (old is None or new is None))
        restorable &= not (kind == "security" and old is None)
        restorable &= not (kind == "tickets" and old is None)
        row = {"_id": uuid4().hex, "guild_id": str(guild_id), "kind": kind, "key": key,
               "before": old, "after": new, "actor_id": str(actor_id), "actor_name": str(actor_name)[:100],
               "action": action, "source": source, "created": datetime.now(timezone.utc).isoformat(),
               "restorable": bool(restorable), "reference": reference}
        db["server_config_history"].insert_one(row)
    return after


def restore_preview(db, guild_id, history_id):
    row = db["server_config_history"].find_one({"_id": history_id, "guild_id": str(guild_id)})
    if not row or row.get("kind") not in KINDS or not row.get("restorable"):
        raise ValueError("This change cannot be restored. Published messages and completed operations are not undone.")
    current = snapshot(db, row["kind"], guild_id).get(row["key"])
    if row["kind"] == "rolemenu":
        # Older records predate approval settings; treat an absent approval as disabled.
        for values in (row["before"], row["after"]):
            if values is not None:
                values.setdefault("approval", None)
    if current != row["after"]:
        raise ValueError("These settings changed again. Review the latest change before restoring.")
    return row


async def restore_configuration(bot, guild, member, history_id):
    import asyncio
    import discord
    from tools.holder_roles import validate_role
    from tools.antiraid_setup import validation_issues
    from tools.server_control_specs import validate_payload
    from types import SimpleNamespace

    row = await asyncio.to_thread(restore_preview, bot.db, guild.id, history_id)
    kind, old = row["kind"], deepcopy(row["before"])
    permission = KINDS[kind][2]
    if not member.guild_permissions.manage_guild or not getattr(member.guild_permissions, permission):
        raise ValueError("Your current server permissions do not allow restoring these settings.")

    def role(raw, assignment=False):
        result = guild.get_role(int(raw or 0))
        if not result or result.is_default() or result.managed:
            raise ValueError("A saved role no longer exists or is managed by an integration. Edit the configuration instead.")
        if assignment:
            validate_role(SimpleNamespace(guild=guild, author=member), result)
        return result

    def channel(raw, category=False):
        result = guild.get_channel(int(raw or 0))
        cls = discord.CategoryChannel if category else discord.TextChannel
        if not isinstance(result, cls) or result.guild.id != guild.id:
            raise ValueError("A saved channel no longer exists. Edit the configuration instead.")
        if not result.permissions_for(member).view_channel:
            raise ValueError("You cannot access a saved channel.")
        permissions = result.permissions_for(guild.me)
        if not permissions.view_channel or (not category and not (permissions.send_messages and permissions.embed_links)):
            raise ValueError("DCORE cannot access or send to a saved channel. Use the permission assistant first.")
        return result

    if old:
        if kind == "nft":
            old.update(min_count=old.get("min_count") or 1, source=old.get("source") or "vault", role_id=str(old["role_id"]))
            validate_payload("nft.set", {"collection_name": old["collection"], "role": old["role_id"],
                "min_count": old.get("min_count") or 1, "template_id": old.get("template_id"), "source": old.get("source") or "vault"})
            role(old["role_id"], True)
        elif kind == "lp":
            old.update(min_usd=old.get("min_usd") or 0, in_range_only=bool(old.get("in_range_only")), role_id=str(old["role_id"]))
            validate_payload("lp.set", {"pool_id": old["pool_id"], "role": old["role_id"],
                "min_usd": old.get("min_usd") or 0, "in_range_only": bool(old.get("in_range_only"))})
            role(old["role_id"], True)
        elif kind == "prefix":
            validate_payload("prefix.set", {"new_prefix": old["prefix"]})
        elif kind == "mining":
            validate_payload("mining.set", {"token": old["token_symbol"], "min_reward": old["min_reward"], "max_reward": old["max_reward"]})
            if old["min_reward"] >= old["max_reward"] or not any(t["symbol"] == old["token_symbol"] for t in bot.tokens):
                raise ValueError("The saved mining reward is no longer valid.")
        elif kind == "tickets":
            old["sla_minutes"] = old.get("sla_minutes") or 60
            if old.get("enabled"):
                channel(old["category_id"], True)
                role(old["support_role_id"])
            if old.get("log_channel_id"):
                channel(old["log_channel_id"])
        elif kind == "security":
            old.update(threshold=old.get("threshold") or 8, window_seconds=old.get("window_seconds") or 15,
                       lockdown_seconds=old.get("lockdown_seconds") or 600)
            if old.get("enabled"):
                issues = validation_issues(guild, old)
                if issues:
                    raise ValueError(" ".join(issues))
        elif kind == "welcome" and old.get("enabled"):
            channel(old["channel_id"])
        elif kind == "store":
            channel(old["channel"])
        elif kind == "rolemenu":
            for entry in old.get("roles") or []:
                role(entry["role_id"], True)
        elif kind == "rain":
            live = await asyncio.to_thread(bot.db["rain_schedules"].find_one, query_for(kind, guild.id, row["key"]))
            if not live or live.get("current_window_end"):
                raise ValueError("Wait for the open rain round to finish before restoring settings.")
            validate_payload("rain.edit", {"schedule_id": row["key"], "amount": old["amount_per_event"],
                "winners": old["winners_count"], "window_minutes": old["window_minutes"], "interval_minutes": old["interval_minutes"]})
            if old["interval_minutes"] < old["window_minutes"]:
                raise ValueError("The saved rain interval is invalid.")

    # Compare again immediately before the conditional write; never replace
    # balances, ticket counters, next-run timestamps or Discord message IDs.
    def apply():
        change = begin_change(bot.db, kind, guild.id)
        try:
            write_restore(change)
        finally:
            end_change(bot.db, change, member.id, member.display_name, "Restore " + row["action"], "dashboard", history_id)

    def write_restore(change):
        current = restore_preview(bot.db, guild.id, history_id)
        collection, fields, _ = KINDS[kind]
        query = query_for(kind, guild.id, row["key"])
        if kind == "security":
            # Match only the settings being restored, retaining other protections.
            query.update({"antiraid." + key: value for key, value in (current["after"] or {}).items()})
            values = old or {"enabled": False}
            update = {"$set": {"antiraid." + key: value for key, value in values.items()}}
        else:
            query.update(current["after"] or {})
            values = {**(old or {}), "guild_id": str(guild.id)} if kind != "store" else (old or {})
            if kind == "rolemenu" and values.get("approval"):
                values["approval"] = {**values["approval"], "revision": uuid4().hex}
            update = {"$set": values}
        if old is None and kind != "security":
            result = bot.db[collection].delete_one(query)
            if getattr(result, "deleted_count", 0) != 1:
                raise ValueError("These settings changed while restoring. Refresh the history.")
        elif current["after"] is None:
            # Recreating removed rules uses their unique guild-scoped identity.
            doc = {**values, "_id": query_for(kind, guild.id, row["key"]).get("_id", row["key"])}
            bot.db[collection].insert_one(doc)
        else:
            result = bot.db[collection].update_one(query, update)
            if not result.matched_count:
                raise ValueError("These settings changed while restoring. Refresh the history.")
    await asyncio.to_thread(apply)
    if kind == "prefix":
        bot._prefix_cache.pop(str(guild.id), None)
        if old:
            bot._prefix_cache[str(guild.id)] = old["prefix"]
    if kind == "security":
        guardian = bot.get_cog("Guardian")
        if guardian:
            guardian._config_cache.pop(guild.id, None)
    nft = bot.get_cog("NFTWallet")
    if kind in ("nft", "lp") and nft:
        nft.holder_roles.next_sweep = 0
    if kind == "rolemenu":
        cog = bot.get_cog("RoleMenu")
        if cog:
            doc = await asyncio.to_thread(bot.db["role_menus"].find_one, query_for(kind, guild.id, row["key"]))
            if doc and doc.get("posted"):
                await cog._sync_posted_message(guild, doc)
    return "Configuration restored. Published messages and completed payments were not replayed."
