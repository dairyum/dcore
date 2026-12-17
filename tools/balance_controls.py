"""Owner-scoped balance filters; masked mode never renders monetary values."""
import math
import discord


def filtered_balances(rows, network=None, novo=False, hide_zero=False, order='value', search=''):
    rows = [row for row in rows if (not network or row.get('blockchain', '').lower() == network)
            and (not novo or row['symbol'].upper() == 'NOVO')
            and (not hide_zero or row['amount'] != 0)
            and (not search or search.lower() in (row['symbol'] + ' ' + row.get('name', '')).lower())]
    return sorted(rows, key=lambda row: (row['amount'] if order == 'amount' else row['usd_value'], row['symbol']), reverse=True)


class BalancePaginationView(discord.ui.View):
    NETWORKS_PER_PAGE = 22  # Leave room for All, More and Back.

    def __init__(self, ctx, balances, total_usd, user_wallet, cog, per_page=8):
        super().__init__(timeout=300)
        self.ctx, self.balances, self.total_usd, self.cog = ctx, balances, total_usd, cog
        self.per_page, self.current_page = per_page, 0
        self.network, self.novo, self.hide_zero, self.masked, self.order = None, False, False, False, 'value'
        self.search = ''
        self.networks = sorted({row.get('blockchain', '').lower() for row in balances} - {''})
        self.network_page = 0
        self.refresh_controls()

    def rows(self):
        return filtered_balances(self.balances, self.network, self.novo, self.hide_zero, self.order, self.search)

    @property
    def total_pages(self):
        return max(1, math.ceil(len(self.rows()) / self.per_page))

    async def interaction_check(self, interaction):
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message('This is not your wallet.', ephemeral=True)
        return False

    def refresh_controls(self):
        self.clear_items()
        pages = self.total_pages

        def page_button(label, target):
            async def go(interaction):
                self.current_page = target
                await self.update(interaction)
            button = discord.ui.Button(label=label, row=0, disabled=not 0 <= target < pages)
            button.callback = go
            self.add_item(button)

        if pages > 1:
            page_button('Previous', self.current_page - 1)
        options = discord.ui.Button(label='Options', row=0, style=discord.ButtonStyle.primary)
        options.callback = self.show_options
        self.add_item(options)
        if pages > 1:
            page_button('Next', self.current_page + 1)

    async def show_menu(self, interaction, placeholder, choices):
        select = discord.ui.Select(placeholder=placeholder, row=0, options=[
            discord.SelectOption(label=label[:100], value=key) for key, label in choices])
        select.callback = self.select_option
        self.clear_items()
        self.add_item(select)
        await interaction.response.edit_message(view=self)

    async def show_options(self, interaction):
        choices = [
            ('search', 'Search token'),
            ('networks', 'Filter by network'),
            ('sort', 'Sort by token amount' if self.order == 'value' else 'Sort by USD value'),
            ('novo', 'All tokens' if self.novo else 'Only NOVO'),
            ('zero', 'Show zero balances' if self.hide_zero else 'Hide zero balances'),
            ('mask', 'Show amounts' if self.masked else 'Hide amounts'),
        ]
        if self.network or self.novo or self.hide_zero or self.search or self.order != 'value':
            choices.append(('reset', 'Reset filters and sorting'))
        if self.total_pages > 2:
            if self.current_page > 0:
                choices.append(('first', 'First page'))
            if self.current_page < self.total_pages - 1:
                choices.append(('last', 'Last page'))
        choices.append(('back', 'Back to wallet'))
        await self.show_menu(interaction, 'Wallet options', choices)

    async def show_networks(self, interaction):
        start = self.network_page * self.NETWORKS_PER_PAGE
        networks = self.networks[start:start + self.NETWORKS_PER_PAGE]
        choices = [('all', 'All networks')]
        choices.extend((f'network:{i}', name.upper()) for i, name in enumerate(networks, start))
        if len(self.networks) > self.NETWORKS_PER_PAGE:
            choices.append(('more', 'More networks'))
        choices.append(('options', 'Back to options'))
        await self.show_menu(interaction, 'Filter by network', choices)

    async def select_option(self, interaction):
        action = interaction.data['values'][0]
        if action == 'search':
            return await self.find_token(interaction)
        if action == 'options':
            return await self.show_options(interaction)
        if action in ('networks', 'more'):
            pages = max(1, math.ceil(len(self.networks) / self.NETWORKS_PER_PAGE))
            self.network_page = 0 if action == 'networks' else (self.network_page + 1) % pages
            return await self.show_networks(interaction)
        if action == 'mask':
            self.masked = not self.masked
        elif action in ('first', 'last'):
            self.current_page = 0 if action == 'first' else self.total_pages - 1
        elif action != 'back':
            self.current_page = 0
            if action == 'novo':
                self.novo = not self.novo
            elif action == 'zero':
                self.hide_zero = not self.hide_zero
            elif action == 'sort':
                self.order = 'amount' if self.order == 'value' else 'value'
            elif action == 'reset':
                self.network, self.novo, self.hide_zero, self.search, self.order = None, False, False, '', 'value'
            elif action == 'all':
                self.network = None
            elif action.startswith('network:'):
                self.network = self.networks[int(action.split(':')[1])]
        await self.update(interaction)

    async def find_token(self, interaction):
        view = self
        class Search(discord.ui.Modal, title='Find a token'):
            query = discord.ui.TextInput(label='Name or symbol (empty clears search)', required=False, max_length=40)
            async def on_submit(self, submitted):
                if submitted.user.id != view.ctx.author.id:
                    await submitted.response.send_message('This is not your wallet.', ephemeral=True)
                    return
                view.search, view.current_page = str(self.query).strip(), 0
                await view.update(submitted)
        await interaction.response.send_modal(Search())

    async def update(self, interaction):
        self.current_page = max(0, min(self.current_page, self.total_pages - 1))
        self.refresh_controls()
        await interaction.response.edit_message(embed=self.get_embed_for_page(self.current_page), view=self)

    def get_embed_for_page(self, page):
        rows = self.rows()
        embed = discord.Embed(title='DCORE · Wallet', color=0x263C50)
        filters = []
        if self.network:
            filters.append(self.network.upper())
        if self.novo:
            filters.append('Only NOVO')
        if self.hide_zero:
            filters.append('Nonzero only')
        if self.search:
            filters.append(f'Search: {discord.utils.escape_markdown(self.search)}')
        if self.order == 'amount':
            filters.append('Sorted by amount')
        if not rows:
            filters.append('No matches. Open Options to reset filters.')
        embed.description = ' · '.join(filters) or None
        for entry in rows[page * self.per_page:(page + 1) * self.per_page]:
            amount = '••••' if self.masked else self.cog.format_balance(entry['amount'], entry['precision'])
            value = '••••' if self.masked else ('$' + self.cog.format_usd(entry['usd_value']) if entry.get('price') else 'Price unavailable')
            embed.add_field(name=f"{entry.get('emoji', '')} {entry['name']}"[:256],
                value=f"**{amount}** {entry['symbol']}\n{value}\n{entry.get('blockchain', '').upper()}")
        total = '••••' if self.masked else '$' + self.cog.format_usd(self.total_usd)
        embed.set_footer(text=f'Total wallet value: {total} USD · Page {page + 1}/{self.total_pages}')
        return embed
