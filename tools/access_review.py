"""Explain the permission checks used by selected DCORE commands."""
from tools.admin_access import bot_admin

PERMISSIONS = {
    "manage_messages": "Clear messages",
    "kick_members": "Kick members",
    "ban_members": "Ban or unban members",
    "manage_roles": "Grant or remove roles",
    "manage_channels": "Manage support tickets",
    "manage_guild": "Configure tickets and open or publish incidents",
    "manage_events": "Manage other organizers' session check-ins",
    "administrator": "Manage protected security settings",
}


def role_grants(role, support_id):
    actions = [action for permission, action in PERMISSIONS.items()
               if role.permissions.administrator or getattr(role.permissions, permission)]
    if role.id == support_id and not role.permissions.administrator and not role.permissions.manage_channels:
        actions.append("Manage support tickets (configured support role)")
    return actions


def member_grants(bot, member, support_id):
    lines = []
    if member.id == member.guild.owner_id:
        lines.append("Server owner: all server permissions")
    if bot_admin(bot, member.id):
        lines.append("DCORE configuration (direct user grant): wallet health and compensation")
    for permission, action in PERMISSIONS.items():
        if getattr(member.guild_permissions, permission):
            sources = [f"{role.name} ({role.id})" for role in member.roles
                       if role.permissions.administrator or getattr(role.permissions, permission)]
            if member.id == member.guild.owner_id:
                sources.insert(0, "server owner")
            lines.append(f"{action}: {', '.join(sources) or 'effective Discord permission'}")
    support = next((role for role in member.roles if role.id == support_id), None)
    if support:
        lines.append(f"Support ticket access: configured role {support.name} ({support.id})")
    return lines
