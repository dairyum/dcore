"""Offline coverage for privacy, inventory transfers, purchases and persistent alerts."""
import asyncio
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
from bson import ObjectId
from economy_fakes import Database, Collection, transaction
from social_fakes import Cursor
from tools.balance_controls import BalancePaginationView, filtered_balances
from tools.balance_helper import get_user_balance
from tools.shop_catalog import availability, utc_date, ShopCatalog
from tools.nft_inventory import batch_action, group_nfts, NFTInventoryView
from tools.nft_actions import NFTActionError
from tools.price_alerts import PriceAlerts, crossed, CancelAlertView
from tools.alert_digest import current_events
from tools.ticket_forms import TicketCategoryView, TicketIntake
from cogs.portfolio import portfolio_allocation, PortfolioCog
from cogs.community_shop import CommunityShop
from cogs.mine import MiningSimulator, upgrade_comparison, mining_stats
from cogs.rolemenu import RoleMenu
from cogs.tickets import Tickets


def balance(symbol, amount, value, network='wax', price=1):
    return dict(symbol=symbol, name=symbol + ' coin', amount=amount, usd_value=value,
                blockchain=network, price=price, precision=4, emoji='')


def database():
    db = Database()
    for name in ('community_shop_products', 'community_shop_orders', 'user_nfts', 'wallets', 'price_alerts'):
        col = db[name]
        col.count_documents = lambda query, collection=col, **kwargs: len(collection.find(query))
    return db


def shop_cog(db):
    bot = NS(db=db, wallets_collection=db['wallets'], tokens=[dict(symbol='NOVO', precision=4)])
    return CommunityShop(bot)


