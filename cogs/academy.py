"""Crypto Academy and clearly labeled, interactive phishing practice."""
import asyncio
import logging
import random
from typing import Literal

import discord
from discord.ext import commands

from tools.academy import AcademyStore, verify_certificate_nft
from tools.academy_content import MODULES, SCENARIOS, SOURCES
from tools.academy_ui import attempt_embed, certificate_card, lesson_embed, progress_embed
from tools.ratelimit import COOLDOWN_EXEMPT_USER_IDS

log = logging.getLogger(__name__)


class PersonalView(discord.ui.View):
    def __init__(self, cog, user_id, timeout=900):
        super().__init__(timeout=timeout)
        self.cog, self.user_id = cog, str(user_id)

    async def interaction_check(self, interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message('Open your own session with /academy or /scamtest.', ephemeral=True)
            return False
        return True

    async def on_error(self, interaction, error, item):
        message = str(error) if isinstance(error, (ValueError, PermissionError)) else 'The learning service is temporarily unavailable. Your saved progress is safe; reopen /academy.'
        if not isinstance(error, (ValueError, PermissionError)):
            log.error('Academy interaction failed', exc_info=(type(error), error, error.__traceback__))
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class ContentSelect(discord.ui.Select):
    def __init__(self, view, progress, laboratory):
        self.personal, self.laboratory = view, laboratory
        bank = SCENARIOS if laboratory else MODULES
        unlocked = [entry for index, entry in enumerate(bank) if laboratory or {m['id'] for m in MODULES[:index]} <= set(progress['modules'])]
        super().__init__(placeholder='Choose a training scenario' if laboratory else 'Choose an unlocked module', options=[
            discord.SelectOption(label=entry['title'], value=entry['id'], emoji='🛡️' if laboratory else entry['icon']) for entry in unlocked])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True)
        if self.laboratory:
            attempt = await asyncio.to_thread(self.personal.cog.store.start, self.personal.user_id, 'scenario', self.values[0])
            await interaction.edit_original_response(embed=attempt_embed(self.personal.cog.store, attempt),
                view=AttemptView(self.personal.cog, self.personal.user_id, attempt), attachments=[])
        else:
            module = next(entry for entry in MODULES if entry['id'] == self.values[0])
            await interaction.edit_original_response(embed=lesson_embed(module, MODULES.index(module) + 1),
                view=LessonView(self.personal.cog, self.personal.user_id, module), attachments=[])


class HomeView(PersonalView):
    def __init__(self, cog, user_id, progress, laboratory=False):
        super().__init__(cog, user_id)
        self.add_item(ContentSelect(self, progress, laboratory))
        button = discord.ui.Button(label='Academy' if laboratory else 'Phishing lab', emoji='🎓' if laboratory else '🛡️', row=1)
        async def switch(interaction):
            await interaction.response.defer(ephemeral=True)
            await self.cog.home_interaction(interaction, not laboratory)
        button.callback = switch
        self.add_item(button)
        if cog.store.eligible(progress):
            certificate = discord.ui.Button(label='My certificate', emoji='🏅', style=discord.ButtonStyle.success, row=1)
            async def show(interaction):
                await interaction.response.defer(ephemeral=True)
                await self.cog.certificate_interaction(interaction)
            certificate.callback = show
            self.add_item(certificate)


class LessonView(PersonalView):
    def __init__(self, cog, user_id, module):
        super().__init__(cog, user_id)
        button = discord.ui.Button(label='Take the quiz', emoji='📝', style=discord.ButtonStyle.primary)
        async def begin(interaction):
            await interaction.response.defer(ephemeral=True)
            attempt = await asyncio.to_thread(cog.store.start, user_id, 'module', module['id'])
            await interaction.edit_original_response(embed=attempt_embed(cog.store, attempt), view=AttemptView(cog, user_id, attempt), attachments=[])
        button.callback = begin
        self.add_item(button)
        self.add_item(back_button(cog))


