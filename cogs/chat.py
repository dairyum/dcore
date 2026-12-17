from tools.ratelimit import owner_cooldown
import discord
from discord.ext import commands
from discord import app_commands
import aiohttp
import json
import os
import asyncio
from datetime import datetime, timezone
import logging

# -------------------------------------------------
# Logging
# -------------------------------------------------
logger = logging.getLogger("chat")

# -------------------------------------------------
# Constants
# -------------------------------------------------
# OpenCode Go (opencode.ai) — OpenAI-compatible /chat/completions endpoint.
# Same request/response shape as the prior NVIDIA integration, just a
# different base URL, key, and model id.
OPENCODE_API_URL = "https://opencode.ai/zen/go/v1/chat/completions"
CHAT_MODEL = os.getenv("CHAT_MODEL", "deepseek-v4-flash")
CHAT_TEMPERATURE = float(os.getenv("CHAT_TEMPERATURE", "1"))
CHAT_TOP_P = float(os.getenv("CHAT_TOP_P", "0.95"))
CHAT_MAX_TOKENS = int(os.getenv("CHAT_MAX_TOKENS", "2048"))
# "thinking" models reason before answering — reasoning_effort trades latency
# for answer quality. High effort + a low max_tokens ceiling can cut the
# response off mid-reasoning before it ever writes the final answer, so keep
# CHAT_MAX_TOKENS generous if you raise this.
CHAT_REASONING_EFFORT = os.getenv("CHAT_REASONING_EFFORT", "high")
CHAT_THINKING = os.getenv("CHAT_THINKING", "true").lower() == "true"
CHAT_COOLDOWN_SECONDS = int(os.getenv("CHAT_COOLDOWN_SECONDS", "15"))
CHAT_SYSTEM_PROMPT = (
    "You are DTempestV0, a highly advanced and helpful AI assistant for the "
    "DTempest ecosystem. You provide concise, smart, and technical answers."
)

# How many past turns (user+assistant pairs) are kept and replayed on each
# call so /chat can actually hold a conversation instead of treating every
# message as a one-off — this is what MAX_HISTORY_MESSAGES caps in Mongo.
MAX_HISTORY_PAIRS = 5
MAX_HISTORY_MESSAGES = MAX_HISTORY_PAIRS * 2

# Discord embed descriptions cap at 4096 chars; leave headroom for the
# "**User:** ... **DTempestV0:** " framing so a long completion can never
# make the embed send fail outright.
EMBED_DESC_LIMIT = 4096
PROMPT_DISPLAY_LIMIT = 400


