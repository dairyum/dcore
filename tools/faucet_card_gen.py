"""Render real faucet amounts over DCORE's illustrated reward artwork."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ARTWORK = ROOT / 'assets' / 'faucet' / 'reward-background.jpg'
WIDTH, HEIGHT = 1200, 480


def quantity_text(amount, precision=8):
    text = f'{amount:.{precision}f}'
    return text.rstrip('0').rstrip('.') if '.' in text else text


@lru_cache(maxsize=32)
def _font(size, display=False):
    paths = ([ROOT / 'fonts' / 'LilitaOne-Regular.ttf'] if display else []) + [
        Path('C:/Windows/Fonts/segoeuib.ttf'),
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
        Path('/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'),
    ]
    for path in paths:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=1)
def _background():
    with Image.open(ARTWORK) as image:
        return image.convert('RGBA').resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


def _fit_font(draw, text, size, width, display=False):
    while size > 15 and draw.textbbox((0, 0), text, font=_font(size, display))[2] > width:
        size -= 1
    return _font(size, display)


def render_faucet_card(username, amount, symbol, network, precision=8, exempt=False):
    image = _background().copy()
    # A translucent HUD panel keeps real data readable over the illustration.
    panel = Image.new('RGBA', image.size)
    d = ImageDraw.Draw(panel)
    d.rounded_rectangle((34, 34, 601, 446), radius=20, fill=(5, 10, 29, 224),
                        outline=(82, 97, 176, 175), width=2)
    d.line((56, 60, 92, 60), fill='#00f0ff', width=4)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.text((106, 46), 'DCORE / FAUCET', font=_font(23), fill='#b6c8ff')
    draw.rounded_rectangle((395, 46, 576, 80), radius=8, fill='#112e31', outline='#1c8b75')
    draw.text((410, 50), 'REWARD CLAIMED', font=_font(17), fill='#6dffcc')
    draw.text((59, 105), 'YOUR REWARD', font=_font(25), fill='#b6c8e9')
    value = '+' + quantity_text(amount, precision)
    draw.text((53, 137), value, font=_fit_font(draw, value, 91, 510, True),
              fill='#f5fcff', stroke_width=1, stroke_fill='#5bd4ff')
    draw.text((59, 240), str(symbol).upper(), font=_fit_font(draw, str(symbol).upper(), 42, 210, True), fill='#ffcf65')
    draw.rounded_rectangle((59, 306, 311, 363), radius=10, fill='#111d37', outline='#2c536e')
    draw.text((73, 309), 'NETWORK', font=_font(14), fill='#85a9ca')
    draw.text((73, 331), network, font=_fit_font(draw, network, 19, 224), fill='#eaf7ff')
    draw.rounded_rectangle((323, 306, 576, 363), radius=10, fill='#241440', outline='#754da9')
    draw.text((337, 309), 'NEXT CLAIM', font=_font(14), fill='#c2a5f6')
    draw.text((337, 331), 'READY NOW / OWNER' if exempt else 'IN 1 HOUR', font=_font(19), fill='#83ffe2' if exempt else '#f0e7ff')
    user = 'Credited to ' + str(username)
    draw.text((59, 391), user, font=_fit_font(draw, user, 23, 510), fill='#b6c8e9')
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    buffer.seek(0)
    return buffer
