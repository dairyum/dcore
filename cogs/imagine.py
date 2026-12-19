from tools.ratelimit import owner_cooldown
# cogs/imagine.py - DTEMPEST Bot | AI Image Generation with Pollinations.ai
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import io
import os
import logging
import asyncio
import random
import re
from PIL import Image, ImageOps
from urllib.parse import urlencode, quote
from cogs.mine import create_onchain_tx

try:
    from dotenv import load_dotenv
    _env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')
    load_dotenv(_env_path, override=True)
except Exception:
    pass

logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(message)s')
logger = logging.getLogger('imagine')

SIZES = {"square": (1024, 1024), "portrait": (768, 1024), "landscape": (1024, 768),
         "wide": (1344, 768), "tall": (768, 1344), "small": (512, 512)}
STYLES = {"anime": "anime illustration", "photo": "photorealistic photography",
          "pixel": "pixel art", "cinematic": "cinematic lighting", "watercolor": "watercolor painting"}


def parse_art(prompt):
    size = SIZES["square"]
    styles = []

    def replace(match):
        nonlocal size
        tag = match[1].lower()
        if tag in SIZES:
            size = SIZES[tag]
        elif tag in STYLES:
            styles.append(STYLES[tag])
        else:
            return match[0]
        return ""

    subject = re.sub(r"\[(\w+)\]", replace, prompt).strip()
    return ", ".join([subject] + styles) if subject else "", size


def fit_size(data, size):
    with Image.open(io.BytesIO(data)) as image:
        if image.size == size:
            return data
        out = io.BytesIO()
        ImageOps.fit(image, size).save(out, "PNG")
        return out.getvalue()

POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "")
POLLINATIONS_API_URL = "https://gen.pollinations.ai/image/"

# Paid models (nanobanana/seedream/gptimage/klein) cost real money per call to
# Pollinations, and a command generates 4 of them — without a cooldown or an
# in-bot cost, /imagine was the only economy feature in this bot with zero
# spam/cost control (everything else — mine, airdrop, tiprain — costs
# something or has a cooldown). Both are env-configurable so the actual price
# can be tuned to match real Pollinations billing.
IMAGINE_COOLDOWN_SECONDS = int(os.getenv("IMAGINE_COOLDOWN_SECONDS", "30"))
PAID_MODEL_COST_TOKEN = os.getenv("IMAGINE_PAID_COST_TOKEN", "NOVO")
PAID_MODEL_COST = float(os.getenv("IMAGINE_PAID_COST", "20"))

TEMPESTVI_MODELS = [
    {
        "key": "flux",
        "name": "Flux",
        "emoji": "\U0001f525",
        "color": 0xFF4757,
        "description": "High Quality | Best Overall",
        "api_model": "flux",
        "free": True,
    },
    {
        "key": "zimage",
        "name": "Z-Image",
        "emoji": "\U0001f5bc\ufe0f",
        "color": 0x70A1FF,
        "description": "Fast & Clean | Anime Style",
        "api_model": "zimage",
        "free": True,
    },
    {
        "key": "kontext",
        "name": "Kontext",
        "emoji": "\u2728",
        "color": 0x9B59B6,
        "description": "In-context Editing | Creative",
        "api_model": "kontext",
        "free": True,
    },
    {
        "key": "nanobanana",
        "name": "NanoBanana",
        "emoji": "\U0001f34c",
        "color": 0xFFA502,
        "description": "Creative & Unique (Paid)",
        "api_model": "nanobanana",
        "free": False,
    },
    {
        "key": "seedream",
        "name": "Seedream",
        "emoji": "\U0001f31f",
        "color": 0xFFD700,
        "description": "Text & Art (Paid)",
        "api_model": "seedream",
        "free": False,
    },
    {
        "key": "gptimage",
        "name": "GPT Image",
        "emoji": "\U0001f916",
        "color": 0x00D9FF,
        "description": "OpenAI Quality (Paid)",
        "api_model": "gptimage",
        "free": False,
    },
    {
        "key": "klein",
        "name": "Klein",
        "emoji": "\U0001f4a0",
        "color": 0x2ED573,
        "description": "FLUX.2 Klein 4B (Paid)",
        "api_model": "klein",
        "free": False,
    },
]

