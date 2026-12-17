"""Compact Discord help: browse first, reveal syntax and examples on demand."""
import math
import discord

from tools.help_branding import ASSETS, COLOR, DASHBOARD_URL, PARENT_BRAND, SUPPORT_URL, emoji


def command_prefix(bot, command, prefix):
    root = bot.get_command(command.split(' ', 1)[0])
    if root is not None and getattr(root, 'app_command', None) is not None:
        return '/'
    return prefix


def short_description(text, limit=100):
    text = ' '.join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(' ', 1)[0] + '…'


def search_embed(ctx, sections, query, prefix):
    query = query.strip().lower()
    words = query.split()
    results = [(key, name, info) for key, section in sections.items()
               for name, info in section['commands'].items()
               if words and all(word in f'{name} {info["desc"]}'.lower() for word in words)]
    results.sort(key=lambda result: (result[1].split(' ')[0] != query, query not in result[1].lower()))
    embed = discord.Embed(title='Find a command', color=COLOR)
    if not results:
        embed.description = 'No matches. Try **wallet**, **mining**, or **tipdm**.'
    else:
        embed.description = f'**{len(results)} matches** · Showing {min(6, len(results))}'
        for key, name, info in results[:6]:
            invocation = command_prefix(ctx.bot, name, prefix)
            embed.add_field(name=f'{emoji(ctx.bot, key)} {invocation}{name}',
                            value=short_description(info['desc'], 145), inline=False)
    embed.set_footer(text=f'DCORE · Browse a category for examples · {prefix}help')
    return embed


class HelpSearchModal(discord.ui.Modal, title='Find a DCORE command'):
    query = discord.ui.TextInput(label='What do you want to do?',
                                 placeholder='e.g. disable tip DMs, mine, deposit', max_length=80)

    def __init__(self, menu):
        super().__init__()
        self.menu = menu

    async def on_submit(self, interaction):
        if interaction.user.id != self.menu.original_user.id:
            await interaction.response.send_message('Open your own help menu to search.', ephemeral=True)
            return
        await interaction.response.send_message(
            embed=search_embed(self.menu.ctx, self.menu.sections, str(self.query), self.menu.prefix),
            ephemeral=True)


