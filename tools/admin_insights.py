"""Guild activity and private, allowlisted audit summaries."""
from datetime import datetime, timedelta, timezone

import discord


def now():
    return datetime.now(timezone.utc)


def record(db, guild, field, uid=None):
    stamp = now()
    day = stamp.date().isoformat()
    key = f"{guild}:{day}:{uid or 'server'}"
    db["guild_activity_days"].update_one({"_id": key}, {
        "$setOnInsert": {"guild": str(guild), "day": day, "member": uid,
                         "expires": stamp + timedelta(days=95)},
        "$inc": {field: 1}}, upsert=True)


def compare(db, guild, days):
    end = now().date()
    start = end - timedelta(days=3 * days)
    groups = [dict(active=set(), messages=0, joins=0, leaves=0, observed=set()) for _ in range(3)]
    for row in db["guild_activity_days"].find({"guild": str(guild),
            "day": {"$gte": start.isoformat(), "$lt": end.isoformat()}}):
        day = datetime.fromisoformat(row["day"]).date()
        g = groups[(day - start).days // days]
        if row.get("messages"):
            g["active"].add(row["member"])
        for field in ("messages", "joins", "leaves"):
            g[field] += row.get(field, 0)
        g["observed"].add(day)
    embed = discord.Embed(title=f"Server activity · {days} days per period", color=0x4278D4)
    for i in (2, 1):
        g, previous = groups[i], groups[i-1]
        first = start + timedelta(days=i*days)
        last = first + timedelta(days=days-1)
        retention = "insufficient data"
        if previous["active"] and len(previous["observed"]) == len(g["observed"]) == days:
            retention = f'{len(previous["active"] & g["active"])/len(previous["active"]):.1%}'
        value = (f'{g["messages"]} messages · {len(g["active"])} authors\n'
                 f'{g["joins"]} joins · {g["leaves"]} departures · net {g["joins"]-g["leaves"]:+}\n'
                 f'Returning authors · {retention}\nObserved days · {len(g["observed"])}/{days}')
        embed.add_field(name=f"{first} – {last}", value=value if g["observed"] else "No observations", inline=False)
    embed.set_footer(text="Completed UTC days · Retention measures the share of prior authors who returned. Missing days give partial totals.")
    return embed


def history(db, uid, guild, server):
    lines = []
    if server:
        for row in db["server_config_history"].find({"guild_id": str(guild)}).sort("created", -1).limit(20):
            lines.append((row["created"], f'{row["action"]} · {row["source"]} · actor {row["actor_id"]}'))
        for row in db["moderation_events"].find({"guild_id": str(guild)}).sort("created", -1).limit(20):
            lines.append((row["created"], f'Command · {row["command"]} · actor {row["actor_id"]} · target {row["target"]}'))
    else:
        for row in db["wallet_operation_receipts"].find({"user_id": str(uid)}).sort("created", -1).limit(20):
            status = "reversed" if row.get("reversed_by") else row["status"]
            lines.append((row["created"].isoformat(), f'{row["kind"]} · {row["network"]} · {status}'))
        for row in db["transactions"].find({"type": "nft_sale", "$or": [{"from": str(uid)}, {"to": str(uid)}]}).sort("timestamp", -1).limit(20):
            side = "purchase" if row["from"] == str(uid) else "sale"
            lines.append((row["timestamp"], f'NFT {side} · {row["token"]} · {row["status"]}'))
        for row in db["nft_trades"].find({"status": "completed", "$or": [{"sender": str(uid)}, {"recipient": str(uid)}]}).sort("completed", -1).limit(20):
            lines.append((row["completed"], "Direct NFT exchange · completed"))
    return "\n".join(f'`{stamp[:16].replace("T", " ")}` {detail[:140]}' for stamp, detail in sorted(lines, reverse=True)[:20]) or "No recorded events."
