import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import discord
from discord.ext import commands, tasks

from tools.nft_actions import NFTActionError, confirm, transaction
from tools.shop_catalog import ShopCatalog, availability, utc_date
from tools.novopangea import template_id

log = logging.getLogger(__name__)


class CommunityShop(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.products = self.db["community_shop_products"]
        self.orders = self.db["community_shop_orders"]
        self.assets = self.db["user_nfts"]
        self.wallets = bot.wallets_collection
        self.restock_alerts = self.db["community_shop_restock_alerts"]

    async def cog_load(self):
        await asyncio.to_thread(self.products.create_index, [('guild', 1), ('active', 1), ('kind', 1), ('_id', -1)])
        await asyncio.to_thread(self.orders.create_index, [('product', 1), ('buyer', 1), ('status', 1)])
        await asyncio.to_thread(self.restock_alerts.create_index, [('check_at', 1)])
        self.deliver_pending.start()

    async def cog_unload(self):
        self.deliver_pending.cancel()

    @staticmethod
    def safe_role(guild, role):
        # Delivery roles may unlock channels via overrides. They cannot grant
        # administrative or other guild-wide permissions.
        return (role is not None and guild.me is not None and guild.me.guild_permissions.manage_roles
                and not role.is_default() and not role.managed and role < guild.me.top_role
                and role.permissions.value == 0)

    def price(self, raw, symbol):
        symbol = symbol.strip().upper()
        token = next((t for t in self.bot.tokens if t.get("symbol", "").upper() == symbol), None)
        if not token or not re.fullmatch(r"[A-Z0-9]{1,12}", symbol):
            raise NFTActionError("Use a supported payment token.")
        try:
            value = Decimal(raw.strip())
            precision = int(token.get("precision", 8))
            if not value.is_finite() or not 0 < value <= 1_000_000 or value != value.quantize(Decimal(1).scaleb(-precision)):
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise NFTActionError("Enter a positive price within the token's decimal precision.") from None
        return float(value), symbol

    @commands.hybrid_group(name="shop", description="Browse your server's rewards and redeem them with tokens", fallback="browse")
    @commands.guild_only()
    async def shop(self, ctx):
        await ctx.defer(ephemeral=True)
        view = ShopCatalog(self, ctx)
        await ctx.send(embed=await view.render(), view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @shop.command(name="configure", description="Set reward dates, per-member limit, image and low-stock alert")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def configure(self, ctx, product_id: str, max_per_member: int = None, starts: str = None,
                        ends: str = None, low_stock: int = None, image: str = None):
        await ctx.defer(ephemeral=True)
        try:
            product = await asyncio.to_thread(self.products.find_one, {'_id': product_id, 'guild': ctx.guild.id, 'active': True})
            if not product:
                raise NFTActionError('No active reward with that ID in this server.')
            start, end = (utc_date(starts) if starts is not None else product.get('starts'),
                          utc_date(ends) if ends is not None else product.get('ends'))
            start = start.replace(tzinfo=timezone.utc) if start and start.tzinfo is None else start
            end = end.replace(tzinfo=timezone.utc) if end and end.tzinfo is None else end
            max_per_member = product.get('max_per_member', 0) if max_per_member is None else max_per_member
            low_stock = product.get('low_stock', 0) if low_stock is None else low_stock
            image = (product.get('image') or 'clear') if image is None else image
            if not 0 <= max_per_member <= 10000 or not 0 <= low_stock <= 10000:
                raise NFTActionError('Limits must be between 0 and 10,000. Zero disables the limit or alert.')
            if start and end and start >= end:
                raise NFTActionError('The closing date must be after the opening date.')
            if image != 'clear':
                from urllib.parse import urlparse
                parsed = urlparse(image)
                if parsed.scheme != 'https' or not parsed.hostname or len(image) > 1000:
                    raise NFTActionError('Use an HTTPS image URL or clear.')
            result = await asyncio.to_thread(self.products.update_one,
                {'_id': product_id, 'guild': ctx.guild.id, 'active': True},
                {'$set': {'max_per_member': max_per_member, 'starts': start, 'ends': end,
                    'low_stock': low_stock, 'image': None if image == 'clear' else image,
                    'stock_alert_sent': False}, '$inc': {'revision': 1}})
            if not result.matched_count:
                raise NFTActionError('No active reward with that ID in this server.')
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send('Reward updated. Low-stock alerts go to the seller by DM. Keep DMs open.', ephemeral=True)

    @shop.command(name="add", description="Publish a role, event access or NFT for tokens")
    @commands.has_guild_permissions(manage_guild=True)
    async def add(self, ctx, name: str, kind: str, price: str, token: str, stock: int = 1,
                  role: discord.Role = None, asset_id: str = None, required_role: discord.Role = None,
                  rules: str = ""):
        await ctx.defer(ephemeral=True)
        seller = str(ctx.author.id)
        kind = kind.strip().lower()
        try:
            amount, symbol = self.price(price, token)
            if not name.strip() or len(name) > 80 or len(rules) > 250 or not 1 <= stock <= 10000:
                raise NFTActionError("Use a name of up to 80 characters, rules up to 250, and stock from 1 to 10,000.")
            if kind in ("role", "event"):
                if not ctx.author.guild_permissions.manage_roles or not self.safe_role(ctx.guild, role):
                    raise NFTActionError("Choose an assignable role with no guild permissions. You need Manage Roles.")
                if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
                    raise NFTActionError("Choose a role below your highest role.")
                if asset_id or required_role == role:
                    raise NFTActionError("Use a separate eligibility role and omit the NFT ID for role rewards.")
            elif kind == "nft":
                if role or stock != 1 or not re.fullmatch(r"[0-9]{1,20}", asset_id or ""):
                    raise NFTActionError("An NFT reward requires one NFT ID and stock of 1.")
            else:
                raise NFTActionError("Choose role, event or nft as the reward type.")
            product = {"_id": uuid4().hex, "guild": ctx.guild.id, "seller": seller, "name": name.strip(),
                       "kind": kind, "price": amount, "token": symbol, "stock": stock, "active": True,
                       "role": role.id if role else None, "asset_id": asset_id,
                       "required_role": required_role.id if required_role else None, "rules": rules.strip()}
            def publish(session):
                if not self.wallets.find_one({"user_id": seller}, {"_id": 1}, session=session):
                    raise NFTActionError("Set up your DCORE wallet before publishing. It receives shop payments.")
                if kind == "nft":
                    result = self.assets.update_one({"asset_id": asset_id, "user_id": seller, "status": "deposited"},
                        {"$set": {"status": "shop_locked", "shop_product": product["_id"]}}, session=session)
                    if not result.modified_count:
                        raise NFTActionError("That NFT is not available in your inventory.")
                self.products.insert_one(product, session=session)
            await transaction(self.db, publish)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Published **{product['name']}**. ID: `{product['_id']}`. Payments go to your DCORE wallet.", ephemeral=True)

    @shop.command(name="remove", description="Close a shop listing and release any unsold NFT")
    @commands.has_guild_permissions(manage_guild=True)
    async def remove(self, ctx, product_id: str):
        await ctx.defer(ephemeral=True)
        def close(session):
            result = self.products.update_one({"_id": product_id, "guild": ctx.guild.id, "active": True},
                {"$set": {"active": False}}, session=session)
            if not result.modified_count:
                raise NFTActionError("No active product with that ID in this server.")
            self.assets.update_one({"shop_product": product_id, "status": "shop_locked"},
                {"$set": {"status": "deposited"}, "$unset": {"shop_product": ""}}, session=session)
        try:
            await transaction(self.db, close)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send("Listing closed. Purchases already in progress can still finish.", ephemeral=True)

    @shop.command(name="restock", description="Add stock to your reward or reserve a matching NFT")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def restock(self, ctx, product_id: str, quantity: int = 1, asset_id: str = None):
        await ctx.defer(ephemeral=True)
        if not 1 <= quantity <= 10000:
            await ctx.send("Add 1–10,000 units at a time.", ephemeral=True)
            return
        seller = str(ctx.author.id)
        query = {"_id": product_id, "guild": ctx.guild.id, "seller": seller, "active": True,
                 "$or": [{"ends": None}, {"ends": {"$gt": datetime.now(timezone.utc)}}]}
        if asset_id is None:
            changed = await asyncio.to_thread(self.products.update_one,
                {**query, "kind": {"$in": ["role", "event"]}, "stock": {"$lte": 10000 - quantity}},
                {"$inc": {"stock": quantity}, "$set": {"stock_alert_sent": False}})
            if not changed.modified_count:
                await ctx.send("Choose your own open role or event reward with room for this quantity. "
                               "For an NFT reward, include the matching asset ID.", ephemeral=True)
                return
        else:
            if quantity != 1 or not re.fullmatch(r"[0-9]{1,20}", asset_id):
                await ctx.send("Restock one matching NFT at a time and provide its asset ID.", ephemeral=True)
                return

            def reserve(session):
                product = self.products.find_one({**query, "kind": "nft", "stock": 0}, session=session)
                if not product:
                    raise NFTActionError("Choose your own open NFT reward that is sold out.")
                original = self.assets.find_one({"asset_id": product["asset_id"]}, session=session)
                owned = {"asset_id": asset_id, "user_id": seller, "status": "deposited"}
                candidate = self.assets.find_one(owned, session=session)
                previous_template = template_id(original) if original else None
                if not candidate or (asset_id != product["asset_id"] and (
                    not previous_template or not previous_template.isdecimal() or int(previous_template) == 0
                    or candidate.get("collection") != original.get("collection")
                    or template_id(candidate) != previous_template
                )):
                    raise NFTActionError("Deposit an available NFT from the same collection and template first.")
                self.assets.update_one(owned, {"$set": {"status": "shop_locked", "shop_product": product_id}}, session=session)
                self.products.update_one({**query, "stock": 0}, {"$set": {
                    "asset_id": asset_id, "stock": 1, "stock_alert_sent": False}, "$inc": {"revision": 1}}, session=session)

            try:
                await transaction(self.db, reserve)
            except NFTActionError as exc:
                await ctx.send(str(exc), ephemeral=True)
                return
        await ctx.send("Stock added. Subscribers will be notified when redemptions are open.", ephemeral=True)

    def validate_member(self, member, product):
        issue = availability(product)
        if issue:
            raise NFTActionError(issue)
        if product.get("required_role") and not member.get_role(product["required_role"]):
            raise NFTActionError(f"You need the <@&{product['required_role']}> role.")
        if product.get("role"):
            role = member.guild.get_role(product["role"])
            if not self.safe_role(member.guild, role):
                raise NFTActionError("The reward role is no longer assignable.")
            if member.get_role(role.id):
                raise NFTActionError("You already have the reward role.")

    async def member_issue(self, member, product):
        if getattr(member, "bot", False):
            return "Bots cannot redeem rewards."
        if product.get("seller") == str(member.id):
            return "You cannot redeem your own reward."
        try:
            self.validate_member(member, product)
        except NFTActionError as exc:
            return str(exc)
        buyer = str(member.id)
        limit = product.get("max_per_member", 0)
        if limit and await asyncio.to_thread(self.orders.count_documents,
                {"product": product["_id"], "buyer": buyer, "status": {"$in": ["pending", "delivered"]}}) >= limit:
            return "You have reached the per-member limit for this reward."
        if product.get("role") and await asyncio.to_thread(self.orders.find_one,
                {"_id": f"{member.guild.id}:{product['role']}:{buyer}"}, {"_id": 1}):
            return "You already have an order for this reward. Check /shop orders."
        return None

    @shop.command(name="redeem", description="Confirm and buy a reward from this server's shop")
    @commands.guild_only()
    async def redeem(self, ctx, product_id: str):
        await ctx.defer(ephemeral=True)
        buyer = str(ctx.author.id)
        query = {"_id": product_id, "guild": ctx.guild.id, "active": True, "stock": {"$gt": 0}}
        product = await asyncio.to_thread(self.products.find_one, query)
        if not product:
            existing = await asyncio.to_thread(self.products.find_one, {"_id": product_id, "guild": ctx.guild.id, "active": True})
            message = "This reward is sold out. Use /shop browse to request a restock alert." if existing else "This reward is unavailable."
            await ctx.send(message, ephemeral=True)
            return
        issue = await self.member_issue(ctx.author, product)
        if issue:
            await ctx.send(issue, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return
        if not await confirm(ctx, discord.Embed(title=f"Redeem {product['name']}?",
            description=f"Pay **{product['price']} {product['token']}** for this {product['kind']} reward.\n"
                        + (product["rules"] or "No additional rules."))):
            return

        order_id = uuid4().hex if product["kind"] == "nft" else f"{ctx.guild.id}:{product['role']}:{buyer}"
        def buy(session):
            existing = self.orders.find_one({"_id": order_id}, session=session)
            if existing:
                raise NFTActionError("You already have an order for this reward. Check /shop orders.")
            price, token = product["price"], product["token"]
            current = self.products.find_one(query, session=session)
            if not current or current.get('revision', 0) != product.get('revision', 0) or any(
                    current.get(key) != product.get(key) for key in ('price', 'token', 'seller', 'role', 'asset_id', 'required_role', 'rules')):
                raise NFTActionError('The reward changed. Open the catalog and confirm it again.')
            issue = availability(current)
            if issue:
                raise NFTActionError(issue)
            limit = current.get('max_per_member', 0)
            if limit and self.orders.count_documents({'product': product_id, 'buyer': buyer,
                    'status': {'$in': ['pending', 'delivered']}}, session=session) >= limit:
                raise NFTActionError('You have reached the per-member limit for this reward.')
            stock = self.products.update_one(query, {"$inc": {"stock": -1}}, session=session)
            if not stock.modified_count:
                raise NFTActionError("The reward sold out or was closed.")
            debit = self.wallets.update_one({"user_id": buyer, token: {"$gte": price}},
                                            {"$inc": {token: -price}}, session=session)
            if not debit.modified_count:
                raise NFTActionError("Insufficient token balance.")
            order = {"_id": order_id, "product": product_id, "guild": ctx.guild.id,
                     "buyer": buyer, "seller": product["seller"], "name": product["name"],
                     "role": product["role"], "price": price, "token": token,
                     "created": datetime.now(timezone.utc), "status": "pending"}
            if product["kind"] == "nft":
                result = self.assets.update_one({"asset_id": product["asset_id"], "status": "shop_locked",
                    "shop_product": product_id, "user_id": product["seller"]},
                    {"$set": {"status": "deposited", "user_id": buyer}, "$unset": {"shop_product": ""},
                     "$push": {"nft_history": {"kind": "shop redemption", "from": product["seller"],
                         "to": buyer, "at": datetime.now(timezone.utc).isoformat()}}}, session=session)
                if not result.modified_count:
                    raise NFTActionError("The NFT is no longer reserved for this shop.")
                self._credit_seller(order, session)
                order["status"] = "delivered"
            self.orders.insert_one(order, session=session)

        try:
            self.validate_member(ctx.author, product)
            await transaction(self.db, buy)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        if product["kind"] == "nft":
            await ctx.send("NFT delivered. Open /nft balance to see it.", ephemeral=True)
            nft = self.bot.get_cog("NFTWallet")
            if nft:
                await nft._sync_user_nft_roles(buyer)
                await nft._sync_user_nft_roles(product["seller"])
        else:
            await ctx.send("Redemption recorded. DCORE will assign the role shortly. Check /shop orders for the status.", ephemeral=True)

    def _credit_seller(self, order, session):
        result = self.wallets.update_one({"user_id": order["seller"]},
            {"$inc": {order["token"]: order["price"]}}, session=session)
        if not result.matched_count:
            raise NFTActionError("The shop's payout wallet is unavailable.")

    @shop.command(name="orders", description="See your redemptions and delivery status")
    async def order_list(self, ctx):
        await ctx.defer(ephemeral=True)
        user = str(ctx.author.id)
        rows = await asyncio.to_thread(lambda: list(self.orders.find(
            {"guild": ctx.guild.id, "$or": [{"buyer": user}, {"seller": user}]}).sort("created", -1).limit(10)))
        lines = [f"• **{row['name']}** · {row['price']} {row['token']} · {row['status'].title()}"
                 + (f" · {row['issue']}" if row.get("issue") else "") for row in rows]
        await ctx.send("\n".join(lines) or "No redemptions yet.", ephemeral=True)

    @tasks.loop(seconds=30)
    async def deliver_pending(self):
        if not self.bot.is_ready():
            return
        now = datetime.now(timezone.utc)
        due = {"status": "pending", "role": {"$ne": None},
               "$or": [{"next_try": {"$exists": False}}, {"next_try": {"$lte": now}}]}
        try:
            await self._stock_alerts(now)
            await self._notify_restock(now)
            rows = await asyncio.to_thread(lambda: list(self.orders.find(due).sort("next_try", 1).limit(20)))
            for order in rows:
                claim = {"_id": order["_id"], **due}
                delay = now + timedelta(minutes=2)
                held = await asyncio.to_thread(self.orders.update_one, claim, {"$set": {"next_try": delay}})
                if not held.modified_count:
                    continue
                try:
                    await self._deliver_role(order)
                except (NFTActionError, discord.HTTPException) as exc:
                    issue = str(exc) if isinstance(exc, NFTActionError) else "Discord role delivery will be retried."
                    await asyncio.to_thread(self.orders.update_one, {"_id": order["_id"], "status": "pending"},
                        {"$set": {"issue": issue}})
                except Exception:
                    log.exception("Could not finish shop order %s", order["_id"])
        except Exception:
            log.exception("Could not load pending shop orders")

    async def _notify_restock(self, now):
        alerts = await asyncio.to_thread(lambda: list(self.restock_alerts.find(
            {"check_at": {"$lte": now}}).sort("check_at", 1).limit(30)))
        products = await asyncio.to_thread(lambda: {row["_id"]: row for row in self.products.find(
            {"_id": {"$in": list({alert["product"] for alert in alerts})}})}) if alerts else {}
        for alert in alerts:
            guard = {"_id": alert["_id"], "check_at": alert["check_at"], "generation": alert["generation"]}
            product = products.get(alert["product"])
            if not product or not product.get("active"):
                await asyncio.to_thread(self.restock_alerts.delete_one, guard)
                continue
            issue = availability(product, now)
            if issue == "This reward has ended.":
                await asyncio.to_thread(self.restock_alerts.delete_one, guard)
                continue
            due = product["stock"] > 0 and not issue
            lease = now + timedelta(minutes=30 if due else 2)
            claimed = await asyncio.to_thread(self.restock_alerts.update_one, guard, {"$set": {"check_at": lease}})
            if not claimed.modified_count or not due:
                continue
            claimed_guard = {**guard, "check_at": lease}
            try:
                guild = self.bot.get_guild(product["guild"])
                if guild is None:
                    continue
                member = guild.get_member(int(alert["user"])) or await guild.fetch_member(int(alert["user"]))
                await member.send(f"**{product['name']}** is back in stock in **{guild.name}**. Open /shop browse to see it.",
                                  allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                pass
            except discord.HTTPException:
                continue
            await asyncio.to_thread(self.restock_alerts.delete_one, claimed_guard)

    async def _stock_alerts(self, now):
        rows = await asyncio.to_thread(lambda: list(self.products.find({'active': True, 'low_stock': {'$gt': 0},
            'stock_alert_sent': {'$ne': True}, '$or': [{'alert_retry': {'$exists': False}}, {'alert_retry': {'$lte': now}}]}).limit(10)))
        for product in rows:
            if product['stock'] > product['low_stock']:
                continue
            claimed = await asyncio.to_thread(self.products.update_one, {'_id': product['_id'],
                'stock_alert_sent': {'$ne': True}, '$or': [{'alert_retry': {'$exists': False}}, {'alert_retry': {'$lte': now}}]},
                {'$set': {'alert_retry': now + timedelta(minutes=30)}})
            if not claimed.modified_count:
                continue
            try:
                user = self.bot.get_user(int(product['seller'])) or await self.bot.fetch_user(int(product['seller']))
                await user.send(f"DCORE shop · **{product['name']}** has **{product['stock']}** remaining in server `{product['guild']}`.",
                                allowed_mentions=discord.AllowedMentions.none())
                await asyncio.to_thread(self.products.update_one, {'_id': product['_id'], 'revision': product.get('revision', 0)} if 'revision' in product else {'_id': product['_id'], 'revision': {'$exists': False}},
                    {'$set': {'stock_alert_sent': True}})
            except discord.HTTPException:
                log.info('Shop stock alert will be retried for %s', product['_id'])

    async def _deliver_role(self, order):
        guild = self.bot.get_guild(order["guild"])
        role = guild.get_role(order["role"]) if guild else None
        if not guild or not self.safe_role(guild, role):
            raise NFTActionError("The server or reward role needs admin review.")
        member = await guild.fetch_member(int(order["buyer"]))
        if not member.get_role(role.id):
            await member.add_roles(role, reason=f"DCORE redemption {order['_id']}")
        def finish(session):
            result = self.orders.update_one({"_id": order["_id"], "status": "pending"},
                {"$set": {"status": "delivered"}, "$unset": {"issue": "", "next_try": ""}}, session=session)
            if result.modified_count:
                self._credit_seller(order, session)
        await transaction(self.db, finish)


async def setup(bot):
    await bot.add_cog(CommunityShop(bot))
