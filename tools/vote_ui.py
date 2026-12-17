"""DCORE vote states, linked actions and attachment-safe illustrated cards."""
import asyncio
import logging
import discord

from tools.help_branding import COLOR, emoji
from tools.faucet_ui import FaucetRewardView
from tools.faucet_card_gen import quantity_text
from tools.deposit_ui import network_info
from tools.vote_card_gen import render_vote_card

log = logging.getLogger(__name__)


def vote_state_embed(bot, state='waiting', *, attempt=0, max_checks=5, interval=60, ready_at=None):
    states = {
        'waiting': ('VOTE · Support DCORE', 'Vote on **Top.gg** with your Discord account. We will verify it automatically.', COLOR),
        'not_detected': ('VOTE · Waiting for your vote', 'Your vote has not appeared yet. Use **Vote on Top.gg** below.', 0xFFB703),
        'no_account': ('VOTE · Connect your account', 'Log in to **Top.gg with Discord**, then vote for this bot.', 0xA855F7),
        'retry': ('VOTE · Verification delayed', 'Top.gg could not be reached. We will retry automatically.', 0xFFB703),
        'no_account_final': ('VOTE · Account required', 'Log in to **Top.gg with Discord**, vote, then run `/vote` again.', 0xA855F7),
        'not_detected_final': ('VOTE · Vote not detected', 'Complete your vote on Top.gg, then run `/vote` again to verify it.', 0xFFB703),
        'error': ('VOTE · Verification unavailable', 'We could not verify your vote. Try `/vote` again in a few minutes.', 0xFFB703),
        'unavailable': ('VOTE · Temporarily unavailable', 'Voting rewards are not configured right now. Please contact the bot owner.', 0xFFB703),
        'active': ('VOTE · Verification already running', 'Your vote is already being checked. Follow the progress on your previous message.', 0xA855F7),
        'empty': ('VOTE · Reward pool empty', 'Your vote was verified, but the reward pool cannot pay right now. No reward was claimed. Try `/vote` again later.', 0xFFB703),
        'cooldown': ('VOTE · Thanks for your support', f'Your next reward is available **<t:{int(ready_at or 0)}:R>**.', 0xA855F7),
    }
    title, text, color = states[state]
    embed = discord.Embed(title=title, description=f'{emoji(bot, "vote")} {text}', color=color)
    embed.set_author(name='DCORE · Voting rewards')
    if state in ('waiting', 'not_detected', 'no_account', 'retry'):
        embed.add_field(name='Verification', value=f'`{attempt}/{max_checks}` checks · Next check in **{interval}s**', inline=False)
        embed.add_field(name='Your reward', value='A random eligible token · Credited after verification', inline=False)
    embed.set_footer(text='DCORE · Verified votes, real token rewards')
    return embed


def vote_reward_embed(bot, user, amount, token, claimed_at, exempt=False):
    embed = discord.Embed(title='VOTE · Reward unlocked', color=COLOR,
        description=f'{emoji(bot, "vote")} **Vote verified** · Thank you for supporting DCORE!')
    embed.set_author(name='DCORE · Voting rewards')
    embed.add_field(name='You received', value=f'**+{quantity_text(amount, token.get("precision", 8))} {token["symbol"]}** {token.get("emoji", "")}', inline=False)
    embed.add_field(name='Network', value=network_info(token.get('blockchain') or 'unspecified')[0], inline=True)
    embed.add_field(name='Next reward', value='**Ready now** · Owner access' if exempt else f'<t:{int(claimed_at + 43200)}:R>', inline=True)
    embed.set_footer(text=f'DCORE · Credited to {user.display_name}')
    return embed


class VoteActionsView(FaucetRewardView):
    def __init__(self, bot, user, bot_id, *, finished=False, exempt=False):
        super().__init__(bot, user)
        self.timeout = 360
        self.artwork = False
        balance, dashboard = self.children
        self.clear_items()
        self.add_item(discord.ui.Button(label='Vote on Top.gg', url=f'https://top.gg/bot/{bot_id}/vote', emoji=emoji(bot, 'vote')))
        self.add_item(balance)
        self.add_item(dashboard)
        if finished and exempt:
            retry = discord.ui.Button(label='Verify again', emoji=emoji(bot, 'vote'), style=discord.ButtonStyle.success)
            retry.callback = self.verify
            self.add_item(retry)

    async def verify(self, interaction):
        await self.invoke(interaction, 'vote')

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user.id:
            await interaction.response.send_message('Use /vote to check your own vote and reward.', ephemeral=True)
            return False
        return True


async def send_vote_card(ctx, embed, view=None, *, message=None, reward=None, exempt=False, ephemeral=False, artwork=True):
    files = []
    if artwork:
        try:
            args = (ctx.author.display_name,)
            if reward:
                amount, token = reward
                args = (ctx.author.display_name, amount, token['symbol'], network_info(token.get('blockchain') or 'unspecified')[0], token.get('precision', 8), exempt)
            buffer = await asyncio.to_thread(render_vote_card, *args)
            files = [discord.File(buffer, filename='dcore-vote-card.png', description='DCORE vote and reward card')]
            embed.set_image(url='attachment://dcore-vote-card.png')
        except Exception:
            log.exception('Could not render vote artwork; sending the text card')
    try:
        try:
            if message is None:
                result = await ctx.send(embed=embed, view=view, files=files, ephemeral=ephemeral)
            else:
                result = await message.edit(embed=embed, view=view, attachments=files)
        except discord.Forbidden:
            embed.set_image(url=None)
            if message is None:
                result = await ctx.send(embed=embed, view=view, ephemeral=ephemeral)
            else:
                result = await message.edit(embed=embed, view=view, attachments=[])
        if view is not None:
            view.message = result
            view.artwork = bool(embed.image.url)
        return result
    finally:
        for file in files:
            file.close()


async def edit_vote_state(message, embed, view):
    if view.artwork:
        embed.set_image(url='attachment://dcore-vote-card.png')
    await message.edit(embed=embed, view=view)
