"""DCORE token-rain event cards and public, read-only actions."""
import asyncio
import logging
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import discord
from discord.ext import commands
from PIL import Image, ImageDraw

from tools.help_branding import COLOR, DASHBOARD_URL, emoji
from tools.faucet_card_gen import _font, _fit_font, quantity_text

ARTWORK = Path(__file__).resolve().parents[1] / 'assets' / 'tiprain' / 'rain-background.jpg'
log = logging.getLogger(__name__)


def quantity(amount, token):
    return f'{quantity_text(amount, token.get("precision", 8))} {token["symbol"]}'


def card(bot, title, description, color=COLOR):
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_author(name='DCORE · Token rain')
    embed.set_footer(text='DCORE · Community activity, token rewards')
    return embed


def setup_embed(bot, step, question, total=7):
    embed = card(bot, f'TIPRAIN · Set up your storm', question)
    embed.add_field(name=f'Step {step}/{total}', value='▰' * step + '▱' * (total - step), inline=False)
    embed.set_footer(text='DCORE · Reply in this channel within 60 seconds')
    return embed


def rain_embed(bot, token, owner, channel, duration, min_amount, max_amount, total_amount, drop_interval, *, confirm=False):
    title = 'TIPRAIN · Review your storm' if confirm else 'TIPRAIN · The storm is live'
    description = 'Review the details, then start the rain.' if confirm else f'{emoji(bot, "rain")} Chat in {channel.mention} to take part. The most active eligible member can win each drop; ties are random.'
    embed = card(bot, title, description)
    embed.add_field(name='Reward pool', value=f'**{quantity(total_amount, token)}**', inline=False)
    embed.add_field(name='Per drop', value=f'{quantity(min_amount, token)} – {quantity(max_amount, token)}', inline=True)
    embed.add_field(name='Drop interval', value=f'Every **{drop_interval:g}s**', inline=True)
    embed.add_field(name='Duration', value=f'**{duration:g} minutes**', inline=True)
    embed.add_field(name='Channel', value=channel.mention, inline=True)
    embed.add_field(name='Hosted by', value=owner.mention, inline=True)
    if confirm:
        embed.set_footer(text='DCORE · Confirm within 30 seconds · Funded from your balance')
    return embed


def drop_embed(bot, winner, amount, token, remaining, total, messages, has_pass=False):
    embed = card(bot, 'TIPRAIN · Drop caught', f'{emoji(bot, "rain")} **{winner.display_name}** earned **{quantity(amount, token)}**.', color=0xA855F7)
    embed.add_field(name='Activity', value=f'**{messages}** messages · Last 60 seconds', inline=True)
    embed.add_field(name='Pool remaining', value=quantity(remaining, token), inline=True)
    if has_pass:
        embed.add_field(name='Monthly pass', value='Bonus active · Limited by the remaining pool', inline=False)
    filled = max(0, min(10, round((total - remaining) / total * 10))) if total > 0 else 0
    embed.set_footer(text=f'DCORE · Pool used {"▰" * filled}{"▱" * (10 - filled)}')
    return embed


def reminder_embed(bot, token, remaining, channel):
    embed = card(bot, 'TIPRAIN · The storm continues', f'{emoji(bot, "rain")} Join the conversation in {channel.mention} to take part.')
    embed.add_field(name='Still in the pool', value=f'**{quantity(remaining, token)}**', inline=False)
    return embed


def summary_embed(bot, token, owner, distributed, drops, winners, remaining, *, returned=True, failed=0):
    needs_attention = (remaining > 0 and not returned) or failed > 0
    embed = card(bot, 'TIPRAIN · Storm complete' if not needs_attention else 'TIPRAIN · Storm ended — review needed',
                 f'{emoji(bot, "rain")} Thanks for keeping the conversation alive!',
                 color=0xFFB703 if needs_attention else COLOR)
    embed.add_field(name='Rewards delivered', value=f'**{quantity(distributed, token)}**', inline=False)
    embed.add_field(name='Successful drops', value=str(drops), inline=True)
    embed.add_field(name='Unique winners', value=str(winners), inline=True)
    if remaining > 0:
        embed.add_field(name='Returned to host' if returned else 'Return needs attention',
                        value=f'{quantity(remaining, token)} · {owner.mention}', inline=False)
    if failed > 0:
        embed.add_field(name='Uncredited drops', value=f'{quantity(failed, token)} · Contact an administrator to review.', inline=False)
    return embed


@lru_cache(maxsize=1)
def _background():
    with Image.open(ARTWORK) as image:
        return image.convert('RGBA').resize((1200, 480), Image.Resampling.LANCZOS)


def render_rain_card(host, token, amount, duration=0, interval=0, *, finished=False, drops=0, winners=0, confirm=False):
    image = _background().copy()
    panel = Image.new('RGBA', image.size)
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((34, 34, 601, 446), radius=20, fill=(5, 10, 29, 224), outline=(82, 97, 176, 175), width=2)
    image = Image.alpha_composite(image, panel)
    draw = ImageDraw.Draw(image)
    draw.line((58, 62, 90, 62), fill='#00f0ff', width=4)
    draw.text((103, 45), 'DCORE / TIPRAIN', font=_font(25), fill='#b6c8ff')
    heading = 'REWARDS DELIVERED' if finished else 'REWARD POOL / REVIEW' if confirm else 'THE TOKEN STORM IS LIVE'
    draw.text((59, 105), heading, font=_font(23), fill='#7fffd7')
    text = quantity_text(amount, token.get('precision', 8))
    draw.text((53, 139), text, font=_fit_font(draw, text, 91, 510, True), fill='#f5fcff', stroke_width=1, stroke_fill='#5bd4ff')
    draw.text((59, 239), token['symbol'], font=_fit_font(draw, token['symbol'], 42, 510, True), fill='#ffcf65')
    metrics = [('SUCCESSFUL DROPS', str(drops)), ('UNIQUE WINNERS', str(winners))] if finished else [('DURATION', f'{duration:g} MINUTES'), ('DROPS EVERY', f'{interval:g} SECONDS')]
    for index, (label, value) in enumerate(metrics):
        x = 59 + index * 264
        draw.rounded_rectangle((x, 305, x + 252, 363), radius=10, fill='#111d37' if index == 0 else '#241440', outline='#2c536e' if index == 0 else '#754da9')
        draw.text((x + 14, 308), label, font=_font(14), fill='#a7bedf')
        draw.text((x + 14, 331), value, font=_font(19), fill='#eaf7ff')
    name = ('Hosted by ' if not finished else 'Thank you, ') + str(host)
    draw.text((59, 396), name, font=_fit_font(draw, name, 22, 510), fill='#b6c8e9')
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    buffer.seek(0)
    return buffer


async def send_rain_card(target, embed, *, artwork=None, view=None, ephemeral=None):
    files = []
    if artwork:
        try:
            buffer = await asyncio.to_thread(render_rain_card, **artwork)
            files = [discord.File(buffer, filename='dcore-tiprain.png', description='DCORE token-rain event card')]
            embed.set_image(url='attachment://dcore-tiprain.png')
        except Exception:
            log.exception('Could not render tiprain artwork; sending event details')
    kwargs = {'embed': embed}
    if view is not None:
        kwargs['view'] = view
    if ephemeral is not None:
        kwargs['ephemeral'] = ephemeral
    try:
        try:
            message = await target.send(files=files, **kwargs)
        except discord.Forbidden:
            embed.set_image(url=None)
            message = await target.send(**kwargs)
        if view is not None:
            view.message = message
        return message
    finally:
        for file in files:
            file.close()


class RainActionsView(discord.ui.View):
    def __init__(self, bot, *, active=True, timeout=600):
        super().__init__(timeout=timeout)
        self.bot = bot
        self.message = None
        if active:
            join = discord.ui.Button(label='How to join', emoji=emoji(bot, 'rain'), style=discord.ButtonStyle.primary)
            join.callback = self.join_info
            self.add_item(join)
        balance = discord.ui.Button(label='Balance', emoji=emoji(bot, 'faucet_balance'), style=discord.ButtonStyle.secondary)
        balance.callback = self.balance
        self.add_item(balance)
        self.add_item(discord.ui.Button(label='Dashboard', url=DASHBOARD_URL, emoji=emoji(bot, 'faucet_dashboard')))

    async def join_info(self, interaction):
        embed = card(self.bot, 'TIPRAIN · Join the conversation',
            'Chat naturally in the event channel. The most active eligible member in the last 60 seconds can win each drop. Ties are random.\n\n'
            'Monthly pass holders can receive a 20% bonus, capped by the remaining pool. There is no entry fee or join button.')
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def balance(self, interaction):
        command = self.bot.get_command('balance')
        if command:
            ctx = await commands.Context.from_interaction(interaction)
            await ctx.invoke(command)
        else:
            await interaction.response.send_message('Use /balance to check your wallet.', ephemeral=True)

    async def on_timeout(self):
        for item in self.children:
            if item.url is None:
                item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class RainConfirmView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=30)
        self.message = None

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


async def close_rain_status(message, embed, view):
    view.stop()
    # A final embed's image references a different message's attachment.
    # Clear it when replacing the old status, so no image is left floating.
    embed = embed.copy()
    embed.set_image(url=None)
    try:
        await message.edit(embed=embed, attachments=[], view=None)
    except discord.HTTPException:
        log.exception('Could not close the original tiprain status message')
