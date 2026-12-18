"""
Centralized embed constants for DTEMPEST Bot
Ensures consistency across all embeds
"""
import discord

# === COLORS ===
EMBED_COLOR = discord.Color.from_rgb(88, 101, 242)  # Discord Blurple
ACCENT_COLOR = discord.Color.from_rgb(255, 115, 250)  # Vibrant Pink
SUCCESS_COLOR = discord.Color.from_rgb(87, 242, 135)  # Neon Green
ERROR_COLOR = discord.Color.from_rgb(255, 107, 107)  # Red
WARNING_COLOR = discord.Color.from_rgb(255, 193, 7)  # Amber
INFO_COLOR = discord.Color.from_rgb(23, 201, 100)  # Discord Green

# Category-specific colors
ECONOMY_COLOR = discord.Color.from_rgb(255, 215, 0)  # Gold
MINING_COLOR = discord.Color.from_rgb(255, 140, 0)  # Dark Orange
GAMES_COLOR = discord.Color.from_rgb(138, 43, 226)  # Purple
NFT_COLOR = discord.Color.from_rgb(255, 20, 147)  # Deep Pink
TRADING_COLOR = discord.Color.from_rgb(0, 255, 127)  # Spring Green
UTILITY_COLOR = discord.Color.from_rgb(128, 128, 128)  # Gray

# === THUMBNAILS ===
THUMBNAIL_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"
LOGO_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Generic logo
WALLET_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Wallet logo
MINING_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Mining logo
GAMES_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Games logo
NFT_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # NFT logo
TRADING_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Trading logo
TOKEN_URL = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"  # Token logo

# === FOOTER ===
FOOTER_TEXT = "DTEMPEST BOT"
FOOTER_ICON = "https://i.ibb.co/9ZpWt1N/modern-help-emoji.png"

def get_default_embed(title: str = None, description: str = None, color=None):
    """Create a default embed with consistent styling"""
    if color is None:
        color = EMBED_COLOR
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(text=FOOTER_TEXT, icon_url=FOOTER_ICON)
    return embed

def set_embed_thumbnail(embed, thumbnail_type="default"):
    """Set thumbnail based on type"""
    thumbnails = {
        "default": THUMBNAIL_URL,
        "logo": LOGO_URL,
        "wallet": WALLET_URL,
        "mining": MINING_URL,
        "games": GAMES_URL,
        "nft": NFT_URL,
        "trading": TRADING_URL,
        "token": TOKEN_URL
    }
    embed.set_thumbnail(url=thumbnails.get(thumbnail_type, THUMBNAIL_URL))
    return embed

def success_embed(title: str, description: str = None):
    """Create a success embed"""
    embed = get_default_embed(title, description, SUCCESS_COLOR)
    embed.set_thumbnail(url=THUMBNAIL_URL)
    return embed

def error_embed(title: str, description: str = None):
    """Create an error embed"""
    embed = get_default_embed(title, description, ERROR_COLOR)
    embed.set_thumbnail(url=THUMBNAIL_URL)
    return embed

def warning_embed(title: str, description: str = None):
    """Create a warning embed"""
    embed = get_default_embed(title, description, WARNING_COLOR)
    embed.set_thumbnail(url=THUMBNAIL_URL)
    return embed

def info_embed(title: str, description: str = None):
    """Create an info embed"""
    embed = get_default_embed(title, description, INFO_COLOR)
    embed.set_thumbnail(url=THUMBNAIL_URL)
    return embed


# === LOADING STATE (for slow commands: send this first, then .edit() with the real result) ===
async def send_loading(ctx, title: str = "Working on it...", description: str = "Fetching live data, one moment.", ephemeral: bool = False):
    """Sends a plain-text 'loading' line and returns the Message so the
    caller can later `await message.edit(content=None, embed=..., attachments=[...])`
    with the finished result — always pass content=None on that edit so this
    text gets cleared out. Keeps the bot feeling responsive on prefix-invoked
    commands (which don't get Discord's native slash 'thinking...' indicator)."""
    icon = getattr(getattr(ctx, "bot", None), "_help_emojis", {}).get("loading")
    prefix = f"{icon} " if icon else ""
    return await ctx.send(content=f"-# {prefix}{title} — {description}", ephemeral=ephemeral)
