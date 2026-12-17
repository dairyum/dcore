"""Layout reference for faucet cards, using example rewards and real embed content."""
from pathlib import Path
from types import SimpleNamespace
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.faucet_ui import reward_embed
from tools.help_branding import ASSETS


def font(size, bold=False):
    return ImageFont.truetype(f'C:/Windows/Fonts/{"segoeuib.ttf" if bold else "segoeui.ttf"}', size)


def main():
    from tools.faucet_card_gen import render_faucet_card
    from io import BytesIO
    image = Image.new('RGB', (1160, 700), '#080d17')
    draw = ImageDraw.Draw(image)
    draw.text((35, 22), 'DCORE / FAUCET REWARDS', font=font(26, True), fill='#f0faff')
    draw.text((35, 60), 'Layout preview · Real generated card and custom icons · Example reward data', font=font(16), fill='#8897b0')
    for index, exempt in enumerate((False, True)):
        x, y = 35 + 560 * index, 110
        username = 'Dairyum' if exempt else 'Player'
        draw.rounded_rectangle((x, y, x + 530, 585), radius=12, fill='#151923', outline='#30384a', width=2)
        draw.rounded_rectangle((x, y, x + 5, 585), radius=3, fill='#00f0ff')
        draw.text((x + 24, y + 18), 'DCORE · Faucet', font=font(14, True), fill='#a9c9df')
        draw.text((x + 24, y + 49), 'FAUCET · Reward unlocked', font=font(23, True), fill='#f1f5ff')
        draw.text((x + 24, y + 84), 'Claim successful · Your tokens are in your wallet.', font=font(16), fill='#b7c6db')
        draw.text((x + 24, y + 120), 'You received', font=font(14, True), fill='#e7f0ff')
        draw.text((x + 24, y + 144), '+0.00421 DTEM', font=font(19, True), fill='#f4fbff')
        draw.text((x + 24, y + 183), 'Network', font=font(14, True), fill='#e7f0ff')
        draw.text((x + 265, y + 183), 'Next claim', font=font(14, True), fill='#e7f0ff')
        draw.text((x + 24, y + 206), 'WAX Mainnet', font=font(16), fill='#b7c6db')
        draw.text((x + 265, y + 206), 'Ready now · Owner access' if exempt else 'In 1 hour', font=font(16), fill='#83ffe2' if exempt else '#b7c6db')
        buffer = render_faucet_card(username, 0.00421, 'DTEM', 'WAX Mainnet', 8, exempt)
        card = Image.open(buffer).convert('RGB').resize((482, 193), Image.Resampling.LANCZOS)
        image.paste(card, (x + 24, y + 247))
        draw.text((x + 24, 562), f'DCORE · Credited to {username}', font=font(12), fill='#8492a8')
        buttons = [('balance', 'Balance'), ('claim', 'Claim again'), ('dashboard', 'Dashboard')] if exempt else [('balance', 'Balance'), ('dashboard', 'Dashboard')]
        left = x
        for key, label in buttons:
            draw.rounded_rectangle((left, 599, left + 162, 641), radius=6, fill='#247f55' if key == 'claim' else '#242b39', outline='#3b455b')
            icon = Image.open(ASSETS / 'emojis' / f'dcore_faucet_{key}.png').convert('RGBA').resize((29, 29), Image.Resampling.LANCZOS)
            image.paste(icon, (left + 9, 605), icon)
            draw.text((left + 45, 608), label, font=font(16, True), fill='#f3f8ff')
            left += 172
    image.save(ASSETS / 'faucet-preview.png')
    icon_preview = Image.new('RGB', (480, 200), '#080d17')
    icon_draw = ImageDraw.Draw(icon_preview)
    for index, key in enumerate(('balance', 'claim', 'dashboard')):
        icon = Image.open(ASSETS / 'emojis' / f'dcore_faucet_{key}.png').convert('RGBA')
        icon_preview.paste(icon, (16 + index * 160, 15), icon)
        icon_draw.text((30 + index * 160, 160), key.title(), font=font(17, True), fill='#e7f0ff')
    icon_preview.save(ROOT / 'assets' / 'faucet' / 'button-icons-preview.png')
    print('Faucet layout and icon previews saved')


if __name__ == '__main__':
    main()
