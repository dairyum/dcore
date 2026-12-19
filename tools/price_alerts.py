"""Persistent, owner-scoped USD crossing alerts with throttled delivery."""
import asyncio
import logging
import math
import time
from uuid import uuid4

import discord
from pymongo.errors import PyMongoError
from tools.alert_digest import enqueue_digest
from tools.quiet_hours import quiet_delivery
from tools.runtime_metrics import runtime_metrics

log = logging.getLogger(__name__)


def token_key(token):
    return '|'.join(str(token.get(key) or '').lower() for key in ('blockchain', 'symbol', 'contract_address', 'contract', 'coingecko_id'))


def crossed(previous, current, target, direction):
    if previous is None or not all(math.isfinite(float(value)) and float(value) > 0 for value in (previous, current, target)):
        return False
    return previous < target <= current if direction == 'above' else previous > target >= current


class PriceAlerts:
    def __init__(self, bot, quote):
        self.bot, self.quote = bot, quote
        self.collection = bot.db['price_alerts']

    async def create(self, owner, token, target, direction, cooldown, delivery='immediate'):
        if delivery not in ('immediate', 'daily'):
            raise ValueError('Set delivery to immediate or daily.')
        if not math.isfinite(target) or target <= 0 or direction not in ('above', 'below') or not 10 <= cooldown <= 1440:
            raise ValueError('Use a positive USD target, above/below, and a cooldown of 10–1440 minutes.')
        # Ten deterministic slots enforce the per-user limit even for concurrent creates.
        baseline = await self.quote(token)
        if not baseline or not math.isfinite(baseline[0]) or baseline[0] <= 0:
            raise ValueError('A current USD quote is unavailable. Try again later.')
        now = time.time()
        for slot in range(10):
            query = {'_id': f'{owner}:{slot}'}
            try:
                result = await asyncio.to_thread(self.collection.update_one,
                    {**query, 'active': {'$ne': True}}, {'$set': {
                        'owner': str(owner), 'token': token, 'token_key': token_key(token),
                        'target': target, 'direction': direction, 'cooldown': cooldown * 60,
                        'last_price': baseline[0], 'source': baseline[1], 'last_sent': 0,
                        'pending': False, 'active': True, 'generation': uuid4().hex,
                        'next_check': now + 60, 'created': now, 'delivery_after': 0,
                        'delivery_issue': None, 'delivery': delivery}}, upsert=True)
            except PyMongoError as exc:
                from pymongo.errors import DuplicateKeyError
                if isinstance(exc, DuplicateKeyError):
                    continue
                raise
            if result.modified_count or result.upserted_id:
                return
        raise ValueError('You already have 10 active alerts. Cancel one from My alerts first.')

    async def poll(self):
        now = time.time()
        rows = await asyncio.to_thread(lambda: list(self.collection.find(
            {'active': True, 'next_check': {'$lte': now}}).sort('next_check', 1).limit(100)))
        quotes = {}
        runtime_metrics.depth('price.alert_checks', len(rows))
        for row in rows:
            key = row['token_key']
            if key not in quotes:
                if len(quotes) >= 8:
                    continue
                try:
                    quotes[key] = await self.quote(row['token'])
                except Exception:
                    log.exception('Price alert quote unavailable')
                    quotes[key] = None
            quote = quotes[key]
            runtime_metrics.observe('price.alert_delay', max(0, now - row['next_check']), failed=not quote)
            update = {'next_check': now + 120, 'checked': now}
            if quote and math.isfinite(quote[0]) and quote[0] > 0:
                price, source = quote
                update.update(last_price=price, source=source, quote_time=now)
                if (not row.get('pending') and now - row.get('last_sent', 0) >= row['cooldown']
                        and crossed(row.get('last_price'), price, row['target'], row['direction'])):
                    update.update(pending=True, triggered_price=price, triggered_at=now, delivery_after=0)
            await asyncio.to_thread(self.collection.update_one,
                {'_id': row['_id'], 'active': True, 'generation': row['generation'], 'next_check': row['next_check']}, {'$set': update})
        await self.deliver()

    async def deliver(self):
        now = time.time()
        rows = await asyncio.to_thread(lambda: list(self.collection.find(
            {'active': True, 'pending': True, 'delivery_after': {'$lte': now}}).limit(20)))
        runtime_metrics.depth('price.pending_delivery', len(rows))
        for row in rows:
            guard = {'_id': row['_id'], 'generation': row['generation'], 'active': True, 'pending': True,
                     'delivery_after': row['delivery_after']}
            claimed = await asyncio.to_thread(self.collection.update_one, guard, {'$set': {'delivery_after': now + 120}})
            if not claimed.modified_count:
                continue
            try:
                due = None if row.get("delivery") == "daily" else await quiet_delivery(self.bot.db, row["owner"], "price")
                if row.get('delivery') == 'daily' or due:
                    source = f"price:{row['_id']}:{row['generation']}"
                    await enqueue_digest(self.bot.db, row['owner'], source, f"{source}:{row['triggered_at']}",
                        f"**{row['token']['symbol']}** crossed {row['direction']} ${row['target']:.10g} USD "
                        f"(observed ${row['triggered_price']:.10g}, <t:{int(row['triggered_at'])}:t>).",
                        subscription_id=row['_id'], generation=row['generation'], due=due)
                    await asyncio.to_thread(self.collection.update_one, {**guard, 'delivery_after': now + 120},
                        {'$set': {'pending': False, 'last_sent': now, 'delivery_issue': None}})
                    continue
                owner = self.bot.get_user(int(row['owner'])) or await self.bot.fetch_user(int(row['owner']))
                embed = discord.Embed(title=f"{row['token']['symbol']} · Price alert",
                    description=f"Price crossed **{row['direction']} ${row['target']:.10g} USD**.\nObserved: **${row['triggered_price']:.10g} USD**.", color=0x3B82F6)
                embed.add_field(name='Source', value=row.get('source') or 'Market provider')
                embed.add_field(name='Observed', value=f"<t:{int(row['triggered_at'])}:f>")
                embed.set_footer(text='Manage or cancel from /price → My alerts. Periodic checks may miss brief crossings.')
                await owner.send(embed=embed, view=CancelAlertView(self, row['_id'], row['generation'], int(row['owner'])))
                await asyncio.to_thread(self.collection.update_one, {'_id': row['_id'], 'generation': row['generation']},
                    {'$set': {'pending': False, 'last_sent': now, 'delivery_issue': None}})
            except discord.HTTPException:
                await asyncio.to_thread(self.collection.update_one, {'_id': row['_id'], 'generation': row['generation']},
                    {'$set': {'delivery_after': now + 1800, 'delivery_issue': 'DM delivery failed; enable server DMs.'}})