class ModernHelpMenu(discord.ui.View):
    def __init__(self, ctx, prefix, section_usage=None, cmd_usage=None, *, sections):
        super().__init__(timeout=300)
        self.ctx = ctx
        self.original_user = ctx.author
        self.prefix = prefix
        self.sections = sections
        self.section_usage = section_usage or {}
        self.cmd_usage = cmd_usage or {}
        self.section_order = sorted(sections, key=lambda key: self.section_usage.get(key, 0), reverse=True)
        self.current_section = None
        self.page = 0
        self.per_page = 5
        self.detail = None
        self.message = None
        self.artwork = True
        self._build_controls()

    @property
    def initial_embed(self):
        return self._create_home_embed()

    def icon(self, key):
        return emoji(self.ctx.bot, key)

    def _pages_for_section(self, key):
        return max(1, math.ceil(len(self.sections[key]['commands']) / self.per_page))

    def _page_commands(self):
        section = self.sections[self.current_section]
        # Sort within each category by real usage; stable for equal counts.
        items = sorted(section['commands'].items(),
                       key=lambda item: self.cmd_usage.get(item[0], self.cmd_usage.get(item[0].split(' ')[0], 0)),
                       reverse=True)
        start = self.page * self.per_page
        return items[start:start + self.per_page]

    def _base_embed(self, title, description):
        embed = discord.Embed(title=title, description=description, color=COLOR)
        if self.artwork and (ASSETS / 'emojis' / 'dcore_mascot.png').is_file():
            embed.set_thumbnail(url='attachment://dcore-mascot.png')
        return embed

    def _create_home_embed(self):
        count = sum(len(section['commands']) for section in self.sections.values())
        embed = self._base_embed('Your DCORE companion',
                                 f'**{len(self.sections)} categories** · **{count} command guides**')
        embed.set_footer(text=f'Powered by {PARENT_BRAND}')
        for key, title, text in (
            ('economy', 'Your wallet', 'Balances, deposits & tips'),
            ('mining', 'Earn tokens', 'Mining, rewards & progress'),
            ('ai', 'Create & explore', 'AI, images & tools'),
        ):
            embed.add_field(name=f'{self.icon(key)} {title}', value=text, inline=True)
        if self.artwork and (ASSETS / 'dcore-banner.jpg').is_file():
            embed.set_image(url='attachment://dcore-banner.jpg')
        return embed

    def _create_section_embed(self, key, page=0):
        section = self.sections[key]
        embed = self._base_embed(section['name'],
                                 f'{self.icon(key)} Pick a command below for its full syntax and an example.')
        for name, info in self._page_commands():
            invocation = command_prefix(self.ctx.bot, name, self.prefix)
            # Signatures and examples belong in the detail view, not every list row.
            short_name = name.split(' <', 1)[0].split(' [', 1)[0].split(' @', 1)[0]
            embed.add_field(name=f'{invocation}{short_name}',
                            value=short_description(info['desc']), inline=False)
        embed.set_footer(text=f'DCORE · {len(section["commands"])} guides · Page {page + 1}/{self._pages_for_section(key)}')
        return embed

    def _create_detail_embed(self):
        section = self.sections[self.current_section]
        info = section['commands'][self.detail]
        invocation = command_prefix(self.ctx.bot, self.detail, self.prefix)
        name = self.detail.split(' <', 1)[0].split(' [', 1)[0].split(' @', 1)[0]
        embed = self._base_embed(f'{invocation}{name}', f'{self.icon(self.current_section)} {info["desc"]}')
        embed.add_field(name='Usage', value=f'```\n{invocation}{self.detail}\n```', inline=False)
        example = info.get('example')
        if example and example != self.detail:
            embed.add_field(name='Example', value=f'```\n{invocation}{example}\n```', inline=False)
        if name == 'tipdm':
            embed.add_field(name='Options', value=f'`{invocation}tipdm off` Disable DMs\n'
                            f'`{invocation}tipdm on` Enable DMs\n'
                            f'`{invocation}tipdm` Show your setting', inline=False)
        embed.set_footer(text=f'DCORE · {section["name"]} · Choose another command or return home')
        return embed

    def render(self):
        if self.detail:
            return self._create_detail_embed()
        if self.current_section:
            return self._create_section_embed(self.current_section, self.page)
        return self._create_home_embed()

    def _button(self, label, callback, key=None, row=2, disabled=False, style=discord.ButtonStyle.secondary):
        button = discord.ui.Button(label=label, emoji=self.icon(key) if key else None,
                                   row=row, disabled=disabled, style=style)
        button.callback = callback
        self.add_item(button)

    def _build_controls(self):
        self.clear_items()
        category = discord.ui.Select(placeholder='Explore a category…', row=0)
        category.add_option(label='Commands', value='home', emoji=self.icon('home'),
                            default=self.current_section is None)
        for key in self.section_order:
            section = self.sections[key]
            category.add_option(label=section['name'], value=key, emoji=self.icon(key),
                                description=f'{len(section["commands"])} guides · {short_description(section["description"], 65)}',
                                default=key == self.current_section)
        category.callback = self._select_callback
        self.add_item(category)

        if self.current_section:
            select = discord.ui.Select(placeholder='View a command & example…', row=1)
            for index, (name, info) in enumerate(self._page_commands()):
                select.add_option(label=name[:100], value=str(index),
                                  description=short_description(info['desc']), default=name == self.detail)
            select.callback = self._command_callback
            self.add_item(select)
            self._button('Previous', self._prev_page, 'previous', disabled=self.page == 0)
            self._button(f'{self.page + 1}/{self._pages_for_section(self.current_section)}', self._home, disabled=True)
            self._button('Home', self._home, 'home', style=discord.ButtonStyle.primary)
            self._button('Next', self._next_page, 'next', disabled=self.page + 1 >= self._pages_for_section(self.current_section))
            self._button('Search', self._search, 'search')
        else:
            for key, label in (('economy', 'Wallet'), ('mining', 'Mining'), ('ai', 'AI & Images')):
                async def jump(interaction, section=key):
                    self.current_section = section
                    self.page = 0
                    self.detail = None
                    await self._refresh(interaction)
                self._button(label, jump, key, row=1, style=discord.ButtonStyle.primary)
            self._button('Search commands', self._search, 'search', row=2)
        row = 3 if self.current_section else 2
        self._button('Start here', self._tutorial, 'mascot', row=row)
        self._button('Continue', self._continue, row=row)
        self.add_item(discord.ui.Button(label='Dashboard', url=DASHBOARD_URL,
                                       emoji=self.icon('dashboard'), row=row))
        self.add_item(discord.ui.Button(label='Support', url=SUPPORT_URL,
                                       emoji=self.icon('support'), row=row))

    async def _refresh(self, interaction):
        self._build_controls()
        await interaction.response.edit_message(embed=self.render(), view=self)

    async def _select_callback(self, interaction):
        selected = interaction.data['values'][0]
        self.current_section = None if selected == 'home' else selected
        self.page = 0
        self.detail = None
        await self._refresh(interaction)

    async def _command_callback(self, interaction):
        self.detail = self._page_commands()[int(interaction.data['values'][0])][0]
        await self._refresh(interaction)

    async def _prev_page(self, interaction):
        if self.current_section and self.page > 0:
            self.page -= 1
        self.detail = None
        await self._refresh(interaction)

    async def _next_page(self, interaction):
        if self.current_section and self.page + 1 < self._pages_for_section(self.current_section):
            self.page += 1
        self.detail = None
        await self._refresh(interaction)

    async def _home(self, interaction):
        self.current_section = None
        self.page = 0
        self.detail = None
        await self._refresh(interaction)

    async def _search(self, interaction):
        await interaction.response.send_modal(HelpSearchModal(self))

    async def _tutorial(self, interaction):
        from tools.onboarding import show_onboarding
        await show_onboarding(interaction)

    async def _continue(self, interaction):
        from tools.help_resume import show_resume
        await show_resume(interaction)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message(f'Open `{self.prefix}help` for your own menu.', ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            if not isinstance(item, discord.ui.Button) or item.url is None:
                item.disabled = True
        embed = self.render()
        embed.set_footer(text=f'DCORE · Session ended · Open {self.prefix}help to continue')
        if self.message:
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass
