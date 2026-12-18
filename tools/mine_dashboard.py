"""Build the personal mining dashboard around the equipped station artwork."""
from datetime import timedelta
from io import BytesIO
import math

from PIL import Image, ImageDraw, ImageOps

from tools.mine_card_gen import HARDWARE, workshop_image
from tools.mine_expedition import GOAL, LOOT, PRESTIGE
from tools.mine_station import ART, SCENES, expedition_tier
from tools.nft_gallery import ORANGE, WIDTH, brand_mark, label

MUTED = "#d0d0d5"


def workshop_card(name, title, height, upgrades, record, decorations):
    scene = record.get("station", "geode")
    if scene not in SCENES:
        scene = "classic"
    source = BytesIO(workshop_image(upgrades, decorations)) if scene == "classic" else ART / f"{scene}.png"
    card = Image.new("RGB", (WIDTH, height), "#121315")
    with Image.open(source) as art:
        banner = ImageOps.fit(art.convert("RGB"), (WIDTH, 322), Image.Resampling.LANCZOS)
    dimmed = Image.new("RGB", banner.size, "#101113")
    fade = Image.linear_gradient("L").resize((WIDTH, 322))
    banner = Image.composite(dimmed, banner, fade.point(lambda p: int(46 + 202 * (p / 255) ** 2)))
    card.paste(banner)

    draw = ImageDraw.Draw(card)
    brand_mark(card, 36, 28, 62)
    label(draw, 110, 59, f"DCORE / {title}", 47, 915)
    label(draw, 38, 230, name, 73, 1000)
    label(draw, 41, 288, SCENES[scene], 41, 990, "#ffe0c6")
    return card, draw


def tile(draw, x, y, w, h):
    draw.rounded_rectangle((x, y, x + w, y + h), 18, fill="#1c1d20", outline="#393a3c", width=2)


def encode(card):
    buffer = BytesIO()
    card.save(buffer, format="JPEG", quality=92, optimize=True)
    return buffer.getvalue()


def draw_dashboard(name, level, blocks, height, upgrades, record, decorations, team_blocks):
    card, draw = workshop_card(name, "Mining workshop", 1050 if team_blocks is not None else 911,
                               upgrades, record, decorations)
    def meter(x, y, w, value, goal):
        draw.rounded_rectangle((x, y, x + w, y + 10), 5, fill="#383136")
        progress = int(w * min(1, max(0, value / goal)))
        if progress:
            draw.rounded_rectangle((x, y, x + progress, y + 10), 5, fill=ORANGE)

    for index, (heading, value) in enumerate((
        ("MINER LEVEL", f"{level:,}"), ("BLOCKS MINED", f"{blocks:,}"), ("NETWORK HEIGHT", f"#{height:,}"),
    )):
        x = 36 + index * 341
        tile(draw, x, 336, 326, 108)
        label(draw, x + 20, 363, heading, 36, 286, MUTED)
        label(draw, x + 20, 409, value, 60, 286)

    label(draw, 37, 474, "Installed hardware", 46, 1000)
    for index, (key, part) in enumerate(HARDWARE.items()):
        x = 36 + index * 255
        tile(draw, x, 506, 243, 71)
        label(draw, x + 14, 542, part[0], 39, 132)
        label(draw, x + 229, 542, f"Lv {upgrades.get(key, 0)}", 37, 77, ORANGE, anchor="rm")

    expedition = record.get("expedition", 0)
    tile(draw, 36, 598, 1008, 141)
    label(draw, 57, 630, f"Prestige {record.get('prestige', 0)} · {expedition_tier(expedition)}", 46, 966)
    label(draw, 58, 679, f"Expedition  {expedition:,}/{PRESTIGE}", 38, 430, ORANGE)
    label(draw, 1021, 679, f"{record.get('shields', 0)}/3 shields  ·  {record.get('workshop_credits', 0):,} credits",
          37, 514, MUTED, anchor="rm")
    meter(58, 709, 962, expedition, PRESTIGE)

    finds = record.get("finds", {})
    label(draw, 37, 769, "Expedition collection", 46, 620)
    if all(finds.get(key) for key in LOOT):
        label(draw, 1043, 774, "Master collector", 35, 330, ORANGE, anchor="rm")
    for index, (key, title) in enumerate(LOOT.items()):
        x = 36 + index * 255
        tile(draw, x, 804, 243, 76)
        count = finds.get(key, 0)
        label(draw, x + 15, 826, title, 37, 213, MUTED)
        label(draw, x + 15, 860, f"×{count:,}", 36, 213, ORANGE if count else MUTED)

    if team_blocks is not None:
        tile(draw, 36, 904, 1008, 114)
        label(draw, 57, 928, "Server drive", 45, 410)
        label(draw, 1022, 930, f"{team_blocks:,}/{GOAL} blocks", 42, 437, ORANGE, anchor="rm")
        boost = "+25% XP active until 00:00 UTC" if team_blocks >= GOAL else "Reach the goal to unlock +25% mining XP"
        label(draw, 58, 970, boost, 37, 947, MUTED)
        meter(58, 992, 962, team_blocks, GOAL)

    return encode(card)


