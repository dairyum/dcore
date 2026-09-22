# tools/rank_card_gen.py - Pillow-rendered /rank card: avatar, level, XP
# progress bar, server rank position. Separate from tools/card_gen.py (the
# balance "ID card") since the content and layout are different — this one
# is about progression, that one is about wallet balance.
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import requests
from io import BytesIO
from urllib.parse import urlparse
import os
import math

WIDTH, HEIGHT = 934, 282


def _load_font(size):
    for p in ("LilitaOne-Regular.ttf", os.path.join("fonts", "LilitaOne-Regular.ttf")):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _fetch_avatar(avatar_url: str, size: int):
    parsed = urlparse(avatar_url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Invalid URL scheme")
    host = parsed.hostname or ""
    if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local") or host.startswith("169.254."):
        raise ValueError("Internal URLs not allowed")
    resp = requests.get(avatar_url, timeout=5, headers={"User-Agent": "DTEMPEST-RankCard/1.0"})
    resp.raise_for_status()
    img = Image.open(BytesIO(resp.content)).convert("RGBA")
    return img.resize((size, size), Image.LANCZOS)


def generate_rank_card(username: str, level: int, current_xp: int, max_xp: int,
                        rank: int, avatar_url: str) -> BytesIO:
    card = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    # Background: dark cyberpunk gradient, same family as card_gen.py
    for y in range(HEIGHT):
        t = y / HEIGHT
        r = int(10 + 15 * math.sin(t * math.pi))
        g = int(8 + 8 * t)
        b = int(35 + 55 * math.sin(t * math.pi * 0.8))
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b, 255))

    overlay = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    o_draw.rounded_rectangle([8, 8, WIDTH - 8, HEIGHT - 8], radius=28, fill=(255, 255, 255, 12))
    card = Image.alpha_composite(card, overlay)
    draw = ImageDraw.Draw(card)

    # Neon border
    draw.rounded_rectangle([4, 4, WIDTH - 4, HEIGHT - 4], radius=30, outline=(0, 191, 255, 160), width=3)

    font_name = _load_font(46)
    font_label = _load_font(20)
    font_rank = _load_font(30)
    font_level = _load_font(26)

    # Avatar with glow, left side
    av_size = 160
    av_x, av_y = 45, (HEIGHT - av_size) // 2
    try:
        av_img = _fetch_avatar(avatar_url, av_size)
        mask = Image.new('L', (av_size, av_size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, av_size, av_size), fill=255)

        glow = Image.new('RGBA', (av_size + 20, av_size + 20), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse([0, 0, av_size + 20, av_size + 20], fill=(0, 255, 200, 90))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=10))

        card.paste(glow, (av_x - 10, av_y - 10), glow)
        card.paste(av_img, (av_x, av_y), mask)
        draw.ellipse([av_x, av_y, av_x + av_size, av_y + av_size], outline=(0, 255, 200, 220), width=4)
    except Exception as e:
        print(f"Rank card avatar error: {e}")

    # Rank badge, top-right
    rank_text = f"#{rank}"
    badge_w, badge_h = 110, 56
    bx, by = WIDTH - badge_w - 35, 30
    draw.rounded_rectangle([bx, by, bx + badge_w, by + badge_h], radius=16, fill=(0, 20, 40, 200), outline=(0, 191, 255, 220), width=2)
    rank_bbox = draw.textbbox((0, 0), rank_text, font=font_rank)
    rw = rank_bbox[2] - rank_bbox[0]
    draw.text((bx + (badge_w - rw) // 2, by + 10), rank_text, font=font_rank, fill=(255, 255, 255, 255))
    draw.text((bx + 8, by + badge_h + 4), "SERVER RANK", font=ImageFont.load_default(), fill=(150, 200, 255, 200))

    text_x = av_x + av_size + 40

    # Username
    display_name = username[:22]
    draw.text((text_x, 45), display_name, font=font_name, fill=(255, 255, 255, 255))

    # Level pill
    level_text = f"LEVEL {level}"
    lvl_bbox = draw.textbbox((0, 0), level_text, font=font_level)
    lvl_w = lvl_bbox[2] - lvl_bbox[0]
    pill_pad = 18
    pill_x, pill_y = text_x, 110
    draw.rounded_rectangle(
        [pill_x, pill_y, pill_x + lvl_w + pill_pad * 2, pill_y + 44],
        radius=22, fill=(0, 255, 170, 40), outline=(0, 255, 170, 220), width=2
    )
    draw.text((pill_x + pill_pad, pill_y + 8), level_text, font=font_level, fill=(0, 255, 170, 255))

    # XP progress bar
    bar_x, bar_y = text_x, 180
    bar_w, bar_h = 480, 28
    draw.rounded_rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], radius=14, fill=(255, 255, 255, 25))

    progress = max(0.0, min(1.0, current_xp / max_xp)) if max_xp else 0.0
    fill_w = int(bar_w * progress)
    if fill_w > 0:
        for i in range(fill_w):
            t = i / bar_w
            r = int(0 + 0 * t)
            g = int(255 - 60 * t)
            b = int(200 + 55 * t)
            draw.line([(bar_x + i, bar_y), (bar_x + i, bar_y + bar_h)], fill=(r, g, b, 255))
        draw.rounded_rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], radius=14, outline=(0, 255, 200, 200), width=2)

    xp_text = f"{current_xp:,} / {max_xp:,} XP"
    draw.text((bar_x, bar_y + bar_h + 8), xp_text, font=font_label, fill=(200, 220, 255, 230))

    output = BytesIO()
    card.save(output, format='PNG')
    output.seek(0)
    return output
