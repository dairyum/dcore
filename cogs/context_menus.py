# cogs/context_menus.py - Menus contextuales (click derecho): Balance, Card, Quote
# Esta build de discord.py no expone user_command/message_command, asi que se
# registran los ContextMenu manualmente sobre el arbol en setup().
import asyncio

import discord
from discord import app_commands
from datetime import datetime, timezone

from tools.embeds import *
from tools.balance_helper import get_user_balance

_bot = None


def _format_balance(amount, precision=6):
    if not amount:
        return "0.0"
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return "0.0"
    if amount == 0:
        return "0.0"
    fp = min(int(precision or 6), 6)
    text = f"{amount:.{fp}f}".rstrip('0').rstrip('.')
    return text if text else "0.0"


async def _balance_embed_for(bot, user: discord.User) -> discord.Embed:
    user_id = str(user.id)
    try:
        wallet_data = await get_user_balance(bot, user_id)
    except Exception:
        wallet_data = {'balances': [], 'total_usd': 0}

    balances = wallet_data.get('balances') or []
    total_usd = wallet_data.get('total_usd') or 0

    embed = discord.Embed(
        title=f"💳 {user.display_name}'s Wallet",
        color=ECONOMY_COLOR,
        timestamp=datetime.now(timezone.utc)
    )

    entries = [b for b in balances if b.get('amount')]
    if not entries:
        embed.description = "This user has no balances yet."
    else:
        lines = []
        for b in entries[:8]:
            amt = _format_balance(b.get('amount'), b.get('precision'))
            usd = b.get('usd_value', 0) or 0
            lines.append(
                f"{b.get('emoji', '')} **{amt}** {b.get('symbol')} — `${usd:,.4f}`"
            )
        embed.description = "\n".join(lines)
        if len(entries) > 8:
            embed.description += f"\n_...and {len(entries) - 8} more_"

    embed.add_field(name="💰 Total Value", value=f"**${total_usd:,.4f}**", inline=False)
    embed.set_author(name=f"{user.display_name} Portfolio", icon_url=user.display_avatar.url)
    embed.set_footer(text="DTEMPEST • Right-click user → Apps → Balance")
    return embed


async def balance_context(interaction: discord.Interaction, user: discord.User):
    await interaction.response.defer(ephemeral=True)
    embed = await _balance_embed_for(_bot, user)
    await interaction.followup.send(embed=embed, ephemeral=True)


async def card_context(interaction: discord.Interaction, user: discord.User):
    await interaction.response.defer(ephemeral=True)
    user_id = str(user.id)
    loop = asyncio.get_event_loop()
    try:
        from tools.card_gen import generate_card
        wallet_data = await get_user_balance(_bot, user_id)
        current_wallet = await loop.run_in_executor(
            None,
            lambda: _bot.wallets_collection.find_one({'user_id': user_id})
        )
        level = current_wallet.get('level', 1) if current_wallet else 1
        card_buffer = await loop.run_in_executor(
            None,
            generate_card, user.display_name, user_id, level,
            wallet_data.get('total_usd', 0), user.display_avatar.url
        )
        card_file = discord.File(card_buffer, filename="dtempest_card.png")
        embed = discord.Embed(
            title=f"💳 {user.display_name}'s ID Card",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_image(url="attachment://dtempest_card.png")
        await interaction.followup.send(embed=embed, file=card_file, ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"❌ Could not generate card: {e}", ephemeral=True)


async def quote_context(interaction: discord.Interaction, message: discord.Message):
    await interaction.response.defer(ephemeral=True)
    content = message.content or "(embed only)"
    embed = discord.Embed(
        title="📌 Message Quote",
        description=content[:1800],
        color=EMBED_COLOR,
        timestamp=datetime.now(timezone.utc)
    )
    embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
    embed.add_field(name="🔗 Link", value=f"[Jump to message]({message.jump_url})", inline=False)
    if message.embeds:
        embed.add_field(name="🖼️ Attached Embeds", value=f"{len(message.embeds)} embedded message(s)", inline=False)
    if message.attachments:
        embed.add_field(name="📎 Attachments", value=f"{len(message.attachments)} file(s)", inline=False)
    embed.set_footer(text="DTEMPEST • Right-click message → Apps → Quote")
    await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot):
    global _bot
    _bot = bot

    menus = [
        app_commands.ContextMenu(name="Balance", callback=balance_context),
        app_commands.ContextMenu(name="Card", callback=card_context),
        app_commands.ContextMenu(name="Quote", callback=quote_context),
    ]
    for menu in menus:
        try:
            bot.tree.remove_command(menu.name)
        except Exception:
            pass
        bot.tree.add_command(menu)
