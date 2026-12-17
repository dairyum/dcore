"""Compact DCORE faucet reward and cooldown cards."""
import asyncio
import logging
import discord
from discord.ext import commands

from tools.help_branding import COLOR, DASHBOARD_URL, emoji
from tools.deposit_ui import brand_card, deposit_files, network_info
from tools.faucet_card_gen import render_faucet_card, quantity_text

log = logging.getLogger(__name__)


def reward_embed(bot, user, amount, token, claimed_at, exempt=False):
    embed = brand_card(bot, 'FAUCET · Reward unlocked',
                       f'{emoji(bot, "faucet_claim")} **Claim successful** · Your tokens are in your wallet.')
    embed.set_author(name='DCORE · Faucet')
    quantity = quantity_text(amount, token.get('precision', 8))
    embed.add_field(name='You received',
                    value=f'**+{quantity} {token["symbol"]}** {token.get("emoji", "")}', inline=False)
    embed.add_field(name='Network', value=network_info(token['blockchain'])[0], inline=True)
    embed.add_field(name='Next claim', value='**Ready now** · Owner access' if exempt else
                    f'<t:{int(claimed_at + 3600)}:R>', inline=True)
    embed.set_footer(text=f'DCORE · Credited to {user.display_name}')
    return embed


def waiting_embed(bot, ready_at, banned=False):
    embed = brand_card(bot, 'Your faucet access is paused' if banned else 'Your next reward is on its way',
                       f'You can claim again **<t:{int(ready_at)}:R>**.', color=0xA855F7)
    embed.set_author(name='DCORE · Faucet')
    embed.set_footer(text='DCORE · One claim per hour')
    return embed


async def send_faucet_card(ctx, embed, view=None, ephemeral=False):
    files = deposit_files()
    if view is not None and view.reward_data is not None:
        try:
            data = view.reward_data
            buffer = await asyncio.to_thread(
                render_faucet_card, ctx.author.display_name, data['amount'], data['token']['symbol'],
                network_info(data['token']['blockchain'])[0], data['token'].get('precision', 8), view.exempt)
            reward_file = discord.File(buffer, filename='dcore-faucet-reward.png',
                                       description=f"Faucet reward: {quantity_text(data['amount'], data['token'].get('precision', 8))} {data['token']['symbol']}")
            # Do not send an unused mascot attachment: Discord displays it
            # outside the embed when the thumbnail is removed.
            for file in files:
                file.close()
            files = [reward_file]
            embed.set_image(url='attachment://dcore-faucet-reward.png')
            # The full-size illustration already includes the mascot.
            embed.set_thumbnail(url=None)
        except Exception:
            log.exception('Could not render faucet reward artwork; sending the text reward')
    try:
        try:
            message = await ctx.send(embed=embed, view=view, files=files, ephemeral=ephemeral)
        except discord.Forbidden:
            embed.set_thumbnail(url=None)
            embed.set_image(url=None)
            message = await ctx.send(embed=embed, view=view, ephemeral=ephemeral)
        if view:
            view.message = message
        return message
    finally:
        for file in files:
            file.close()


class FaucetRewardView(discord.ui.View):
    def __init__(self, bot, user, exempt=False, reward_data=None):
        super().__init__(timeout=300)
        self.bot = bot
        self.user = user
        self.message = None
        self.exempt = exempt
        self.reward_data = reward_data
        balance = discord.ui.Button(label='Balance', emoji=emoji(bot, 'faucet_balance'), style=discord.ButtonStyle.secondary)
        balance.callback = self.balance
        self.add_item(balance)
        if exempt:
            claim = discord.ui.Button(label='Claim again', emoji=emoji(bot, 'faucet_claim'), style=discord.ButtonStyle.success)
            claim.callback = self.claim
            self.add_item(claim)
        self.add_item(discord.ui.Button(label='Dashboard', url=DASHBOARD_URL, emoji=emoji(bot, 'faucet_dashboard')))

    async def invoke(self, interaction, name):
        command = self.bot.get_command(name)
        if command is None:
            await interaction.response.send_message(f'Use /{name} to continue.', ephemeral=True)
            return
        ctx = await commands.Context.from_interaction(interaction)
        await ctx.invoke(command)

    async def balance(self, interaction):
        await self.invoke(interaction, 'balance')

    async def claim(self, interaction):
        await self.invoke(interaction, 'faucet')

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user.id:
            await interaction.response.send_message('Use /faucet to claim your own reward.', ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            if item.url is None:
                item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass
