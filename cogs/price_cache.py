# cogs/price_cache.py - Price Cache Prefetcher
from discord.ext import commands, tasks
from price import prefetch_all_prices
import logging

logger = logging.getLogger(__name__)

class PriceCache(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.prefetch_prices.start()
    
    @tasks.loop(hours=1)
    async def prefetch_prices(self):
        """Prefetch all token prices every hour to warm up the cache."""
        try:
            await prefetch_all_prices()
            logger.info("✅ Hourly price prefetch completed!")
        except Exception as e:
            logger.error(f"❌ Price prefetch failed: {e}")
    
    @prefetch_prices.before_loop
    async def before_prefetch(self):
        """Wait for bot to be ready before starting."""
        await self.bot.wait_until_ready()
        # Run once on startup
        try:
            await prefetch_all_prices()
            logger.info("✅ Initial price prefetch completed!")
        except Exception as e:
            logger.error(f"❌ Initial price prefetch failed: {e}")

async def setup(bot):
    await bot.add_cog(PriceCache(bot))
