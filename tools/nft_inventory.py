"""Template grouping and confirmed atomic batch actions for deposited NFTs."""
import asyncio
import logging
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import discord
from tools.nft_gallery import GALLERY_COLOR, GalleryMedia, PAGE_SIZE
from tools.nft_actions import NFTActionError, confirm, transaction, interaction_context


log = logging.getLogger(__name__)


def group_nfts(nfts):
    groups = OrderedDict()
    for nft in nfts:
        raw = nft.get('data') or {}
        raw_template = (raw.get('template') or {}) if isinstance(raw, dict) else {}
        template = str(nft.get('template_id') or (raw_template.get('template_id') if isinstance(raw_template, dict) else None) or '')
        # NFTs with no template are unique; do not merge unrelated assets as template 0.
        identity = template if template not in ('', '0', '-1', 'None') else 'asset:' + str(nft['asset_id'])
        key = (str(nft.get('collection') or 'Unknown'), identity)
        groups.setdefault(key, []).append(nft)
    return list(groups.items())


def batch_price(cog, raw, token):
    try:
        value = Decimal(raw)
        symbol = cog._nft_price(float(value), token)
        definition = next(item for item in cog.bot.tokens if item['symbol'].upper() == symbol)
        if value != value.quantize(Decimal(1).scaleb(-int(definition.get('precision', 8)))):
            raise InvalidOperation
        return float(value), symbol
    except (ValueError, OverflowError, InvalidOperation, StopIteration):
        raise NFTActionError('Use a positive price within the payment token decimal precision.') from None


async def batch_action(cog, ctx, ids, mode, *, price=None, token=None, name=None, recipient=None):
    sender = str(ctx.author.id)
    if not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids) or mode not in ('sell', 'gift', 'bundle'):
        raise NFTActionError('Select 1–20 distinct NFTs.')
    if mode == 'bundle' and len(ids) < 2:
        raise NFTActionError('A bundle needs at least two NFTs.')
    receiver = None
    if mode == 'gift':
        if recipient is None or recipient.bot or recipient.id == ctx.author.id:
            raise NFTActionError('Choose another person as the recipient.')
        receiver = str(recipient.id)
    else:
        price, token = batch_price(cog, str(price), token)
        if mode == 'bundle' and (not name or len(name.strip()) > 80):
            raise NFTActionError('Give the bundle a name of 1–80 characters.')
    nfts = await asyncio.to_thread(lambda: list(cog.user_nfts.find(
        {'user_id': sender, 'asset_id': {'$in': ids}, 'status': 'deposited', 'keep_owner': {'$ne': sender}})))
    if len(nfts) != len(ids):
        raise NFTActionError('A selected NFT is unavailable or marked Keep. Refresh your inventory.')
    summary = '\n'.join(f"• {str(nft.get('name') or 'NFT')[:60]} (`{nft['asset_id']}`)" for nft in nfts)
    terms = f'Give all selected NFTs to {recipient.mention}.' if mode == 'gift' else (
        f'List at **{price} {token} per NFT**. Total if all sell: **{price * len(ids):g} {token}**.' if mode == 'sell'
        else f'Bundle **{name}** · total price **{price} {token}**.')
    if not await confirm(ctx, discord.Embed(title=f'Confirm NFT {mode}', description=terms + '\n\n' + summary, color=0x263C50)):
        return False
    bundle_id = uuid4().hex
    def execute(session):
        current = cog._owned_nft_batch(sender, ids, session, exclude_kept=True)
        if mode == 'bundle':
            from cogs.nft import _nft_image
            cog.bot.db['nft_bundles'].insert_one({'_id': bundle_id, 'name': name.strip(), 'seller': sender,
                'price': price, 'token': token, 'assets': ids, 'status': 'open',
                'created': datetime.now(timezone.utc).isoformat(), 'preview': _nft_image(current[0])}, session=session)
        for nft in current:
            if mode == 'gift':
                update = {'$set': {'user_id': receiver}, '$push': {'nft_history': cog._nft_event('gift', sender, receiver)}}
            elif mode == 'bundle':
                update = {'$set': {'status': 'bundle_locked', 'bundle_id': bundle_id}}
            else:
                update = {'$set': {'status': 'market_locked', 'list_price': price, 'list_token': token,
                    'listing_id': uuid4().hex, 'listed_at': datetime.now(timezone.utc).isoformat(),
                    'store_guild': str(ctx.guild.id) if ctx.guild else None}, '$unset': {'listing_expires': ''}}
            result = cog.user_nfts.update_one({'_id': nft['_id'], 'user_id': sender, 'status': 'deposited'}, update, session=session)
            if not result.modified_count:
                raise NFTActionError('A selected NFT changed. Nothing was transferred or listed.')
    await transaction(cog.bot.db, execute)
    await ctx.send(f'{len(ids)} NFTs processed: {mode}.' + (f' Bundle ID: `{bundle_id}`.' if mode == 'bundle' else '') + ' Refresh your inventory to update its selection.', ephemeral=True,
                   allowed_mentions=discord.AllowedMentions.none())
    if mode == 'gift':
        await cog._sync_user_nft_roles(sender)
        await cog._sync_user_nft_roles(receiver)
    return True


