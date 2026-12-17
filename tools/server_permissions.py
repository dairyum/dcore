"""Read-only diagnostics using the bot's actual channel permissions and hierarchy."""
import asyncio
from datetime import datetime, timezone


async def scan_permissions(bot, guild):
    issues, checked = [], set()
    me = guild.me
    if not me:
        raise ValueError("DCORE membership could not be checked.")

    def issue(code, feature, target, detail, fix):
        key = (code, feature, str(target))
        if key not in checked:
            checked.add(key)
            issues.append({"code": code, "feature": feature, "target": str(target), "detail": detail, "fix": fix})

    def check_role(raw, feature, assign=True):
        role = guild.get_role(int(raw or 0))
        if not role:
            issue("missing_role", feature, raw or "No role selected", "The configured role no longer exists.",
                  "Choose an existing role in this feature's settings.")
            return
        if assign and not me.guild_permissions.manage_roles:
            issue("manage_roles", feature, role.name, "DCORE cannot assign or remove roles.",
                  "In Server Settings → Roles → DCORE, enable Manage Roles.")
        if assign and (role.is_default() or role.managed):
            issue("managed_role", feature, role.name, "This role cannot be assigned by DCORE.",
                  "Create a dedicated role and select it instead of @everyone or an integration role.")
        if assign and role >= me.top_role:
            issue("role_hierarchy", feature, role.name, "This role is at or above DCORE's highest role.",
                  "In Server Settings → Roles, move DCORE above this role.")
        if assign and role.permissions.administrator:
            issue("administrator_role", feature, role.name, "An eligibility role must not grant Administrator.",
                  "Use a dedicated role without Administrator and grant channel access with channel overrides.")

    def check_channel(raw, feature, required=("view_channel", "send_messages", "embed_links")):
        channel = guild.get_channel(int(raw or 0))
        if not channel:
            issue("missing_channel", feature, raw or "No channel selected", "The configured channel no longer exists.",
                  "Select an existing channel in this feature's settings.")
            return
        permissions = channel.permissions_for(me)
        missing = [name.replace("_", " ") for name in required if not getattr(permissions, name, False)]
        if missing:
            issue("channel_permissions", feature, channel.name, "Missing permissions: " + ", ".join(missing) + ".",
                  "Open this channel's Settings → Permissions and allow these permissions for DCORE. Check category overrides too.")

    def configuration():
        db, gid = bot.db, str(guild.id)
        return {
            "nft": list(db["nft_guild_roles"].find({"guild_id": gid})),
            "lp": list(db["alcor_guild_roles"].find({"guild_id": gid})),
            "menus": list(db["role_menus"].find({"guild_id": gid})),
            "welcome": db["welcome_config"].find_one({"guild_id": gid}) or {},
            "tickets": db["ticket_config"].find_one({"guild_id": gid}) or {},
            "store": db["nft_stores"].find_one({"_id": gid}) or {},
            "security": (db["guardian_config"].find_one({"_id": gid}) or {}).get("antiraid") or {},
            "rains": list(db["rain_schedules"].find({"guild_id": gid, "active": True})),
            "launches": list(db["novo_launches"].find({"guild": guild.id, "cancelled": False})),
            "products": list(db["community_shop_products"].find({"guild": guild.id, "active": True})),
        }
    cfg = await asyncio.to_thread(configuration)
    for rule in cfg["nft"] + cfg["lp"]:
        check_role(rule.get("role_id"), "NFT holders" if "collection" in rule else "Liquidity providers")
    for menu in cfg["menus"]:
        for entry in menu.get("roles") or []:
            check_role(entry.get("role_id"), "Role menu " + str(menu.get("title", "")))
        if menu.get("posted"):
            check_channel(menu.get("channel_id"), "Role menu " + str(menu.get("title", "")))
    if cfg["welcome"].get("enabled"):
        check_channel(cfg["welcome"].get("channel_id"), "Welcome messages")
    if cfg["tickets"].get("enabled"):
        check_role(cfg["tickets"].get("support_role_id"), "Ticket support", assign=False)
        check_channel(cfg["tickets"].get("category_id"), "Ticket category", ("view_channel", "manage_channels", "manage_roles"))
        if cfg["tickets"].get("log_channel_id"):
            check_channel(cfg["tickets"].get("log_channel_id"), "Ticket transcripts", ("view_channel", "send_messages", "attach_files"))
    if cfg["store"].get("channel"):
        check_channel(cfg["store"]["channel"], "NFT store")
    for row in cfg["rains"]:
        check_channel(row.get("channel_id"), "Activity rain")
    for row in cfg["launches"]:
        check_channel(row.get("channel"), "Launch " + str(row.get("name", "")))
    for row in cfg["products"]:
        if row.get("role"):
            check_role(row["role"], "Reward " + str(row.get("name", "")))
    if cfg["security"].get("enabled"):
        check_role(cfg["security"].get("quarantine_role_id"), "Anti-raid quarantine")
        check_channel(cfg["security"].get("alert_channel_id"), "Anti-raid alerts")
        if not me.guild_permissions.manage_guild:
            issue("manage_guild", "Anti-raid", "DCORE", "DCORE cannot change the server verification level.",
                  "Enable Manage Server for DCORE in Server Settings → Roles.")
        for channel in guild.text_channels:
            check_channel(channel.id, "Anti-raid channel overrides", ("view_channel", "manage_roles"))
    if (cfg["nft"] or cfg["lp"]) and not bot.intents.members:
        issue("members_intent", "Holder verification", "DCORE", "The member list may be incomplete.",
              "The bot owner must enable Server Members Intent in the Discord Developer Portal and the bot configuration.")
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "issues": issues,
              "bot_top_role": me.top_role.name, "scope": "Configured features only; no permissions were changed."}
    await asyncio.to_thread(bot.db["server_permission_reports"].update_one, {"_id": str(guild.id)}, {"$set": report}, upsert=True)
    return report
