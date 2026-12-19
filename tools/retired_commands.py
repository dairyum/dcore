"""Remove retired utility commands from reloads and the public command catalog."""
import logging

log = logging.getLogger(__name__)
RETIRED_COMMAND_ROOTS = frozenset({
    'github', 'registry', 'net', 'convert', 'format', 'sys',
    'site', 'monitor', 'weather', 'license',
    'healthcheck', 'stats_pro', 'reload', 'sync',
})


def is_retired_command(name):
    words = str(name or '').strip().lower().split()
    root = words[0].lstrip('/.!') if words else ""
    # Studio reuses these bare names as text commands, not legacy subcommands.
    return root in RETIRED_COMMAND_ROOTS or (root in {"code", "search"} and len(words) > 1)


def _retired_module(name):
    return name in ('cogs.devtools_loader', 'cogs.search', 'cogs.devtools',
                    'cogs.healthcheck', 'cogs.admin_stats', 'cogs.sync_commands') or name.startswith('cogs.devtools.')


async def unload_retired_commands(bot):
    # The former loader imported cog classes from other modules; removing only
    # its extension can leave those cogs and their background tasks registered.
    for name in list(bot.extensions):
        if _retired_module(name):
            await bot.unload_extension(name)
            log.info('Unloaded retired extension %s', name)
    for name, cog in list(bot.cogs.items()):
        if _retired_module(cog.__class__.__module__):
            await bot.remove_cog(name)
            log.info('Removed retired cog %s', name)
    for name in RETIRED_COMMAND_ROOTS:
        bot.remove_command(name)
    for name in RETIRED_COMMAND_ROOTS | {"code", "search"}:
        bot.tree.remove_command(name)
        for guild in bot.guilds:
            bot.tree.remove_command(name, guild=guild)
