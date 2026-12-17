"""Explicit grants. Panel access never grants Discord command privileges."""
import os


def configured_ids(*names):
    return tuple(dict.fromkeys(
        int(value) for name in names for item in os.getenv(name, "").split(",")
        if (value := item.strip()).isascii() and value.isdigit()
        and len(value) <= 20 and 0 < int(value) < 2**64
    ))


def panel_admin(user_id):
    return str(user_id) in map(str, configured_ids("ADMIN_ID", "DASHBOARD_ADMIN_ID"))


def bot_admin(bot, user_id):
    grants = getattr(bot, "admin_ids", (getattr(bot, "admin_id", None),))
    return any(grant and str(grant) == str(user_id) for grant in grants)
