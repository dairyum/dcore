# cogs/aiagent.py - DTEMPEST AI Agent: an activatable, conversational
# participant (not a slash-command-only assistant like /chat).
#
# An admin turns it on for a specific channel; from then on, whenever
# someone @mentions the bot or replies to one of its messages in that
# channel, it reads the recent conversation (not just that one message)
# and replies in plain chat — like another member of the server, not a
# command output. It reuses cogs/chat.py's OpenRouter call so there's one
# place that actually talks to the API, just with its own system prompt
# and its own per-channel rolling conversation buffer.
#
# Deliberately conservative by default to avoid the two failure modes an
# "AI joins chat" feature usually has — spam and runaway API cost:
#   - Off everywhere until an admin explicitly enables a channel.
#   - Only replies when mentioned or replied to, never on every message.
#   - A per-channel cooldown (not per-user) throttles bursts regardless
#     of how many different people are pinging it at once.
import discord
from discord.ext import commands
from discord import app_commands
import os
import time
import asyncio
import logging
from collections import defaultdict, deque
from datetime import datetime, timezone

logger = logging.getLogger("aiagent")

AGENT_SYSTEM_PROMPT = (
    "You are DTempestV0, a friendly and knowledgeable AI participant living inside "
    "a Discord server for the DTempest crypto ecosystem. You're joining an ongoing "
    "group conversation between multiple users, shown below as \"Username: message\" "
    "lines. Reply naturally and concisely like a helpful member of the community "
    "would, not like a formal assistant — a sentence or two is usually enough. Only "
    "address what's relevant to the latest message; don't summarize the whole "
    "conversation back."
)

AGENT_COOLDOWN_SECONDS = int(os.getenv("AIAGENT_COOLDOWN_SECONDS", "8"))
AGENT_CONTEXT_MESSAGES = 12  # rolling window of recent channel messages fed as context
AGENT_REPLY_LIMIT = 1900  # Discord plain-message cap is 2000; leave a little headroom


