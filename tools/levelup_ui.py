"""Celebration artwork shared by chat and mining level announcements."""
import asyncio
import logging
from functools import lru_cache
from io import BytesIO

import discord
from PIL import Image, ImageDraw

from tools.faucet_card_gen import ROOT, _font, _fit_font
from tools.help_branding import emoji

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _background():
    with Image.open(ROOT / 'assets/levelup/levelup-background.jpg') as image:
        return image.convert('RGBA').resize((1200, 480), Image.Resampling.LANCZOS)


def render_levelup_card(username, level, rank_name, xp, max_xp, old_level=None):
    image = _background().copy()
    panel = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((34, 30, 622, 450), radius=20,
                           fill=(5, 10, 29, 232), outline='#8474c7', width=2)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.line((58, 64, 91, 64), fill='#ffd477', width=4)
    draw.text((106, 47), 'DCORE / LEVEL UP', font=_font(24), fill='#c1d5ff')
    draw.text((59, 99), 'NEW LEVEL UNLOCKED', font=_font(23), fill='#ffda88')
    value = f'LEVEL {level}'
    draw.text((53, 127), value, font=_fit_font(draw, value, 84, 540, True),
              fill='#f1fbff', stroke_width=1, stroke_fill='#73dcff')
    draw.text((59, 225), str(username),
              font=_fit_font(draw, str(username), 30, 535), fill='#e5e9ff')
    transition = f'LEVEL {old_level}  >  {level}  /  ' if old_level is not None else ''
    label = transition + str(rank_name).upper()
    draw.text((59, 276), label, font=_fit_font(draw, label, 22, 535), fill='#ffda88')
    progress = min(1, max(0, xp / max(1, max_xp)))
    draw.rounded_rectangle((59, 327, 594, 345), radius=9, fill='#202841')
    if progress > 0:
        draw.rounded_rectangle((59, 327, 59 + max(18, int(535 * progress)), 345),
                               radius=9, fill='#40e1f4')
    label = f'{xp:,} / {max_xp:,} XP  /  NEXT LEVEL {level + 1}'
    draw.text((59, 360), label, font=_fit_font(draw, label, 21, 535), fill='#b9d5f5')
    draw.text((59, 406), 'KEEP GOING. YOUR NEXT MILESTONE AWAITS.',
              font=_font(17), fill='#a199cd')
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    buffer.seek(0)
    return buffer


async def prepare_levelup(bot, user, level, rank_name, xp, max_xp, old_level=None):
    """Return an embed and only its referenced attachment; retain text on art failure."""
    embed = discord.Embed(
        title='LEVEL UP · New milestone unlocked', color=0xFFD477,
        description=f'{emoji(bot, "levelup")} {user.mention} reached **Level {level}**!')
    embed.add_field(name='Rank', value=f'**{rank_name}**', inline=True)
    embed.add_field(name='Next level', value=f'**{xp:,} / {max_xp:,} XP**', inline=True)
    embed.set_footer(text='DCORE · Every step counts')
    try:
        buffer = await asyncio.to_thread(render_levelup_card, user.display_name, level,
                                         rank_name, xp, max_xp, old_level)
        filename = 'dcore-level-up.png'
        attachment = discord.File(buffer, filename=filename)
        embed.set_image(url=f'attachment://{filename}')
        return embed, [attachment]
    except Exception:
        log.exception('Could not render level-up artwork; using text announcement')
        return embed, []


async def send_levelup(channel, embed, files):
    try:
        try:
            await channel.send(embed=embed, files=files, delete_after=15)
        except discord.Forbidden:
            if not files:
                raise
            embed.set_image(url=None)
            await channel.send(embed=embed, delete_after=15)
    finally:
        for attachment in files:
            attachment.close()
