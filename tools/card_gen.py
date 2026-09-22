from PIL import Image, ImageDraw, ImageFont, ImageFilter
import requests
from io import BytesIO
import os
import math

def generate_card(user_name, user_id, level, total_usd, avatar_url):
    # Card Dimensions (Credit Card Ratio 85.6mm x 53.98mm -> ~856x540)
    width, height = 856, 540
    
    # Create base image with transparency
    card = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    # === 1. ANIMATED GRADIENT BACKGROUND ===
    # Deep space gradient: Dark Blue -> Purple -> Black
    for y in range(height):
        # Create a smooth gradient transition
        t = y / height
        r = int(15 + 20 * math.sin(t * math.pi))
        g = int(10 + 10 * t)
        b = int(40 + 60 * math.sin(t * math.pi * 0.8))
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

    # === 2. GLASSMORPHISM OVERLAY ===
    # Create a rounded rectangle with slight transparency
    overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    
    # Main card body with rounded corners
    corner_radius = 40
    o_draw.rounded_rectangle([10, 10, width-10, height-10], radius=corner_radius, fill=(255, 255, 255, 15))
    
    # Subtle inner glow
    o_draw.rounded_rectangle([15, 15, width-15, height-15], radius=corner_radius-5, fill=(255, 255, 255, 5))
    
    card = Image.alpha_composite(card, overlay)
    draw = ImageDraw.Draw(card)

    # === 3. FONTS ===
    font_paths = ["LilitaOne-Regular.ttf", os.path.join("fonts", "LilitaOne-Regular.ttf")]
    font_path = None
    for p in font_paths:
        if os.path.exists(p):
            font_path = p
            break
    
    try:
        font_brand = ImageFont.truetype(font_path, 32) if font_path else ImageFont.load_default()
        font_name = ImageFont.truetype(font_path, 42) if font_path else ImageFont.load_default()
        font_balance_label = ImageFont.truetype(font_path, 24) if font_path else ImageFont.load_default()
        font_balance = ImageFont.truetype(font_path, 52) if font_path else ImageFont.load_default()
        font_level = ImageFont.truetype(font_path, 36) if font_path else ImageFont.load_default()
        font_id = ImageFont.truetype(font_path, 20) if font_path else ImageFont.load_default()
        font_chip = ImageFont.truetype(font_path, 18) if font_path else ImageFont.load_default()
    except Exception:
        font_brand = ImageFont.load_default()
        font_name = ImageFont.load_default()
        font_balance_label = ImageFont.load_default()
        font_balance = ImageFont.load_default()
        font_level = ImageFont.load_default()
        font_id = ImageFont.load_default()
        font_chip = ImageFont.load_default()

    # === 4. CHIP (EMV Style) ===
    chip_x, chip_y = 40, 180
    chip_w, chip_h = 70, 55
    # Gold gradient for chip
    for i in range(chip_h):
        shade = int(200 + 55 * (i / chip_h))
        draw.rectangle([chip_x, chip_y + i, chip_x + chip_w, chip_y + i + 1], fill=(shade, shade - 40, 50, 255))
    # Chip lines
    draw.rectangle([chip_x, chip_y, chip_x + chip_w, chip_y + chip_h], outline=(180, 160, 50, 255), width=2)
    draw.line([chip_x + 15, chip_y + 5, chip_x + 15, chip_y + chip_h - 5], fill=(180, 160, 50, 200), width=2)
    draw.line([chip_x + chip_w - 15, chip_y + 5, chip_x + chip_w - 15, chip_y + chip_h - 5], fill=(180, 160, 50, 200), width=2)
    draw.line([chip_x + 5, chip_y + 20, chip_x + chip_w - 5, chip_y + 20], fill=(180, 160, 50, 200), width=2)
    draw.line([chip_x + 5, chip_y + 35, chip_x + chip_w - 5, chip_y + 35], fill=(180, 160, 50, 200), width=2)

    # === 5. CONTACTLESS SYMBOL ===
    cx, cy = chip_x + chip_w + 25, chip_y + chip_h // 2 + 5
    for i in range(3):
        r = 12 + i * 8
        draw.arc([cx - r, cy - r, cx + r, cy + r], start=-45, end=45, fill=(200, 200, 200, 180), width=3)

    # === 6. USER AVATAR (Circular with Glow) ===
    av_size = 90
    av_x, av_y = width - 130, 40
    try:
        from urllib.parse import urlparse
        parsed = urlparse(avatar_url)
        if parsed.scheme not in ("https", "http"):
            raise ValueError("Invalid URL scheme")
        if parsed.hostname in ("localhost", "127.0.0.1", "0.0.0.0") or parsed.hostname.endswith(".local") or parsed.hostname.startswith("169.254."):
            raise ValueError("Internal URLs not allowed")
        response = requests.get(avatar_url, timeout=5, headers={"User-Agent": "DTEMPEST-CardGen/1.0"})
        response.raise_for_status()
        av_img = Image.open(BytesIO(response.content)).convert("RGBA")
        av_img = av_img.resize((av_size, av_size), Image.LANCZOS)
        
        # Circular mask
        mask = Image.new('L', (av_size, av_size), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.ellipse((0, 0, av_size, av_size), fill=255)
        
        # Glow effect
        glow = Image.new('RGBA', (av_size + 10, av_size + 10), (0, 0, 0, 0))
        glow_draw = ImageDraw.Draw(glow)
        glow_draw.ellipse([0, 0, av_size + 10, av_size + 10], fill=(0, 191, 255, 80))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=8))
        
        card.paste(glow, (av_x - 5, av_y - 5), glow)
        card.paste(av_img, (av_x, av_y), mask)
        
        # Border ring
        draw.ellipse([av_x, av_y, av_x + av_size, av_y + av_size], outline=(0, 191, 255, 200), width=3)
    except Exception as e:
        print(f"Avatar error: {e}")

    # === 7. BRANDING (Top Left) ===
    draw.text((40, 35), "DTEMPEST", font=font_brand, fill=(0, 191, 255, 255))
    draw.text((40, 70), "PLATINUM CARD", font=font_chip, fill=(150, 150, 150, 200))

    # === 8. USER NAME ===
    name_y = 280
    draw.text((40, name_y), user_name.upper()[:20], font=font_name, fill=(255, 255, 255, 255))
    
    # === 9. CARD NUMBER (User ID masked) ===
    masked_id = f"**** **** **** {user_id[-4:]}" if len(user_id) >= 4 else user_id
    draw.text((40, name_y + 55), masked_id, font=font_id, fill=(180, 180, 180, 220))

    # === 10. BALANCE SECTION ===
    bal_x, bal_y = 40, height - 130
    draw.text((bal_x, bal_y), "AVAILABLE BALANCE", font=font_balance_label, fill=(120, 120, 120, 255))
    
    # Format USD with comma separator
    usd_str = f"${total_usd:,.2f}"
    draw.text((bal_x, bal_y + 35), usd_str, font=font_balance, fill=(0, 255, 140, 255))
    draw.text((bal_x + len(usd_str) * 28, bal_y + 55), "USD", font=font_balance_label, fill=(0, 255, 140, 180))

    # === 11. LEVEL BADGE (Bottom Right) ===
    badge_w, badge_h = 140, 50
    badge_x, badge_y = width - badge_w - 40, height - badge_h - 30
    
    # Badge background with gradient
    for i in range(badge_h):
        alpha = int(60 + 40 * (i / badge_h))
        draw.rectangle([badge_x, badge_y + i, badge_x + badge_w, badge_y + i + 1], fill=(0, 100, 200, alpha))
    
    draw.rounded_rectangle([badge_x, badge_y, badge_x + badge_w, badge_y + badge_h], radius=15, outline=(0, 191, 255, 200), width=2)
    
    # Level text centered
    lvl_text = f"LVL {level}"
    # Approximate text width for centering
    lvl_w = len(lvl_text) * 18
    draw.text((badge_x + (badge_w - lvl_w) // 2, badge_y + 8), lvl_text, font=font_level, fill=(255, 255, 255, 255))

    # === 12. HOLOGRAPHIC STRIP (Right Edge) ===
    holo_w = 8
    for y in range(50, height - 50):
        hue = (y * 3) % 360
        if hue < 60:
            r, g, b = 255, int(255 * hue / 60), 0
        elif hue < 120:
            r, g, b = int(255 * (120 - hue) / 60), 255, 0
        elif hue < 180:
            r, g, b = 0, 255, int(255 * (hue - 120) / 60)
        elif hue < 240:
            r, g, b = 0, int(255 * (240 - hue) / 60), 255
        elif hue < 300:
            r, g, b = int(255 * (hue - 240) / 60), 0, 255
        else:
            r, g, b = 255, 0, int(255 * (360 - hue) / 60)
        draw.line([(width - holo_w, y), (width, y)], fill=(r, g, b, 150))

    # === 13. SUBTLE NOISE TEXTURE ===
    # Adds a professional grainy feel
    noise = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    n_draw = ImageDraw.Draw(noise)
    for _ in range(3000):
        nx, ny = int(width * (hash(str(_)) % 1000) / 1000), int(height * (hash(str(_ * 2)) % 1000) / 1000)
        n_draw.point((nx, ny), fill=(255, 255, 255, 10))
    card = Image.alpha_composite(card, noise)

    # Save to buffer
    output = BytesIO()
    card.save(output, format='PNG')
    output.seek(0)
    return output