class CancelAlertView(discord.ui.View):
    def __init__(self, service, alert_id, generation, owner):
        super().__init__(timeout=600)
        self.service, self.alert_id, self.generation, self.owner = service, alert_id, generation, owner

    @discord.ui.button(label='Cancel alert', style=discord.ButtonStyle.danger)
    async def cancel(self, interaction, button):
        if interaction.user.id != self.owner:
            await interaction.response.send_message('This is not your alert.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await asyncio.to_thread(self.service.collection.update_one,
            {'_id': self.alert_id, 'owner': str(self.owner), 'generation': self.generation},
            {'$set': {'active': False, 'pending': False}})
        await asyncio.to_thread(self.service.bot.db['alert_digest_events'].delete_many,
            {'owner': str(self.owner), 'source': f'price:{self.alert_id}:{self.generation}', 'sent': False})
        await interaction.followup.send('Alert cancelled.', ephemeral=True)


class AlertModal(discord.ui.Modal, title='Create a price alert (USD)'):
    target = discord.ui.TextInput(label='Target price in USD', max_length=32)
    direction = discord.ui.TextInput(label='Direction: above or below', default='above', max_length=5)
    cooldown = discord.ui.TextInput(label='Minimum minutes between alerts (10–1440)', default='60', max_length=4)
    delivery = discord.ui.TextInput(label='Delivery: immediate or daily (00:00 UTC)', default='immediate', max_length=9)

    def __init__(self, service, owner, token):
        super().__init__()
        self.service, self.owner, self.token = service, owner, token

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner:
            await interaction.response.send_message('Open your own price alert.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.service.create(self.owner, self.token, float(str(self.target)), str(self.direction).strip().lower(),
                                      int(str(self.cooldown)), str(self.delivery).strip().lower())
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await interaction.followup.send('Alert saved. Keep DMs open. Checks are periodic; a brief crossing may not be observed. Cancel from /price → My alerts.', ephemeral=True)


async def show_alerts(service, interaction):
    await interaction.response.defer(ephemeral=True)
    rows = await asyncio.to_thread(lambda: list(service.collection.find({'owner': str(interaction.user.id), 'active': True}).limit(10)))
    embed = discord.Embed(title='My price alerts', color=0x263C50)
    view = discord.ui.View(timeout=300)
    for index, row in enumerate(rows, 1):
        embed.add_field(name=f"{index}. {row['token']['symbol']} · {row['token'].get('blockchain', '').upper()}",
            value=f"{row['direction']} **${row['target']:.10g} USD** · {row['cooldown'] // 60} min interval\n"
                  + ('Daily summary' if row.get('delivery') == 'daily' else 'Immediate · priority')
                  + (f" · {row['delivery_issue']}" if row.get('delivery_issue') else ''), inline=False)
    if rows:
        select = discord.ui.Select(placeholder='Select an alert to manage', options=[
            discord.SelectOption(label=f"{i}. {row['token']['symbol']} {row['direction']} ${row['target']:.8g}"[:100], value=str(i - 1)) for i, row in enumerate(rows, 1)])
        async def manage(click):
            if click.user.id != interaction.user.id:
                await click.response.send_message('Open your own alerts.', ephemeral=True)
                return
            row = rows[int(select.values[0])]
            owner = click.user.id
            controls = CancelAlertView(service, row['_id'], row['generation'], owner)
            for label, mode in [('Daily summary', 'daily'), ('Immediate · priority', 'immediate')]:
                button = discord.ui.Button(label=label)

                async def change(action, delivery=mode):
                    if action.user.id != owner:
                        await action.response.send_message('Open your own alerts.', ephemeral=True)
                        return
                    await action.response.defer(ephemeral=True)
                    result = await asyncio.to_thread(service.collection.update_one,
                        {'_id': row['_id'], 'owner': str(owner), 'generation': row['generation'], 'active': True},
                        {'$set': {'delivery': delivery}})
                    message = 'Daily summary enabled (00:00 UTC).' if delivery == 'daily' else 'Immediate alerts enabled.'
                    await action.followup.send(message if result.matched_count else 'This alert is no longer active.', ephemeral=True)

                button.callback = change
                controls.add_item(button)
            await click.response.send_message(f"Delivery for **{row['token']['symbol']}**", view=controls, ephemeral=True)
        select.callback = manage
        view.add_item(select)
    else:
        embed.description = 'No active alerts. Open a token with /price and choose Create alert.'
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)
