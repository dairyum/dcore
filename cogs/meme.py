from tools.ratelimit import owner_cooldown
# cogs/meme.py - /meme: a random crypto meme, generated with the exact same
# Pollinations pipeline cogs/imagine.py already talks to. Reuses
# Imagine.generate_image() directly instead of duplicating the API calls,
# so there's still just one place in the codebase that knows how to reach
# Pollinations. Always uses the free "flux" model — this is a lightweight
# fun command, not a full /imagine session, so no paid-model cost applies.
import discord
from discord.ext import commands
import io
import random
import logging

from cogs.imagine import IMAGINE_COOLDOWN_SECONDS

logger = logging.getLogger("meme")

MEME_PROMPTS = [
    "a stressed trader staring wide-eyed at a crashing red candlestick chart on multiple monitors, dramatic meme photo style, humorous exaggerated expression",
    "a dog wearing sunglasses and a gold chain standing in front of a cartoon rocket labeled 'TO THE MOON', bright comic meme illustration",
    "a crying Wojak-style character watching a Bitcoin price chart plummet on a laptop screen, minimalist meme illustration",
    "a smug cartoon frog holding a bag of cash in front of a green candlestick chart going up, comic meme style",
    "a confused old man in a suit scratching his head looking at a giant question mark next to a Bitcoin logo, cartoon meme style",
    "a diamond-encrusted hand tightly gripping a phone showing a crashing crypto chart, 'diamond hands' meme concept, bold illustration",
    "a person sweating nervously while holding a phone with a countdown timer next to a crypto exchange withdrawal screen, exaggerated meme illustration",
    "an ape wearing a business suit and VR glasses staring at a wall of green crypto charts, meme comic illustration",
    "a tiny shiba inu dog sitting on top of a giant pile of gold coins looking smug, dogecoin meme illustration",
    "a stick figure man crying into a bowl of instant ramen next to a laptop showing 'PORTFOLIO: -98%', minimalist meme comic",
    "a cartoon bull and bear wrestling on top of a crypto candlestick chart, dynamic comic meme illustration",
    "a person in a hazmat suit carefully handling a glowing radioactive coin labeled 'ALTCOIN', exaggerated cartoon meme style",
    "a robot investor calmly sipping coffee while chaos and red numbers explode around it, 'this is fine' meme energy, illustration",
    "a group of cartoon monkeys in suits high-fiving in front of a green upward chart, meme illustration",
    "a single candle standing tall labeled 'HODL' while a storm rages around it, dramatic meme illustration",
]

MEME_MODEL_KEY = "flux"


class Meme(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="meme", description="Make a meme from a reply, message count or topic")
    @owner_cooldown(1, IMAGINE_COOLDOWN_SECONDS, commands.BucketType.user)
    async def meme(self, ctx: commands.Context, *, topic: str = None):
        if ctx.message.reference or (topic and topic.isdecimal()):
            studio = self.bot.get_cog("Studio")
            if not studio:
                return await ctx.send("Studio is unavailable.")
            return await studio.run_tool(ctx, "meme", topic or "")
        imagine_cog = self.bot.get_cog("Imagine")
        if not imagine_cog:
            ctx.command.reset_cooldown(ctx)
            await ctx.send("❌ The image generator isn't loaded right now.", ephemeral=True)
            return

        await ctx.defer()

        prompt = random.choice(MEME_PROMPTS)
        topic_clean = topic.strip()[:80] if topic else None
        if topic_clean:
            prompt = f"{prompt}, featuring {topic_clean}"

        embed = discord.Embed(
            title="🐸 Generating your meme...",
            description=f"Theme: `{topic_clean}`" if topic_clean else "Rolling the dice on a random crypto meme...",
            color=discord.Color.orange(),
        )
        msg = await ctx.send(embed=embed)

        data, result = await imagine_cog.generate_image(prompt, MEME_MODEL_KEY)

        if data is None:
            error_embed = discord.Embed(
                title="❌ Meme Generation Failed",
                description=f"Error: {result if isinstance(result, str) else 'Unknown error'}",
                color=discord.Color.red(),
            )
            await msg.edit(embed=error_embed)
            return

        file = discord.File(fp=io.BytesIO(data), filename="meme.png")
        final_embed = discord.Embed(title="🐸 Random Crypto Meme", color=discord.Color.orange())
        if topic_clean:
            final_embed.description = f"Theme: `{topic_clean}`"
        final_embed.set_image(url="attachment://meme.png")
        final_embed.set_footer(text="Powered by Pollinations.ai")

        await msg.delete()
        await ctx.send(embed=final_embed, file=file)

    @meme.error
    async def meme_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
        else:
            raise error


async def setup(bot):
    await bot.add_cog(Meme(bot))