# -------------------------------------------------
# Cog
# -------------------------------------------------
class Chat(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.history = bot.db["chat_history"] if hasattr(bot, "db") else None

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    # -------------------------------------------------
    # Conversation history (MongoDB — survives restarts, unlike an
    # in-memory dict, and this bot already keeps everything else there)
    # -------------------------------------------------
    async def _get_history(self, user_id: str) -> list:
        if self.history is None:
            return []
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(None, lambda: self.history.find_one({"_id": user_id}))
        return doc.get("messages", []) if doc else []

    async def _append_history(self, user_id: str, prompt: str, response: str):
        if self.history is None:
            return
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.history.update_one(
                {"_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                {"role": "user", "content": prompt},
                                {"role": "assistant", "content": response},
                            ],
                            "$slice": -MAX_HISTORY_MESSAGES,
                        }
                    },
                    "$set": {"updated_at": datetime.now(timezone.utc).isoformat()},
                },
                upsert=True,
            ),
        )

    async def _reset_history(self, user_id: str):
        if self.history is None:
            return
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.history.delete_one({"_id": user_id}))

    # -------------------------------------------------
    # OpenCode Go helper (opencode.ai/zen/go — OpenAI-compatible)
    # -------------------------------------------------
    async def get_ai_response(self, prompt: str, history: list = None, system_prompt: str = None, session_id: str = None) -> str:
        """Shared OpenCode Go API call — also used by cogs/aiagent.py so the
        always-on channel participant doesn't duplicate this request/error
        handling, just swaps in its own system_prompt."""
        api_key = os.getenv('OPENCODE_API_KEY')
        if not api_key or api_key == "YOUR_OPENCODE_KEY_HERE":
            return "Error: No valid OpenCode API key found in .env."

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            # OpenCode Go rejects requests without this in practice (verified
            # live — not just the "recommended" the docs suggest). Must stay
            # STABLE per user/channel so their routing/prompt-caching
            # actually works, not a fresh random ID on every call.
            "x-opencode-session": f"dtempest-{session_id or 'default'}",
        }

        messages = [{"role": "system", "content": system_prompt or CHAT_SYSTEM_PROMPT}]
        for turn in (history or []):
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": CHAT_MODEL,
            "messages": messages,
            "temperature": CHAT_TEMPERATURE,
            "top_p": CHAT_TOP_P,
            "max_tokens": CHAT_MAX_TOKENS,
            "chat_template_kwargs": {"thinking": CHAT_THINKING, "reasoning_effort": CHAT_REASONING_EFFORT},
            "stream": False,
        }

        try:
            # "high" reasoning effort can take noticeably longer than a plain
            # completion — a longer timeout than OpenRouter's plain-model 45s
            # avoids cutting the model off mid-thought.
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as session:
                async with session.post(OPENCODE_API_URL, headers=headers, json=payload) as resp:
                    if resp.status != 200:
                        txt = await resp.text()
                        logger.error(f"OpenCode API HTTP {resp.status}: {txt}")
                        return f"Error: API returned status {resp.status}"

                    data = await resp.json()
                    choices = data.get("choices")
                    if not choices:
                        logger.warning(f"OpenCode API empty response: {data}")
                        return "Warning: AI response was empty."

                    message = choices[0].get("message", {}) or {}
                    content = (message.get("content") or "").strip()
                    if not content:
                        # Some "thinking" models put everything in the reasoning
                        # field and leave content empty if cut off early —
                        # fall back to it rather than returning nothing.
                        content = (message.get("reasoning_content") or message.get("reasoning") or "").strip()
                    return content or "Warning: AI response was empty."

        except asyncio.TimeoutError:
            return "Error: Request to OpenCode API timed-out."
        except Exception as e:
            logger.error(f"Unexpected error contacting OpenCode API: {e}")
            return f"Error contacting AI API: {e}"

    # -------------------------------------------------
    # /chat command
    # -------------------------------------------------
    @commands.hybrid_command(
        name="chat",
        description="Talk to DTempestV0 (Powered by Arcee AI).",
    )
    @app_commands.describe(prompt="Your message or question to the AI")
    @commands.guild_only()
    @owner_cooldown(1, CHAT_COOLDOWN_SECONDS, commands.BucketType.user)
    async def chat(self, ctx: commands.Context, *, prompt: str):
        uid = str(ctx.author.id)

        # ---------- Thinking embed ----------
        thinking_embed = discord.Embed(
            title="Processing Protocol…",
            description="**DTempestV0** is analyzing your request.",
            color=0x00BFFF,
            timestamp=datetime.now(timezone.utc)
        ).set_footer(text="DTEMPEST")

        # ---------- Send thinking message ----------
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=thinking_embed)
            msg = await ctx.interaction.original_response()
        else:
            msg = await ctx.send(embed=thinking_embed)

        # ---------- Get AI response (with recent conversation history) ----------
        history = await self._get_history(uid)
        ai_response = await self.get_ai_response(prompt, history, session_id=uid)

        # ---------- Final embed ----------
        if ai_response.startswith(("Error", "Warning")):
            final_embed = discord.Embed(
                title="AI Protocol Failure",
                description=ai_response,
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc)
            )
        else:
            await self._append_history(uid, prompt, ai_response)

            prompt_display = prompt if len(prompt) <= PROMPT_DISPLAY_LIMIT else prompt[:PROMPT_DISPLAY_LIMIT - 1] + "…"
            prefix = f"**User:** {prompt_display}\n\n**DTempestV0:** "
            room_left = EMBED_DESC_LIMIT - len(prefix) - 1
            response_display = ai_response if len(ai_response) <= room_left else ai_response[:room_left - 1] + "…"

            final_embed = discord.Embed(
                title="DTempest Interface",
                description=f"{prefix}{response_display}",
                color=0x00BFFF,
                timestamp=datetime.now(timezone.utc)
            )
            final_embed.set_thumbnail(url="https://i.ibb.co/dYL5x5k/logo.png")

        final_embed.set_footer(text="DTEMPEST")

        # ---------- Edit original message ----------
        try:
            await msg.edit(embed=final_embed)
        except (discord.NotFound, discord.Forbidden) as e:
            logger.warning(f"Could not edit chat response for {uid}: {e}")

    @chat.error
    async def chat_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.CommandOnCooldown):
            desc = f"Slow down — try again in {error.retry_after:.0f}s."
        elif isinstance(error, commands.MissingRequiredArgument):
            desc = "Please provide a protocol prompt!"
        elif isinstance(error, commands.NoPrivateMessage):
            desc = "This interface only works within secure server environments."
        else:
            desc = "Unexpected core failure. Try again later."

        embed = discord.Embed(title="System Error", description=desc, color=discord.Color.red())
        await ctx.send(embed=embed, ephemeral=True)

    # -------------------------------------------------
    # /chat_reset — clears your conversation memory
    # -------------------------------------------------
    @commands.hybrid_command(
        name="chat_reset",
        description="Forget your conversation history with DTempestV0.",
    )
    @commands.guild_only()
    async def chat_reset(self, ctx: commands.Context):
        await self._reset_history(str(ctx.author.id))
        embed = discord.Embed(
            title="Memory Cleared",
            description="**DTempestV0** no longer remembers your previous conversation.",
            color=0x00BFFF,
        )
        await ctx.send(embed=embed, ephemeral=True)

# -------------------------------------------------
# Setup
# -------------------------------------------------
async def setup(bot):
    await bot.add_cog(Chat(bot))
