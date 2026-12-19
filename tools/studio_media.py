"""Image formats and compositions for Discord. Template art lives in assets/studio."""
import io
import random
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]


class StudioError(Exception):
    """Safe to show in chat."""


def decode(data):
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP", "GIF")) as im:
            if im.width * im.height > 16_000_000:
                raise StudioError("The image exceeds 16 megapixels.")
            return ImageOps.exif_transpose(im).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise StudioError("Attach a valid PNG, JPEG, GIF or WebP image.") from exc


def encode(im, limit=9_500_000):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    if buf.tell() > limit:
        buf = io.BytesIO()
        im.quantize(colors=256).save(buf, "PNG", optimize=True)
    if buf.tell() > limit:
        raise StudioError("The result is too large. Try a smaller image.")
    return buf.getvalue()


def transform(data, kind, arg=""):
    im = decode(data)
    if kind in ("sticker", "emoji"):
        side = 320 if kind == "sticker" else 128
        if im.getbbox() is None:
            raise StudioError("The image is empty.")
        im = im.crop(im.getbbox())
        return encode(ImageOps.pad(im, (side, side)), 512000 if side == 320 else 256000)
    if kind == "pixel":
        bits = arg.lower().split()[0] if arg else "16"
        if bits not in ("8", "16", "32"):
            raise StudioError("Choose 8, 16 or 32 bits.")
        im.thumbnail((1536, 1536))
        size = im.size
        side = int(bits) * 4
        im.thumbnail((side, side))
        im = im.quantize(colors=int(bits) * 4).resize(size, Image.Resampling.NEAREST)
    elif kind == "upscale":
        if max(im.size) > 2048:
            raise StudioError("For 2× upscaling, use an image up to 2,048 pixels per side.")
        im = im.resize((im.width * 2, im.height * 2), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.8, percent=140, threshold=3))
    elif kind == "banner":
        im = ImageOps.fit(im, (1500, 500))
    else:
        im.thumbnail((2048, 2048))
    return encode(im)


def card(kind, uid, name, avatar):
    rng = random.Random(f"{kind}:{uid}:{datetime.now(timezone.utc).date()}")
    with Image.open(ROOT / "assets" / "studio" / f"{kind}.png") as template:
        canvas = template.convert("RGB")
    ink = "#351705" if kind == "wanted" else "#ffe0a0"
    draw = ImageDraw.Draw(canvas)

    def label(y, value, size, width=790, color=ink):
        value = " ".join(value.split())[:40]
        while True:
            font = ImageFont.truetype(str(ROOT / "fonts/LilitaOne-Regular.ttf"), size)
            if draw.textlength(value, font) <= width:
                break
            size -= 2
        draw.text((512, y), value, fill=color, font=font, anchor="mm")

    portrait = ImageOps.fit(decode(avatar), (420, 420))
    if kind == "wanted":
        canvas.paste(ImageOps.colorize(portrait.convert("L"), "#250f03", "#ffe19a"),
                     (302, 361), portrait)
        label(858, name, 91)
        label(989, rng.choice(["Stealing the sheriff's Wi-Fi", "Mining with a toaster",
                               "Pinging the whole town", "Playing poker with five aces",
                               "Selling spineless cacti"]), 57)
        label(1128, "REWARD", 59)
        label(1240, f"{rng.randint(10, 999) * 100:,} coins", 99)
        label(1404, "DCORE   /   PARODY   /   NO CASH VALUE", 33)
    else:
        canvas.paste(portrait, (302, 248), portrait)
        stats = [rng.randint(1, 100) for _ in range(3)]
        label(758, name, 80, 670, "#fff7de")
        label(914, f"{sum(stats) * 10:,} pts", 118)
        for i, (title, score) in enumerate(zip(("Charisma", "Chaos", "Luck"), stats)):
            label(1065 + i * 90, f"{title}    {score}/100", 61, color="#fff7de")
        label(1404, "DCORE   /   DAILY AURA   /   JUST FOR FUN", 36)
    return encode(canvas)

def social_card(kind, users, blocks=0):
    with Image.open(ROOT / "assets/studio" / f"{kind}.png") as source:
        canvas = source.convert("RGB").resize((1536, 1024))
    draw = ImageDraw.Draw(canvas)

    def title(x, y, text, width, size=72, color="#ffce78"):
        text = " ".join(text.split())[:45]
        while True:
            font = ImageFont.truetype(str(ROOT / "fonts/LilitaOne-Regular.ttf"), size)
            if draw.textlength(text, font) <= width:
                break
            size -= 2
        draw.text((x,y), text, fill=color, font=font, anchor="mm", stroke_width=3, stroke_fill="#080810")

    for index, (name, data) in enumerate(users):
        x = (325,1211)[index] if kind == "duelpic" else 355
        face = ImageOps.fit(decode(data), (420,420))
        canvas.paste(face, (x-210,300), face)
        title(x, 800, name, 510, 68, "white")
    if kind == "duelpic":
        title(768, 925, "DCORE   /   DUEL NIGHT", 750, 45)
    else:
        if kind == "passport":
            rank = next(rank for n,rank in [(1000,"Galaxy Pioneer"),(100,"Mars Explorer"),(1,"Moon Miner"),(0,"Earth Visitor")] if blocks >= n)
            lines = ("TRAVEL STAMP", rank, "MINING ACHIEVEMENT", f"{blocks:,} blocks mined")
        elif kind == "arrest":
            lines = ("CHARGE", random.choice(["Stealing gravity", "Pirating the moon", "Smuggling memes", "Speeding on a snail"]),
                     "SENTENCE", random.choice(["100 dad jokes", "One week in slow mode", "Polish 42 asteroids"]))
        else:
            lines = ("POWER", random.choice(["Time travel", "Teleportation", "Mind reading", "Invisibility", "Laser vision"]),
                     "WEAKNESS", random.choice(["Only works on Tuesdays", "Disabled by pizza", "Requires wet socks", "Costs one sneeze"]))
        for i, line in enumerate(lines):
            title(1030, (360,455,615,710)[i], line, 760, 46 if i%2 == 0 else 83,
                  "#ffcc74" if i%2 == 0 else "white")
        title(768, 917, "DCORE   /   FICTIONAL GAME CARD", 1000, 36)
    return encode(canvas)
