import logging

from discord.ext import commands

from cogs.devtools.code import CodeToolsCog
from cogs.devtools.convert import ConvertCog
from cogs.devtools.encoding import EncodeCog
from cogs.devtools.github import GitHubCog
from cogs.devtools.network import NetworkCog
from cogs.devtools.registry import RegistryCog
from cogs.devtools.security import SecurityCog
from cogs.devtools.site import WebsiteMonitor
from cogs.devtools.sys import SysOpsCog
from cogs.devtools.weather import WeatherCog

logger = logging.getLogger(__name__)

COGS = (GitHubCog, RegistryCog, NetworkCog, EncodeCog, WebsiteMonitor, WeatherCog, ConvertCog, CodeToolsCog, SysOpsCog, SecurityCog)


async def setup(bot):
    for cog_cls in COGS:
        try:
            await bot.add_cog(cog_cls(bot))
            logger.info(f"Loaded devtools cog: {cog_cls.__name__}")
        except Exception as e:
            logger.error(f"Failed to load {cog_cls.__name__}: {e}")
