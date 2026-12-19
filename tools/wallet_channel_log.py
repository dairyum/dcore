"""Send deposit and withdrawal notices to the wallet operations channel."""
import asyncio
import logging
from decimal import Decimal

import discord

WALLET_LOG_CHANNEL_ID = 1424262651210367066
log = logging.getLogger(__name__)


async def send_wallet_log(bot, action, user_id, symbol, amount, *, network, tx_id=None,
                          address=None, reference=None):
    title, status, color = (
        (f"{symbol} Deposit", "Credited", discord.Color.green()) if action == "deposit"
        else (f"{symbol} Withdrawal", "Submitted", discord.Color.blue())
    )
    embed = discord.Embed(title=title, color=color, timestamp=discord.utils.utcnow())
    embed.add_field(name="User ID", value=str(user_id), inline=True)
    embed.add_field(name="Amount", value=f"{Decimal(str(amount)):f} {symbol}", inline=True)
    embed.add_field(name="Network", value=network.upper(), inline=True)
    embed.add_field(name="Status", value=status, inline=True)
    if reference:
        embed.add_field(name="Receipt", value=str(reference), inline=False)
    if tx_id:
        embed.add_field(name="TXID", value=str(tx_id)[:1024], inline=False)
    if action == "deposit" and address:
        embed.add_field(name="Address", value=str(address)[:1024], inline=False)

    try:
        async with asyncio.timeout(5):
            channel = bot.get_channel(WALLET_LOG_CHANNEL_ID)
            if channel is None:
                channel = await bot.fetch_channel(WALLET_LOG_CHANNEL_ID)
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except Exception as exc:
        log.warning("Could not send %s log to channel %s (%s)", action,
                    WALLET_LOG_CHANNEL_ID, type(exc).__name__)
        db = getattr(bot, "db", None)
        if db is not None:
            try:
                await asyncio.wait_for(asyncio.to_thread(db["wallet_log_failures"].insert_one, {
                    "created": discord.utils.utcnow(), "action": action, "network": network,
                    "reference": reference, "tx_id": tx_id, "error": type(exc).__name__,
                }), timeout=2)
            except Exception:
                log.warning("Could not store the wallet log failure")
