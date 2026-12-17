"""Original DCORE mining pictograms, rendered as transparent Discord PNGs."""
from pathlib import Path
from PIL import Image, ImageDraw

OUTPUT = Path(__file__).resolve().parents[1] / 'assets' / 'help' / 'emojis'
NAMES = ('mine_efficiency', 'mine_speed', 'mine_luck', 'mine_xp',
         'mine_upgrades', 'mine_earns', 'mine_changelog')


def build_icon(name):
    image = Image.new('RGBA', (512, 512))
    draw = ImageDraw.Draw(image)
    cyan, mint, white, purple = '#00e5ff', '#6bf0bb', '#effcff', '#a855f7'

    def line(points, color=cyan, width=6):
        draw.line([(x * 4, y * 4) for x, y in points], fill=color, width=width * 4, joint='curve')

    def poly(points, color):
        draw.polygon([(x * 4, y * 4) for x, y in points], fill=color)

    def circle(box, color, width=0):
        draw.ellipse(tuple(v * 4 for v in box), fill=None if width else color,
                     outline=color, width=width * 4)

    def box(coords, color=cyan):
        draw.rounded_rectangle(tuple(v * 4 for v in coords), 6 * 4, outline=color, width=5 * 4)

    if name == 'mine_efficiency':
        poly([(72, 12), (27, 70), (56, 70), (48, 116), (104, 49), (74, 49)], mint)
        line([(68, 28), (43, 61)], white, 3)
    elif name == 'mine_speed':
        poly([(86, 14), (105, 20), (108, 41), (67, 87), (43, 64)], cyan)
        poly([(43, 52), (22, 60), (18, 86), (46, 74)], purple)
        poly([(78, 85), (67, 109), (43, 113), (56, 84)], purple)
        circle((77, 29, 94, 46), white)
        line([(36, 85), (19, 103)], mint, 6)
        line([(44, 94), (32, 111)], mint, 4)
    elif name == 'mine_luck':
        for coords in ((34, 18, 65, 58), (64, 18, 95, 58), (22, 49, 64, 86), (65, 49, 107, 86)):
            circle(coords, mint)
        line([(65, 64), (69, 94), (54, 111)], cyan, 7)
        circle((57, 49, 73, 65), white)
    elif name == 'mine_xp':
        box((17, 77, 35, 109), purple)
        box((46, 57, 64, 109), cyan)
        box((76, 35, 94, 109), mint)
        line([(19, 56), (52, 25), (105, 25)], white, 5)
        line([(91, 12), (106, 25), (91, 38)], white, 5)
    elif name == 'mine_upgrades':
        box((17, 19, 112, 111))
        for x, y in ((39, 50), (65, 79), (91, 40)):
            line([(x, 32), (x, 98)], purple, 4)
            box((x - 8, y - 8, x + 8, y + 8), mint)
    elif name == 'mine_earns':
        box((15, 52, 67, 104), purple)
        line([(25, 68), (54, 68)], white, 4)
        line([(25, 81), (44, 81)], white, 4)
        circle((59, 21, 111, 73), mint, 5)
        line([(75, 48), (84, 57), (99, 38)], white, 5)
        line([(82, 88), (109, 88)], cyan, 5)
        line([(98, 77), (110, 88), (98, 99)], cyan, 5)
    elif name == 'mine_changelog':
        box((28, 16, 100, 113))
        for y in (42, 65, 88):
            circle((40, y - 3, 46, y + 3), mint)
            line([(56, y), (85, y)], white, 4)
        line([(44, 16), (44, 9), (83, 9), (83, 16)], purple, 4)
    else:
        raise ValueError(name)
    return image.resize((128, 128), Image.Resampling.LANCZOS)


if __name__ == '__main__':
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        build_icon(name).save(OUTPUT / f'dcore_{name}.png', optimize=True)
    print(f'Created {len(NAMES)} mining emojis in {OUTPUT}')
