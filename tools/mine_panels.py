"""Visual cards for the hardware catalog, streak and server XP drive."""
import asyncio
from io import BytesIO
import logging

from PIL import Image, ImageDraw

from tools.mine_card_gen import HARDWARE, _sprite, workshop_postcard
from tools.mine_dashboard import MUTED, encode, tile, workshop_card
from tools.mine_decor import DECORATIONS, ROOM_OBJECTS, TROPHY
from tools.mine_expedition import GOAL, PRESTIGE
from tools.mine_station import SCENES
from tools.mine_terminal import send_workshop_art
from tools.nft_gallery import ORANGE, brand_mark, label

log = logging.getLogger(__name__)


async def send_panel(ctx, embed, details, filename, render, *args, **kwargs):
    try:
        artwork = await asyncio.to_thread(render, *args)
    except (OSError, ValueError):
        log.exception("Could not render %s", filename)
        artwork = None
    description = "\n".join([details.description or ""] + [
        f"{field.name}: {field.value}" for field in details.fields
    ]).replace("**", "").strip()
    await send_workshop_art(ctx, embed, artwork, filename, description=description[:1024],
                            fallback_embed=details, **kwargs)


def meter(draw, x, y, width, count, goal):
    draw.rounded_rectangle((x, y, x + width, y + 14), 7, fill="#373239")
    filled = round(width * min(1, max(0, count / goal)))
    if filled:
        draw.rounded_rectangle((x, y, x + filled, y + 14), 7, fill=ORANGE)


