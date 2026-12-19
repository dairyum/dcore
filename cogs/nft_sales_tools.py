"""Prefix commands and automatic settlement for timed NFT sales."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re
from types import SimpleNamespace

import discord
from discord.ext import commands, tasks
from pymongo.errors import PyMongoError

from tools.nft_actions import NFTActionError, confirm, transaction
from tools.nft_auction import close_auction, open_auction, place_bid, value
from tools.nft_cart import ASSET, parse_assets
from tools.nft_gallery import GALLERY_COLOR
from tools.nft_listing_rules import ListingRuleError, create_coupon, exact_amount, expire_listings, set_deadline, utc
from tools.nft_web_market import MarketError

log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()
AUCTION_ID = re.compile(r"[a-f0-9]{12}")
COUPON_CODE = re.compile(r"[A-F0-9]{12}")


def timestamp(stamp):
    aware = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    return int(aware.timestamp())


def read_deadline(raw, now):
    if raw.lower() == "off":
        return None
    hours = re.fullmatch(r"([0-9]{1,3})h", raw.lower())
    try:
        if hours:
            deadline = now + timedelta(hours=int(hours[1]))
        else:
            deadline = datetime.fromisoformat(raw)
        if deadline.utcoffset() is not None and now < deadline <= now + timedelta(days=30):
            return deadline.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise ListingRuleError("Use a duration like 24h, an ISO date with timezone, or off. The limit is 30 days.")


def auction_details(row):
    ends = timestamp(row["ends"])
    price = row.get("highest") or row["minimum"]
    price_label = "Highest bid" if row.get("highest") else "Minimum bid"
    return (f"**{price_label}** · {price} {row['token']}\n"
            f"**Closes** · <t:{ends}:f> (<t:{ends}:R>)\n"
            f"**Asset** · `{row['asset']}` · **Bidders** · {len(row['bids'])}")


class NFTSalesTools(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.settle_timed_sales.start()

    def cog_unload(self):
        self.settle_timed_sales.cancel()

    async def private(self, ctx, *args, **kwargs):
        send = ctx.author.send if ctx.guild else ctx.send
        try:
            return await send(*args, allowed_mentions=NO_MENTIONS, **kwargs)
        except discord.Forbidden:
            if ctx.guild:
                await ctx.send("Open a DM with me to continue.")

    async def cog_command_error(self, ctx, error):
        cause = getattr(error, "original", error)
        if isinstance(cause, (ListingRuleError, MarketError)):
            ctx.nft_sales_error_handled = True
            await self.private(ctx, str(cause))
        elif isinstance(cause, (NFTActionError, PyMongoError)):
            ctx.nft_sales_error_handled = True
            log.warning("NFT sale tool unavailable: %s", type(cause).__name__, exc_info=cause)
            await self.private(ctx, "The NFT market could not verify this action. Check its status before trying again.")
        elif isinstance(cause, (commands.MissingRequiredArgument, commands.BadArgument)):
            ctx.nft_sales_error_handled = True
            command = ctx.command
            await self.private(ctx, f"Usage: `{ctx.clean_prefix}{command.qualified_name} {command.signature}`")
        elif isinstance(cause, commands.NoPrivateMessage):
            ctx.nft_sales_error_handled = True
            await self.private(ctx, "Auctions are available in Discord servers.")

    @commands.group(name="auction", invoke_without_command=True)
    @commands.guild_only()
    async def auction(self, ctx, reference: str = ""):
        """Browse public NFT auctions in this server or view their latest bids."""
        guild_id = str(ctx.guild.id)
        prefix = ctx.clean_prefix
        auctions = self.bot.db["nft_auctions"]
        if reference:
            ref = reference.lower()
            row = await asyncio.to_thread(auctions.find_one, {"_id": ref, "guild_id": guild_id}) if AUCTION_ID.fullmatch(ref) else None
            if not row:
                raise ListingRuleError("Auction not found in this server.")
            embed = discord.Embed(title=f"DCORE · {row['name']}", description=auction_details(row), color=GALLERY_COLOR)
            state = row["state"]
            if state == "open":
                ends = timestamp(row["ends"])
                state = f"`{prefix}auction bid {ref} AMOUNT`" if ends > utc().timestamp() else "Awaiting settlement"
            elif state == "sold":
                state = f"Sold · Receipt `{row['receipt']}`"
            embed.add_field(name=f"Auction {ref}", value=state, inline=False)
        else:
            rows = await asyncio.to_thread(lambda: list(auctions.find(
                {"guild_id": guild_id, "state": "open", "ends": {"$gt": utc()}}).sort("ends", 1).limit(10)))
            embed = discord.Embed(title="DCORE · NFT auctions", color=GALLERY_COLOR,
                                  description=f"Open a sale with `{prefix}auction open ASSET MINIMUM TOKEN HOURS`.")
            for row in rows:
                embed.add_field(name=row["name"], value=auction_details(row) +
                                f"\n`{prefix}auction {row['_id']}`", inline=False)
            if rows:
                embed.set_footer(text="Showing up to 10 auctions ordered by closing time")
            else:
                embed.description = "There are no open auctions in this server.\n" + embed.description
        await ctx.send(embed=embed, allowed_mentions=NO_MENTIONS)

    @auction.command(name="open")
    @commands.guild_only()
    async def auction_open(self, ctx, asset_id: str, minimum: str, token: str, hours: int = 24):
        """List an available NFT and publish its minimum bid and closing time."""
        if not ASSET.fullmatch(asset_id):
            raise ListingRuleError("Enter a numeric NFT asset ID.")
        db = self.bot.db
        row = await transaction(db, lambda session: open_auction(
            db, str(ctx.author.id), asset_id, minimum, token.upper(), hours, str(ctx.guild.id), session))
        embed = discord.Embed(title=f"DCORE · Auction opened · {row['name']}",
                              description=auction_details(row), color=GALLERY_COLOR)
        embed.add_field(name="Place a bid", value=f"`{ctx.clean_prefix}auction bid {row['_id']} AMOUNT`")
        await ctx.send(embed=embed, allowed_mentions=NO_MENTIONS)

    @auction.command(name="bid")
    @commands.guild_only()
    async def auction_bid(self, ctx, reference: str, amount: str):
        """Review and reserve wallet funds for an auction bid."""
        db = self.bot.db
        ref, guild_id, bidder = reference.lower(), str(ctx.guild.id), str(ctx.author.id)
        row = await asyncio.to_thread(db["nft_auctions"].find_one, {
            "_id": ref, "guild_id": guild_id, "state": "open", "ends": {"$gt": utc()},
        }) if AUCTION_ID.fullmatch(ref) else None
        if not row:
            raise ListingRuleError("This auction is not open in this server.")
        if bidder == row["seller"]:
            raise ListingRuleError("You cannot bid on your own auction.")
        price = exact_amount(amount, row["precision"])
        if price < value(row["minimum"]) or (row.get("highest") and price <= value(row["highest"])):
            raise ListingRuleError(f"Meet the minimum and exceed any current bid. Use {ctx.clean_prefix}auction {ref}.")
        additional = price - value(row["bids"].get(bidder, 0))
        currency = row["token"]
        embed = discord.Embed(
            title=f"DCORE · Confirm bid · {row['name']}", color=GALLERY_COLOR,
            description=f"**Bid** · {price:f} {currency}\n**Additional reserve** · Up to {additional:f} {currency}\n"
                        "Your funds stay reserved until settlement. Losing bids are refunded.",
        )

        async def send(*args, ephemeral=False, **kwargs):
            return await ctx.author.send(*args, allowed_mentions=NO_MENTIONS, **kwargs)

        try:
            accepted = await confirm(SimpleNamespace(author=ctx.author, send=send), embed)
        except discord.Forbidden:
            return await ctx.send("Enable DMs from this server to confirm your bid privately.")
        if accepted:
            await transaction(db, lambda session: place_bid(db, ref, guild_id, bidder, amount, session))
            await self.private(ctx, f"Bid saved. **{price:f} {currency}** is reserved for auction `{ref}`.")

    @auction.command(name="cancel")
    @commands.guild_only()
    async def auction_cancel(self, ctx, reference: str):
        """Return your NFT to inventory if its auction has no bids."""
        db = self.bot.db
        ref, owner = reference.lower(), str(ctx.author.id)
        row = await asyncio.to_thread(db["nft_auctions"].find_one, {
            "_id": ref, "seller": owner, "guild_id": str(ctx.guild.id), "state": "open", "ends": {"$gt": utc()},
        }) if AUCTION_ID.fullmatch(ref) else None
        if not row:
            raise ListingRuleError("You have no matching open auction in this server.")
        settled = await transaction(db, lambda session: close_auction(db, ref, session, cancel_by=owner))
        await self.private(ctx, f"Auction `{ref}` is {settled['state']}.")

    @commands.group(name="coupon", invoke_without_command=True)
    async def coupon(self, ctx, code: str = ""):
        """Apply a seller's coupon and review the discounted cart privately."""
        prefix = ctx.clean_prefix
        if not code:
            return await self.private(ctx, f"Redeem with `{prefix}coupon CODE`. Create with "
                                      f"`{prefix}coupon make PERCENT HOURS USES ASSET_IDS`.")
        code = code.upper()
        if not COUPON_CODE.fullmatch(code):
            raise ListingRuleError("Enter a valid coupon code.")
        cart = self.bot.get_cog("NFTCart")
        if not cart:
            raise ListingRuleError("The cart is temporarily unavailable.")
        await cart.show_cart(ctx, coupon=code)

    @coupon.command(name="make")
    async def coupon_make(self, ctx, percent: int, hours: int, uses: int, *, assets: str):
        """Create a limited coupon for up to five of your active listings."""
        db = self.bot.db
        ids, owner = parse_assets(assets), str(ctx.author.id)
        row = await transaction(db, lambda session: create_coupon(db, owner, ids, percent, hours, uses, session))
        await self.private(ctx, f"Coupon `{row['_id']}` · **{percent}% off** · {uses} checkout(s) · "
                           f"Expires <t:{timestamp(row['expires'])}:f>\nAssets: {', '.join(ids)}")

    @coupon.command(name="list")
    async def coupon_list(self, ctx):
        """Show your active coupon codes in a DM."""
        rows = await asyncio.to_thread(lambda: list(self.bot.db["nft_coupons"].find(
            {"seller": str(ctx.author.id), "active": True, "expires": {"$gt": utc()}})
            .sort("expires", 1).limit(10)))
        lines = [f"`{row['_id']}` · {row['percent']}% off · "
                 f"{row['limit'] - row['uses']} uses left · <t:{timestamp(row['expires'])}:R>" for row in rows]
        await self.private(ctx, "\n".join(lines) or "You have no active coupons.")

    @coupon.command(name="off")
    async def coupon_off(self, ctx, code: str):
        """Disable a coupon you created."""
        code = code.upper()
        if not COUPON_CODE.fullmatch(code):
            raise ListingRuleError("Enter a valid coupon code.")
        result = await asyncio.to_thread(self.bot.db["nft_coupons"].update_one,
                                         {"_id": code, "seller": str(ctx.author.id), "active": True},
                                         {"$set": {"active": False}})
        await self.private(ctx, "Coupon disabled." if result.modified_count else "You have no matching active coupon.")

    @commands.command(name="listuntil")
    async def listuntil(self, ctx, asset_id: str, until: str):
        """Set or clear the expiration of your current fixed-price NFT listing."""
        if not ASSET.fullmatch(asset_id):
            raise ListingRuleError("Enter a numeric NFT asset ID.")
        deadline = read_deadline(until, utc())
        await asyncio.to_thread(set_deadline, self.bot.db, str(ctx.author.id), asset_id, deadline)
        if deadline:
            await self.private(ctx, f"Listing `{asset_id}` expires <t:{timestamp(deadline)}:f>. "
                               "If unsold, it will return to your inventory automatically.")
        else:
            await self.private(ctx, f"Listing `{asset_id}` no longer has a deadline.")

    @tasks.loop(seconds=30)
    async def settle_timed_sales(self):
        db = self.bot.db
        now = utc()
        collection = db["nft_auctions"]
        try:
            await asyncio.to_thread(expire_listings, db, now)
        except PyMongoError:
            log.warning("NFT listing expiration failed", exc_info=True)
        try:
            rows = await asyncio.to_thread(lambda: list(collection.find(
                {"state": "open", "ends": {"$lte": now},
                 "$or": [{"retry_at": {"$exists": False}}, {"retry_at": {"$lte": now}}]},
                {"_id": 1}).sort("ends", 1).limit(20)))
        except PyMongoError:
            log.warning("Could not load auctions due for settlement", exc_info=True)
            return
        for row in rows:
            ref = row["_id"]
            try:
                await transaction(db, lambda session: close_auction(db, ref, session))
            except (NFTActionError, ListingRuleError, PyMongoError):
                log.warning("NFT auction %s settlement failed", ref, exc_info=True)
                try:
                    await asyncio.to_thread(collection.update_one, {"_id": ref, "state": "open"},
                                             {"$set": {"retry_at": utc() + timedelta(minutes=5)}})
                except PyMongoError:
                    log.warning("Could not schedule a retry for auction %s", ref, exc_info=True)

    @settle_timed_sales.before_loop
    async def wait_for_discord(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(NFTSalesTools(bot))
