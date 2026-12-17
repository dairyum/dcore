"""Visual reference built from the real deposit embeds; example data only."""
from pathlib import Path
from types import SimpleNamespace
import sys
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.deposit_ui import build_deposit_embed
from tools.help_branding import ASSETS


def font(size, bold=False):
    return ImageFont.truetype(f'C:/Windows/Fonts/{"segoeuib.ttf" if bold else "segoeui.ttf"}', size)


def clean(text):
    return text.replace('**', '').replace('`', '').replace('💎', '').replace('⚠', '').strip()


def main():
    image = Image.new('RGB', (1160, 880), '#080d17')
    d = ImageDraw.Draw(image)
    d.text((35, 22), 'DCORE / DEPOSITS', font=font(26, True), fill='#effaff')
    d.text((35, 60), 'Layout preview · Example deposit data · Discord controls may render differently', font=font(16), fill='#8897b0')
    examples = [('wax', 'NOVO', 'tempestgame1', '12345678'),
                ('polygon', 'POL', '0x1234567890abcdef1234567890abcdef12345678', '')]
    for index, args in enumerate(examples):
        embed = build_deposit_embed(SimpleNamespace(), *args)
        x, y = 35 + index * 560, 110
        d.rounded_rectangle((x, y, x + 530, 840), radius=15, fill='#151923', outline='#30384a', width=2)
        d.rounded_rectangle((x, y, x + 5, 840), radius=3, fill='#00f0ff')
        d.text((x + 24, y + 22), embed.author.name, font=font(15, True), fill='#00f0ff')
        d.text((x + 24, y + 55), embed.title, font=font(25, True), fill='#f1f5ff')
        mascot = Image.open(ASSETS / 'emojis' / 'dcore_mascot.png').convert('RGBA').resize((65, 65))
        image.paste(mascot, (x + 439, y + 20), mascot)
        cursor = y + 100
        for paragraph in clean(embed.description).splitlines():
            for line in textwrap.wrap(paragraph, 51):
                d.text((x + 24, cursor), line, font=font(17), fill='#aebbd0')
                cursor += 25
        cursor += 18
        for field in embed.fields:
            label = clean(field.name)
            d.text((x + 24, cursor), label, font=font(16, True), fill='#ffb703' if 'REQUIRED' in label else '#e7f0ff')
            cursor += 27
            value = clean(field.value)
            if field.name in ('Destination account', 'Deposit address') or 'REQUIRED' in field.name:
                d.rounded_rectangle((x + 24, cursor, x + 506, cursor + 43), radius=6, fill='#0b1120', outline='#3a4963')
                mono = ImageFont.truetype('C:/Windows/Fonts/consola.ttf', 16)
                d.text((x + 37, cursor + 10), value, font=mono, fill='#effaff')
                cursor += 58
            else:
                for line in textwrap.wrap(value, 55):
                    d.text((x + 24, cursor), line, font=font(16), fill='#aebbd0')
                    cursor += 23
                cursor += 13
        cursor = 720
        for row, labels in enumerate((['Copy details' if args[0] == 'wax' else 'Copy address', 'QR code'],
                                     ['How to deposit', 'Before you send', 'Wallets & explorers'])):
            left = x + 24
            for label in labels:
                width = 148 if row else 178
                d.rounded_rectangle((left, cursor, left + width, cursor + 36), radius=6, fill='#263966' if 'Copy' in label else '#262e3d')
                d.text((left + 9, cursor + 7), label, font=font(14, True), fill='#e7efff')
                left += width + 10
            cursor += 46
        d.text((x + 24, 819), 'DCORE · Verify the network and deposit details before confirming', font=font(12), fill='#8492a8')
    path = ASSETS / 'deposit-preview.png'
    image.save(path)
    print(path)


if __name__ == '__main__':
    main()
