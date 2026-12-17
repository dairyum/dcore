"""Validation and a dry-run model for the existing anti-raid detector."""
PROFILES = {
    "small": {"threshold": 5, "window_seconds": 20, "lockdown_seconds": 300},
    "growing": {"threshold": 10, "window_seconds": 15, "lockdown_seconds": 600},
    "busy": {"threshold": 25, "window_seconds": 10, "lockdown_seconds": 600},
}


def validation_issues(guild, config):
    issues = []
    bot = guild.me
    if not bot:
        return ["Bot membership could not be checked."]
    if not bot.guild_permissions.manage_guild:
        issues.append("The bot needs Manage Server to change the verification level.")
    if not bot.guild_permissions.manage_roles:
        issues.append("The bot needs Manage Roles for quarantine and channel overrides.")
    channel = guild.get_channel(int(config.get("alert_channel_id") or 0))
    if not channel:
        issues.append("Choose an existing alert channel.")
    else:
        permissions = channel.permissions_for(bot)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            issues.append("The bot needs View Channel, Send Messages and Embed Links in the alert channel.")
    role = guild.get_role(int(config.get("quarantine_role_id") or 0))
    if not role or role.is_default() or role.managed or role.permissions.value or role >= bot.top_role:
        issues.append("Choose a quarantine role with no server permissions below the bot's highest role.")
    missing = sum(1 for channel in guild.text_channels if
                  not (channel.permissions_for(bot).view_channel and channel.permissions_for(bot).manage_roles))
    if missing:
        issues.append(f"The bot cannot manage channel overrides in {missing} text channel(s).")
    return issues


def simulated_peak(joins, seconds, window):
    # An explicitly uniform arrival model, including both endpoints.
    if joins <= 1:
        return joins
    return min(joins, int(window * (joins - 1) // seconds) + 1)