class BalanceAndPortfolio(unittest.IsolatedAsyncioTestCase):
    async def test_quotes_only_requested_for_nonzero_holdings(self):
        db = database()
        db['wallets'].insert_one({'user_id': '42', 'NOVO': 2, 'balances': {'WAX_wax': 3}})
        bot = NS(wallets_collection=db['wallets'], tokens=[
            dict(symbol=symbol, name=symbol, blockchain='wax') for symbol in ('NOVO', 'WAX', 'EMPTY')])
        quote = AsyncMock(return_value=2.0)
        with patch('tools.balance_helper.get_cached_price_async', quote):
            result = await get_user_balance(bot, '42')
        self.assertEqual(result['total_usd'], 10)
        self.assertEqual({call.args[0]['symbol'] for call in quote.await_args_list}, {'NOVO', 'WAX'})
        self.assertEqual(result['balances'][-1]['symbol'], 'EMPTY')

    async def test_filters_combine_and_mask_covers_every_rendered_amount(self):
        rows = [balance('NOVO', 1234.5678, 87.65), balance('WAX', 0, 0), balance('ETH', 3, 9000, 'ethereum')]
        self.assertEqual([r['symbol'] for r in filtered_balances(rows, network='wax', hide_zero=True)], ['NOVO'])
        self.assertEqual(filtered_balances(rows, novo=True, network='ethereum'), [])
        self.assertEqual(filtered_balances(rows, search='novo coin'), rows[:1])
        self.assertEqual([r['symbol'] for r in filtered_balances(rows, order='amount')], ['NOVO', 'ETH', 'WAX'])
        formatter = NS(format_balance=lambda a, p: f'{a:.4f}', format_usd=lambda a: f'{a:.2f}')
        view = BalancePaginationView(NS(author=NS(id=42)), rows, 9087.65, {}, formatter, per_page=1)
        view.masked = True
        for page in range(view.total_pages):
            payload = str(view.get_embed_for_page(page).to_dict())
            for private in ('1234.5678', '87.65', '9087.65', '9000.00', '3.0000'):
                self.assertNotIn(private, payload)
        other = NS(user=NS(id=99), response=NS(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(other))

    async def test_entire_portfolio_is_in_chart_and_unquoted_holdings_remain_visible(self):
        rows = [balance(f'T{i}', 1, 10 - i) for i in range(10)] + [balance('MISSING', 25, 0, price=0)]
        priced, unpriced, labels, values = portfolio_allocation(rows)
        self.assertEqual(labels[-1], 'Others')
        self.assertEqual(sum(values), sum(row['usd_value'] for row in priced))
        self.assertEqual(unpriced[0]['symbol'], 'MISSING')
        ctx = NS(author=NS(id=42), defer=AsyncMock(), send=AsyncMock())
        data = dict(raw_wallet={'user_id': '42'}, balances=rows[-1:], total_usd=0)
        with patch('cogs.portfolio.ensure_wallet', AsyncMock()), patch('cogs.portfolio.get_user_balance', AsyncMock(return_value=data)):
            await PortfolioCog.portfolio.callback(PortfolioCog(NS()), ctx)
        embed = ctx.send.call_args.kwargs['embed']
        self.assertIn('MISSING', str(embed.to_dict()))


class ShopRules(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = database()
        self.cog = shop_cog(self.db)
        self.product = dict(_id='product', guild=1, seller='7', name='NFT prize', kind='nft', price=5,
            token='NOVO', stock=5, active=True, role=None, required_role=None, rules='', asset_id='100', max_per_member=1)
        self.cog.products.insert_one(self.product)
        self.cog.assets.insert_one(dict(asset_id='100', user_id='7', status='shop_locked', shop_product='product'))
        self.cog.wallets.insert_one(dict(user_id='42', NOVO=100))
        self.cog.wallets.insert_one(dict(user_id='7', NOVO=0))
        self.ctx = NS(author=NS(id=42, get_role=lambda role: None), guild=NS(id=1, name='Community'), defer=AsyncMock(), send=AsyncMock())

    async def checkout(self, confirmation=None):
        with patch('cogs.community_shop.confirm', confirmation or AsyncMock(return_value=True)), \
             patch('cogs.community_shop.transaction', transaction):
            await CommunityShop.redeem.callback(self.cog, self.ctx, 'product')

    async def test_existing_member_order_prevents_any_debit_or_stock_change(self):
        self.cog.orders.insert_one(dict(_id='old', product='product', buyer='42', status='delivered'))
        await self.checkout()
        self.assertEqual(self.cog.wallets.find_one({'user_id': '42'})['NOVO'], 100)
        self.assertEqual(self.cog.products.find_one({'_id': 'product'})['stock'], 5)
        self.assertIn('per-member', str(self.ctx.send.call_args))

    async def test_changed_reward_and_expiry_during_confirmation_do_not_charge(self):
        async def change(*args):
            self.cog.products.update_one({'_id': 'product'}, {'$set': {'revision': 1, 'price': 10}})
            return True
        await self.checkout(AsyncMock(side_effect=change))
        self.assertEqual(self.cog.wallets.find_one({'user_id': '42'})['NOVO'], 100)
        async def expire(*args):
            self.cog.products.update_one({'_id': 'product'}, {'$set': {'ends': datetime.now(timezone.utc) - timedelta(seconds=1)}})
            return True
        await self.checkout(AsyncMock(side_effect=expire))
        self.assertEqual(self.cog.wallets.find_one({'user_id': '42'})['NOVO'], 100)

    async def test_failed_nft_delivery_rolls_back_debit_and_stock(self):
        self.cog.assets.update_one({'asset_id': '100'}, {'$set': {'status': 'deposited'}})
        await self.checkout()
        self.assertEqual(self.cog.wallets.find_one({'user_id': '42'})['NOVO'], 100)
        self.assertEqual(self.cog.products.find_one({'_id': 'product'})['stock'], 5)
        self.assertEqual(list(self.cog.orders.find({})), [])

    async def test_catalog_uses_database_pages_and_categories(self):
        for i in range(14):
            self.cog.products.insert_one({**self.product, '_id': f'p{i:02}', 'kind': 'event'})
        view = ShopCatalog(self.cog, self.ctx)
        with patch.object(Cursor, 'skip', lambda rows, n: Cursor(rows[n:]), create=True):
            view.page = 2
            embed = await view.render()
            self.assertEqual(len(view.rows), 5)
            self.assertIn('3/3', embed.footer.text)
            view.kind, view.page = 'nft', 0
            await view.render()
            self.assertEqual(len(view.rows), 1)
            self.assertTrue(any(getattr(child, 'label', None) == 'Redeem' for child in view.children))

    async def test_sold_out_product_accepts_a_subscription_and_notifies_once_after_restock(self):
        self.cog.products.update_one({'_id': 'product'}, {'$set': {'stock': 0}})
        view = ShopCatalog(self.cog, self.ctx)
        with patch.object(Cursor, 'skip', lambda rows, n: Cursor(rows[n:]), create=True):
            await view.render()
            click = NS(response=NS(defer=AsyncMock()), followup=NS(send=AsyncMock()), edit_original_response=AsyncMock())
            await next(child for child in view.children if getattr(child, 'label', None) == 'Notify me').callback(click)
        subscriber = NS(send=AsyncMock())
        self.cog.bot.get_guild = lambda _: NS(name='Community', get_member=lambda uid: subscriber)
        self.cog.products.update_one({'_id': 'product'}, {'$inc': {'stock': 1}})
        now = datetime.now(timezone.utc)
        await self.cog._notify_restock(now)
        await self.cog._notify_restock(now + timedelta(hours=1))
        subscriber.send.assert_awaited_once()

    def test_schedule_is_timezone_aware_and_handles_mongo_utc_dates(self):
        self.assertEqual(utc_date('2026-12-01T18:00:00-05:00').hour, 23)
        with self.assertRaises(NFTActionError):
            utc_date('2026-12-01T18:00:00')
        now = datetime.now(timezone.utc)
        self.assertIsNotNone(availability({'starts': (now + timedelta(hours=1)).replace(tzinfo=None)}, now))
        self.assertIsNotNone(availability({'ends': now}, now))

    async def test_low_stock_notifies_seller_once_and_configuration_keeps_omitted_fields(self):
        now = datetime.now(timezone.utc)
        self.cog.products.update_one({'_id': 'product'}, {'$set': {'stock': 2, 'low_stock': 3, 'max_per_member': 2}})
        seller = NS(send=AsyncMock())
        self.cog.bot.get_user = lambda uid: seller
        await self.cog._stock_alerts(now)
        await self.cog._stock_alerts(now + timedelta(minutes=31))
        seller.send.assert_awaited_once()
        await CommunityShop.configure.callback(self.cog, self.ctx, 'product', image='https://example.com/image.png')
        row = self.cog.products.find_one({'_id': 'product'})
        self.assertEqual((row['max_per_member'], row['low_stock']), (2, 3))
        self.assertEqual(row['image'], 'https://example.com/image.png')


class BatchInventory(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from cogs.nft import NFTWallet
        self.db = database()
        self.cog = object.__new__(NFTWallet)
        self.cog.bot = NS(db=self.db, tokens=[dict(symbol='NOVO', precision=4)])
        self.cog.user_nfts = self.db['user_nfts']
        self.cog._sync_user_nft_roles = AsyncMock()
        for asset in ('100', '101'):
            self.cog.user_nfts.insert_one(dict(asset_id=asset, user_id='42', status='deposited', collection='c', template_id='5', name='Same NFT'))
        self.ctx = NS(author=NS(id=42), guild=NS(id=1), send=AsyncMock())

    def test_grouping_keeps_untemplated_assets_and_collections_separate(self):
        rows = list(self.cog.user_nfts.find({}))
        rows += [dict(rows[0], asset_id='102', collection='other')]
        rows += [dict(rows[0], asset_id=asset, template_id='0') for asset in ('103', '104')]
        self.assertEqual(sorted(len(items) for _, items in group_nfts(rows)), [1, 1, 1, 2])

    async def test_batch_cancel_and_ownership_change_leave_every_asset_untouched(self):
        with patch('tools.nft_inventory.confirm', AsyncMock(return_value=False)):
            self.assertFalse(await batch_action(self.cog, self.ctx, ['100', '101'], 'sell', price=2, token='NOVO'))
        async def change(*args):
            self.cog.user_nfts.update_one({'asset_id': '101'}, {'$set': {'user_id': '7'}})
            return True
        with patch('tools.nft_inventory.confirm', AsyncMock(side_effect=change)), patch('tools.nft_inventory.transaction', transaction):
            with self.assertRaises(NFTActionError):
                await batch_action(self.cog, self.ctx, ['100', '101'], 'gift', recipient=NS(id=9, bot=False, mention='<@9>'))
        self.assertEqual(self.cog.user_nfts.find_one({'asset_id': '100'})['user_id'], '42')

    async def test_batch_sell_sets_distinct_listings_and_bundle_reserves_all(self):
        with patch('tools.nft_inventory.confirm', AsyncMock(return_value=True)), patch('tools.nft_inventory.transaction', transaction):
            await batch_action(self.cog, self.ctx, ['100', '101'], 'sell', price=2, token='NOVO')
        rows = list(self.cog.user_nfts.find({}))
        self.assertEqual({row['status'] for row in rows}, {'market_locked'})
        self.assertEqual(len({row['listing_id'] for row in rows}), 2)
        for row in rows:
            self.cog.user_nfts.update_one({'_id': row['_id']}, {'$set': {'status': 'deposited'}})
        with patch('tools.nft_inventory.confirm', AsyncMock(return_value=True)), patch('tools.nft_inventory.transaction', transaction):
            await batch_action(self.cog, self.ctx, ['100', '101'], 'bundle', price=3, token='NOVO', name='Pair')
        bundle = self.db['nft_bundles'].find_one({})
        self.assertEqual(bundle['price'], 3)
        self.assertEqual({row['status'] for row in self.cog.user_nfts.find({})}, {'bundle_locked'})

    async def test_keep_mark_added_during_confirmation_blocks_the_entire_batch(self):
        async def mark(*args):
            self.cog.user_nfts.update_one({'asset_id': '101'}, {'$set': {'keep_owner': '42'}})
            return True

        with patch('tools.nft_inventory.confirm', AsyncMock(side_effect=mark)), patch('tools.nft_inventory.transaction', transaction):
            with self.assertRaisesRegex(NFTActionError, 'protected'):
                await batch_action(self.cog, self.ctx, ['100', '101'], 'sell', price=2, token='NOVO')
        self.assertEqual({row['status'] for row in self.cog.user_nfts.find({})}, {'deposited'})

    async def test_market_pages_tied_dates_by_id(self):
        from cogs.nft import NFTMarketPaginationView
        for number in range(1, 6):
            self.cog.user_nfts.insert_one(dict(_id=number, asset_id=str(number), user_id='42', status='market_locked',
                                             listed_at='2026-11-20T00:00:00+00:00', name=f'NFT {number}'))
        view = NFTMarketPaginationView(self.cog.user_nfts, {'status': 'market_locked'}, 5, per_page=2)
        for page, expected in enumerate(([5, 4], [3, 2], [1])):
            embed = await view.get_embed_for_page(page)
            self.assertEqual([field.name for field in embed.fields], [f'🎨 NFT {n}' for n in expected])
        self.assertTrue(view.next_btn.disabled)

    async def test_selection_survives_group_navigation_and_ignores_locked_assets(self):
        rows = list(self.cog.user_nfts.find({}))
        rows.append(dict(rows[0], asset_id='102', status='market_locked'))
        view = NFTInventoryView(self.ctx, rows, self.cog)
        view.selected = {'100'}
        view.group = ('c', '5')
        view.render()
        picker = next(child for child in view.children if isinstance(child, discord.ui.Select))
        self.assertEqual({option.value for option in picker.options}, {'100', '101'})
        self.assertTrue(next(o for o in picker.options if o.value == '100').default)


class AlertPersistence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = database()
        self.user = NS(send=AsyncMock())
        self.bot = NS(db=self.db, get_user=lambda owner: self.user)
        self.quote = AsyncMock(return_value=(.9, 'source'))
        self.service = PriceAlerts(self.bot, self.quote)
        self.token = dict(symbol='NOVO', blockchain='wax', contract='tokens.novo')

    async def test_daily_alert_queues_instead_of_sending_immediately_and_can_be_cancelled(self):
        await self.service.create(42, self.token, 1, 'above', 10, 'daily')
        self.service.collection.update_one({'_id': '42:0'}, {'$set': {'next_check': 0}})
        self.quote.return_value = (1.1, 'source')
        await self.service.poll()
        self.user.send.assert_not_awaited()
        event = self.db['alert_digest_events'].find_one({'owner': '42'})
        self.assertIn('NOVO', event['message'])
        self.assertEqual(event['due'].hour, 0)
        self.assertEqual(current_events(self.db, '42', [event]), [event])
        row = self.service.collection.find_one({'_id': '42:0'})
        cancel = CancelAlertView(self.service, row['_id'], row['generation'], 42)
        await cancel.children[0].callback(NS(user=NS(id=42), response=NS(defer=AsyncMock()), followup=NS(send=AsyncMock())))
        self.assertIsNone(self.db['alert_digest_events'].find_one({'owner': '42'}))
        self.assertEqual(current_events(self.db, '42', [event]), [])

    async def test_crossing_is_edge_triggered_persistent_and_throttled(self):
        self.assertFalse(crossed(1.1, 1.2, 1, 'above'))
        self.assertTrue(crossed(.9, 1, 1, 'above'))
        self.assertTrue(crossed(1.1, 1, 1, 'below'))
        with patch('tools.price_alerts.time.time', return_value=100000):
            await self.service.create(42, self.token, 1, 'above', 10)
        # Rebuild the service to simulate a process restart.
        restored = PriceAlerts(self.bot, AsyncMock(return_value=(1.1, 'source')))
        with patch('tools.price_alerts.time.time', return_value=100180):
            await restored.poll()
        self.user.send.assert_awaited_once()
        restored.quote.return_value = (.9, 'source')
        with patch('tools.price_alerts.time.time', return_value=100310):
            await restored.poll()
        restored.quote.return_value = (1.2, 'source')
        with patch('tools.price_alerts.time.time', return_value=100440):
            await restored.poll()
        self.user.send.assert_awaited_once()

    async def test_limit_and_owner_scoped_cancel(self):
        for _ in range(10):
            await self.service.create(42, self.token, 1, 'above', 10)
        with self.assertRaisesRegex(ValueError, '10 active'):
            await self.service.create(42, self.token, 1, 'above', 10)
        row = self.service.collection.find_one({'_id': '42:0'})
        view = CancelAlertView(self.service, row['_id'], row['generation'], 42)
        click = NS(user=NS(id=99), response=NS(send_message=AsyncMock(), defer=AsyncMock()), followup=NS(send=AsyncMock()))
        await view.children[0].callback(click)
        self.assertTrue(self.service.collection.find_one({'_id': '42:0'})['active'])
        click.user.id = 42
        await view.children[0].callback(click)
        self.assertFalse(self.service.collection.find_one({'_id': '42:0'})['active'])

    async def test_missing_quote_does_not_treat_failure_as_a_price_drop(self):
        with patch('tools.price_alerts.time.time', return_value=100000):
            await self.service.create(42, self.token, .5, 'below', 10)
        self.quote.return_value = None
        with patch('tools.price_alerts.time.time', return_value=100180):
            await self.service.poll()
        self.assertEqual(self.service.collection.find_one({'_id': '42:0'})['last_price'], .9)
        self.user.send.assert_not_awaited()

    async def test_failed_dm_remains_pending_for_retry_after_restart(self):
        with patch('tools.price_alerts.time.time', return_value=100000):
            await self.service.create(42, self.token, 1, 'above', 10)
        self.quote.return_value = (1.2, 'source')
        self.user.send.side_effect = discord.Forbidden(NS(status=403, reason='Forbidden'), 'DM blocked')
        with patch('tools.price_alerts.time.time', return_value=100180):
            await self.service.poll()
        row = self.service.collection.find_one({'_id': '42:0'})
        self.assertTrue(row['pending'])
        self.assertIn('DM', row['delivery_issue'])
        self.user.send.side_effect = None
        with patch('tools.price_alerts.time.time', return_value=102000):
            await PriceAlerts(self.bot, self.quote).deliver()
        self.assertFalse(self.service.collection.find_one({'_id': '42:0'})['pending'])


class TicketAndUpgradeUI(unittest.IsolatedAsyncioTestCase):
    async def test_ticket_categories_have_relevant_fields_and_cannot_be_used_by_another_member(self):
        view = TicketCategoryView(NS(), 42)
        self.assertEqual({option.value for option in view.children[0].options}, {'deposit', 'withdraw', 'nft', 'general'})
        click = NS(user=NS(id=9), response=NS(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(click))
        self.assertIn('Amount', [field.label for field in TicketIntake(NS(), 'deposit', 42).children])
        self.assertNotIn('Amount', [field.label for field in TicketIntake(NS(), 'nft', 42).children])

    def test_upgrade_comparison_reports_actual_configured_effects(self):
        self.assertIn('60 min → 55 min', upgrade_comparison('speed', 0))
        self.assertIn('3% → 8%', upgrade_comparison('luck', 0))
        self.assertIn('1× → 2×', upgrade_comparison('xp_boost', 0))

    async def test_upgrade_is_confirmed_and_price_and_level_commit_together(self):
        db = database()
        db['wallets'].insert_one(dict(user_id='42', NOVO=500))
        db['mining'].insert_one(dict(user_id='42', upgrades={'speed': 0}))
        cog = object.__new__(MiningSimulator)
        cog.bot = NS(db=db, tokens=[dict(symbol='NOVO')], wallets_collection=db['wallets'], mining_collection=db['mining'])
        cog.get_user_stats = AsyncMock(return_value={'upgrades': {'speed': 0}})
        ctx = NS(author=NS(id=42), send=AsyncMock())
        with patch('cogs.mine.confirm_purchase', AsyncMock(return_value=False)):
            await MiningSimulator.mine_upgrade.callback(cog, ctx, 'speed')
        self.assertEqual(db['wallets'].find_one({'user_id': '42'})['NOVO'], 500)
        with patch('cogs.mine.confirm_purchase', AsyncMock(return_value=True)), patch('cogs.mine.upgrade_transaction', transaction):
            await MiningSimulator.mine_upgrade.callback(cog, ctx, 'CPU')
        self.assertEqual(db['wallets'].find_one({'user_id': '42'})['NOVO'], 300)
        self.assertEqual(db['mining'].find_one({'user_id': '42'})['upgrades']['speed'], 1)
        # A second confirmation based on a stale level must not charge again.
        cog.get_user_stats.return_value = {'upgrades': {'speed': 0}}
        with patch('cogs.mine.confirm_purchase', AsyncMock(return_value=True)), patch('cogs.mine.upgrade_transaction', transaction):
            await MiningSimulator.mine_upgrade.callback(cog, ctx, 'speed')
        self.assertEqual(db['wallets'].find_one({'user_id': '42'})['NOVO'], 300)

    async def test_ticket_assignment_only_accepts_support_staff(self):
        cog = object.__new__(Tickets)
        db = database()
        cog.tickets_col = db['tickets']
        cog.tickets_col.insert_one(dict(guild_id='1', channel_id='3', status='open'))
        cog._get_config = AsyncMock(return_value={'support_role_id': 8})
        members = {42: NS(id=42, roles=[], guild_permissions=NS(manage_channels=True), bot=False),
                   7: NS(id=7, roles=[], guild_permissions=NS(manage_channels=False), bot=False, display_name='Untrusted', mention='<@7>')}
        guild = NS(id=1, fetch_member=AsyncMock(side_effect=lambda uid: members[uid]))
        ctx = NS(author=members[42], guild=guild, channel=NS(id=3, send=AsyncMock()), defer=AsyncMock(), send=AsyncMock())
        await cog.assign_ticket(ctx, members[7])
        self.assertNotIn('assigned_to', cog.tickets_col.find_one({'channel_id': '3'}))
        members[7].roles = [NS(id=8)]
        await cog.assign_ticket(ctx, members[7])
        self.assertEqual(cog.tickets_col.find_one({'channel_id': '3'})['assigned_to'], '7')


class MenuRules(unittest.IsolatedAsyncioTestCase):
    async def test_live_prerequisite_and_exclusive_switch_are_enforced_for_buttons(self):
        cog = object.__new__(RoleMenu)
        cog._member_locks = {}
        cog.menus_col = Collection()
        menu_id = ObjectId()
        cog.menus_col.insert_one(dict(_id=menu_id, guild_id='1', posted=True, channel_id='3', message_id='4',
            roles=[{'role_id': '10'}, {'role_id': '11'}], required_role='20', exclusive=True))
        roles = {uid: NS(id=uid, name=str(uid)) for uid in (10, 11, 20)}
        member = NS(id=42, roles=[roles[10]])
        member.get_role = lambda uid: next((r for r in member.roles if r.id == uid), None)
        async def add(*selected, **kwargs):
            member.roles.extend(selected)
        async def remove(*selected, **kwargs):
            member.roles[:] = [r for r in member.roles if r not in selected]
        member.add_roles, member.remove_roles = AsyncMock(side_effect=add), AsyncMock(side_effect=remove)
        cog._is_assignable = lambda guild, role: None
        guild = NS(id=1, fetch_member=AsyncMock(return_value=member), get_role=roles.get)
        click = NS(guild=guild, user=NS(id=42), channel_id=3, message=NS(id=4),
                   response=NS(defer=AsyncMock()), followup=NS(send=AsyncMock()))
        await cog.handle_toggle(click, 11, str(menu_id))
        member.add_roles.assert_not_awaited()
        self.assertEqual([r.id for r in member.roles], [10])
        member.roles.append(roles[20])
        await cog.handle_toggle(click, 11, str(menu_id))
        self.assertEqual({r.id for r in member.roles}, {11, 20})
        # Even an old dropdown that permits multiple choices cannot bypass exclusivity.
        await cog.handle_select(click, {10, 11}, {10, 11}, str(menu_id))
        self.assertEqual({r.id for r in member.roles}, {11, 20})
        # A removed option is rejected even if the old message still has its button.
        cog.menus_col.update_one({'_id': menu_id}, {'$set': {'roles': [{'role_id': '10'}]}})
        await cog.handle_toggle(click, 11, str(menu_id))
        self.assertEqual({r.id for r in member.roles}, {11, 20})
