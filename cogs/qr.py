# cogs/qr.py - Generador de codigos QR (Pillow + qrcode)
import io
import logging

import discord
from discord.ext import commands
from discord import app_commands

logger = logging.getLogger(__name__)

MAX_QR_TEXT = 500


class QRGenerator(commands.Cog):
    """Genera codigos QR a partir de texto o URLs."""

    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="qr", description="Generate a QR code from text or a URL")
    @app_commands.describe(
        text="Text or URL to encode (max 500 chars)",
        size="QR module size in pixels (4-24, default 10)"
    )
    async def qr(self, ctx: commands.Context, text: str, size: int = 10):
        text = (text or "").strip()
        if not text:
            await ctx.send("❌ Please provide some text or a URL to encode.", ephemeral=True)
            return

        if len(text) > MAX_QR_TEXT:
            await ctx.send(f"❌ Text is too long. Maximum is {MAX_QR_TEXT} characters.", ephemeral=True)
            return

        size = max(4, min(24, size or 10))

        try:
            import qrcode
            from qrcode.constants import ERROR_CORRECT_M
        except ImportError:
            await ctx.send("❌ The `qrcode` library is not installed. Run `pip install qrcode`.", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)

        try:
            qr = qrcode.QRCode(
                version=None,
                error_correction=ERROR_CORRECT_M,
                box_size=size,
                border=4,
            )
            qr.add_data(text)
            qr.make(fit=True)

            img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            buffer = io.BytesIO()
            img.save(buffer, format="PNG")
            buffer.seek(0)
        except Exception as e:
            logger.error(f"QR generation error: {e}")
            await ctx.send(f"❌ Failed to generate QR code: {e}", ephemeral=True)
            return

        preview = text[:200].replace("`", "\\`")
        if len(text) > 200:
            preview += "..."

        embed = discord.Embed(
            title="📱 QR Code Generated",
            description=f"**Encoded:**\n`{preview}`",
            color=0x00BFFF,
        )
        embed.set_image(url="attachment://qrcode.png")
        if text.startswith(("http://", "https://")):
            embed.add_field(name="🔗 Link", value=f"[Open link]({text})", inline=False)
        embed.set_footer(text=f"DTEMPEST Utility | {len(text)} chars | {size}px")

        await ctx.send(embed=embed, file=discord.File(buffer, filename="qrcode.png"), ephemeral=True)


async def setup(bot):
    await bot.add_cog(QRGenerator(bot))
