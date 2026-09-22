# cogs/compensate.py - Acreditacion manual de tokens (Admin only)
import asyncio
import math
import logging
from datetime import datetime, timezone

import discord
from discord.ext import commands
from discord import app_commands

from cogs.mine import create_onchain_tx

logger = logging.getLogger(__name__)

ADMIN_IDS = {1005571216679112775, 1336351686167629967}
MAX_COMPENSATE = 1_000_000_000


class CompensateConfirmView(discord.ui.View):
    """Vista de confirmacion antes de acreditar tokens."""

    def __init__(self, author):
        super().__init__(timeout=60.0)
        self.author = author
        self.value = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.green, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            return
        self.value = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            return
        self.value = False
        self.stop()
        await interaction.response.defer()


class Compensate(commands.Cog):
    """Acreditacion manual de tokens a un usuario (solo admins)."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def tokens(self):
        return getattr(self.bot, "tokens", [])

    def is_admin(self, user_id):
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return False
        if uid in ADMIN_IDS:
            return True
        admin_id = getattr(self.bot, "admin_id", None)
        return admin_id is not None and uid == int(admin_id)

    def format_amount(self, amount, precision=8):
        if amount == 0:
            return "0.0"
        formatted = f"{amount:.{precision}f}"
        if '.' in formatted:
            formatted = formatted.rstrip('0').rstrip('.')
        return formatted or "0.0"

    @commands.command(name="comp", aliases=["compensate"], description="[ADMIN] Credit tokens manually to a user's wallet")
    @app_commands.describe(
        user="User to compensate (mention or ID)",
        token="Token symbol (WAX, DTEM, DTX, etc)",
        amount="Amount to credit",
        reason="Optional reason (shown in the log)"
    )
    async def compensate(self, ctx: commands.Context, user: discord.User, token: str, amount: float, reason: str = None):
        """Credita tokens al wallet del usuario (solo admins)."""
        if not self.is_admin(ctx.author.id):
            await ctx.send("❌ You don't have permission to use this command.", ephemeral=True)
            return

        if not isinstance(amount, (int, float)) or not math.isfinite(amount):
            await ctx.send("❌ Amount must be a valid positive number.", ephemeral=True)
            return
        if amount <= 0:
            await ctx.send("❌ Amount must be greater than zero.", ephemeral=True)
            return
        if amount > MAX_COMPENSATE:
            await ctx.send(f"❌ Amount exceeds the maximum of {MAX_COMPENSATE:,.0f}.", ephemeral=True)
            return

        token = token.upper()
        token_info = next((t for t in self.tokens if t.get("symbol", "").upper() == token), None)
        if not token_info:
            supported = ", ".join(t.get("symbol", "") for t in self.tokens[:20]) or "none"
            embed = discord.Embed(
                title="❌ Token Not Found",
                description=f"**{token}** is not a supported token.",
                color=discord.Color.red()
            )
            embed.add_field(name="💡 Supported Tokens", value=f"`{supported}`", inline=False)
            await ctx.send(embed=embed, ephemeral=True)
            return

        precision = token_info.get("precision", 8)
        user_id = str(user.id)

        # Confirmacion antes de acreditar
        confirm_embed = discord.Embed(
            title="⚠️ Confirm Compensation",
            description="Review the details before crediting funds:",
            color=discord.Color.orange(),
            timestamp=datetime.now(timezone.utc)
        )
        confirm_embed.add_field(name="🎯 User", value=f"{user.mention} (`{user_id}`)", inline=True)
        confirm_embed.add_field(name="🪙 Token", value=f"{token_info.get('emoji', '')} **{token}**", inline=True)
        confirm_embed.add_field(name="📊 Amount", value=f"**`{self.format_amount(amount, precision)}`**", inline=True)
        if reason:
            confirm_embed.add_field(name="📝 Reason", value=reason[:200], inline=False)
        confirm_embed.set_footer(text="DTEMPEST Admin Protocol")

        view = CompensateConfirmView(ctx.author)
        msg = await ctx.send(embed=confirm_embed, view=view, ephemeral=True)

        await view.wait()

        if view.value is None:
            await msg.edit(content="⏱️ Timeout. Compensation cancelled.", embed=None, view=None)
            return
        if not view.value:
            await msg.edit(content="❌ Compensation cancelled.", embed=None, view=None)
            return

        await msg.edit(content="⏳ Crediting funds...", embed=None, view=None)

        loop = asyncio.get_event_loop()

        # Acreditacion atomica (igual que los deposit handlers)
        await loop.run_in_executor(
            None,
            lambda: self.bot.wallets_collection.update_one(
                {"user_id": user_id},
                {"$inc": {token: amount}},
                upsert=True
            )
        )

        # Registro on-chain en el explorer
        tx_hash = await create_onchain_tx(
            loop,
            self.bot.transactions_collection,
            tx_type="compensate",
            from_addr=str(ctx.author.id),
            to_addr=user_id,
            token_symbol=token,
            amount=amount,
            precision=precision,
            description=f"Manual compensation by admin {ctx.author.id}" + (f": {reason}" if reason else ""),
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id
        )

        # Log al canal de transacciones
        if hasattr(self.bot, "log_transaction_event"):
            await self.bot.log_transaction_event(user_id, "compensate", token, amount, tx_hash=tx_hash)

        # Notificar al usuario por DM
        try:
            dm_embed = discord.Embed(
                title="💸 Compensation Received",
                description=f"You have received a compensation of **{self.format_amount(amount, precision)} {token}**.",
                color=0x00FF88,
                timestamp=datetime.now(timezone.utc)
            )
            if reason:
                dm_embed.add_field(name="📝 Reason", value=reason[:200], inline=False)
            dm_embed.add_field(name="🔗 Explorer", value=f"[View TX](https://bot.dtempest.site/explore/tx/{tx_hash})", inline=False)
            dm_embed.set_footer(text="DTEMPEST Wallet")
            await user.send(embed=dm_embed)
        except discord.Forbidden:
            logger.debug(f"Cannot DM user {user_id}")
        except Exception as e:
            logger.warning(f"DM error for {user_id}: {e}")

        # Respuesta al admin
        success_embed = discord.Embed(
            title="✅ Compensation Applied",
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        success_embed.add_field(name="🎯 User", value=f"{user.mention} (`{user_id}`)", inline=True)
        success_embed.add_field(name="🪙 Token", value=f"{token_info.get('emoji', '')} **{token}**", inline=True)
        success_embed.add_field(name="📊 Amount", value=f"**`{self.format_amount(amount, precision)}`**", inline=True)
        success_embed.add_field(
            name="🔗 Explorer",
            value=f"[View TX](https://bot.dtempest.site/explore/tx/{tx_hash})",
            inline=False
        )
        success_embed.set_footer(text="DTEMPEST Admin Protocol")
        await ctx.send(embed=success_embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Compensate(bot))
