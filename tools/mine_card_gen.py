"""Compose the top-down DCORE mining room from independent game sprites."""
from functools import lru_cache
from io import BytesIO
from math import sin
import re

from PIL import Image, ImageDraw, ImageOps
from tools.faucet_card_gen import ROOT, _font
from tools.mine_decor import ROOM_OBJECTS

ART = ROOT / 'assets' / 'mining' / 'top-down'
WIDTH, HEIGHT = 1200, 650
MINT = '#69f2c7'
INK = '#f2f7ff'
MUTED = '#b0bfdb'
PANEL = '#0e172c'
HARDWARE = {
    'efficiency': ('GPU', 'Rewards', '#c79aff', 'gpu.png'),
    'speed': ('CPU', 'Cooldown', '#74f0cf', 'cpu.png'),
    'xp_boost': ('RAM', 'XP', '#c5ef79', 'ram.png'),
    'luck': ('Cooling', 'Rare blocks', '#79d9ff', 'cooling.png'),
}
UPGRADE_CAPS = {'efficiency': 10, 'speed': 5, 'xp_boost': 5, 'luck': 5}
SLOT_CENTERS = (215, 472, 728, 985)
BUS_Y = 279
SOCKET_Y = 316
EVENT_COLORS = {
    'rare': ('#ffd388', '#24182b', '#ffbb61'),
    'overclock': ('#df9bff', '#1c1536', '#c083ff'),
    'combo': ('#ffd388', '#261837', '#dc96ff'),
}


@lru_cache(maxsize=1)
def _room():
    with Image.open(ART / 'room.png') as image:
        return ImageOps.fit(image.convert('RGB'), (WIDTH, HEIGHT), centering=(0.5, 0.0))


@lru_cache(maxsize=64)
def _sprite(filename, width, height):
    with Image.open(ART / filename) as image:
        sprite = image.convert('RGBA')
    bounds = sprite.getchannel('A').point(lambda alpha: 255 if alpha > 110 else 0).getbbox()
    if bounds:
        # Trim empty margins and preserve alpha on each independent sprite.
        sprite = sprite.crop(bounds)
    sprite.thumbnail((width, height), Image.Resampling.LANCZOS)
    return sprite


def _label(draw, xy, value, size, color=INK, width=385, display=False, anchor=None):
    value = str(value).replace('\n', ' ').replace('\r', ' ')
    while size > 16 and draw.textlength(value, font=_font(size, display)) > width:
        size -= 1
    while len(value) > 1 and draw.textlength(value, font=_font(size, display)) > width:
        value = value[:-2] + '…'
    draw.text(xy, value, font=_font(size, display), fill=color, anchor=anchor)


def _bar(draw, bounds, fraction, accent, slots=12):
    x0, y0, x1, y1 = bounds
    step = (x1 - x0) / slots
    clamped = min(1, max(0, fraction))
    for index in range(slots):
        left = int(x0 + index * step)
        draw.rectangle((left, y0, int(left + step - 5), y1), fill='#2a3853')
        fill = min(1, max(0, slots * clamped - index))
        if fill:
            draw.rectangle((left, y0, int(left + (step - 5) * fill), y1), fill=accent)


def _encode(image, *, gif=False):
    output = BytesIO()
    if gif:
        first = image[0].quantize(colors=256, method=Image.Quantize.MEDIANCUT)
        frames = [frame.quantize(palette=first, dither=Image.Dither.NONE) for frame in image[1:]]
        first.save(output, format='GIF', save_all=True, append_images=frames,
                   duration=200, loop=0, optimize=True, disposal=1)
    else:
        image.save(output, format='PNG', optimize=True)
    output.seek(0)
    return output


def _levels(upgrades):
    upgrades = upgrades or {}
    return tuple(max(0, upgrades.get(key, 0)) for key in HARDWARE)


