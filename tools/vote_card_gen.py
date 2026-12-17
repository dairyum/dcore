"""Local DCORE vote artwork with real reward values, without network requests."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from tools.faucet_card_gen import _font, _fit_font, quantity_text

ARTWORK = Path(__file__).resolve().parents[1] / 'assets' / 'vote' / 'vote-background.jpg'


@lru_cache(maxsize=1)
def _background():
    with Image.open(ARTWORK) as image:
        return image.convert('RGBA').resize((1200, 480), Image.Resampling.LANCZOS)


def render_vote_card(username, amount=None, symbol='', network='', precision=8, exempt=False):
    image = _background().copy()
    panel = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((34, 34, 601, 446), radius=20, fill=(5, 10, 29, 224),
                           outline=(82, 97, 176, 175), width=2)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.line((58, 62, 90, 62), fill='#00f0ff', width=4)
    draw.text((103, 45), 'DCORE / VOTE', font=_font(25), fill='#b6c8ff')
    if amount is None:
        draw.text((58, 108), 'YOUR VOTE', font=_font(61, True), fill='#f4fcff')
        draw.text((58, 179), 'POWERS DCORE', font=_font(43, True), fill='#ffcf65')
        for y, number, text in ((264, '01', 'Vote on Top.gg'), (307, '02', 'We verify your vote'), (350, '03', 'Receive your token reward')):
            draw.text((59, y), number, font=_font(22), fill='#00f0ff')
            draw.text((103, y), text, font=_font(22), fill='#d6e5ff')
    else:
        draw.text((59, 105), 'VOTE VERIFIED / REWARD CLAIMED', font=_font(22), fill='#7fffd7')
        value = '+' + quantity_text(amount, precision)
        draw.text((53, 139), value, font=_fit_font(draw, value, 91, 510, True), fill='#f5fcff',
                  stroke_width=1, stroke_fill='#5bd4ff')
        draw.text((59, 239), str(symbol).upper(), font=_fit_font(draw, str(symbol).upper(), 42, 510, True), fill='#ffcf65')
        draw.rounded_rectangle((59, 305, 311, 363), radius=10, fill='#111d37', outline='#2c536e')
        draw.text((73, 308), 'NETWORK', font=_font(14), fill='#85a9ca')
        draw.text((73, 331), network, font=_fit_font(draw, network, 19, 224), fill='#eaf7ff')
        draw.rounded_rectangle((323, 305, 576, 363), radius=10, fill='#241440', outline='#754da9')
        draw.text((337, 308), 'NEXT REWARD', font=_font(14), fill='#c2a5f6')
        draw.text((337, 331), 'READY NOW / OWNER' if exempt else '12H CLAIM INTERVAL', font=_font(18), fill='#83ffe2' if exempt else '#f0e7ff')
    name = ('Thank you, ' if amount is None else 'Credited to ') + str(username)
    draw.text((59, 396), name, font=_fit_font(draw, name, 22, 510), fill='#b6c8e9')
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    buffer.seek(0)
    return buffer