class BatchPriceModal(discord.ui.Modal):
    def __init__(self, inventory, mode, ids=None):
        super().__init__(title='Sell selected NFTs' if mode == 'sell' else 'Create NFT bundle')
        self.inventory, self.mode = inventory, mode
        self.ids = sorted(inventory.selected if ids is None else ids)
        self.price = discord.ui.TextInput(label='Price per NFT' if mode == 'sell' else 'Total bundle price', max_length=30)
        self.token = discord.ui.TextInput(label='Payment token', default='NOVO', max_length=12)
        self.add_item(self.price)
        self.add_item(self.token)
        self.name = discord.ui.TextInput(label='Bundle name', max_length=80) if mode == 'bundle' else None
        if self.name is not None:
            self.add_item(self.name)

    async def on_submit(self, interaction):
        if interaction.user.id != self.inventory.ctx.author.id:
            await interaction.response.send_message('Open your own inventory.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await batch_action(self.inventory.cog, interaction_context(interaction), self.ids, self.mode,
                price=str(self.price), token=str(self.token), name=str(self.name) if self.name is not None else None)
        except NFTActionError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)


class BatchGiftView(discord.ui.View):
    def __init__(self, inventory, ids=None):
        super().__init__(timeout=180)
        self.inventory, self.ids = inventory, sorted(inventory.selected if ids is None else ids)
        picker = discord.ui.UserSelect(placeholder='Choose a recipient')
        async def choose(interaction):
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                await batch_action(inventory.cog, interaction_context(interaction), self.ids, 'gift', recipient=picker.values[0])
            except NFTActionError as exc:
                await interaction.followup.send(str(exc), ephemeral=True)
        picker.callback = choose
        self.add_item(picker)

    async def interaction_check(self, interaction):
        return await self.inventory.interaction_check(interaction)