def _center_sprite(image, sprite, x, y):
    image.paste(sprite, (x - sprite.width // 2, y - sprite.height // 2), sprite)


@lru_cache(maxsize=1)
def _computer():
    sprite = _sprite('computer.png', 128, 82)
    return sprite, (600 - sprite.width // 2, 147 - sprite.height)


def _cable(draw, x, installed):
    points = ((600, 233), (600, BUS_Y), (x, BUS_Y), (x, SOCKET_Y))
    draw.line(points, fill='#090e20', width=11)
    draw.line(points, fill='#3b7780' if installed else '#3a4a64', width=4)


def _socket(draw, x, accent, level):
    left, right = x - 98, x + 98
    draw.rectangle((left, SOCKET_Y + 5, right, 515), fill='#080e21')
    draw.rectangle((left, SOCKET_Y, right, 506), fill='#101b30',
                   outline=accent if level else '#52607d', width=2)
    draw.rectangle((x - 89, SOCKET_Y + 10, x + 89, 440), fill='#172340',
                   outline='#263653', width=2)
    for dx in (-88, 84):
        for y in (SOCKET_Y + 10, 490):
            draw.rectangle((x + dx, y, x + dx + 4, y + 4), fill='#526989')
    draw.rectangle((x - 8, SOCKET_Y - 6, x + 8, SOCKET_Y + 5), fill=accent if level else '#536280')


@lru_cache(maxsize=4)
def _lit_room(event):
    room = _room()
    if event is None:
        return room
    _, shadow, highlight = EVENT_COLORS[event]
    colored = ImageOps.colorize(room.convert('L'), shadow, highlight)
    return Image.blend(room, colored, 0.62)


def _build_scene(levels, decorations=(), event=None, *, postcard_name=None):
    image = _lit_room(event).copy()
    for key in decorations:
        artwork, size, positions = ROOM_OBJECTS[key]
        sprite = _sprite(artwork, *size)
        for position in positions:
            _center_sprite(image, sprite, *position)
    draw = ImageDraw.Draw(image)
    # Route the four cables behind the bays and the monitor's status plate.
    for x, level in sorted(zip(SLOT_CENTERS, levels), key=lambda slot: bool(slot[1])):
        _cable(draw, x, level > 0)

    computer, position = _computer()
    image.paste(computer, position, computer)
    accent = EVENT_COLORS[event][0] if event else MINT
    draw.rectangle((408, 178, 792, 234), fill='#0a1427', outline=accent if event else '#66a2ac', width=2)
    if postcard_name is None:
        _label(draw, (600, 206), 'DCORE  /  MINING ROOM', 27, accent, 351, display=True, anchor='mm')
    else:
        _label(draw, (600, 190), 'DCORE  /  WORKSHOP', 16, MINT, 350, anchor='mm')
        _label(draw, (600, 216), postcard_name, 25, INK, 345, display=True, anchor='mm')

    for x, level, (key, part) in zip(SLOT_CENTERS, levels, HARDWARE.items()):
        component, _, accent, filename = part
        cap = UPGRADE_CAPS[key]
        _socket(draw, x, accent, level)
        if level:
            # Higher levels add signal lights and scale the sprite within the bay.
            growth = min(level, cap) / cap
            sprite = _sprite(filename, 136 + round(29 * growth), 70 + round(30 * growth))
            _center_sprite(image, sprite, x, 376)
            if postcard_name is None:
                _bar(draw, (x - 62, 429, x + 65, 434), growth, accent, slots=cap)
        else:
            draw.rectangle((x - 44, 351, x + 44, 408), outline='#475773', width=2)
            if postcard_name is None:
                _label(draw, (x, 380), '+', 33, '#8799b8', 60, anchor='mm')
        _label(draw, (x, 476 if postcard_name is not None else 460), component, 24, accent if level else MUTED,
               165, display=True, anchor='mm')
        if postcard_name is None:
            _label(draw, (x, 487), f'LV {level}' if level else 'EMPTY SLOT', 18, MUTED, 165, anchor='mm')
    return image


def _footer(draw):
    draw.rectangle((92, 548, 1107, 622), fill='#0a1427', outline='#486582', width=2)


def _mining_signal(image, frame):
    draw = ImageDraw.Draw(image, 'RGBA')
    computer, (left, top) = _computer()
    width, height = computer.size
    # Light travels down the monitor trace without covering the CRT bezel.
    scan_y = top + round(height * (0.32 + frame * 0.028))
    draw.rectangle((left + round(width * 0.145), scan_y,
                    left + round(width * 0.46), scan_y + 1), fill=(105, 242, 199, 85))
    shade = '#b2ffe9' if frame % 2 else '#69f2c7'
    draw.rectangle((left + round(width * 0.916), top + round(height * 0.602),
                    left + round(width * 0.937), top + round(height * 0.631)), fill=shade)


def _event_signal(image, frame, event):
    accent = EVENT_COLORS[event][0]
    violet = EVENT_COLORS['overclock'][0]
    glow = violet if event == 'combo' and frame >= 4 else accent
    computer, (left, top) = _computer()
    width, height = computer.size
    x = left + round(width * 0.15)
    y = top + round(height * 0.32)
    screen_width, screen_height = round(width * 0.34), round(height * 0.22)
    draw = ImageDraw.Draw(image)
    draw.rectangle((x, y, x + screen_width, y + screen_height), fill='#120f23')
    if event == 'rare' or (event == 'combo' and frame < 4):
        cx, cy = x + screen_width // 2, y + screen_height // 2
        radius = 4 + frame % 4
        draw.polygon(((cx, cy-radius), (cx+radius, cy), (cx, cy+radius), (cx-radius, cy)),
                     outline=accent, fill='#62402b')
        draw.point((cx, cy), fill=INK)
        for index, (sx, sy) in enumerate(((489, 96), (713, 107), (467, 132), (732, 145))):
            if (index + frame) % 4 != 0:
                dy = (frame + index * 2) % 5 - 2
                draw.line((sx-3, sy+dy, sx+3, sy+dy), fill=accent)
                draw.line((sx, sy+dy-3, sx, sy+dy+3), fill=accent)
    else:
        wave = [(x + offset, y + screen_height // 2 + round(6 * sin(offset * 0.31 + frame * 0.8)))
                for offset in range(1, screen_width)]
        draw.line(wave, fill=violet, width=2)
        for direction in (-1, 1):
            packet = 600 + direction * (34 + frame * 39)
            draw.rectangle((packet - 6, BUS_Y - 2, packet + 6, BUS_Y + 2), fill=violet)
    draw.rectangle((left + round(width * 0.916), top + round(height * 0.602),
                    left + round(width * 0.937), top + round(height * 0.631)), fill=glow)
    leds = ImageDraw.Draw(image, 'RGBA')
    rgb = tuple(bytes.fromhex(glow[1:]))
    for x in (214, 909):
        leds.rectangle((x, 28, x + 73, 38), fill=(*rgb, 140 + (frame % 4) * 17))


@lru_cache(maxsize=16)
def _active_image(levels, decorations):
    base = _build_scene(levels, decorations)
    draw = ImageDraw.Draw(base)
    _footer(draw)
    _label(draw, (117, 570), 'MINING IN PROGRESS', 28, MINT, 480, display=True)
    frames = []
    for index in range(8):
        frame = base.copy()
        _mining_signal(frame, index)
        draw = ImageDraw.Draw(frame)
        for slot, level in zip(SLOT_CENTERS, levels):
            if level:
                x = round(600 + (slot - 600) * (index + 1) / 8)
                draw.rectangle((x - 4, BUS_Y - 2, x + 4, BUS_Y + 2), fill=MINT)
        for light in range(8):
            x = 746 + light * 41
            shade = MINT if (light - index) % 8 < 3 else '#234557'
            draw.rectangle((x, 579, x + 29, 591), fill=shade)
        frames.append(frame)
    return _encode(frames, gif=True).getvalue()


def _decoration_keys(decorations):
    return tuple(key for key in ROOM_OBJECTS if key in decorations)


def mining_animation(upgrades=None, decorations=()):
    return BytesIO(_active_image(_levels(upgrades), _decoration_keys(decorations)))


@lru_cache(maxsize=24)
def _workshop_image(levels, decorations):
    image = _build_scene(levels, decorations)
    draw = ImageDraw.Draw(image)
    _footer(draw)
    _label(draw, (117, 569), 'RIG STANDBY', 27, MINT, 450, display=True)
    _label(draw, (1079, 585), f'{sum(level > 0 for level in levels)} / 4 UPGRADED', 23, MUTED, 520, anchor='rm')
    output = BytesIO()
    image.save(output, format='JPEG', quality=92, optimize=True)
    return output.getvalue()


def workshop_image(upgrades=None, decorations=()):
    return _workshop_image(_levels(upgrades), _decoration_keys(decorations))


def workshop_postcard(display_name, upgrades=None, decorations=()):
    room = _build_scene(_levels(upgrades), _decoration_keys(decorations), postcard_name=display_name)
    return _encode(room.crop((0, 0, WIDTH, 576)))


def hardware_card(parts):
    """Show all available upgrade levels and prices with their standalone sprites."""
    image = Image.new('RGB', (WIDTH, HEIGHT), '#080d20')
    draw = ImageDraw.Draw(image)
    _label(draw, (35, 22), 'DCORE / Hardware', 39, MINT, display=True)
    for index, (upgrade_id, level, cap, cost) in enumerate(parts):
        component, effect, accent, filename = HARDWARE[upgrade_id]
        x = 36 + index % 2 * 570
        y = 86 + index // 2 * 270
        draw.rounded_rectangle((x, y, x + 555, y + 250), radius=19, fill=PANEL, outline='#3b506f', width=2)
        _center_sprite(image, _sprite(filename, 235, 168), x + 135, y + 125)
        _label(draw, (x + 272, y + 36), component, 48, accent, 258, display=True)
        _label(draw, (x + 275, y + 99), effect, 27, MUTED, 251)
        _label(draw, (x + 275, y + 141), f'LV {level} / {cap}', 28, width=251)
        price = f'{cost:,} NOVO' if cost is not None else 'MAX LEVEL'
        _label(draw, (x + 275, y + 187), price, 30, accent, 251)
    return _encode(image)


def generate_mine_card(username, avatar_url, block_number, reward_text, xp_gained,
                       xp_bonus_text, streak_days, streak_milestone, level, current_xp,
                       max_xp, level_up=False, lucky=False, overclock=False,
                       token_symbol=None, upgrades=None, decorations=(), **kwargs):
    event = 'combo' if lucky and overclock else 'rare' if lucky else 'overclock' if overclock else None
    accent = EVENT_COLORS[event][0] if event else MINT
    base = _build_scene(_levels(upgrades), _decoration_keys(decorations), event)
    draw = ImageDraw.Draw(base)
    _footer(draw)
    reward = re.sub(r'<a?:\w+:\d+>', '', str(reward_text or '')).strip().lstrip('+')
    if token_symbol and len(reward.split()) == 1:
        reward += f' {token_symbol.upper()}'
    milestone = {'combo': 'LUCKY BLOCK + OVERCLOCK', 'rare': 'LUCKY BLOCK', 'overclock': 'OVERCLOCK'}.get(
        event, 'LEVEL UP' if level_up else 'BLOCK MINED')
    _label(draw, (117, 557), f'{milestone}  #{block_number:,}', 20, MUTED, 432)
    _label(draw, (115, 581), '+' + reward, 31, accent, 434, display=True)
    _label(draw, (640, 557), f'+{xp_gained:,} XP  /  LV {level}', 24, INK, 276)
    _bar(draw, (640, 593, 887, 605), current_xp / max_xp if max_xp > 0 else 0, accent)
    _label(draw, (1079, 586), f'{streak_days}D STREAK', 21, MUTED, 150, anchor='rm')
    frames = []
    for index in (range(8) if event else (0, 2, 4, 6)):
        frame = base.copy()
        if event:
            _event_signal(frame, index, event)
        else:
            _mining_signal(frame, index)
        frames.append(frame)
    return _encode(frames, gif=True)