def draw_mining_stats(name, level, rank, blocks, xp, streak, upgrades, record, decorations, production, bonuses, boost):
    start, values, tokens = production
    days = len(values)
    today = start + timedelta(days=days - 1)
    peak = max(values)
    reward_rows = max(1, math.ceil(len(tokens) / 3))
    hardware_y = 844 + reward_rows * 52
    card, draw = workshop_card(name, "Mining stats", hardware_y + (205 if boost else 160),
                               upgrades, record, decorations)
    for i, (heading, value) in enumerate((
        (f"RANK · LV {level}", rank), ("TOTAL BLOCKS", f"{blocks:,}"),
        ("XP", f"{xp:,}"), ("STREAK", f"{streak:,} {'day' if streak == 1 else 'days'}"),
    )):
        x = 36 + i * 255
        tile(draw, x, 336, 243, 98)
        label(draw, x + 16, 360, heading, 35, 211, MUTED)
        label(draw, x + 16, 402, value, 46, 211)

    tile(draw, 36, 453, 1008, 361)
    label(draw, 59, 482, "Daily production", 47, 620)
    label(draw, 1021, 484, f"{days} days", 42, 218, ORANGE, anchor="rm")
    label(draw, 60, 527, f"{start:%d %b} – {today:%d %b} UTC", 37, 455, MUTED)
    label(draw, 1021, 527, f"{sum(values):,} blocks · Peak {peak:,}/day", 37, 484, MUTED, anchor="rm")
    x0, x1, top, bottom = 142, 1018, 565, 753
    # Whole-block grid intervals keep the axis readable even with a peak of one.
    tick = max(1, math.ceil(peak / 3))
    ceiling = max(tick, math.ceil(peak / tick) * tick)
    for value in range(0, ceiling + 1, tick):
        y = bottom - round((bottom - top) * value / ceiling)
        draw.line((x0, y, x1, y), fill="#414146", width=2)
        label(draw, x0 - 13, y, f"{value:,}", 33, 70, MUTED, anchor="rm")
    slot = (x1 - x0) / days
    for i, count in enumerate(values):
        if count:
            x = round(x0 + (i + 0.5) * slot)
            bar_height = max(2, round((bottom - top) * count / ceiling))
            half = min(30, int(slot * .34))
            draw.rounded_rectangle((x - half, bottom - bar_height, x + half, bottom), 3,
                                   fill="#ffd0a4" if i == days - 1 else ORANGE)
    if peak == 0:
        label(draw, (x0 + x1) // 2, (top + bottom) // 2, "No blocks recorded in this period",
              40, 760, MUTED, anchor="mm")
    ticks = {0, days // 4, days // 2, 3 * days // 4, days - 1}
    for i in sorted(ticks):
        label(draw, round(x0 + (i + .5) * slot), 779, f"{start + timedelta(days=i):%d %b}",
              34, 123, MUTED, anchor="mm")

    label(draw, 37, 838, "Rewards in this period", 43, 1000)
    for i, (symbol, amount) in enumerate(sorted(tokens.items())):
        x, y = 36 + (i % 3) * 341, 865 + (i // 3) * 52
        tile(draw, x, y, 326, 44)
        label(draw, x + 13, y + 22, f"{amount:.6g} {symbol}", 37, 300, ORANGE)
    if not tokens:
        label(draw, 38, 887, "No rewards recorded", 38, 1000, MUTED)
    label(draw, 37, hardware_y + 40, "Installed hardware", 43, 1000)
    for i, (key, part) in enumerate(HARDWARE.items()):
        x = 36 + i * 255
        label(draw, x, hardware_y + 85, f"{part[0]}  Lv {upgrades.get(key, 0)}", 40, 242)
    label(draw, 37, hardware_y + 131, f"Rank bonuses  ·  {bonuses}", 38, 1004, MUTED)
    if boost:
        label(draw, 37, hardware_y + 176, f"Active boost  ·  {boost}", 38, 1004, ORANGE)
    return encode(card)
