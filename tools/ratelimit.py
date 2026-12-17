import time
from collections import defaultdict
from discord.ext import commands

from tools.admin_access import configured_ids


def is_cooldown_exempt(user_id):
    grants = configured_ids("COOLDOWN_EXEMPT_USER_IDS") or configured_ids("ADMIN_ID")[:1]
    return str(user_id) in map(str, grants)


def owner_cooldown(rate, per, type=commands.BucketType.default):
    """Apply the normal command cooldown to everyone except the explicit owner ID."""
    return commands.dynamic_cooldown(
        lambda ctx: None if is_cooldown_exempt(ctx.author.id) else commands.Cooldown(rate, per), type)


class RateLimiter:

    def __init__(self):
        self.cooldowns = {}
        self.strikes = defaultdict(lambda: {"count": 0, "window_end": 0})
        self.bans = {}
        self.defaults = {
            "mine": {"cooldown": 3600, "max_strikes": 5, "ban_time": 1800},
            "faucet": {"cooldown": 3600, "max_strikes": 5, "ban_time": 3600},
            "vote": {"cooldown": 43200, "max_strikes": 3, "ban_time": 1800},
            "tip": {"cooldown": 10, "max_strikes": 8, "ban_time": 300},
            "tiprain": {"cooldown": 120, "max_strikes": 5, "ban_time": 600},
        }

    def is_banned(self, user_id, command):
        if is_cooldown_exempt(user_id):
            return False, 0
        key = f"{user_id}:{command}"
        if key in self.bans:
            remaining = self.bans[key] - time.time()
            if remaining > 0:
                return True, int(remaining)
            else:
                del self.bans[key]
        return False, 0

    def check_cooldown(self, user_id, command, custom_cooldown=None):
        if is_cooldown_exempt(user_id):
            return False, 0
        key = f"{user_id}:{command}"
        config = self.defaults.get(command, {"cooldown": 60, "max_strikes": 3, "ban_time": 600})
        effective_cooldown = custom_cooldown if custom_cooldown is not None else config["cooldown"]
        if key in self.cooldowns:
            remaining = effective_cooldown - (time.time() - self.cooldowns[key])
            if remaining > 0:
                return True, int(remaining)
        return False, 0

    def record_use(self, user_id, command):
        if is_cooldown_exempt(user_id):
            return
        key = f"{user_id}:{command}"
        self.cooldowns[key] = time.time()
        if key in self.strikes:
            self.strikes[key]["count"] = max(0, self.strikes[key]["count"] - 1)

    def add_strike(self, user_id, command):
        if is_cooldown_exempt(user_id):
            return False, 0, 0
        key = f"{user_id}:{command}"
        config = self.defaults.get(command, {"cooldown": 60, "max_strikes": 3, "ban_time": 600})
        now = time.time()
        strike_data = self.strikes[key]
        if now > strike_data["window_end"]:
            strike_data["count"] = 0
            strike_data["window_end"] = now + 3600
        strike_data["count"] += 1
        if strike_data["count"] >= config["max_strikes"]:
            ban_until = now + config["ban_time"]
            self.bans[key] = ban_until
            strike_data["count"] = 0
            return True, config["ban_time"], 0
        return False, 0, config["max_strikes"] - strike_data["count"]

    def get_strikes(self, user_id, command):
        if is_cooldown_exempt(user_id):
            return 0
        return self.strikes.get(f"{user_id}:{command}", {}).get("count", 0)


rate_limiter = RateLimiter()