def back_button(cog, laboratory=False):
    button = discord.ui.Button(label='Back to training' if laboratory else 'Back to Academy', emoji='↩️')
    async def back(interaction):
        await interaction.response.defer(ephemeral=True)
        await cog.home_interaction(interaction, laboratory)
    button.callback = back
    return button


class AttemptView(PersonalView):
    def __init__(self, cog, user_id, attempt):
        super().__init__(cog, user_id)
        self.attempt = attempt
        if attempt['status'] == 'active':
            content = cog.store.content(attempt)
            questions = content['questions'] if attempt['kind'] == 'module' else content['steps']
            for index in range(len(questions[attempt['index']]['options'])):
                button = discord.ui.Button(label=chr(65 + index), style=discord.ButtonStyle.primary)
                async def answer(interaction, selected=index):
                    await interaction.response.defer(ephemeral=True)
                    updated, correct, explanation, points = await asyncio.to_thread(cog.store.answer,
                        user_id, attempt['_id'], attempt['index'], selected)
                    await interaction.edit_original_response(embed=attempt_embed(cog.store, updated, (correct, explanation), points),
                        view=AttemptView(cog, user_id, updated), attachments=[])
                button.callback = answer
                self.add_item(button)
        else:
            retry = discord.ui.Button(label='Practice again', emoji='🔄')
            async def again(interaction):
                await interaction.response.defer(ephemeral=True)
                fresh = await asyncio.to_thread(cog.store.start, user_id, attempt['kind'], attempt['content_id'])
                await interaction.edit_original_response(embed=attempt_embed(cog.store, fresh), view=AttemptView(cog, user_id, fresh), attachments=[])
            retry.callback = again
            self.add_item(retry)
            self.add_item(back_button(cog, attempt['kind'] == 'scenario'))


