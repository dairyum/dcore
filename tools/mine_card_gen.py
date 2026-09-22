# tools/mine_card_gen.py - Next-Gen Gaming HUD /mine result card.
# Features dark carbon backdrop, cyber scanline grid, HUD corner brackets,
# glowing kinetic avatar ring, clean token syntax parsing, and dynamic event themes.
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import requests
from io import BytesIO
from urllib.parse import urlparse
import os
import re

WIDTH, HEIGHT = 940, 320

THEMES = {
    'normal': {
        'accent': (0, 229, 255),      # Neon Cyan
        'secondary': (179, 71, 255),  # Electric Violet
        'highlight': (0, 255, 163),   # Emerald
        'glow': (0, 229, 255, 60),
        'bg_top': (8, 12, 20),
        'bg_bot': (14, 18, 30),
    },
    'lucky': {
        'accent': (255, 215, 0),      # Gold
        'secondary': (255, 140, 0),   # Amber
        'highlight': (0, 255, 163),   # Emerald
        'glow': (255, 215, 0, 70),
        'bg_top': (18, 14, 8),
        'bg_bot': (26, 20, 10),
    },
    'overclock': {
        'accent': (255, 0, 180),      # High-voltage Magenta
        'secondary': (157, 78, 221),  # Violet
        'highlight': (0, 229, 255),   # Cyan
        'glow': (255, 0, 180, 70),
        'bg_top': (18, 8, 22),
        'bg_bot': (28, 12, 34),
    }
}


def _get_font(name_list, size):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in name_list:
        for c in [name, os.path.join(base_dir, name), os.path.join(base_dir, 'fonts', name), os.path.join('C:/Windows/Fonts', name)]:
            if os.path.exists(c):
                try:
                    return ImageFont.truetype(c, size)
                except Exception:
                    pass
    return ImageFont.load_default()


