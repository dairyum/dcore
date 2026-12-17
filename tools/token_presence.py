"""Rotate public USD quotes without coupling presence to service heartbeats."""
import asyncio
import logging
from decimal import Decimal

import discord

from price import get_token_price, WAX_TOKENS
from tools.wax_prices import positive_price

log = logging.getLogger(__name__)
STATUS_TOKENS = ('DTEM', 'SHIT', 'NOVO', 'BGT', 'KNFE')


def find_status_token(tokens, symbol):
    # Prefer an exact configured symbol; support the common KNFE/NKFE spelling.
    for candidate in (symbol, 'NKFE') if symbol == 'KNFE' else (symbol,):
        matches = [token for token in tokens if str(token.get('symbol', '')).upper() == candidate]
        if matches:
            return next((token for token in matches if token.get('blockchain', 'wax').lower() == 'wax'), matches[0])
    if symbol in WAX_TOKENS:
        return {'symbol': symbol, 'blockchain': 'wax'}
    return None


def price_status(symbol, value):
    price = positive_price(value)
    if not price:
        return f'{symbol} | Price unavailable'
    # Eight significant digits preserve tiny prices without displaying $0.00.
    amount = format(Decimal(f'{price:.8g}'), 'f')
    if '.' in amount:
        amount = amount.rstrip('0').rstrip('.')
    if len(amount) > 35:
        amount = f'{price:.7g}'
    return f'{symbol}: ${amount} USD'


async def rotate_token_presence(bot):
    index = getattr(bot, '_token_presence_index', 0) % len(STATUS_TOKENS)
    requested = STATUS_TOKENS[index]
    bot._token_presence_index = (index + 1) % len(STATUS_TOKENS)
    token = find_status_token(getattr(bot, 'tokens', []), requested)
    symbol = token['symbol'].upper() if token else requested
    value = 0
    if token:
        try:
            value = await asyncio.wait_for(get_token_price(token), timeout=20)
        except Exception:
            log.warning('Presence price unavailable for %s', symbol, exc_info=True)
    try:
        await bot.change_presence(activity=discord.Activity(
            type=discord.ActivityType.watching, name=price_status(symbol, value)))
    except discord.HTTPException:
        log.warning('Could not update token presence', exc_info=True)