class CertificateView(PersonalView):
    @discord.ui.button(label='Claim certificate NFT', emoji='🏅', style=discord.ButtonStyle.success)
    async def claim(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        nft = await asyncio.to_thread(self.cog.store.claim, self.user_id)
        await interaction.followup.send(self.cog.claim_message(nft), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label='Back to Academy', emoji='↩️')
    async def back(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        await self.cog.home_interaction(interaction)


class Academy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.store = AcademyStore(bot.db)

    async def cog_load(self):
        await asyncio.to_thread(self.store.indexes)

    async def cog_command_error(self, ctx, error):
        original = getattr(error, 'original', error)
        if isinstance(original, (ValueError, PermissionError)):
            await ctx.send(str(original), ephemeral=True)
        else:
            log.error('Academy command failed', exc_info=(type(original), original, original.__traceback__))
            await ctx.send('The learning service is temporarily unavailable. Reopen /academy to recover saved progress.', ephemeral=True)

    async def home_interaction(self, interaction, laboratory=False):
        progress = await asyncio.to_thread(self.store.reconcile, interaction.user.id)
        await interaction.edit_original_response(embed=progress_embed(progress, laboratory),
            view=HomeView(self, interaction.user.id, progress, laboratory), attachments=[])

    async def home(self, ctx, laboratory=False):
        await ctx.defer(ephemeral=True)
        progress = await asyncio.to_thread(self.store.reconcile, ctx.author.id)
        await ctx.send(embed=progress_embed(progress, laboratory), view=HomeView(self, ctx.author.id, progress, laboratory),
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def certificate_payload(self, user):
        await asyncio.to_thread(self.store.reconcile, user.id)
        certificate = await asyncio.to_thread(self.store.certificate, user.id)
        card = await asyncio.to_thread(certificate_card, user.display_name, certificate)
        embed = discord.Embed(title='🏅 DCORE · Academy graduate', color=0xE9C985,
            description=f'You completed **6 modules + 6 training scenarios**.\nCertificate: `{certificate["certificate_id"]}`\n\nUse the button below to claim your WAX certificate NFT when stock is available.')
        if certificate.get('asset_id'):
            embed.add_field(name='Certificate NFT', value=f'Asset `{certificate["asset_id"]}` · view it with `/nft list`', inline=False)
        embed.set_image(url='attachment://academy-certificate.png')
        embed.set_footer(text='DCORE · Completion collectible · Not professional accreditation')
        return embed, discord.File(card, filename='academy-certificate.png')

    async def certificate_interaction(self, interaction):
        embed, file = await self.certificate_payload(interaction.user)
        await interaction.edit_original_response(embed=embed, attachments=[file], view=CertificateView(self, interaction.user.id))

    @staticmethod
    def claim_message(nft):
        if not nft:
            return 'Your completion certificate is earned. Certificate NFT stock is currently empty; your eligibility is saved. Use /academy claim again after the owner adds stock.'
        return (f'🏅 Your original certificate NFT award is asset **{nft["asset_id"]}**.\n'
            f'If it is still in your bot NFT wallet, inspect it with `/nft list` or send it to WAX with `/nft withdraw {nft["asset_id"]} <wax-account>`.\n'
            'Repeated claims return the same award. If you already withdrew or transferred it, no replacement NFT is issued.')

    @commands.hybrid_group(name='academy', description='Learn crypto through modules, quizzes and a graduation NFT', invoke_without_command=True)
    async def academy(self, ctx):
        await self.home(ctx)

    def module_for(self, progress, number):
        if number == 0:
            number = next((index + 1 for index, module in enumerate(MODULES) if module['id'] not in progress['modules']), len(MODULES))
        if not 1 <= number <= len(MODULES):
            raise ValueError('Choose a module number from 1 to 6.')
        if not {m['id'] for m in MODULES[:number - 1]} <= set(progress['modules']):
            raise ValueError('Complete the earlier modules first.')
        return MODULES[number - 1], number

    @academy.command(name='lesson', description='Read an unlocked module; omit the number for your next lesson')
    async def lesson(self, ctx, module: int = 0):
        await ctx.defer(ephemeral=True)
        progress = await asyncio.to_thread(self.store.reconcile, ctx.author.id)
        content, number = self.module_for(progress, module)
        await ctx.send(embed=lesson_embed(content, number), view=LessonView(self, ctx.author.id, content), ephemeral=True)

    @academy.command(name='quiz', description='Take an unlocked module quiz; pass all questions to advance')
    async def quiz(self, ctx, module: int = 0):
        await ctx.defer(ephemeral=True)
        progress = await asyncio.to_thread(self.store.reconcile, ctx.author.id)
        content, _ = self.module_for(progress, module)
        attempt = await asyncio.to_thread(self.store.start, ctx.author.id, 'module', content['id'])
        await ctx.send(embed=attempt_embed(self.store, attempt), view=AttemptView(self, ctx.author.id, attempt), ephemeral=True)

    @academy.command(name='progress', description='View your saved modules, learning XP and graduation progress')
    async def progress(self, ctx):
        await self.home(ctx)

    @academy.command(name='certificate', description='Show your completion certificate after finishing the full route')
    async def certificate(self, ctx):
        await ctx.defer(ephemeral=True)
        embed, file = await self.certificate_payload(ctx.author)
        await ctx.send(embed=embed, file=file, view=CertificateView(self, ctx.author.id), ephemeral=True)

    @academy.command(name='claim', description='Claim your earned WAX certificate NFT from the owner-funded stock')
    async def claim(self, ctx):
        await ctx.defer(ephemeral=True)
        await asyncio.to_thread(self.store.reconcile, ctx.author.id)
        nft = await asyncio.to_thread(self.store.claim, ctx.author.id)
        await ctx.send(self.claim_message(nft), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @academy.command(name='stock', description='Bot owner: donate one of your deposited certificate NFTs to graduation stock')
    async def stock(self, ctx, asset_id: str):
        if str(ctx.author.id) not in COOLDOWN_EXEMPT_USER_IDS and not await self.bot.is_owner(ctx.author):
            raise PermissionError('Only the bot owner can fund certificate stock.')
        await ctx.defer(ephemeral=True)
        verified = await asyncio.to_thread(verify_certificate_nft, asset_id)
        await asyncio.to_thread(self.store.stock, ctx.author.id, asset_id, verified)
        await ctx.send(f'Certificate NFT `{asset_id}` was donated to Academy stock. It can now be awarded to one graduate.', ephemeral=True)

    @academy.command(name='verify', description='Look up a DCORE completion certificate ID')
    async def verify(self, ctx, certificate_id: str):
        await ctx.defer(ephemeral=True)
        if len(certificate_id) > 40:
            raise ValueError('Enter the DCORE certificate ID shown on the completion card.')
        certificate = await asyncio.to_thread(self.store.certificates.find_one, {'certificate_id': certificate_id.upper()})
        if not certificate:
            raise ValueError('No Academy completion certificate matches that ID.')
        embed = discord.Embed(title='✓ DCORE completion record', color=0x53DFFF,
            description=f'Certificate `{certificate["certificate_id"]}`\nLearner: <@{certificate["user_id"]}>\nCourse version: **{certificate["version"]}**\nEarned: **{certificate["earned_at"]:%Y-%m-%d} UTC**\nCompleted: **6 modules + 6 scenarios**')
        if certificate.get('asset_id'):
            embed.add_field(name='Original NFT award', value=f'AtomicAssets asset `{certificate["asset_id"]}`. Current ownership may change after transfer.', inline=False)
        await ctx.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @academy.command(name='leaderboard', description='Show the top learners by Academy XP')
    async def leaderboard(self, ctx):
        from tools.academy_content import COURSE_VERSION
        await ctx.defer(ephemeral=True)
        rows = await asyncio.to_thread(lambda:list(self.store.progress.find({'version': COURSE_VERSION, 'points': {'$gt': 0}}).sort([('points', -1), ('user_id', 1)]).limit(10)))
        embed = discord.Embed(title='🏆 DCORE · Academy leaderboard', color=0xE9C985,
            description='\n'.join(f'**{index}.** <@{row["user_id"]}> · **{row["points"]} Academy XP**' for index, row in enumerate(rows, 1)) or 'Complete your first quiz to join the leaderboard.')
        embed.set_footer(text='Academy XP is awarded once per activity and has no token value.')
        await ctx.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @academy.command(name='sources', description='Read the official learning sources used by the Academy')
    async def sources(self, ctx):
        await ctx.send('\n'.join(f'[{name}]({url})' for name, url in SOURCES), ephemeral=True)

    @commands.hybrid_group(name='scamtest', description='Practice identifying phishing in fictional interactive scenarios', invoke_without_command=True)
    async def scamtest(self, ctx):
        await self.home(ctx, True)

    @scamtest.command(name='start', description='Start a fictional phishing scenario; no secrets or real transfers')
    async def scam_start(self, ctx, scenario: Literal['random', 'support', 'airdrop', 'domain', 'approval', 'hijack', 'verified'] = 'random'):
        await ctx.defer(ephemeral=True)
        progress = await asyncio.to_thread(self.store.reconcile, ctx.author.id)
        if scenario == 'random':
            candidates = [entry for entry in SCENARIOS if entry['id'] not in progress['scenarios']] or SCENARIOS
            scenario = random.choice(candidates)['id']
        attempt = await asyncio.to_thread(self.store.start, ctx.author.id, 'scenario', scenario)
        await ctx.send(embed=attempt_embed(self.store, attempt), view=AttemptView(self, ctx.author.id, attempt), ephemeral=True)

    @scamtest.command(name='progress', description='Show your completed phishing training scenarios')
    async def scam_progress(self, ctx):
        await self.home(ctx, True)


async def setup(bot):
    await bot.add_cog(Academy(bot))