class AIAgent(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.channels_col = bot.db["ai_agent_channels"] if hasattr(bot, "db") else None
        self.active_channels = set()  # channel_id (str) — cached from Mongo
        self.buffers = defaultdict(lambda: deque(maxlen=AGENT_CONTEXT_MESSAGES))  # channel_id -> recent messages
        self.last_reply_at = {}  # channel_id -> monotonic timestamp, per-channel cooldown
        if self.channels_col is not None:
            self.bot.loop.create_task(self._load_active_channels())

    async def _load_active_channels(self):
        await self.bot.wait_until_ready()
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(self.channels_col.find({"active": True})))
        self.active_channels = {d["_id"] for d in docs}
        logger.info(f"AI agent active in {len(self.active_channels)} channel(s)")

    def _get_chat_cog(self):
        return self.bot.get_cog("Chat")

    # ------------------------------------------------------------------
    # Conversation listener
    # ------------------------------------------------------------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        channel_id = str(message.channel.id)
        if channel_id not in self.active_channels:
            return

        display_name = getattr(message.author, "display_name", message.author.name)
        self.buffers[channel_id].append((display_name, message.clean_content))

        mentioned = self.bot.user in message.mentions
        replied_to_bot = (
            message.reference is not None
            and getattr(message.reference.resolved, "author", None) == self.bot.user
        )
        if not (mentioned or replied_to_bot):
            return

        now = time.monotonic()
        last = self.last_reply_at.get(channel_id, 0.0)
        if now - last < AGENT_COOLDOWN_SECONDS:
            try:
                await message.add_reaction("⏳")
            except discord.HTTPException:
                pass
            return
        self.last_reply_at[channel_id] = now

        chat_cog = self._get_chat_cog()
        if chat_cog is None:
            logger.warning("AI agent triggered but the Chat cog isn't loaded — can't reach OpenRouter.")
            return

        # Strip the mention text (e.g. "<@123456789>") so the model sees clean speech.
        clean_prompt = message.clean_content.replace(f"@{self.bot.user.display_name}", "").strip()
        if not clean_prompt:
            return

        context_lines = [f"{name}: {content}" for name, content in self.buffers[channel_id]]
        conversation_block = "\n".join(context_lines)

        async with message.channel.typing():
            response = await chat_cog.get_ai_response(
                f"Recent conversation:\n{conversation_block}\n\nRespond to the latest message above.",
                history=None,
                system_prompt=AGENT_SYSTEM_PROMPT,
                session_id=f"channel-{channel_id}",
            )

        if response.startswith(("Error", "Warning")):
            logger.warning(f"AI agent reply failed in channel {channel_id}: {response}")
            try:
                await message.add_reaction("⚠️")
            except discord.HTTPException:
                pass
            return

        if len(response) > AGENT_REPLY_LIMIT:
            response = response[:AGENT_REPLY_LIMIT - 1] + "…"

        try:
            sent = await message.reply(response, mention_author=False)
            self.buffers[channel_id].append((self.bot.user.display_name, response))
        except discord.HTTPException as e:
            logger.warning(f"AI agent could not send reply in channel {channel_id}: {e}")

    # ------------------------------------------------------------------
    # Activation commands
    # ------------------------------------------------------------------
    @commands.group(name="ai", description="Turn the AI agent on/off in a channel (Admin only)", invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def ai_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🤖 AI Agent",
                description=(
                    "`/ai on [channel]` — let DTempestV0 join conversations there\n"
                    "`/ai off [channel]` — turn it back off\n"
                    "`/ai status` — list channels where it's active\n\n"
                    f"Once on, mention {self.bot.user.mention} or reply to one of its "
                    "messages in that channel to talk to it."
                ),
                color=discord.Color.blurple(),
            )
            await ctx.send(embed=embed, ephemeral=True)

    @ai_group.command(name="on", description="Turn the AI agent on in a channel")
    @app_commands.describe(channel="Channel to turn it on in (defaults to this one)")
    @commands.has_permissions(administrator=True)
    async def on(self, ctx: commands.Context, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.channels_col.update_one(
                {"_id": str(channel.id)},
                {"$set": {
                    "guild_id": str(ctx.guild.id),
                    "active": True,
                    "activated_by": str(ctx.author.id),
                    "activated_at": datetime.now(timezone.utc).isoformat(),
                }},
                upsert=True,
            ),
        )
        self.active_channels.add(str(channel.id))
        await ctx.send(
            f"✅ AI agent is now **on** in {channel.mention} — mention {self.bot.user.mention} or reply to it to talk.",
            ephemeral=True,
        )

    @ai_group.command(name="off", description="Turn the AI agent off in a channel")
    @app_commands.describe(channel="Channel to turn it off in (defaults to this one)")
    @commands.has_permissions(administrator=True)
    async def off(self, ctx: commands.Context, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None, lambda: self.channels_col.update_one({"_id": str(channel.id)}, {"$set": {"active": False}})
        )
        self.active_channels.discard(str(channel.id))
        self.buffers.pop(str(channel.id), None)
        await ctx.send(f"🔇 AI agent is now **off** in {channel.mention}.", ephemeral=True)

    @ai_group.command(name="status", description="List channels where the AI agent is on")
    @commands.has_permissions(administrator=True)
    async def status(self, ctx: commands.Context):
        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(
            None, lambda: list(self.channels_col.find({"guild_id": str(ctx.guild.id), "active": True}))
        )
        if not docs:
            await ctx.send("The AI agent isn't active in any channel here.", ephemeral=True)
            return
        lines = []
        for d in docs:
            ch = ctx.guild.get_channel(int(d["_id"]))
            lines.append(f"• {ch.mention if ch else d['_id']}")
        embed = discord.Embed(title="🤖 AI Agent — Active Channels", description="\n".join(lines), color=discord.Color.blurple())
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(AIAgent(bot))