class NFTInventoryView(discord.ui.View):
    def __init__(self, ctx, nfts, cog):
        super().__init__(timeout=600)
        self.ctx, self.nfts, self.cog = ctx, nfts or [], cog
        self.page, self.group, self.selected = 0, None, set()
        self.parent_page = 0
        self.sync_pending = False
        self.media = getattr(cog, 'gallery', None) or GalleryMedia(None)
        self.edit_lock = asyncio.Lock()

    def batch_available(self, nft):
        return nft.get('status') == 'deposited' and nft.get('keep_owner') != str(self.ctx.author.id)

    async def reload(self):
        self.nfts = await asyncio.to_thread(self.cog._sync_get_user_nfts, str(self.ctx.author.id)) or []
        self.selected &= {str(nft['asset_id']) for nft in self.nfts if self.batch_available(nft)}

    async def interaction_check(self, interaction):
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message('This is not your NFT inventory.', ephemeral=True)
        return False

    def card(self, items):
        available = sum(self.batch_available(n) for n in items)
        if any(str(n['asset_id']) in self.selected for n in items):
            state = 'Selected'
        elif available:
            state = 'Available'
        elif all(n.get('keep_owner') == str(self.ctx.author.id) for n in items):
            state = 'Keep'
        elif all(n.get('status') == 'market_locked' for n in items):
            state = 'Listed'
        elif all(n.get('status') == 'auction_locked' for n in items):
            state = 'Auction'
        elif all(n.get('status') == 'withdraw_pending' for n in items):
            state = 'Withdrawing'
        else:
            state = 'Locked'
        return dict(nft=items[0], copies=len(items), available=available, state=state)

    def render(self):
        self.clear_items()
        groups = group_nfts(self.nfts)
        if len(self.nfts) <= 1:
            self.selected.clear()
        copies = dict(groups).get(self.group) if self.group else None
        if self.group and (not copies or len(self.nfts) <= 1):
            self.group, self.page = None, self.parent_page
        rows = [(self.group, [n]) for n in copies] if self.group else groups
        self.pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page = max(0, min(self.page, self.pages - 1))
        visible = rows[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]
        self.cards = [self.card(items) for _, items in visible]
        embed = discord.Embed(color=GALLERY_COLOR)
        if not self.nfts:
            embed.title = 'My NFTs'
            embed.description = 'No NFTs yet. Use `/nft deposit` for your permanent memo or `/nft claim` to recheck an asset ID.'
            self.button('Refresh', 'refresh', 0)
        else:
            footer = [f'{len(self.nfts)} NFTs' if len(self.nfts) > 1 else f"Asset ID  {self.nfts[0]['asset_id']}"]
            if self.pages > 1:
                footer.append(f'Page {self.page + 1}/{self.pages}')
            if self.selected:
                footer.append(f'{len(self.selected)}/20 selected')
            embed.set_footer(text='  ·  '.join(footer))
            for card in self.cards:
                nft = card['nft']
                details = (f"{card['copies']} copies · {card['available']} available" if card['copies'] > 1
                           else f"{nft['asset_id']} · {card['state']}")
                embed.add_field(name=str(nft.get('name') or 'NFT')[:256],
                                value=f"{str(nft.get('collection') or '')[:120]}\n{details}")
            self.controls(visible)
        favorites = [str(c["nft"]["asset_id"]) for c in self.cards if c["nft"].get("_pinned")]
        if favorites:
            embed.description = "Pinned · " + " · ".join(favorites)
        if self.sync_pending:
            embed.description = ((embed.description or '') + '\nWAX check pending. Showing the last saved inventory.').strip()
        return embed

    def button(self, label, action, row):
        button = discord.ui.Button(label=label, row=row)
        async def click(interaction):
            await self.update(interaction, action)
        button.callback = click
        self.add_item(button)

    def controls(self, visible):
        options = []
        def add(label, value, description=None):
            options.append(discord.SelectOption(label=label[:100], value=value,
                                                 description=description[:100] if description else None))
        single = len(self.nfts) == 1
        copies = [items[0] for _, items in visible] if self.group or single else []
        if not copies:
            for i, card in enumerate(self.cards):
                nft = card['nft']
                summary = (f"{card['copies']} copies · {card['available']} available" if card['copies'] > 1
                           else f"{card['state']} · {nft['asset_id']}")
                add(f"{i+1}. {nft.get('name') or 'NFT'}", f'group:{i}', f"{nft.get('collection') or ''} · {summary}")
        available = [str(n['asset_id']) for n in copies if self.batch_available(n)]
        if self.group and available and len(copies) > 1:
            picker = discord.ui.Select(row=0, placeholder='Select available copies', min_values=0,
                max_values=len(available), options=[
                    discord.SelectOption(label=f"Mint #{n['mint']}" if n.get('mint') else str(n['asset_id']),
                        description=f"Asset ID  {n['asset_id']}", value=str(n['asset_id']),
                        default=str(n['asset_id']) in self.selected) for n in copies if self.batch_available(n)])
            async def select(interaction):
                await self.update(interaction, 'select', (set(available), set(picker.values)))
            picker.callback = select
            self.add_item(picker)
        if self.selected and not single:
            add(f'Sell selected ({len(self.selected)})', 'sell')
            add(f'Gift selected ({len(self.selected)})', 'gift')
            if len(self.selected) >= 2:
                add('Create bundle', 'bundle')
            add('Clear selection', 'clear')
        for nft in copies:
            aid = str(nft['asset_id'])
            suffix = f" · {aid}" if len(copies) > 1 else ''
            add('View details' + suffix, 'details:' + aid)
            if len(copies) == 1 and available:
                if not self.selected:
                    add('Sell NFT', 'sell')
                    add('Gift NFT', 'gift')
                if not single:
                    add('Deselect NFT' if aid in self.selected else 'Select for batch', 'toggle:' + aid)
            if nft.get('status') == 'deposited':
                kept = nft.get('keep_owner') == str(self.ctx.author.id)
                add(('Remove Keep' if kept else 'Keep') + suffix, ('unkeep:' if kept else 'keep:') + aid,
                    'Allow batch actions again' if kept else 'Exclude this NFT from batch actions')
        add('Refresh', 'refresh', 'Check WAX for new deposits')
        menu = discord.ui.Select(row=len(self.children), options=options,
            placeholder='Manage NFT' if single else ('NFT actions' if copies else 'Browse NFTs & actions'))
        async def choose(interaction):
            value = menu.values[0]
            if value not in {opt.value for opt in options}:
                return await interaction.response.send_message('Refresh your inventory.', ephemeral=True)
            action, _, target = value.partition(':')
            if action == 'details':
                return await self.cog._open_owned_nft(interaction, target)
            if action in ('gift', 'sell', 'bundle'):
                ids = sorted(self.selected) or available
                if action == 'gift':
                    return await interaction.response.send_message('Choose a recipient.', view=BatchGiftView(self, ids), ephemeral=True)
                return await interaction.response.send_modal(BatchPriceModal(self, action, ids))
            if action == 'toggle':
                choices = set() if target in self.selected else {target}
                return await self.update(interaction, 'select', ({target}, choices))
            if action == 'group':
                target = visible[int(target)][0]
            await self.update(interaction, action, target)
        menu.callback = choose
        self.add_item(menu)
        row = len(self.children)
        if self.group:
            self.button('Back', 'back', row)
        if self.page > 0:
            self.button('Previous', 'previous', row)
        if self.page + 1 < self.pages:
            self.button('Next', 'next', row)

    async def payload(self):
        embed = self.render()
        if not self.cards:
            return embed, None
        try:
            alt = ' | '.join(f"{f.name}: {f.value}" for f in embed.fields)
            data = await self.media.render(self.cards, self.page, self.pages)
            file = discord.File(data, filename='nft-gallery.jpg', description=alt[:1024])
        except Exception:
            log.exception('Could not render NFT gallery')
            embed.title = 'My NFTs'
            return embed, None
        embed.clear_fields()
        embed.set_image(url='attachment://nft-gallery.jpg')
        return embed, file

    async def update(self, interaction, action, target=None):
        if self.edit_lock.locked():
            return await interaction.response.send_message('Your gallery is still updating.', ephemeral=True)
        async with self.edit_lock:
            await interaction.response.defer()
            if action == 'refresh':
                self.sync_pending = not await self.cog.refresh_deposits()
                await self.reload()
            elif action == 'group':
                self.parent_page, self.group, self.page = self.page, target, 0
            elif action == 'back':
                self.group, self.page = None, self.parent_page
            elif action in ('next', 'previous'):
                self.page += 1 if action == 'next' else -1
            elif action == 'clear':
                self.selected.clear()
            elif action == 'select':
                available, choices = target
                selection = (self.selected - available) | (choices & available)
                if len(selection) > 20:
                    return await interaction.followup.send('You can select up to 20 NFTs at once.', ephemeral=True)
                self.selected = selection
            elif action in ('keep', 'unkeep'):
                owner = str(self.ctx.author.id)
                query = {'asset_id': target, 'user_id': owner, 'status': 'deposited'}
                if action == 'unkeep':
                    query['keep_owner'] = owner
                    change = {'$unset': {'keep_owner': ''}}
                else:
                    change = {'$set': {'keep_owner': owner}}
                await asyncio.to_thread(self.cog.user_nfts.update_one, query, change)
                await self.reload()
            embed, file = await self.payload()
            try:
                await interaction.edit_original_response(embed=embed, view=self, attachments=[file] if file else [])
            finally:
                if file:
                    file.close()