def draw_hardware(name, levels, record, decorations, parts, current_output, suggestion):
    image, draw = workshop_card(name, "Hardware", 846, levels, record, decorations)
    for i, (key, level, cap, cost, estimate) in enumerate(parts):
        x, y = 36 + i % 2 * 512, 336 + i // 2 * 180
        component, effect, _, filename = HARDWARE[key]
        tile(draw, x, y, 496, 166)
        sprite = _sprite(filename, 128, 87)
        image.paste(sprite, (x + 16 + (128 - sprite.width) // 2, y + 16 + (87 - sprite.height) // 2), sprite)
        label(draw, x + 158, y + 32, component, 50, 316)
        label(draw, x + 159, y + 75, f"{effect} · Lv {level}", 35, 310, MUTED)
        label(draw, x + 159, y + 113, f"{cost:,} NOVO · Lv {level + 1}/{cap}" if cost is not None else "Max level",
              34, 310, ORANGE)
        if estimate:
            label(draw, x + 17, y + 144, estimate, 30, 459, MUTED)
    tile(draw, 36, 696, 1008, 118)
    label(draw, 57, 727, "24h simulator", 43, 428)
    label(draw, 1020, 728, current_output, 38, 564, ORANGE, anchor="rm")
    label(draw, 57, 779, f"Suggested · {suggestion}", 37, 962, MUTED)
    return encode(image)


def draw_streak(name, levels, record, decorations, streak, shields, last_mined, bonus, milestone):
    image, draw = workshop_card(name, "Mining streak", 779, levels, record, decorations)
    for i, (heading, value) in enumerate((
        ("CURRENT STREAK", f"{streak:,} {'day' if streak == 1 else 'days'}"),
        ("STREAK SHIELDS", f"{shields}/3"),
        ("XP BONUS", f"+{bonus}%"),
    )):
        x = 36 + i * 341
        tile(draw, x, 336, 326, 106)
        label(draw, x + 18, 364, heading, 35, 288, MUTED)
        label(draw, x + 18, 408, value, 58, 288, ORANGE)
    tile(draw, 36, 457, 1008, 139)
    if milestone:
        days, award = milestone
        label(draw, 57, 489, "Next milestone", 46, 470)
        label(draw, 1022, 490, f"{days} days · +{award}% XP", 41, 484, ORANGE, anchor="rm")
        meter(draw, 58, 535, 962, streak, days)
        label(draw, 58, 573, f"{days - streak} {'day' if days - streak == 1 else 'days'} to go", 35, 960, MUTED)
    else:
        label(draw, 57, 502, "Maximum milestone reached", 46, 962)
        label(draw, 57, 555, "Keep mining to maintain your bonus.", 37, 962, MUTED)
    label(draw, 37, 633, f"Last mined  ·  {last_mined}", 39, 1006)
    label(draw, 37, 688, "A shield covers one missed UTC day.", 37, 1006, MUTED)
    label(draw, 37, 735, "Earn every 7 days, find in chests or craft for 5 credits.", 35, 1006, MUTED)
    return encode(image)


def draw_server_drive(guild_name, levels, record, decorations, blocks):
    image, draw = workshop_card(guild_name, "Server drive", 694, levels, record, decorations)
    tile(draw, 36, 336, 1008, 176)
    label(draw, 57, 370, "Daily server goal", 46, 500)
    if blocks is None:
        label(draw, 58, 433, "Available when you mine in a server.", 38, 960, MUTED)
    else:
        label(draw, 1022, 370, f"{blocks:,}/{GOAL} blocks", 43, 455, ORANGE, anchor="rm")
        meter(draw, 58, 415, 962, blocks, GOAL)
        line = "+25% XP active until 00:00 UTC" if blocks >= GOAL else f"{GOAL - blocks} more blocks to unlock +25% mining XP"
        label(draw, 58, 473, line, 39, 962, MUTED)
    tile(draw, 36, 530, 1008, 130)
    label(draw, 57, 564, "Personal boost", 46, 520)
    label(draw, 1020, 565, "2× token rewards", 40, 430, ORANGE, anchor="rm")
    label(draw, 58, 620, "/mine_boost · Choose 1–24 hours", 39, 960, MUTED)
    return encode(image)


def draw_decorations(name, levels, decorations, progress, items):
    image, draw = workshop_card(name, "Decorations", 910, levels, {"station": "classic"}, decorations)
    for i, (caption, count) in enumerate((
        ("BLOCKS MINED", progress["blocks"]), ("BEST STREAK", progress["streak"]), ("MINING DAYS", progress["days"]),
    )):
        x = 36 + i * 341
        tile(draw, x, 336, 326, 89)
        label(draw, x + 17, 361, caption, 34, 292, MUTED)
        label(draw, x + 17, 397, f"{count:,}", 44, 292)
    for i, (key, status) in enumerate(items):
        item = DECORATIONS[key]
        x, y = 36 + i % 2 * 512, 439 + i // 2 * 148
        tile(draw, x, y, 496, 136)
        sprite = _sprite(item.artwork, 108, 70)
        image.paste(sprite, (x + 12 + (108 - sprite.width) // 2, y + 12 + (70 - sprite.height) // 2), sprite)
        label(draw, x + 132, y + 31, f"{item.name} · {item.category}", 40, 349)
        label(draw, x + 132, y + 71, status, 35, 349, MUTED if status == "Locked" else ORANGE)
        label(draw, x + 18, y + 105, f"{min(progress[item.metric], item.target):,}/{item.target:,} {item.unit}",
              32, 461, MUTED)
        meter(draw, x + 18, y + 121, 460, progress[item.metric], item.target)
    return encode(image)


def draw_trophy(name, levels, decorations, count, last_date):
    image, draw = workshop_card(name, "Trophy case", 627, levels, {"station": "classic"}, decorations)
    tile(draw, 36, 336, 1008, 255)
    sprite = _sprite(ROOM_OBJECTS[TROPHY][0], 186, 186)
    if not count:
        sprite = sprite.copy()
        sprite.putalpha(sprite.getchannel("A").point(lambda alpha: alpha // 2))
    image.paste(sprite, (54 + (186 - sprite.width) // 2, 370 + (186 - sprite.height) // 2), sprite)
    label(draw, 266, 388, "Rare block trophy", 55, 749)
    label(draw, 266, 454, f"{count:,} {'rare block' if count == 1 else 'rare blocks'} found", 46, 749, ORANGE)
    label(draw, 266, 510, f"Last found · {last_date}" if last_date else "Mine your first rare block to unlock it.",
          38, 749, MUTED)
    return encode(image)


def draw_station(name, levels, record, decorations):
    image, draw = workshop_card(name, "Station & prestige", 803, levels, record, decorations)
    blocks = record.get("expedition", 0)
    prestige = record.get("prestige", 0)
    station = record.get("station", "geode")
    tile(draw, 36, 336, 1008, 143)
    label(draw, 56, 369, f"Prestige {prestige}", 48, 410)
    label(draw, 1022, 370, f"{blocks}/{PRESTIGE} expedition blocks", 39, 550, ORANGE, anchor="rm")
    meter(draw, 57, 411, 965, blocks, PRESTIGE)
    milestone = "Prestige ready · Unlocks Aurum" if blocks >= PRESTIGE else f"{PRESTIGE - blocks} blocks to next prestige"
    label(draw, 57, 452, milestone, 35, 961, MUTED)

    for i, key in enumerate(SCENES):
        x = 36 + i * 255
        tile(draw, x, 504, 243, 103)
        label(draw, x + 15, 532, SCENES[key].split(" · ")[0], 43, 212)
        if key == station:
            status = "Equipped"
        elif key == "frostline" and not record.get("frostline"):
            status = "10 credits"
        elif key == "aurum" and not prestige:
            status = "Prestige 1"
        else:
            status = "Available"
        label(draw, x + 15, 579, status, 35, 212, ORANGE if key == station else MUTED)

    tile(draw, 36, 627, 1008, 142)
    label(draw, 57, 660, f"{record.get('workshop_credits', 0):,} workshop credits", 45, 566)
    label(draw, 1022, 662, f"{record.get('shields', 0)}/3 shields", 43, 377, ORANGE, anchor="rm")
    label(draw, 57, 714, "Craft a shield for 5 credits.", 38, 962, MUTED)
    label(draw, 57, 748, "Prestige resets expedition progress and keeps lifetime rewards.", 31, 962, MUTED)
    return encode(image)


def draw_comparison(name, record, decorations, players):
    image, draw = workshop_card(name, "Mining comparison", 893, record.get("upgrades") or {}, record, decorations)
    for i, (player, level, blocks, streak, hardware, efficiency, cooldown, output, xp, next_part) in enumerate(players):
        x = 36 + i * 512
        tile(draw, x, 336, 496, 521)
        label(draw, x + 20, 372, player, 49, 456)
        label(draw, x + 20, 418, f"Lv {level} · {blocks:,} blocks · {streak}d streak", 36, 456, MUTED)
        for j, (part, current, cap) in enumerate(hardware):
            y = 463 + j * 53
            label(draw, x + 20, y, part, 35, 175)
            label(draw, x + 477, y, f"Lv {current}/{cap}", 33, 141, ORANGE, anchor="rm")
            meter(draw, x + 20, y + 19, 457, current, cap)
        label(draw, x + 20, 682, f"{efficiency} efficiency · {cooldown:g} min cooldown", 33, 456, MUTED)
        label(draw, x + 20, 724, f"~{output:.1f} base rewards/day", 36, 456)
        label(draw, x + 20, 759, f"~{xp:.0f} XP/day", 36, 456)
        label(draw, x + 20, 821, f"Next · {next_part}", 35, 456, ORANGE)
    return encode(image)


def draw_postcard(name, levels, decorations, blocks):
    with workshop_postcard("", levels, decorations) as original, Image.open(original) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((18, 18, 457, 102), 16, fill="#151619", outline="#525054", width=2)
    brand_mark(image, 33, 29, 62)
    label(draw, 106, 60, "Workshop postcard", 41, 330)
    draw.rounded_rectangle((18, 457, image.width - 18, image.height - 18), 18,
                           fill="#151619", outline="#525054", width=2)
    label(draw, 42, 493, name, 57, 1100)
    label(draw, 43, 535, f"{blocks:,} blocks mined", 37, 1050, ORANGE)
    result = BytesIO()
    image.save(result, format="PNG", optimize=True)
    result.seek(0)
    return result
