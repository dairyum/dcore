"""UTC mining progression. The caller runs settle() inside a Mongo transaction."""
from datetime import date, timedelta
from math import isfinite

from tools.mine_decor import workshop_credit_fields
from tools.nft_actions import NFTActionError

GOAL = 25
PRESTIGE = 50
CRITICAL_COST = 5
DAILY_CAP = 500
LOOT = {"quartz": "Quartz", "coil": "Copper coil", "chest": "Supply chest", "relic": "Fossil badge"}
STREAK_TIERS = ((3, 1.05), (7, 1.10), (14, 1.15), (30, 1.20), (60, 1.35), (100, 1.50), (365, 2))


def discovery(roll):
    for ceiling, item in ((.02, "relic"), (.06, "chest"), (.16, "coil"), (.32, "quartz")):
        if roll < ceiling:
            return item
    return None


def advance(record, today):
    last = record.get("last_mine_date")
    gap = (today - date.fromisoformat(last)).days if last else None
    streak = record.get("streak", 0)
    shields = record.get("shields", 0)
    protected = gap == 2 and shields > 0
    if gap == 0:
        return streak, shields, False, False
    streak = streak + 1 if gap == 1 or protected else 1
    shields -= int(protected)
    earned = streak % 7 == 0 and shields < 3
    return streak, shields + int(earned), protected, earned


def streak_factor(days):
    return next((bonus for threshold, bonus in reversed(STREAK_TIERS) if days >= threshold), 1)


def team_id(scope, today):
    return f"{scope}:{today.isoformat()}"


def settle(bot, session, *, uid, scope, channel, now, request, cooldown, exempt, symbol,
           amount, xp_base, lucky, critical, item, overclock_roll):
    db = bot.db
    day = now.date()
    stamp = now.timestamp()
    key = {"user_id": uid}
    if not isfinite(amount) or amount <= 0:
        raise NFTActionError("Invalid block reward. Contact support.")
    if db["mine_claims"].find_one({"_id": request}, session=session):
        raise NFTActionError("This block was already processed.")
    db["mine_claims"].insert_one({"_id": request, "created": now}, session=session)
    wallet = bot.wallets_collection.find_one(key, session=session)
    record = bot.mining_collection.find_one(key, session=session) or {}
    cd_key = {**key, "guild_id": scope}
    previous = db["mine_cooldowns"].find_one(cd_key, session=session) or {}
    last = previous.get("last_mined", wallet.get("last_mined", 0))
    used = not exempt and stamp - last < cooldown
    charges = wallet.get("overclock_charges", 0)
    if used and not charges:
        raise NFTActionError("Your rig is cooling down. Check /minedash.")
    charges -= int(used)
    triggered = not charges and overclock_roll < .03
    if triggered:
        charges = 3
    paid = bot.wallets_collection.update_one({"user_id": "bot", symbol: {"$gte": amount}},
                                              {"$inc": {symbol: -amount}}, session=session)
    if not paid.modified_count:
        raise NFTActionError(f"Not enough {symbol} in the mining pool.")
    global_key = {"_id": "global_stats"}
    bot.mining_collection.update_one(global_key, {"$inc": {"total_blocks": 1}}, upsert=True, session=session)
    height = bot.mining_collection.find_one(global_key, session=session)["total_blocks"]

    streak, shields, protected, earned = advance(record, day)
    notes = []
    if protected:
        notes.append("Shield used · streak protected")
    if earned:
        notes.append("Weekly milestone · +1 shield")
    increments = {"total_mined": amount, "total_blocks": 1, "expedition": 1}
    if critical:
        budget = db["mine_critical_budget"]
        date_key = {"_id": day.isoformat()}
        spent = (budget.find_one(date_key, session=session) or {}).get("spent", 0)
        if spent + CRITICAL_COST <= DAILY_CAP:
            budget.update_one(date_key, {"$inc": {"spent": CRITICAL_COST}}, upsert=True, session=session)
            increments.update(workshop_credits=CRITICAL_COST, critical_blocks=1)
            notes.append(f"Critical block · +{CRITICAL_COST} workshop credits")
    if item:
        increments[f"finds.{item}"] = 1
        notes.append(f"Found {LOOT[item]} · collection saved")
        if item == "chest" and shields < 3:
            shields += 1
            notes.append("Chest opened · +1 shield")
    team = 0
    if scope != "dm":
        team_key = {"_id": team_id(scope, day)}
        db["mine_teams"].update_one(team_key, {"$inc": {"blocks": 1}}, upsert=True, session=session)
        team = db["mine_teams"].find_one(team_key, session=session)["blocks"]
        if team == GOAL:
            notes.append("Server goal reached · +25% XP until 00:00 UTC")
    factor = streak_factor(streak)
    xp = int(xp_base * factor * (1.25 if team >= GOAL else 1))
    level = wallet.get("level", 1)
    remaining = wallet.get("xp", 0) + xp
    while remaining >= bot.calculate_xp_for_level(level):
        remaining -= bot.calculate_xp_for_level(level)
        level += 1
    credit = workshop_credit_fields(wallet, now, lucky)
    credit.setdefault("$inc", {}).update({symbol: amount, "mining_points": 1})
    credit["$set"] = {"level": level, "xp": remaining, "overclock_charges": charges}
    bot.wallets_collection.update_one(key, credit, session=session)
    bot.mining_collection.update_one(key, {"$inc": increments,
        "$set": {"streak": streak, "shields": shields, "last_mine_date": day.isoformat()},
        "$max": {"best_streak": max(record.get("streak", 0), streak)}}, upsert=True, session=session)
    db["mine_cooldowns"].update_one(cd_key, {"$set": {"last_mined": stamp, "channel_id": channel,
        "ready_notification_sent": False}}, upsert=True, session=session)
    db["mine_daily"].update_one({"_id": team_id(uid, day)},
        {"$set": {"day": day.isoformat(), "user_id": uid, "level": level},
         "$inc": {"blocks": 1, f"tokens.{symbol}": amount, "xp": xp}}, upsert=True, session=session)
    return dict(wallet=bot.wallets_collection.find_one(key, session=session),
                record=bot.mining_collection.find_one(key, session=session), height=height,
                leveled=level > wallet.get("level", 1), xp=xp, factor=factor, team=team,
                used=used, triggered=triggered, notes=notes, critical="critical_blocks" in increments)