MODELS = {m["key"]: m for m in TEMPESTVI_MODELS}
MAX_RETRIES = 3


class Imagine(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def get_model_info(self, model_key):
        return MODELS.get(model_key, TEMPESTVI_MODELS[0])

    def _has_valid_key(self):
        return bool(POLLINATIONS_API_KEY and POLLINATIONS_API_KEY.strip())

    async def _charge_paid_model(self, user_id: str) -> bool:
        """Atomically deducts PAID_MODEL_COST for a paid-model generation.
        Returns True if the balance was sufficient and deducted."""
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.bot.wallets_collection.find_one_and_update(
                {"user_id": user_id, PAID_MODEL_COST_TOKEN: {"$gte": PAID_MODEL_COST}},
                {"$inc": {PAID_MODEL_COST_TOKEN: -PAID_MODEL_COST}},
            ),
        )
        if result is None:
            return False
        try:
            await create_onchain_tx(
                loop, self.bot.transactions_collection,
                tx_type="imagine", from_addr=user_id, to_addr="IMAGINE_POOL",
                token_symbol=PAID_MODEL_COST_TOKEN, amount=PAID_MODEL_COST, precision=6,
                description="Paid AI image model usage",
            )
        except Exception as e:
            logger.warning(f"On-chain log for imagine charge failed: {e}")
        return True

    async def _refund_paid_model(self, user_id: str):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.bot.wallets_collection.update_one(
                {"user_id": user_id}, {"$inc": {PAID_MODEL_COST_TOKEN: PAID_MODEL_COST}}
            ),
        )

    async def generate_image(self, prompt, model_key="flux", seed=None, size=(1024, 1024)):
        model = self.get_model_info(model_key)
        model_name = model["api_model"]
        has_key = self._has_valid_key()
        is_free = model.get("free", False)
        actual_seed = seed if seed else random.randint(1000, 999999)
        encoded_prompt = quote("Use English for any new lettering. " + prompt, safe="")

        last_error = None
        # Pollinations now requires auth (Authorization header or ?key=) on most
        # requests, including plain/free models - the old anonymous fallback
        # gets 401'd almost immediately. Always attach the key when we have one.
        headers = {"Authorization": f"Bearer {POLLINATIONS_API_KEY}"} if has_key else None

        async def try_model(target_model_name, full_params):
            nonlocal last_error
            if full_params:
                params = {"model": target_model_name, "width": size[0], "height": size[1], "nologo": "true", "seed": actual_seed}
                url = f"{POLLINATIONS_API_URL}{encoded_prompt}?{urlencode(params)}"
            else:
                url = f"{POLLINATIONS_API_URL}{encoded_prompt}?model={target_model_name}"
            data, err = await self._fetch_image(url, headers=headers)
            if err:
                last_error = err
            if data:
                try:
                    return await asyncio.to_thread(fit_size, data, size)
                except Exception:
                    last_error = "Invalid image"
                    return None
            return data

        # Strategy 1: requested model, authenticated, full quality params
        logger.info("Generating with %s, seed=%s", model_name, actual_seed)
        image_data = await try_model(model_name, full_params=True)
        if image_data is not None:
            return image_data, model

        # Strategy 2: requested model again, simpler params (in case width/height/
        # nologo/seed are what's rejected, e.g. cached-prompt free tier quirks)
        if is_free:
            logger.info("Retrying with %s", model_name)
            image_data = await try_model(model_name, full_params=False)
            if image_data is not None:
                return image_data, model

        # Strategy 3: if a non-flux model failed, fall back to flux (still authenticated)
        if model_key != "flux":
            logger.info("Trying flux fallback")
            image_data = await try_model("flux", full_params=True)
            if image_data is not None:
                return image_data, self.get_model_info("flux")
            image_data = await try_model("flux", full_params=False)
            if image_data is not None:
                return image_data, self.get_model_info("flux")

        if last_error:
            return None, f"Pollinations API error: {last_error}"
        return None, "All generation methods failed. The free tier may be rate-limited. Set a valid POLLINATIONS_API_KEY in .env with credits."

    async def _fetch_image(self, url, headers=None, retries=MAX_RETRIES):
        """Returns (image_bytes, None) on success, or (None, error_detail) on failure."""
        last_error = None
        for attempt in range(retries):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=120)) as response:
                        ct = response.headers.get("Content-Type", "")
                        if response.status == 200 and "image" in ct:
                            image_data = await response.read()
                            logger.info(f"[OK] Got image: {len(image_data)} bytes (attempt {attempt+1})")
                            return image_data, None
                        elif response.status in (401, 402):
                            detail = await self._extract_error_detail(response)
                            last_error = f"{response.status} {detail}".strip()
                            logger.warning(f"[Auth] {last_error} on attempt {attempt+1}")
                            return None, last_error
                        elif response.status == 429:
                            last_error = "429 rate limited"
                            wait = 2 ** (attempt + 1)
                            logger.warning(f"[RateLimit] 429 on attempt {attempt+1}, waiting {wait}s")
                            await asyncio.sleep(wait)
                            continue
                        else:
                            detail = await self._extract_error_detail(response)
                            last_error = f"{response.status} {detail}".strip()
                            logger.error(f"[Error] {last_error} on attempt {attempt+1}")
                            if attempt < retries - 1:
                                await asyncio.sleep(2)
                                continue
                            return None, last_error
            except asyncio.TimeoutError:
                last_error = "timeout"
                logger.warning(f"[Timeout] attempt {attempt+1}")
                if attempt < retries - 1:
                    await asyncio.sleep(2)
                    continue
                return None, last_error
            except Exception as e:
                last_error = str(e)
                logger.error(f"[Exception] {e}")
                if attempt < retries - 1:
                    await asyncio.sleep(2)
                    continue
                return None, last_error
        return None, last_error

    async def _extract_error_detail(self, response):
        try:
            data = await response.json(content_type=None)
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    return err.get("message", "")
                return data.get("message", "") or str(err or "")
        except Exception:
            pass
        return ""

    @commands.hybrid_command(name="imagine", description="Generate images with AI")
    @owner_cooldown(1, IMAGINE_COOLDOWN_SECONDS, commands.BucketType.user)
    async def imagine(self, ctx: commands.Context, *, full_prompt: str = None):
        if not full_prompt:
            ctx.command.reset_cooldown(ctx)
            await ctx.send("Please provide a prompt! Usage: `/imagine a beautiful sunset`")
            return

        model_key = "flux"
        prompt = full_prompt

        model_tags = {
            "[flux]": "flux",
            "[zimage]": "zimage",
            "[kontext]": "kontext",
            "[nanobanana]": "nanobanana",
            "[seedream]": "seedream",
            "[gptimage]": "gptimage",
            "[klein]": "klein",
        }

        for tag, mkey in model_tags.items():
            if tag.lower() in prompt.lower():
                model_key = mkey
                prompt = prompt.replace(tag, "").replace(tag.upper(), "").strip()
                break

        negative_prompt = ""
        if "###" in prompt:
            parts = prompt.split("###")
            prompt = parts[0].strip()
            negative_prompt = parts[1].strip() if len(parts) > 1 else ""

        prompt, size = parse_art(prompt)
        if not prompt:
            ctx.command.reset_cooldown(ctx)
            return await ctx.send("Example: `imagine [wide] [anime] sunset`")
        model = self.get_model_info(model_key)
        is_paid = not model.get("free", False)

        # Paid model requested but no key configured — fall back to Flux
        # up front instead of burning a failed paid attempt first.
        if is_paid and not self._has_valid_key():
            await ctx.send(f"⚠️ {model['name']} needs a paid API key that isn't configured — using Flux instead.", ephemeral=True)
            model_key = "flux"
            model = self.get_model_info("flux")
            is_paid = False

        user_id = str(ctx.author.id)
        charged = False
        if is_paid:
            charged = await self._charge_paid_model(user_id)
            if not charged:
                ctx.command.reset_cooldown(ctx)
                await ctx.send(
                    f"❌ Insufficient {PAID_MODEL_COST_TOKEN} balance — {model['name']} costs "
                    f"**{PAID_MODEL_COST} {PAID_MODEL_COST_TOKEN}** per generation.",
                    ephemeral=True,
                )
                return

        await ctx.defer()

        embed = discord.Embed(
            title=f"{model['emoji']} {model['name']}",
            description=f"Generating 4 images...\nPrompt: `{prompt[:100]}`",
            color=discord.Color(model['color']),
        )
        msg = await ctx.send(embed=embed)

        # All 4 generated concurrently instead of one-by-one — cuts wall time
        # from ~4x a single generation down to whichever of the 4 is slowest.
        progress_lock = asyncio.Lock()
        completed = 0

        async def _generate_one():
            nonlocal completed
            data, result = await self.generate_image(prompt, model_key, size=size)
            async with progress_lock:
                completed += 1
                try:
                    await msg.edit(embed=discord.Embed(
                        title=f"{model['emoji']} {model['name']}",
                        description=f"Generated {completed}/4 images...\nPrompt: `{prompt[:100]}`",
                        color=discord.Color(model['color']),
                    ))
                except Exception:
                    pass
            return data, result

        gen_results = await asyncio.gather(*(_generate_one() for _ in range(4)))

        images = []
        used_fallback = False
        first_error = None
        for data, result in gen_results:
            if data is None:
                if first_error is None:
                    first_error = result if isinstance(result, str) else "Unknown error"
                continue
            actual_model = result if not isinstance(result, str) else model
            if actual_model.get("key") != model.get("key"):
                used_fallback = True
            images.append(data)

        if not images:
            if charged:
                await self._refund_paid_model(user_id)
            error_embed = discord.Embed(
                title="Generation Failed",
                description=f"Error: {first_error or 'Unknown error'}",
                color=discord.Color.red(),
            )
            await msg.edit(embed=error_embed)
            return

        # Built straight from the in-memory bytes — no temp files on disk,
        # so there's nothing to clean up (and nothing to leak on a partial
        # failure, unlike the old write-to-./temp_images/-then-delete flow).
        files = [discord.File(fp=io.BytesIO(d), filename=f"image_{i+1}.png") for i, d in enumerate(images)]

        fallback_note = " (fallback from paid model)" if used_fallback else ""
        partial_note = f"\n⚠️ {4 - len(images)} of 4 failed: {first_error}" if len(images) < 4 else ""
        final_embed = discord.Embed(
            title=f"{model['emoji']} {model['name']} - Complete!{fallback_note}",
            description=f"**Prompt:** `{prompt}`{partial_note}\n\nYour {len(images)} Image(s):",
            color=discord.Color(model['color']),
        )

        await msg.delete()
        await ctx.send(embed=final_embed, files=files)

    @imagine.error
    async def imagine_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", ephemeral=True)
        else:
            raise error

    @commands.hybrid_command(name="imagine_models", description="View available AI models")
    async def imagine_models(self, ctx: commands.Context):
        has_key = self._has_valid_key()

        embed = discord.Embed(
            title="Available AI Models",
            description="Use tags like [flux], [zimage], [kontext] to select a model.",
            color=discord.Color.from_rgb(88, 101, 242),
        )

        for model in TEMPESTVI_MODELS:
            if model.get("free"):
                embed.add_field(
                    name=f"{model['emoji']} {model['name']} (Free)",
                    value=f"{model['description']}\n`[{model['key']}]`",
                    inline=False,
                )
            else:
                status = "Key loaded" if has_key else "NEEDS KEY"
                embed.add_field(
                    name=f"{model['emoji']} {model['name']} ({status})",
                    value=f"{model['description']}\n`[{model['key']}]`",
                    inline=False,
                )

        embed.add_field(
            name="Usage",
            value="Sizes: " + ", ".join(SIZES) + "\nStyles: " + ", ".join(STYLES) +
                  "\n```\n/imagine [flux] [wide] [anime] a dragon\n/imagine [portrait] [photo] a city\n```",
            inline=False,
        )

        key_status = "API Key: Loaded" if has_key else "API Key: Not set (free tier - may be limited)"
        embed.set_footer(text=f"DTEMPEST AI | {key_status}")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(Imagine(bot))