def _clean_reward(raw_text, fallback_symbol: str = None):
    text = str(raw_text or '').strip()
    # 1. Cleans Discord custom emoji <:token_name:id> or <a:token_name:id> to TOKEN_NAME
    text = re.sub(r'<a?:([a-zA-Z0-9_]+):\d+>', r' \1', text)
    # 2. Strip Unicode emojis, pictographs and symbols that cannot be rendered in standard fonts
    text = re.sub(r'[\U00010000-\U0010ffff\u2600-\u27bf\u2300-\u23ff\ufe0f]', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    parts = text.split(' ', 1)
    if len(parts) == 2:
        sym = parts[1].upper().strip()
        if sym:
            return f"{parts[0]} {sym}"
        elif fallback_symbol:
            return f"{parts[0]} {fallback_symbol.upper().strip()}"
    elif len(parts) == 1 and fallback_symbol:
        return f"{parts[0]} {fallback_symbol.upper().strip()}"
    return text.upper()


def _text_w(draw, text, font):
    bbox = draw.textbbox((0, 0), str(text), font=font)
    return bbox[2] - bbox[0]


def _fetch_avatar(avatar_url: str, size: int):
    if not avatar_url:
        return None
    try:
        parsed = urlparse(avatar_url)
        if parsed.scheme not in ('https', 'http'):
            return None
        host = parsed.hostname or ''
        if host in ('localhost', '127.0.0.1', '0.0.0.0') or host.endswith('.local') or host.startswith('169.254.'):
            return None
        resp = requests.get(avatar_url, timeout=3, headers={'User-Agent': 'DTEMPEST-MineCard/2.0'})
        resp.raise_for_status()
        img = Image.open(BytesIO(resp.content)).convert('RGBA')
        return img.resize((size, size), Image.LANCZOS)
    except Exception:
        return None


def generate_mine_card(
    username: str,
    avatar_url: str,
    block_number: int,
    reward_text: str,
    xp_gained: int,
    xp_bonus_text: str,
    streak_days: int,
    streak_milestone: bool,
    level: int,
    current_xp: int,
    max_xp: int,
    level_up: bool = False,
    lucky: bool = False,
    overclock: bool = False,
    token_symbol: str = None,
    **kwargs,
) -> BytesIO:
    theme_key = 'lucky' if lucky else ('overclock' if overclock else 'normal')
    theme = THEMES[theme_key]
    accent = theme['accent']
    secondary = theme['secondary']
    highlight = theme['highlight']

    # 1. Base canvas & deep carbon gradient
    card = Image.new('RGBA', (WIDTH, HEIGHT), (10, 13, 20, 255))
    draw = ImageDraw.Draw(card)
    for y in range(HEIGHT):
        t = y / HEIGHT
        r = int(theme['bg_top'][0] * (1 - t) + theme['bg_bot'][0] * t)
        g = int(theme['bg_top'][1] * (1 - t) + theme['bg_bot'][1] * t)
        b = int(theme['bg_top'][2] * (1 - t) + theme['bg_bot'][2] * t)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b, 255))

    # 2. Cyber scanlines and grid weave
    tex = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    t_draw = ImageDraw.Draw(tex)
    for y in range(0, HEIGHT, 4):
        t_draw.line([(0, y), (WIDTH, y)], fill=(0, 0, 0, 40))
    for x in range(0, WIDTH, 36):
        t_draw.line([(x, 0), (x, HEIGHT)], fill=(*accent, 7))
    for y in range(0, HEIGHT, 36):
        t_draw.line([(0, y), (WIDTH, y)], fill=(*accent, 7))

    # 3. Ambient atmospheric lighting
    glow = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    g_draw.ellipse([25, 35, 265, 275], fill=theme['glow'])
    g_draw.ellipse([WIDTH - 360, -20, WIDTH + 60, 240], fill=(*secondary, 35))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=38))

    card = Image.alpha_composite(card, glow)
    card = Image.alpha_composite(card, tex)

    # 4. Sci-Fi HUD Panel & Chamfered Frame
    hud = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    h_draw = ImageDraw.Draw(hud)
    ch = 18
    poly = [
        (ch, 4), (WIDTH - ch, 4), (WIDTH - 4, ch),
        (WIDTH - 4, HEIGHT - ch), (WIDTH - ch, HEIGHT - 4),
        (ch, HEIGHT - 4), (4, HEIGHT - ch), (4, ch)
    ]
    h_draw.polygon(poly, fill=(16, 22, 32, 160), outline=(*accent, 150))

    # Corner brackets (Tactical HUD)
    c_len = 28
    for corner in [(8, 14, 14, 8, 1, 1), (WIDTH - 8, 14, WIDTH - 14, 8, -1, 1), (8, HEIGHT - 14, 14, HEIGHT - 8, 1, -1), (WIDTH - 8, HEIGHT - 14, WIDTH - 14, HEIGHT - 8, -1, -1)]:
        x1, y1, x2, y2, dx, dy = corner
        h_draw.line([(x1, y1), (x1 + dx * c_len, y1)], fill=(*accent, 255), width=2)
        h_draw.line([(x2, y2), (x2, y2 + dy * c_len)], fill=(*accent, 255), width=2)

    card = Image.alpha_composite(card, hud)
    draw = ImageDraw.Draw(card)

    # 5. Typography System
    f_title = _get_font(['LilitaOne-Regular.ttf', 'segoeuib.ttf'], 30)
    f_hud = _get_font(['consola.ttf', 'segoeuib.ttf'], 13)
    f_badge = _get_font(['LilitaOne-Regular.ttf', 'segoeuib.ttf'], 22)
    f_sub = _get_font(['consola.ttf', 'segoeuib.ttf'], 12)

    # 6. Avatar Socket (Left side)
    av_size = 144
    av_x, av_y = 52, 60

    # Dual kinetic neon ring
    draw.ellipse([av_x - 6, av_y - 6, av_x + av_size + 6, av_y + av_size + 6], outline=(*accent, 220), width=3)
    draw.ellipse([av_x - 11, av_y - 11, av_x + av_size + 11, av_y + av_size + 11], outline=(*secondary, 120), width=1)

    av_img = _fetch_avatar(avatar_url, av_size)
    mask = Image.new('L', (av_size, av_size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, av_size, av_size), fill=255)

    if av_img:
        card.paste(av_img, (av_x, av_y), mask)
    else:
        av_ph = Image.new('RGBA', (av_size, av_size), (22, 28, 42, 255))
        aph_draw = ImageDraw.Draw(av_ph)
        aph_draw.ellipse([0, 0, av_size, av_size], fill=(18, 24, 38))
        aph_draw.text((av_size//2 - 28, av_size//2 - 14), 'MINER', font=f_badge, fill=(*accent, 240))
        card.paste(av_ph, (av_x, av_y), mask)

    # Level badge under avatar
    lvl_str = f'LEVEL {level}'
    lvl_w = _text_w(draw, lvl_str, f_hud) + 26
    lvl_x = av_x + (av_size - lvl_w) // 2
    lvl_y = av_y + av_size + 14
    draw.rounded_rectangle([lvl_x, lvl_y, lvl_x + lvl_w, lvl_y + 26], radius=6, fill=(*highlight, 30), outline=(*highlight, 240), width=2)
    draw.text((lvl_x + 13, lvl_y + 3), lvl_str, font=f_hud, fill=(*highlight, 255))

    # 7. Right Telemetry Column
    tx = av_x + av_size + 42

    # Top Header Telemetry
    draw.text((tx, 26), 'DTEMPEST CORE // BLOCK PROTOCOL', font=f_hud, fill=(130, 160, 190, 220))

    # Block Height Pill (Top right)
    block_text = f'BLOCK #{block_number}'
    bw = _text_w(draw, block_text, f_hud) + 24
    bx = WIDTH - bw - 44
    draw.rounded_rectangle([bx, 22, bx + bw, 48], radius=6, fill=(*accent, 25), outline=(*accent, 180), width=1)
    draw.text((bx + 12, 27), block_text, font=f_hud, fill=(*accent, 255))

    # Event badge (Lucky / Overclock / Level Up) next to block pill
    if lucky or overclock or level_up:
        if lucky:
            eb_text = '🍀 3X CRITICAL DROP'
            eb_col = (255, 215, 0)
        elif overclock:
            eb_text = '⚡ OVERCLOCK +3'
            eb_col = (255, 0, 180)
        else:
            eb_text = '👑 LEVEL UP!'
            eb_col = (0, 255, 163)
        ebw = _text_w(draw, eb_text, f_hud) + 20
        ebx = bx - ebw - 10
        draw.rounded_rectangle([ebx, 22, ebx + ebw, 48], radius=6, fill=(*eb_col, 35), outline=(*eb_col, 220), width=1)
        draw.text((ebx + 10, 27), eb_text, font=f_hud, fill=(*eb_col, 255))

    # Username
    draw.text((tx, 48), username[:24], font=f_title, fill=(255, 255, 255, 255))

    # Mined Reward Section with dynamic scaling
    clean_reward = _clean_reward(reward_text, fallback_symbol=token_symbol)
    hero_size = 42 if len(clean_reward) <= 18 else (34 if len(clean_reward) <= 24 else 28)
    f_hero = _get_font(['LilitaOne-Regular.ttf', 'segoeuib.ttf'], hero_size)

    draw.text((tx, 90), 'MINED REWARD', font=f_hud, fill=(*accent, 220))
    draw.text((tx, 108), clean_reward, font=f_hero, fill=(255, 255, 255, 255))

    # Chips row (XP + Streak)
    cy = 168

    # XP chip
    xp_str = f'+{xp_gained} XP'
    xp_w = _text_w(draw, xp_str, f_badge) + 28
    draw.rounded_rectangle([tx, cy, tx + xp_w, cy + 36], radius=8, fill=(*accent, 25), outline=(*accent, 200), width=2)
    draw.text((tx + 14, cy + 5), xp_str, font=f_badge, fill=(*accent, 255))

    # Streak chip
    sx = tx + xp_w + 14
    st_str = f'🔥 {streak_days}D STREAK'
    st_col = (255, 140, 0) if streak_milestone else (255, 180, 40)
    st_w = _text_w(draw, st_str, f_badge) + 28
    draw.rounded_rectangle([sx, cy, sx + st_w, cy + 36], radius=8, fill=(*st_col, 25), outline=(*st_col, 200), width=2)
    draw.text((sx + 14, cy + 5), st_str, font=f_badge, fill=(*st_col, 255))

    # Subtext (bonuses)
    if xp_bonus_text:
        draw.text((sx + st_w + 16, cy + 9), xp_bonus_text, font=f_sub, fill=(145, 170, 200, 230))

    # XP Progress bar area
    bar_y = 236
    bar_w = WIDTH - tx - 44
    bar_h = 20
    pct = max(0.0, min(1.0, current_xp / max_xp)) if max_xp else 0.0

    draw.text((tx, bar_y - 20), 'XP PROGRESSION', font=f_hud, fill=(130, 155, 185, 220))
    pct_text = f'{current_xp:,} / {max_xp:,} XP ({pct*100:.1f}%)'
    draw.text((tx + bar_w - _text_w(draw, pct_text, f_hud), bar_y - 20), pct_text, font=f_hud, fill=(*highlight, 240))

    # Progress bar trough
    draw.rounded_rectangle([tx, bar_y, tx + bar_w, bar_y + bar_h], radius=6, fill=(16, 22, 34, 255), outline=(255, 255, 255, 35), width=1)

    # Progress bar fill (gradient from accent to highlight)
    fill_w = max(6, int(bar_w * pct))
    for i in range(fill_w):
        t = i / bar_w
        r = int(accent[0] * (1 - t) + highlight[0] * t)
        g = int(accent[1] * (1 - t) + highlight[1] * t)
        b = int(accent[2] * (1 - t) + highlight[2] * t)
        draw.line([(tx + i, bar_y + 2), (tx + i, bar_y + bar_h - 2)], fill=(r, g, b, 255))

    # Segment notches
    for n in range(1, 10):
        nx = tx + int(bar_w * (n / 10))
        draw.line([(nx, bar_y + 2), (nx, bar_y + bar_h - 2)], fill=(10, 14, 22, 180), width=1)

    output = BytesIO()
    card.save(output, format='PNG')
    output.seek(0)
    return output

