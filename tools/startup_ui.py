"""Branded startup notice; never probes or changes live services."""
import asyncio
import logging
import math
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO

import discord
from PIL import Image, ImageDraw

from tools.faucet_card_gen import ROOT, _font, _fit_font
from tools.help_branding import DASHBOARD_URL, PARENT_BRAND, SUPPORT_URL, emoji

log = logging.getLogger(__name__)


def latency_text(latency):
    return f'{round(latency * 1000):,} ms' if math.isfinite(latency) and latency >= 0 else 'Measuring'


@lru_cache(maxsize=1)
def _background():
    with Image.open(ROOT / 'assets/startup/startup-background.jpg') as image:
        return image.convert('RGBA')


def render_startup_card(version, latency, servers, users, text_commands, slash_commands, tokens, networks):
    image = _background().copy()
    panel = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((30, 28, 635, 452), radius=20,
                           fill=(5, 10, 29, 232), outline='#7064bd', width=2)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.ellipse((55, 52, 69, 66), fill='#65ffc1')
    draw.text((84, 42), 'DISCORD CONNECTED', font=_font(22), fill='#88f8ca')
    draw.text((50, 83), 'DCORE ONLINE', font=_fit_font(draw, 'DCORE ONLINE', 65, 560, True), fill='#edfbff')
    label = f'PROTOCOL v{version}  /  {latency_text(latency)}'
    draw.text((55, 159), label, font=_fit_font(draw, label, 23, 550), fill='#b7d5ff')
    metrics = [('SERVERS', f'{servers:,}'), ('USERS', f'{users:,}'),
               ('TEXT / SLASH', f'{text_commands:,} / {slash_commands:,}'),
               ('TOKENS', f'{tokens:,}'), ('NETWORKS', f'{networks:,}'), ('STATUS', 'ONLINE')]
    for index, (label, value) in enumerate(metrics):
        x = 55 + (index % 3) * 185
        y = 214 + (index // 3) * 89
        draw.rounded_rectangle((x, y, x + 174, y + 76), radius=10,
                               fill='#111c37', outline='#444979')
        draw.text((x + 12, y + 9), label, font=_font(14), fill='#a5b4de')
        draw.text((x + 12, y + 30), value, font=_fit_font(draw, value, 28, 150, True),
                  fill='#77f5d2' if label == 'STATUS' else '#f0f5ff')
    draw.text((55, 409), f'DCORE / PART OF {PARENT_BRAND}', font=_font(17), fill='#bda7ed')
    output = BytesIO()
    image.convert('RGB').save(output, format='PNG', optimize=True)
    output.seek(0)
    return output


async def send_startup_notice(channel, bot, *, version, started_at, servers, users,
                              text_commands, slash_commands):
    tokens, networks = len(bot.tokens), len(bot.networks)
    embed = discord.Embed(title='DCORE · Protocol online', color=0x00F0FF,
                          description='**Connected to Discord** · A new session has started.',
                          timestamp=datetime.now(timezone.utc))
    embed.add_field(name='Connection', value=f'`v{version}` · **{latency_text(bot.latency)}**')
    embed.add_field(name='Community', value=f'**{servers:,}** servers · **{users:,}** users')
    embed.add_field(name='Commands', value=f'**{text_commands:,}** text · **{slash_commands:,}** slash')
    embed.add_field(name='Assets', value=f'**{tokens:,}** tokens · **{networks:,}** networks')
    embed.add_field(name='Session started', value=f'<t:{int(started_at.timestamp())}:F>')
    embed.set_footer(text=f'DCORE · Part of {PARENT_BRAND}')
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label='Dashboard', url=DASHBOARD_URL, emoji=emoji(bot, 'dashboard')))
    view.add_item(discord.ui.Button(label='Support server', url=SUPPORT_URL, emoji=emoji(bot, 'support')))
    file = None
    try:
        try:
            buffer = await asyncio.to_thread(render_startup_card, version, bot.latency,
                servers, users, text_commands, slash_commands, tokens, networks)
            file = discord.File(buffer, filename='dcore-online.png')
            embed.set_image(url='attachment://dcore-online.png')
        except Exception:
            log.exception('Startup artwork unavailable; sending text notice')
        try:
            if file:
                return await channel.send(embed=embed, file=file, view=view)
            return await channel.send(embed=embed, view=view)
        except discord.Forbidden:
            if not file:
                raise
            embed.set_image(url=None)
            return await channel.send(embed=embed, view=view)
    except discord.HTTPException:
        # Notification failures must not stop the remaining startup work.
        log.exception('Could not send startup notice to the configured channel')
    finally:
        if file:
            file.close()
