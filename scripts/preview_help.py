"""Render a layout reference from real help embeds; no Discord connection required."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
import sys
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cogs.help import COMMAND_SECTIONS
from tools.help_ui import ModernHelpMenu
from tools.help_branding import ASSETS


def font(size, bold=False):
    directory = Path('C:/Windows/Fonts')
    name = 'segoeuib.ttf' if bold else 'segoeui.ttf'
    return ImageFont.truetype(str(directory / name), size)


def clean(text):
    for mark in ('**', '`', '💎', '⛏️', '✨', '🤖', '🔎', '🔮', '🎫', '⚡', '📊', '💬', '🪙', '🛡️', '🎁', '🧩'):
        text = text.replace(mark, '')
    return text.strip()


def card(image, origin, embed, kind):
    x, y = origin
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((x, y, x + 530, y + 655), radius=15, fill='#151923', outline='#30384a', width=2)
    draw.rounded_rectangle((x, y, x + 5, y + 655), radius=3, fill='#00f0ff')
    mascot = Image.open(ASSETS / 'emojis' / 'dcore_mascot.png').convert('RGBA').resize((64, 64))
    image.paste(mascot, (x + 441, y + 20), mascot)
    draw.text((x + 24, y + 24), embed.title, font=font(23, True), fill='#f1f5ff')
    cursor = y + 66
    for text in clean(embed.description).splitlines():
        for line in textwrap.wrap(text, 49):
            draw.text((x + 24, cursor), line, font=font(17), fill='#aeb9ce')
            cursor += 24
    cursor += 18
    if kind == 'home':
        for i, (key, label, description) in enumerate((
                ('economy', 'Your wallet', 'Balances, deposits\n& tips'),
                ('mining', 'Earn tokens', 'Mining, rewards\n& progress'),
                ('ai', 'Create & explore', 'AI, images\n& tools'))):
            column = x + 24 + i * 163
            icon = Image.open(ASSETS / 'emojis' / f'dcore_{key}.png').resize((40, 40))
            image.paste(icon, (column, cursor), icon)
            draw.text((column, cursor + 47), label, font=font(17, True), fill='#f1f5ff')
            draw.multiline_text((column, cursor + 74), description, font=font(15), fill='#9daac0', spacing=5)
        banner = Image.open(ASSETS / 'dcore-banner.jpg').resize((482, 161))
        image.paste(banner, (x + 24, cursor + 142))
        cursor += 328
    else:
        for field in embed.fields:
            draw.text((x + 24, cursor), clean(field.name), font=font(18, True), fill='#e9f8ff')
            cursor += 27
            for line in textwrap.wrap(clean(field.value), 55):
                draw.text((x + 24, cursor), line, font=font(16), fill='#aeb9ce')
                cursor += 23
            cursor += 18
    cursor = max(cursor, y + 475)
    draw.rounded_rectangle((x + 24, cursor, x + 506, cursor + 42), radius=7, fill='#222936', outline='#3c4659')
    draw.text((x + 38, cursor + 9), 'Explore a category…' if kind == 'home' else 'Economy & Wallet', font=font(17), fill='#e3e9f6')
    draw.text((x + 480, cursor + 9), '⌄', font=font(18), fill='#00f0ff')
    if kind == 'home':
        labels = ['Wallet', 'Mining', 'AI & Images']
    else:
        cursor += 52
        draw.rounded_rectangle((x + 24, cursor, x + 506, cursor + 42), radius=7, fill='#222936', outline='#3c4659')
        draw.text((x + 38, cursor + 9), 'View a command & example…', font=font(17), fill='#e3e9f6')
        labels = ['Previous', '1/4', 'Home', 'Next']
    cursor += 54
    for i, label in enumerate(labels):
        width = 146 if kind == 'home' else 108
        left = x + 24 + i * (width + 12)
        draw.rounded_rectangle((left, cursor, left + width, cursor + 36), radius=6, fill='#263966' if label in ('Wallet', 'Home') else '#262e3d')
        draw.text((left + 12, cursor + 6), label, font=font(16, True), fill='#e2efff')
    draw.text((x + 24, y + 626), 'DCORE · Interactive help · English', font=font(13), fill='#718099')


async def main():
    ctx = SimpleNamespace(author=SimpleNamespace(id=42, display_name='Dairyum'),
                          bot=SimpleNamespace(get_command=lambda name: SimpleNamespace(app_command=object())))
    menu = ModernHelpMenu(ctx, '.', sections=COMMAND_SECTIONS)
    image = Image.new('RGB', (1160, 800), '#080d17')
    draw = ImageDraw.Draw(image)
    draw.text((35, 22), 'DCORE / HELP REDESIGN', font=font(25, True), fill='#f0f8ff')
    draw.text((35, 59), 'Layout preview · Actual content from the bot · Discord controls may render differently', font=font(16), fill='#8492aa')
    card(image, (35, 109), menu.initial_embed, 'home')
    menu.current_section = 'economy'
    card(image, (595, 109), menu.render(), 'section')
    image.save(ASSETS / 'help-preview.png')

    sheet = Image.new('RGB', (760, 740), '#080d17')
    draw = ImageDraw.Draw(sheet)
    draw.text((25, 18), 'DCORE CUSTOM EMOJIS', font=font(24, True), fill='#f0f8ff')
    paths = sorted((ASSETS / 'emojis').glob('*.png'))
    for index, path in enumerate(paths):
        x = 25 + (index % 5) * 148
        y = 78 + (index // 5) * 160
        icon = Image.open(path).convert('RGBA')
        sheet.paste(icon, (x, y), icon)
        draw.text((x + 6, y + 128), path.stem.replace('dcore_', ''), font=font(15), fill='#b2c2d8')
    sheet.save(ASSETS / 'emoji-preview.png')
    print('Saved help-preview.png and emoji-preview.png')


if __name__ == '__main__':
    asyncio.run(main())
