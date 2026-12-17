"""Create copy-ready, English announcement variants for each DTEMPEST platform."""
import io
import re
from html import escape as html_escape
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands


MAX_SOURCE_LENGTH = 1600
TWITCH_MAX_LENGTH = 450


def clean_text(value: str) -> str:
    """Collapse whitespace while retaining words from a Markdown announcement."""
    value = re.sub(r"[`*_>#]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def shorten(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    shortened = value[: limit - 1].rsplit(" ", 1)[0].rstrip(".,;: ")
    return f"{shortened}…"


def split_announcement(message: str) -> tuple[str, str]:
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    first_line = clean_text(lines[0]) if lines else clean_text(message)
    title = shorten(first_line, 90)
    body = "\n".join(lines[1:]).strip() if len(lines) > 1 else message.strip()
    if clean_text(body) == title:
        body = message.strip()
    return title, body


def valid_link(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlparse(value.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return value.strip()


def build_variants(message: str, link: str | None = None) -> dict[str, str]:
    """Adapt one announcement to four platform-appropriate English formats."""
    title, body = split_announcement(message)
    plain_body = clean_text(body)
    safe_link = valid_link(link)
    link_line = f"\n\n🔗 Learn more: {safe_link}" if safe_link else ""

    discord_version = f"📣 **{title}**\n\n{body}{link_line}"
    telegram_link = f'\n\n🔗 <a href="{html_escape(safe_link, quote=True)}">Learn more</a>' if safe_link else ""
    telegram_version = f"📣 <b>{html_escape(title)}</b>\n\n{html_escape(body)}{telegram_link}"

    twitch_prefix = f"📣 {title} — "
    twitch_suffix = f" | {safe_link}" if safe_link else ""
    twitch_room = max(20, TWITCH_MAX_LENGTH - len(twitch_prefix) - len(twitch_suffix))
    twitch_version = f"{twitch_prefix}{shorten(plain_body, twitch_room)}{twitch_suffix}"

    reddit_body = (
        f"## {title}\n\n"
        f"{body}\n\n"
        "Please share your questions or feedback below."
        f"{link_line}"
    )
    return {
        "Discord": discord_version,
        "Telegram": telegram_version,
        "Twitch": twitch_version,
        "Reddit title": shorten(title, 300),
        "Reddit body": reddit_body,
    }


class AnnouncementAdapter(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="announceadapt", description="Adapt an English announcement for Discord, Telegram, Twitch and Reddit")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        announcement="The English announcement to adapt",
        link="Optional HTTPS link for more details"
    )
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def announceadapt(self, ctx: commands.Context, *, announcement: str, link: str = None):
        """Create platform-ready copy without publishing anything automatically."""
        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=True)

        message = announcement.strip()
        if not message:
            await ctx.send("❌ Please provide an announcement in English.", ephemeral=True)
            return
        if len(message) > MAX_SOURCE_LENGTH:
            await ctx.send(f"❌ Keep the announcement under {MAX_SOURCE_LENGTH} characters.", ephemeral=True)
            return
        if link and not valid_link(link):
            await ctx.send("❌ The optional link must be a valid `https://` URL.", ephemeral=True)
            return

        variants = build_variants(message, link)
        copy_ready = "\n\n".join(
            (
                "DCORE MULTI-CHANNEL ANNOUNCEMENT — COPY-READY",
                "\n[DISCORD]\n" + variants["Discord"],
                "\n[TELEGRAM — HTML]\n" + variants["Telegram"],
                "\n[TWITCH CHAT]\n" + variants["Twitch"],
                "\n[REDDIT TITLE]\n" + variants["Reddit title"],
                "\n[REDDIT BODY — MARKDOWN]\n" + variants["Reddit body"],
            )
        )
        file = discord.File(
            io.BytesIO(copy_ready.encode("utf-8")),
            filename="dcore-announcement-variants.txt",
        )
        embed = discord.Embed(
            title="📣 Multi-Channel Announcement Ready",
            description="Your English, copy-ready variants are attached. Nothing has been posted automatically.",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Discord", value=f"Rich Markdown • {len(variants['Discord'])} characters", inline=True)
        embed.add_field(name="Telegram", value=f"HTML formatting • {len(variants['Telegram'])} characters", inline=True)
        embed.add_field(name="Twitch", value=f"Short chat copy • {len(variants['Twitch'])} characters", inline=True)
        embed.add_field(name="Reddit", value="Formal title and Markdown body", inline=False)
        embed.set_footer(text="Review each version before publishing.")
        await ctx.send(embed=embed, file=file, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(AnnouncementAdapter(bot))
