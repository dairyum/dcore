"""Paged community shop, reusing the same confirmed checkout as /shop redeem."""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4
import discord
from tools.nft_actions import interaction_context, NFTActionError


def utc_date(raw):
    if not raw or raw.strip().lower() in ('none', 'clear'):
        return None
    try:
        value = datetime.fromisoformat(raw.strip().replace('Z', '+00:00'))
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except ValueError:
        raise NFTActionError('Use an ISO date with timezone, for example 2026-12-01T18:00:00-05:00, or clear.') from None


def availability(product, now=None):
    now = now or datetime.now(timezone.utc)
    for key in ('starts', 'ends'):
        value = product.get(key)
        if value and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        if key == 'starts' and value and now < value:
            return 'This reward is not available yet.'
        if key == 'ends' and value and now >= value:
            return 'This reward has ended.'
    return None


class ShopCatalog(discord.ui.View):
    def __init__(self, cog, ctx):
        super().__init__(timeout=300)
        self.cog, self.ctx = cog, ctx
        self.page, self.kind, self.rows, self.selected = 0, 'all', [], None

    async def interaction_check(self, interaction):
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message('Open your own /shop catalog.', ephemeral=True)
        return False

    async def render(self):
        query = {'guild': self.ctx.guild.id, 'active': True}
        if self.kind != 'all':
            query['kind'] = self.kind
        count = await asyncio.to_thread(self.cog.products.count_documents, query)
        self.page = max(0, min(self.page, max(0, (count - 1) // 5)))
        self.rows = await asyncio.to_thread(lambda: list(self.cog.products.find(query).sort('_id', -1).skip(self.page * 5).limit(5)))
        if self.selected not in {row['_id'] for row in self.rows}:
            self.selected = self.rows[0]['_id'] if self.rows else None
        self.clear_items()
        category = discord.ui.Select(row=0, options=[discord.SelectOption(label=label, value=value, default=value == self.kind)
            for label, value in [('All categories', 'all'), ('Roles', 'role'), ('Events', 'event'), ('NFTs', 'nft')]])
        async def filter_category(interaction):
            self.kind, self.page, self.selected = category.values[0], 0, None
            await self.update(interaction)
        category.callback = filter_category
        self.add_item(category)
        embed = discord.Embed(title=f'{self.ctx.guild.name[:210]} · Rewards', color=0x263C50)
        if self.rows:
            picker = discord.ui.Select(row=1, placeholder='Select a reward', options=[
                discord.SelectOption(label=row['name'][:100], value=row['_id'], default=row['_id'] == self.selected,
                    description=f"{row['price']} {row['token']} · {row['stock']} left"[:100]) for row in self.rows])
            async def select(interaction):
                self.selected = picker.values[0]
                await self.update(interaction)
            picker.callback = select
            self.add_item(picker)
            product = next(row for row in self.rows if row['_id'] == self.selected)
            issue = await self.cog.member_issue(self.ctx.author, product)
            embed.description = f"### {product['name']}\n**{product['price']} {product['token']}** · {product['stock']} left\n{product.get('rules') or ''}"
            for key, label in [('starts', 'Opens'), ('ends', 'Closes')]:
                if product.get(key):
                    date = product[key].replace(tzinfo=timezone.utc) if product[key].tzinfo is None else product[key]
                    embed.add_field(name=label, value=f'<t:{int(date.timestamp())}:f>')
            if product.get('max_per_member'):
                embed.add_field(name='Per-member limit', value=str(product['max_per_member']))
            if product.get('required_role'):
                embed.add_field(name='Required role', value=f"<@&{product['required_role']}>")
            image = product.get('image')
            if not image and product.get('asset_id'):
                nft = await asyncio.to_thread(self.cog.assets.find_one, {'asset_id': product['asset_id']})
                if nft:
                    from cogs.nft import _nft_image
                    image = _nft_image(nft)
            if image:
                embed.set_image(url=image)
            button = discord.ui.Button(label='Redeem', row=2, style=discord.ButtonStyle.success,
                                       disabled=bool(issue) or product['stock'] <= 0)
            async def buy(interaction):
                await interaction.response.defer(ephemeral=True, thinking=True)
                context = interaction_context(interaction)
                async def defer(**kwargs):
                    return None
                context.defer = defer
                await self.cog.redeem.callback(self.cog, context, product['_id'])
            button.callback = buy
            self.add_item(button)
            if issue or product['stock'] <= 0:
                embed.add_field(name='Availability', value=issue or 'Sold out.', inline=False)
            owner = str(self.ctx.author.id)
            key = f"{product['_id']}:{owner}"
            subscribed = await asyncio.to_thread(self.cog.restock_alerts.find_one, {'_id': key}, {'_id': 1})
            if subscribed or (product['stock'] <= 0 and availability(product) != 'This reward has ended.'):
                alert = discord.ui.Button(label='Cancel restock alert' if subscribed else 'Notify me', row=2)

                async def toggle_alert(interaction):
                    await interaction.response.defer()
                    if subscribed:
                        await asyncio.to_thread(self.cog.restock_alerts.delete_one, {'_id': key, 'user': owner})
                    else:
                        now = datetime.now(timezone.utc)
                        found = await asyncio.to_thread(self.cog.products.find_one, {
                            '_id': product['_id'], 'guild': self.ctx.guild.id, 'active': True,
                            '$or': [{'ends': None}, {'ends': {'$gt': now}}]})
                        if not found:
                            await interaction.followup.send('This reward has closed.', ephemeral=True)
                        else:
                            await asyncio.to_thread(self.cog.restock_alerts.update_one, {'_id': key}, {'$setOnInsert': {
                                'user': owner, 'product': product['_id'], 'check_at': now, 'generation': uuid4().hex,
                            }}, upsert=True)
                            await interaction.followup.send('Restock alert enabled. Check that your Discord DMs are open.', ephemeral=True)
                    await interaction.edit_original_response(embed=await self.render(), view=self)

                alert.callback = toggle_alert
                self.add_item(alert)
        else:
            embed.description = 'No rewards in this category.'
        for label, offset in [('Previous', -1), ('Next', 1)]:
            button = discord.ui.Button(label=label, row=2, disabled=self.page + offset < 0 or (self.page + offset) * 5 >= count)
            async def move(interaction, delta=offset):
                self.page += delta
                self.selected = None
                await self.update(interaction)
            button.callback = move
            self.add_item(button)
        embed.set_footer(text=f'Page {self.page + 1}/{max(1, (count + 4) // 5)} · Select a reward and confirm your redemption')
        return embed

    async def update(self, interaction):
        await interaction.response.defer()
        embed = await self.render()
        await interaction.edit_original_response(embed=embed, view=self)
