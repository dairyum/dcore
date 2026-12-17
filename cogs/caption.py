from tools.ratelimit import owner_cooldown
# cogs/caption.py - /caption: AI describes an uploaded image.
# Reuses the same OpenRouter chat/completions endpoint cogs/search.py already
# calls for its summarizer, just with a vision-capable model and an
# OpenAI-style multimodal message (text + image_url) instead of plain text.
import asyncio
import logging
import os

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger("caption")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
CAPTION_MODEL = os.getenv("CAPTION_MODEL", "openai/gpt-4o-mini")
SITE_URL = os.getenv("SITE_URL", "https://bot.dtempest.site")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
DESC_LIMIT = 4000  # headroom under Discord's 4096-char embed description cap


class Caption(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def cog_unload(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _describe_image(self, image_url: str, question: str) -> str:
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key or api_key == "YOUR_OPENROUTER_KEY_HERE":
            return "Error: No valid OpenRouter API key found in .env."

        headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": SITE_URL,
            "X-Title": "DTEMPEST Caption",
            "Content-Type": "application/json",
        }
        payload = {
            "model": CAPTION_MODEL,
            "messages": [
                {"role": "system", "content": "You describe images accurately and concisely for Discord users."},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                },
            ],
            "temperature": 0.4,
            "max_tokens": 500,
        }
        try:
            session = await self._get_session()
            async with session.post(
                OPENROUTER_URL, headers=headers, json=payload,
                timeout=aiohttp.ClientTimeout(total=45)
            ) as resp:
                if resp.status != 200:
                    txt = await resp.text()
                    logger.error(f"OpenRouter caption HTTP {resp.status}: {txt}")
                    return f"Error: API returned status {resp.status}."
                data = await resp.json()
                choices = data.get("choices")
                if not choices:
                    return "Warning: AI response was empty."
                content = (choices[0].get("message", {}).get("content") or "").strip()
                return content or "Warning: AI response was empty."
        except asyncio.TimeoutError:
            return "Error: Request to the AI API timed out."
        except Exception as e:
            logger.error(f"OpenRouter caption error: {e}")
            return f"Error contacting AI API: {e}"

    @commands.hybrid_command(name="caption", description="Have the AI describe an uploaded image")
    @app_commands.describe(image="The image to describe", question="Optional — ask something specific about the image")
    @owner_cooldown(1, 15, commands.BucketType.user)
    async def caption(self, ctx: commands.Context, image: discord.Attachment, *, question: str = None):
        if not (image.content_type or "").startswith("image/"):
            await ctx.send("❌ That attachment isn't an image.", ephemeral=True)
            return
        if image.size > MAX_IMAGE_BYTES:
            await ctx.send("❌ That image is too large to describe (max 8 MB).", ephemeral=True)
            return

        if ctx.interaction:
            await ctx.defer()

        prompt = question or "Describe this image in detail."
        description = await self._describe_image(image.url, prompt)

        if description.startswith(("Error", "Warning")):
            embed = discord.Embed(title="🖼️ Caption Failed", description=description, color=discord.Color.red())
        else:
            display = description if len(description) <= DESC_LIMIT else description[:DESC_LIMIT - 1] + "…"
            embed = discord.Embed(title="🖼️ Image Description", description=display, color=discord.Color.from_rgb(0, 240, 255))
            embed.set_thumbnail(url=image.url)
            if question:
                embed.set_footer(text=f"Asked: {question[:200]}")

        await ctx.send(embed=embed)

    @caption.error
    async def caption_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("❌ Please attach an image.", ephemeral=True)
            return
        logger.error(f"Caption command error: {error}")
        try:
            await ctx.send("❌ Something went wrong describing that image.", ephemeral=True)
        except Exception:
            pass


async def setup(bot):
    await bot.add_cog(Caption(bot))
