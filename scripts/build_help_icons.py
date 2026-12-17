"""Build DCORE's original neon pictogram set as Discord-ready transparent PNGs."""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'assets' / 'help' / 'emojis'
CYAN = '#00f0ff'
PURPLE = '#a855f7'
WHITE = '#effcff'


def build_icon(name):
    scale = 4
    canvas = Image.new('RGBA', (128 * scale, 128 * scale))
    d = ImageDraw.Draw(canvas)

    def points(coords):
        return [(int(x * scale), int(y * scale)) for x, y in coords]

    def line(coords, color=CYAN, width=6):
        d.line(points(coords), fill=color, width=width * scale, joint='curve')

    def polygon(coords, fill=None, outline=CYAN, width=4):
        d.polygon(points(coords), fill=fill)
        if outline:
            line(coords + [coords[0]], outline, width)

    def box(coords, color=CYAN, radius=7, width=5, fill=None):
        d.rounded_rectangle(tuple(int(v * scale) for v in coords), radius * scale,
                            fill=fill, outline=color, width=width * scale)

    def circle(coords, color=CYAN, width=5, fill=None):
        d.ellipse(tuple(int(v * scale) for v in coords), fill=fill,
                  outline=color, width=width * scale)

    # Helmet-like angular frame unifies the set with DCORE's mascot.
    polygon([(64, 5), (112, 32), (112, 92), (64, 121), (16, 92), (16, 32)],
            fill='#10132be8', outline=PURPLE, width=4)
    line([(28, 34), (28, 24), (40, 31)], CYAN, 3)
    line([(88, 31), (100, 24), (100, 34)], CYAN, 3)

    if name == 'economy':
        box((33, 44, 96, 87))
        box((71, 55, 99, 76), color=WHITE, fill='#25254a')
        circle((78, 62, 83, 67), width=2, fill=CYAN)
        line([(36, 44), (80, 34), (88, 44)], PURPLE, 4)
    elif name == 'mining':
        line([(43, 91), (78, 42)], WHITE, 8)
        line([(34, 49), (56, 35), (80, 38), (97, 55)], CYAN, 8)
        line([(36, 49), (54, 45)], PURPLE, 4)
    elif name == 'leveling':
        polygon([(70, 31), (39, 67), (59, 67), (52, 96), (87, 55), (67, 55)], fill=CYAN, outline=WHITE, width=2)
    elif name == 'stats':
        box((34, 68, 46, 92), fill=PURPLE, color=PURPLE, radius=3)
        box((58, 52, 70, 92), fill=CYAN, radius=3)
        box((82, 35, 94, 92), fill=WHITE, color=WHITE, radius=3)
    elif name == 'social':
        box((31, 38, 87, 74))
        line([(42, 74), (42, 87), (58, 74)], CYAN, 5)
        line([(91, 52), (99, 52), (99, 87), (83, 87), (83, 97), (70, 87)], PURPLE, 5)
        line([(42, 52), (75, 52)], WHITE, 4)
        line([(42, 62), (65, 62)], WHITE, 4)
    elif name == 'ai':
        box((41, 41, 87, 87), radius=9)
        for n in (50, 64, 78):
            line([(n, 31), (n, 41)], PURPLE, 4)
            line([(n, 87), (n, 97)], PURPLE, 4)
            line([(31, n), (41, n)], PURPLE, 4)
            line([(87, n), (97, n)], PURPLE, 4)
        polygon([(64, 50), (69, 59), (78, 64), (69, 69), (64, 78), (59, 69), (50, 64), (59, 59)], fill=WHITE, outline=None)
    elif name == 'tokens':
        circle((35, 35, 94, 94), color=PURPLE, width=6)
        circle((41, 35, 88, 94), color=CYAN, width=4)
        line([(57, 47), (69, 47), (78, 56), (78, 73), (69, 82), (57, 82), (57, 47)], WHITE, 5)
    elif name == 'nft':
        polygon([(64, 32), (94, 58), (64, 96), (34, 58)], fill='#252354', outline=CYAN, width=5)
        line([(34, 58), (94, 58)], WHITE, 3)
        line([(64, 32), (53, 58), (64, 96), (75, 58), (64, 32)], PURPLE, 3)
    elif name in ('reputation', 'support'):
        polygon([(64, 32), (91, 44), (87, 75), (64, 96), (41, 75), (37, 44)], outline=CYAN, width=5)
        line([(50, 63), (60, 74), (79, 53)], WHITE, 6)
    elif name == 'tickets':
        box((33, 44, 95, 85), radius=4)
        circle((25, 57, 42, 74), color=PURPLE, fill='#10132b', width=3)
        circle((86, 57, 103, 74), color=PURPLE, fill='#10132b', width=3)
        for y in (51, 62, 73):
            line([(71, y), (71, y + 5)], WHITE, 3)
    elif name == 'community':
        box((34, 59, 94, 94), color=CYAN, radius=3)
        box((30, 49, 98, 63), color=WHITE, radius=2)
        line([(64, 49), (64, 94)], PURPLE, 6)
        line([(64, 49), (45, 44), (42, 33), (53, 31), (64, 49), (75, 31), (86, 33), (83, 44), (64, 49)], CYAN, 4)
    elif name == 'search':
        circle((33, 31, 77, 75), width=6)
        line([(72, 71), (95, 95)], WHITE, 9)
    elif name == 'home':
        line([(31, 60), (64, 31), (97, 60)], WHITE, 6)
        line([(40, 56), (40, 93), (88, 93), (88, 56)], CYAN, 5)
        line([(56, 93), (56, 71), (72, 71), (72, 93)], PURPLE, 5)
    elif name in ('previous', 'next'):
        coords = [(77, 38), (49, 64), (77, 90)]
        if name == 'next':
            coords = [(128 - x, y) for x, y in coords]
        line(coords, WHITE, 9)
    elif name == 'dashboard':
        box((31, 36, 97, 82), radius=4)
        line([(64, 82), (64, 96)], PURPLE, 5)
        line([(48, 96), (80, 96)], WHITE, 5)
        line([(41, 68), (52, 54), (64, 61), (86, 45)], CYAN, 4)

    return canvas.resize((128, 128), Image.Resampling.LANCZOS)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    names = ['economy', 'mining', 'leveling', 'stats', 'social', 'ai', 'tokens', 'nft',
             'reputation', 'tickets', 'community', 'home', 'search', 'previous',
             'next', 'dashboard', 'support']
    for name in names:
        build_icon(name).save(OUTPUT / f'dcore_{name}.png', optimize=True)
    print(f'Built {len(names)} original icons in {OUTPUT}')


if __name__ == '__main__':
    main()
