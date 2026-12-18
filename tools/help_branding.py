"""Local artwork and reusable application emojis for DCORE help."""
import asyncio
import logging
import os
from pathlib import Path

import discord

ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'help'
COLOR = 0x00F0FF
DASHBOARD_URL = os.getenv('DASHBOARD_BASE_URL') or 'https://bot.dtempest.site'
SUPPORT_URL = 'https://discord.gg/novopangea'
PARENT_BRAND = 'NOVODIGITAL'
FALLBACKS = {
    'loading': '',
    'mascot': '🤖', 'economy': '💎', 'mining': '⛏️', 'leveling': '⚡', 'stats': '📊',
    'social': '💬', 'ai': '✨', 'tokens': '🪙', 'nft': '🔮', 'reputation': '🛡️',
    'tickets': '🎫', 'community': '🎁', 'home': '🏠', 'search': '🔎',
    'previous': '◀️', 'next': '▶️', 'dashboard': '🌐', 'support': '🛡️',
    'faucet_balance': '💰', 'faucet_claim': '🎁', 'faucet_dashboard': '📈',
    'vote': '🗳️',
    'rain': '🌧️',
    'levelup': '🏆',
    'mine_efficiency': '⚡', 'mine_speed': '🚀', 'mine_luck': '🍀',
    'mine_xp': '📈', 'mine_upgrades': '🔧', 'mine_earns': '💰',
    'mine_changelog': '📝',
}
log = logging.getLogger(__name__)


def emoji(bot, key):
    return getattr(bot, '_help_emojis', {}).get(key, FALLBACKS.get(key, '✨'))


def help_files():
    files = []
    for path, filename in ((ASSETS / 'dcore-banner.jpg', 'dcore-banner.jpg'),
                           (ASSETS / 'emojis' / 'dcore_mascot.png', 'dcore-mascot.png')):
        if path.is_file():
            files.append(discord.File(path, filename=filename))
    return files


async def prepare_emojis(bot):
    """Reuse named application emojis; upload only missing assets after login."""
    if not hasattr(bot, 'fetch_application_emojis'):
        log.warning('Custom help emojis require discord.py >= 2.5; using Unicode fallbacks')
        return
    lock = getattr(bot, '_help_emoji_lock', None)
    if lock is None:
        lock = bot._help_emoji_lock = asyncio.Lock()
    async with lock:
        if getattr(bot, '_help_emojis_ready', False) and all(
                key in getattr(bot, '_help_emojis', {}) for key in FALLBACKS):
            return
        try:
            existing = {item.name: item for item in await bot.fetch_application_emojis()}
            registry = getattr(bot, '_help_emojis', {})
            bot._help_emojis = registry
            for key in FALLBACKS:
                name = f'dcore_{key}'
                item = existing.get(name)
                if item is None:
                    path = ASSETS / 'emojis' / f'{name}.png'
                    if not path.is_file():
                        continue
                    image = path.read_bytes()
                    if len(image) > 256 * 1024:
                        log.warning('Skipping oversized help emoji %s', name)
                        continue
                    item = await bot.create_application_emoji(name=name, image=image)
                registry[key] = str(item)
            bot._help_emojis_ready = True
        except (discord.HTTPException, discord.DiscordException, OSError):
            log.exception('Could not prepare custom help emojis; Unicode fallbacks remain available')
