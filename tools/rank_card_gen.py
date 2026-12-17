"""DCORE progression profile, using the shared celebration art and rank crest."""
from io import BytesIO
from functools import lru_cache
from urllib.parse import urlparse
import logging

import requests
from PIL import Image, ImageDraw, ImageOps
from tools.faucet_card_gen import ROOT, _font, _fit_font

WIDTH, HEIGHT = 1200, 480
log = logging.getLogger(__name__)


def _fetch_avatar(avatar_url: str, size: int):
    parsed = urlparse(avatar_url)
    # Discord avatars are supplied by display_avatar, never arbitrary remote URLs.
    if parsed.scheme != 'https' or parsed.hostname not in ('cdn.discordapp.com', 'media.discordapp.net'):
        raise ValueError('Expected a Discord avatar URL')
    resp = requests.get(avatar_url, timeout=5, allow_redirects=False,
                        headers={'User-Agent': 'DCORE-RankCard/2.0'})
    resp.raise_for_status()
    with Image.open(BytesIO(resp.content)) as image:
        return ImageOps.fit(image.convert('RGBA'), (size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _artwork():
    with Image.open(ROOT / 'assets/levelup/levelup-background.jpg') as image:
        return image.convert('RGBA').resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _crest():
    with Image.open(ROOT / 'assets/help/emojis/dcore_levelup.png') as image:
        return image.convert('RGBA').resize((100, 100), Image.Resampling.LANCZOS)


def generate_rank_card(username: str, level: int, current_xp: int, max_xp: int,
                       rank: int, avatar_url: str, rank_name='Novice',
                       next_rank_name=None, next_rank_level=None) -> BytesIO:
    card = _artwork().copy()
    panel = Image.new('RGBA', card.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((30, 25, 658, 455), radius=22,
                           fill=(5, 10, 29, 238), outline='#8673d1', width=2)
    card = Image.alpha_composite(card, panel)
    draw = ImageDraw.Draw(card)
    draw.line((52, 57, 81, 57), fill='#42eaff', width=4)
    draw.text((96, 41), 'DCORE / PLAYER PROFILE', font=_font(22), fill='#c6d6ff')
    # Avatar has a visible branded fallback when Discord CDN is unavailable.
    avatar_size = 100
    try:
        avatar = _fetch_avatar(avatar_url, avatar_size)
    except Exception:
        log.debug('Avatar unavailable; using DCORE crest', exc_info=True)
        avatar = _crest().copy()
    mask = Image.new('L', (avatar_size, avatar_size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 99, 99), fill=255)
    draw.ellipse((49, 88, 157, 196), fill='#161e42', outline='#46e5ff', width=3)
    card.paste(avatar, (53, 92), mask)
    draw.text((177, 91), str(username), font=_fit_font(draw, str(username), 33, 450), fill='#f2f8ff')
    label = f'GLOBAL POSITION  #{rank:,}'
    draw.text((179, 142), label, font=_fit_font(draw, label, 20, 446), fill='#95c2ed')
    draw.text((49, 203), f'LEVEL {level}',
              font=_fit_font(draw, f'LEVEL {level}', 65, 360, True), fill='#e9faff')
    card.alpha_composite(_crest(), (523, 196))
    draw.text((54, 280), str(rank_name).upper(),
              font=_fit_font(draw, str(rank_name).upper(), 24, 500), fill='#ffda83')
    progress = min(1.0, max(0.0, current_xp / max_xp)) if max_xp > 0 else 0.0
    draw.rounded_rectangle((54, 327, 629, 347), radius=10, fill='#252945')
    # Clip the fill to the bar, including very small amounts of XP.
    if progress > 0:
        fill = Image.new('RGBA', (575, 20), '#44e1f4')
        clip = Image.new('L', (575, 20), 0)
        ImageDraw.Draw(clip).rounded_rectangle((0, 0, 574, 19), radius=10, fill=255)
        ImageDraw.Draw(clip).rectangle((int(575 * progress), 0, 575, 20), fill=0)
        card.paste(fill, (54, 327), clip)
    label = f'{current_xp:,} / {max_xp:,} XP  /  {progress:.0%}'
    draw.text((54, 360), label, font=_fit_font(draw, label, 21, 575), fill='#c6dcf7')
    remaining = max(0, max_xp - current_xp)
    label = f'{remaining:,} XP TO LEVEL {level + 1}'
    draw.text((54, 398), label, font=_fit_font(draw, label, 17, 575), fill='#8fcee9')
    milestone = (f'NEXT RANK: {next_rank_name.upper()} / LEVEL {next_rank_level}'
                 if next_rank_name and next_rank_level else 'HIGHEST RANK UNLOCKED')
    draw.text((54, 425), milestone, font=_fit_font(draw, milestone, 16, 575), fill='#c1a6f2')
    output = BytesIO()
    card.convert('RGB').save(output, format='PNG', optimize=True)
    output.seek(0)
    return output