def period_start(period, today):
    if period == "week":
        return today - timedelta(days=today.weekday())
    if period == "month":
        return today.replace(day=1)
    if period == "season":
        return today.replace(month=1 + 3 * ((today.month - 1) // 3), day=1)
    raise ValueError("Unknown period")


def standings(db, period, today):
    return list(db["mine_daily"].aggregate([
        {"$match": {"day": {"$gte": period_start(period, today).isoformat(), "$lte": today.isoformat()}}},
        {"$group": {"_id": "$user_id", "mining_points": {"$sum": "$blocks"}, "level": {"$max": "$level"}}},
        {"$sort": {"mining_points": -1, "_id": 1}}, {"$limit": 200},
        {"$project": {"user_id": "$_id", "mining_points": 1, "level": 1}}
    ]))


def production_data(db, uid, today, days):
    start = today - timedelta(days=days - 1)
    rows = db["mine_daily"].find({"user_id": uid, "day": {"$gte": start.isoformat(), "$lte": today.isoformat()}})
    counts, tokens = {}, {}
    for row in rows:
        counts[row["day"]] = row["blocks"]
        for symbol, amount in row["tokens"].items():
            tokens[symbol] = tokens.get(symbol, 0) + amount
    values = [counts.get((start + timedelta(days=i)).isoformat(), 0) for i in range(days)]
    return start, values, tokens


def production_text(start, values, tokens):
    today = start + timedelta(days=len(values) - 1)
    peak = max(values)
    bars = "".join("·" if not v else "▁▂▃▄▅▆▇█"[round(7 * v / peak)] for v in values)
    amounts = " · ".join(f"{v:.6g} {k}" for k, v in sorted(tokens.items()))
    return (f"`{bars}`\n{start:%d %b} → {today:%d %b} UTC · **{sum(values)} blocks** · peak {peak}/day\n"
            + (amounts or "No blocks recorded in this period."))[:1024]


def production(db, uid, today, days):
    return production_text(*production_data(db, uid, today, days))
