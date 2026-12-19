"""Register community commands and remove retired guild copies without a Discord maintenance command."""
import asyncio
import json

from tools.retired_commands import is_retired_command


def normalized(payload):
    if isinstance(payload, dict):
        return {key: normalized(value) for key, value in payload.items()
                if key not in ('id', 'application_id', 'guild_id', 'version')
                and value is not None and value is not False and value != [] and value != {} and value != ''}
    if isinstance(payload, list):
        return [normalized(value) for value in payload]
    return payload


def same_commands(tree, local, remote):
    current = {(command.type.value, command.name): command for command in remote}
    desired = []
    actual = []
    for command in local:
        payload = command.to_dict(tree)
        key = (payload.get('type', 1), payload['name'])
        if key not in current:
            return False
        registered = current.pop(key)
        other = registered.to_dict()
        other['default_member_permissions'] = (registered.default_member_permissions.value
            if registered.default_member_permissions is not None else None)
        other['dm_permission'] = registered.dm_permission if registered.dm_permission is not None else True
        other['nsfw'] = registered.nsfw
        # None delegates these settings to the application's defaults.
        for field in ('contexts', 'integration_types'):
            if payload.get(field) is None:
                payload.pop(field, None)
                other.pop(field, None)
        desired.append(normalized(payload))
        actual.append(normalized(other))
    return not current and json.dumps(desired, sort_keys=True) == json.dumps(actual, sort_keys=True)


async def synchronize_commands(bot):
    if getattr(bot, '_community_commands_synced', False):
        return
    lock = getattr(bot, '_command_sync_lock', None)
    if lock is None:
        lock = bot._command_sync_lock = asyncio.Lock()
    async with lock:
        if getattr(bot, '_community_commands_synced', False):
            return
        if getattr(bot, '_extension_load_failures', None):
            raise RuntimeError('Command registration waits until all bot extensions load successfully.')
        local = bot.tree.get_commands()
        if not local:
            raise RuntimeError('Refusing to replace Discord commands with an empty command tree.')
        remote = await bot.tree.fetch_commands()
        if not same_commands(bot.tree, local, remote):
            await bot.tree.sync()
        # Keep server-specific community commands; delete only retired tools.
        for guild in bot.guilds:
            registered = await bot.tree.fetch_commands(guild=guild)
            for command in registered:
                if is_retired_command(command.name) or command.name in {"code", "search"}:
                    await command.delete()
        bot._community_commands_synced = True
