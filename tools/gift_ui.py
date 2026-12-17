"""Illustrated receipts for gifts; presentation never moves wallet funds."""
import asyncio
import logging
from functools import lru_cache
from io import BytesIO

import discord
from PIL import Image, ImageDraw

from tools.faucet_card_gen import ROOT, _font, _fit_font, quantity_text
from tools.help_branding import DASHBOARD_URL, emoji

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _background():
    with Image.open(ROOT / 'assets/gift/gift-background.jpg') as image:
        return image.convert('RGBA')


def _message_lines(draw, message, width=535):
    lines, line = [], ''
    # Break by character as well as spaces so long unbroken messages cannot overflow.
    for char in ' '.join(message.split()):
        if draw.textlength(line + char, font=_font(21)) > width:
            lines.append(line.rstrip())
            line = char.lstrip()
        else:
            line += char
    if line:
        lines.append(line)
    if len(lines) > 3:
        lines = lines[:3]
        lines[-1] = lines[-1][:-3] + '...'
    return lines


def render_gift_card(sender, recipient, amount, symbol, precision, message):
    image = _background().copy()
    panel = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((30, 28, 633, 451), radius=20,
                           fill=(5, 10, 29, 234), outline='#9471c6', width=2)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.line((55, 60, 84, 60), fill='#ffd67c', width=4)
    draw.text((99, 44), 'DCORE / A GIFT FOR YOU', font=_font(23), fill='#c9d7ff')
    value = '+' + quantity_text(amount, precision)
    draw.text((49, 92), value, font=_fit_font(draw, value, 76, 550, True), fill='#effbff')
    draw.text((55, 179), symbol, font=_fit_font(draw, symbol, 30, 535, True), fill='#ffda87')
    for y, label in ((231, f'FROM  {sender}'), (267, f'TO      {recipient}')):
        draw.text((55, y), label, font=_fit_font(draw, label, 23, 535), fill='#c9dcff')
    draw.rounded_rectangle((54, 319, 606, 426), radius=12, fill='#1d1635', outline='#665080')
    for index, line in enumerate(_message_lines(draw, message or 'A little gift to make your day!')):
        draw.text((66, 330 + index * 28), line, font=_font(21), fill='#f1e5ff')
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    buffer.seek(0)
    return buffer


def gift_embed(sender, recipient, amount, symbol, precision, message):
    embed = discord.Embed(title='GIFT · A little something for you', color=0xC47AFF,
        description=f'{sender.mention} sent a gift to {recipient.mention}!')
    embed.add_field(name='You received', value=f'**+{quantity_text(amount, precision)} {symbol}**', inline=False)
    note = discord.utils.escape_markdown(discord.utils.escape_mentions(message or 'A little gift to make your day!'))
    embed.add_field(name='Personal message', value=note, inline=False)
    embed.set_footer(text='DCORE · Tokens delivered to your wallet')
    return embed


async def send_gift_card(ctx, recipient, amount, symbol, precision, message):
    embed = gift_embed(ctx.author, recipient, amount, symbol, precision, message)
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label='Open dashboard', url=DASHBOARD_URL,
                                   emoji=emoji(ctx.bot, 'faucet_balance')))
    mentions = discord.AllowedMentions(users=[ctx.author, recipient], roles=False, everyone=False, replied_user=False)
    file = None
    try:
        try:
            buffer = await asyncio.to_thread(render_gift_card, ctx.author.display_name,
                recipient.display_name, amount, symbol, precision, message)
            file = discord.File(buffer, filename='dcore-gift.png')
            embed.set_image(url='attachment://dcore-gift.png')
        except Exception:
            log.exception('Gift artwork unavailable; sending text receipt')
        kwargs = dict(content=f'{recipient.mention} 🎁', embed=embed, view=view, allowed_mentions=mentions)
        try:
            sent = await ctx.send(**kwargs, **({'file': file} if file else {}))
        except discord.Forbidden:
            if not file:
                raise
            embed.set_image(url=None)
            sent = await ctx.send(**kwargs)
        dm_embed = embed.copy()
        attachments = getattr(sent, 'attachments', [])
        dm_embed.set_image(url=attachments[0].url if attachments else None)
        return dm_embed
    except discord.HTTPException:
        log.exception('Gift transferred but channel receipt could not be sent')
        embed.set_image(url=None)
        return embed
    finally:
        if file:
            file.close()
