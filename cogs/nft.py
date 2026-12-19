import discord
from tools import nft_exchange as exchange
from tools import nft_marketplace as market
from tools.admin_access import bot_admin
from tools.nft_listing_rules import REMOVE_LISTING, active_deadline
from discord.ext import commands, tasks
from discord.ui import Button, Select, View
import aiohttp
import asyncio
from contextlib import asynccontextmanager
import os
import sys
import logging
import random
import math
from typing import Literal
import hashlib
from uuid import uuid4
import re
import ssl
import certifi
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price
from cogs.mine import create_onchain_tx
from tools.help_branding import DASHBOARD_URL, SUPPORT_URL
from tools.embeds import send_loading
from tools.nft_gallery import GALLERY_COLOR, GalleryMedia, PAGE_SIZE as GALLERY_PAGE_SIZE, listing_price
from tools.nft_deposits import NFTDeposits, VAULT, inventory_query
from tools.novopangea import NovoPangea, LaunchReminderButton
from tools.holder_roles import HolderRoles, validate_role
from tools.alert_digest import enqueue_digest
from tools.quiet_hours import quiet_delivery
from tools.nft_actions import (
    GiftRecipient, NFTActionError, RaffleJoin, StoreBuy, StorePanel, asset_ids,
    confirm as confirm_nft_action, transaction as nft_transaction,
)

load_dotenv()

logger = logging.getLogger(__name__)

try:
    import pyntelope
    PNYTELOPE_AVAILABLE = True
except ImportError:
    PNYTELOPE_AVAILABLE = False
    logger.warning("pyntelope not installed - automatic NFT transfers disabled")

ssl_context = ssl.create_default_context(cafile=certifi.where())

WAX_ACCOUNT = VAULT
WAX_NFT_CONTRACT = "atomicassets"
WAX_PRIVATE_KEY = os.getenv("WAX_PRIVATE_KEY", "")

# Multi-collection by design: this is a general WAX NFT vault, not tied to
# one project — ANY AtomicAssets collection can be deposited. NFT_BLOCKED_COLLECTIONS
# is just an opt-in safety valve for admins to reject specific bad-actor
# collections (spam/scam mints) if that's ever needed; empty by default.
NFT_BLOCKED_COLLECTIONS = [c.strip() for c in os.getenv("NFT_BLOCKED_COLLECTIONS", "").split(",") if c.strip()]


async def _load_blocked_collections(db, *, strict=False) -> list:
    """Load blocked collections from DB, merging with env var defaults."""
    try:
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None,
            lambda: db['nft_config'].find_one({"_id": "blocked_collections"})
        )
        if doc and "collections" in doc:
            env_collections = NFT_BLOCKED_COLLECTIONS
            db_collections = [c for c in doc["collections"] if c.strip()]
            return list(dict.fromkeys(env_collections + db_collections))
    except Exception as e:
        if strict:
            raise NFTActionError("Deposit checks are temporarily unavailable. Try again later.") from e
        logger.warning(f"Could not load blocked collections from DB: {e}")
    return NFT_BLOCKED_COLLECTIONS


WAX_TOKEN_RPC = [
    "https://wax.greymass.com",
    "https://api.waxsweden.org"
]

WAX_HISTORY_RPC = [
    "https://wax.greymass.com",
    "https://api.waxsweden.org",
    "https://wax.pink.gg"
]

WAX_NFT_RPC = [
    "https://wax.api.atomicassets.io/atomicassets/v1",
    "https://wax-atomic-api.eosphere.io/atomicassets/v1",
    "https://aa.neftyblocks.com/atomicassets/v1",
]

EMBED_COLOR = discord.Color.from_rgb(255, 20, 147)
SUCCESS_COLOR = discord.Color.from_rgb(87, 242, 135)
ERROR_COLOR = discord.Color.from_rgb(255, 107, 107)
WARNING_COLOR = discord.Color.from_rgb(255, 193, 7)


def parse_airdrop_duration(duration_str: str) -> int:
    """Same Xs/Xm/Xh grammar as the token /airdrop command, kept local so
    this cog doesn't depend on load order with cogs/airdrop.py."""
    if not re.match(r'^\d+[smh]$', duration_str):
        raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 30s, 5m, 2h).")
    unit = duration_str[-1]
    value = int(duration_str[:-1])
    return value * {'s': 1, 'm': 60, 'h': 3600}[unit]


IPFS_GATEWAY = "https://ipfs.io/ipfs/"


def _nft_image(nft_data: dict):
    """Support normalized images and raw assets from older deposits."""
    img = nft_data.get('image')
    if not img:
        raw = nft_data.get('data') or {}
        img = raw.get('img') or raw.get('image') or (raw.get('data') or {}).get('img') or (raw.get('data') or {}).get('image')
    if not img:
        return None
    return img if img.startswith('http') else f"{IPFS_GATEWAY}{img}"


class NFTBalancePaginationView(View):
    """Grid layout (3 columns x 3 rows per page) instead of one long
    vertical list — same first/prev/page/next/last pattern as ,bals and
    /supported, plus a thumbnail so a page isn't just a wall of text."""

    def __init__(self, ctx, nfts: list, per_page: int = 9, *, cog=None):
        super().__init__(timeout=180)
        self.cog = cog
        self.ctx = ctx
        self.nfts = nfts
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (len(nfts) + per_page - 1) // per_page)

        self.first_btn = Button(emoji="⏮️", style=discord.ButtonStyle.secondary, disabled=True)
        self.first_btn.callback = self.first_page
        self.add_item(self.first_btn)

        self.prev_btn = Button(emoji="◀️", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

        self.last_btn = Button(emoji="⏭️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.last_btn.callback = self.last_page
        self.add_item(self.last_btn)

        self._update_buttons()

    def _update_buttons(self):
        self.first_btn.disabled = self.current_page == 0
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.last_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"

    def get_embed_for_page(self, page: int) -> discord.Embed:
        start = page * self.per_page
        page_nfts = self.nfts[start:start + self.per_page]

        if self.cog:
            for item in list(self.children):
                if isinstance(item, discord.ui.Select):
                    self.remove_item(item)
            options = [discord.SelectOption(label=str(n.get("name") or "NFT")[:100],
                                            value=str(n["asset_id"]),
                                            description=str(n.get("status", "unknown"))[:100])
                       for n in page_nfts if n.get("asset_id")]
            if options:
                picker = discord.ui.Select(placeholder="Open an NFT…", options=options, row=1)
                async def open_card(interaction):
                    if await self._check_user(interaction):
                        await self.cog._open_owned_nft(interaction, picker.values[0])
                picker.callback = open_card
                self.add_item(picker)

        pending_count = sum(1 for n in self.nfts if n.get("status") == "pending_claim")

        embed = discord.Embed(
            title=f"🎨 Your NFTs ({len(self.nfts)})",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        if pending_count:
            embed.description = f"{pending_count} awaiting claim — use `/nft pending` to see them."

        thumb = next((_nft_image(n) for n in page_nfts if _nft_image(n)), None)
        if thumb:
            embed.set_thumbnail(url=thumb)

        for nft_data in page_nfts:
            status = nft_data.get("status", "")
            status_emoji = "Pending ·" if status == "pending_claim" else "✅"
            collection = nft_data.get("collection_display") or nft_data.get("collection", "Unknown")
            embed.add_field(
                name=f"{status_emoji} {nft_data.get('name', 'Unnamed')[:100]}",
                value=f"📁 {collection}\n`{nft_data.get('asset_id')}`",
                inline=True
            )

        embed.set_footer(text=f"DTEMPEST NFT • Page {page + 1}/{self.total_pages}")
        return embed

    async def _check_user(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message("This is not your NFT collection.", ephemeral=True)
            return False
        return True

    async def _safe_edit(self, interaction: discord.Interaction):
        embed = self.get_embed_for_page(self.current_page)
        try:
            await interaction.response.edit_message(embed=embed, view=self)
        except discord.InteractionResponded:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.NotFound:
            pass

    async def first_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = 0
        self._update_buttons()
        await self._safe_edit(interaction)

    async def prev_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def next_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def last_page(self, interaction: discord.Interaction):
        if not await self._check_user(interaction): return
        self.current_page = self.total_pages - 1
        self._update_buttons()
        await self._safe_edit(interaction)


@asynccontextmanager
async def _loading_gallery(ctx, title, description, *, ephemeral=False):
    message = await send_loading(ctx, title, description, ephemeral=ephemeral)
    try:
        async with asyncio.timeout(60):
            yield message
    except Exception:
        logger.exception("Could not load NFT gallery: %s", title)
        await message.edit(content="Could not load the NFTs. Please try again shortly.",
                           embed=None, attachments=[], view=None)


async def _show_gallery(message, view, payload):
    embed, file = payload
    try:
        await message.edit(content=None, embed=embed, view=view, attachments=[file] if file else [])
    finally:
        if file:
            file.close()


class NFTMarketPaginationView(View):
    """Browsing the marketplace isn't gated to one user like /nft balance —
    anyone can page through active listings, so there's no _check_user here."""

    def __init__(self, collection, query: dict, count: int, per_page: int = 6, *, store=None, gallery=None):
        super().__init__(timeout=180)
        self.collection = collection
        self.query = query
        self.count = count
        self.store = store
        self.gallery = gallery
        self.page_lock = asyncio.Lock()
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (count + per_page - 1) // per_page)
        self.page_starts = {0: None}
        self.cart_picker = None
        if store:
            return  # Store controls depend on the currently visible listings.

        self.prev_btn = Button(emoji="◀️", style=discord.ButtonStyle.secondary, disabled=True)
        self.prev_btn.callback = self.prev_page
        self.add_item(self.prev_btn)

        self.page_btn = Button(label=f"1/{self.total_pages}", style=discord.ButtonStyle.secondary, disabled=True)
        self.add_item(self.page_btn)

        self.next_btn = Button(emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.total_pages <= 1))
        self.next_btn.callback = self.next_page
        self.add_item(self.next_btn)

    def _update_buttons(self):
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1
        self.page_btn.label = f"{self.current_page + 1}/{self.total_pages}"

    async def _page_listings(self, page):
        while True:
            anchor = self.page_starts[page]
            query = {"$and": [self.query, active_deadline()]}
            front = []
            featured = self.store[1].get("products", []) if self.store else []
            if featured:
                if page == 0:
                    front = await asyncio.to_thread(lambda: list(self.collection.find(
                        {**query, "asset_id": {"$in": featured}})))
                    front.sort(key=lambda row: featured.index(row["asset_id"]))
                query = {**query, "asset_id": {"$nin": featured}}
            if anchor:
                stamp, row_id = anchor
                older = [{"listed_at": stamp, "_id": {"$lt": row_id}}]
                if stamp is not None:
                    older.extend([{"listed_at": {"$lt": stamp}}, {"listed_at": None}])
                    if isinstance(stamp, datetime):
                        older.append({"listed_at": {"$type": "string"}})
                query = {"$and": [query, {"$or": older}]}
            page_listings = front + await asyncio.to_thread(
                lambda: list(self.collection.find(query)
                             .sort([("listed_at", -1), ("_id", -1)])
                             .limit(self.per_page + 1))
            )
            if page_listings or not page:
                break
            # Listings can sell between clicking Next and fetching the page.
            page -= 1
        more = len(page_listings) > self.per_page
        page_listings = page_listings[:self.per_page]
        self.current_page = page
        if more:
            last = page_listings[-1]
            self.page_starts[page + 1] = (last.get("listed_at"), last["_id"])
        self.total_pages = max(page + 2, (self.count + self.per_page - 1) // self.per_page) if more else page + 1
        return page_listings

    async def store_page(self, page):
        listings = await self._page_listings(page)
        cog, store = self.store
        self.clear_items()
        if listings:
            self.add_item(StoreBuy(cog, listings))
        if self.current_page > 0:
            previous = Button(label="Previous", row=1)
            previous.callback = self.prev_page
            self.add_item(previous)
        if self.current_page + 1 < self.total_pages:
            following = Button(label="Next", row=1)
            following.callback = self.next_page
            self.add_item(following)
        return await cog._store_payload(listings, store, self.current_page, self.total_pages)

    def _market_embed(self, page_listings):
        self._update_buttons()
        if self.cart_picker:
            self.remove_item(self.cart_picker)
            self.cart_picker = None
        eligible = [row for row in page_listings if row.get("listing_id") and row.get("asset_id")]
        if eligible:
            picker = Select(placeholder="Add NFTs to cart", min_values=1, max_values=min(5, len(eligible)), row=1,
                            options=[discord.SelectOption(label=str(row.get("name") or "NFT")[:100],
                                value=str(row["asset_id"]), description=listing_price(row)[:100]) for row in eligible])

            async def add_selection(interaction):
                cog = interaction.client.get_cog("NFTCart")
                if cog is None:
                    return await interaction.response.send_message("Cart unavailable. Try .cart later.", ephemeral=True)
                await interaction.response.defer(ephemeral=True, thinking=True)
                await cog.add_from_market(interaction, tuple(picker.values))

            picker.callback = add_selection
            self.cart_picker = picker
            self.add_item(picker)
        embed = discord.Embed(
            title=f"NFT Market · {self.count} listed",
            description=("Buy with `/nft buy <asset_id>` · Sell with `/nft sell`" if page_listings
                         else "No listings match these filters."),
            color=GALLERY_COLOR,
        )
        for nft_data in page_listings:
            collection = nft_data.get("collection_display") or nft_data.get("collection", "Unknown")
            mint = f" · #{nft_data['mint']}" if nft_data.get("mint") else ""
            deadline = nft_data.get("listing_expires")
            expiry = (f"\nExpires <t:{int(deadline.replace(tzinfo=timezone.utc).timestamp())}:R>"
                      if isinstance(deadline, datetime) else "")
            embed.add_field(
                name=f"🎨 {str(nft_data.get('name') or 'Unnamed')[:100]}",
                value=(
                    f"{collection}{mint}\n"
                    f"**{listing_price(nft_data)}** · `{nft_data['asset_id']}`\n"
                    f"{nft_data.get('rarity') or 'Unrated'} · {str(nft_data.get('listed_at') or '')[:10]} · <@{nft_data.get('user_id')}>{expiry}"
                ),
                inline=True
            )

        embed.set_footer(text=f"DCORE · Page {self.current_page + 1}/{self.total_pages}")
        return embed

    async def get_embed_for_page(self, page: int) -> discord.Embed:
        return self._market_embed(await self._page_listings(page))

    async def market_page(self, page):
        page_listings = await self._page_listings(page)
        embed = self._market_embed(page_listings)
        if not page_listings or not self.gallery:
            return embed, None
        cards = [{"nft": row, "price": listing_price(row)} for row in page_listings]
        try:
            data = await self.gallery.render(cards, self.current_page, self.total_pages, market=True)
            alt = " | ".join(f"{c['nft'].get('name') or 'NFT'} · {c['price']} · ID {c['nft']['asset_id']}"
                             for c in cards)
            file = discord.File(data, filename="nft-market.jpg", description=alt[:1024])
        except Exception:
            logger.exception("Could not render NFT marketplace gallery")
            return embed, None
        embed.set_image(url="attachment://nft-market.jpg")
        return embed, file

    async def _change_page(self, interaction: discord.Interaction, step: int):
        await interaction.response.defer()
        async with self.page_lock:
            target = min(max(0, self.current_page + step), self.total_pages - 1)
            file = None
            try:
                render = self.store_page if self.store else self.market_page
                embed, file = await render(target)
                await interaction.edit_original_response(embed=embed, view=self if self.children else None,
                                                         attachments=[file] if file else [])
            except discord.NotFound:
                pass
            finally:
                if file:
                    file.close()

    async def prev_page(self, interaction: discord.Interaction):
        await self._change_page(interaction, -1)

    async def next_page(self, interaction: discord.Interaction):
        await self._change_page(interaction, 1)


class NFTBuyConfirmView(View):
    """Author-gated confirm/cancel before a purchase actually executes —
    same guardrail /swap uses before spending a user's balance."""

    def __init__(self, author):
        super().__init__(timeout=30)
        self.author = author
        self.value = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("This isn't your purchase to confirm.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm Purchase", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: Button):
        self.value = True
        for c in self.children:
            c.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: Button):
        self.value = False
        for c in self.children:
            c.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()


class NFTAirdropView(View):
    """A raffle, not a split — an NFT can't be divided among winners like a
    token amount can, so this picks exactly one winner from whoever joins."""

    def __init__(self, cog, host_id: str, asset_id: str):
        super().__init__(timeout=None)
        self.cog = cog
        self.host_id = host_id
        self.asset_id = asset_id
        self.participants = []
        self.message = None

    @discord.ui.button(label="Join Raffle", style=discord.ButtonStyle.success, emoji="🎟️")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = str(interaction.user.id)

        if user_id == self.host_id:
            await interaction.response.send_message("❌ You can't join your own raffle!", ephemeral=True)
            return
        if user_id in self.participants:
            await interaction.response.send_message("🎟️ You're already in!", ephemeral=True)
            return

        self.participants.append(user_id)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.cog.bot.db['nft_airdrops'].update_one(
                {"message_id": str(self.message.id)},
                {"$push": {"participants": user_id}}
            )
        )

        await interaction.response.send_message(
            f"🎟️ You're in! **{len(self.participants)}** entries so far — good luck!",
            ephemeral=True
        )

        # Live-updating entry counter on the public embed itself, not just
        # the ephemeral confirmation — makes the raffle feel alive as people
        # pile in instead of only the host knowing the count went up.
        try:
            if self.message.embeds:
                embed = self.message.embeds[0]
                for i, field in enumerate(embed.fields):
                    if field.name == "🎟️ Entries":
                        embed.set_field_at(i, name="🎟️ Entries", value=str(len(self.participants)), inline=field.inline)
                        break
                await self.message.edit(embed=embed)
        except Exception:
            pass


class NFTWallet(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.nft_collections = bot.db['nft_collections'] if hasattr(bot, 'db') else None
        self.user_nfts = bot.db['user_nfts'] if hasattr(bot, 'db') else None
        self._blocked_collections = NFT_BLOCKED_COLLECTIONS
        self.novopangea = NovoPangea(bot, WAX_NFT_RPC, WAX_ACCOUNT)
        self.gallery = GalleryMedia(self.novopangea.api)
        self.holder_roles = HolderRoles(bot, self.novopangea)
        self.deposits = NFTDeposits(bot.db, self.novopangea.api, self._irreversible_block)
        self.nft_store_panel = StorePanel(self)
        self.nft_raffle_panel = RaffleJoin(self)
        self.bot.loop.create_task(self._resume_nft_airdrops())
        logger.info("NFT Wallet System initialized — multi-collection (any WAX collection accepted)")

        if not WAX_PRIVATE_KEY:
            logger.warning("WAX_PRIVATE_KEY not found in environment - automatic withdrawals disabled")
        else:
            logger.info("WAX_PRIVATE_KEY found - automatic withdrawals enabled")

    def _is_bot_owner(self, user_id) -> bool:
        # discord.py's commands.is_owner() depends on bot.owner_id/owner_ids
        # being set (or falls back to whatever Discord's Developer Portal
        # says owns the app). Check the configured owner IDs directly instead.
        return bot_admin(self.bot, user_id)

    async def cog_load(self):
        await asyncio.to_thread(self.deposits.memos.indexes)
        market_order = [("listed_at", -1), ("_id", -1)]
        for fields in ((), ("collection",), ("list_token",), ("collection", "list_token"),
                       ("store_guild",), ("user_id",)):
            keys = [("status", 1), *((field, 1) for field in fields), *market_order]
            await asyncio.to_thread(self.user_nfts.create_index, keys)
        await asyncio.to_thread(self.user_nfts.create_index, [("status", 1), ("template_id", 1), *market_order])
        await asyncio.to_thread(self.bot.db["nft_wishes"].create_index, [("checked", 1)])
        await asyncio.to_thread(self.bot.db["nft_floor_samples"].create_index, [("market", 1), ("day", -1)])
        await asyncio.to_thread(self.bot.db["transactions"].create_index, [("type", 1), ("asset_ids", 1), ("timestamp", -1)],
                                partialFilterExpression={"type": "nft_sale"})
        self.check_nft_deposits.start()
        self.bot.add_dynamic_items(LaunchReminderButton)
        self.novopangea_tick.start()
        self.holder_role_tick.start()
        self.novopangea_album_tick.start()
        self.bot.add_view(self.nft_store_panel)
        self.bot.add_view(self.nft_raffle_panel)
        self._blocked_collections = await _load_blocked_collections(self.bot.db)
        if self._blocked_collections:
            logger.info(f"NFT Wallet System loaded — blocked collections: {self._blocked_collections}")
        else:
            logger.info("NFT Wallet System loaded — no blocked collections, fully open")

    async def cog_unload(self):
        self.novopangea_tick.cancel()
        self.holder_role_tick.cancel()
        self.novopangea_album_tick.cancel()
        self.bot.remove_dynamic_items(LaunchReminderButton)
        await self.holder_roles.close()
        await self.novopangea.close()
        self.check_nft_deposits.cancel()
        self.nft_store_panel.stop()
        self.nft_raffle_panel.stop()
        logger.info("NFT Wallet System unloaded")

    async def _resume_nft_airdrops(self):
        """Reattaches to any raffle still marked active after a restart —
        otherwise the NFT would stay locked forever with no countdown task
        left to unlock or award it."""
        await self.bot.wait_until_ready()
        await asyncio.sleep(2)
        if self.bot.db is None:
            return

        loop = asyncio.get_event_loop()
        docs = await loop.run_in_executor(None, lambda: list(self.bot.db['nft_airdrops'].find({})))

        for airdrop in docs:
            try:
                channel = self.bot.get_channel(int(airdrop['channel_id']))
                if not channel:
                    continue
                message = await channel.fetch_message(int(airdrop['message_id']))

                view = NFTAirdropView(self, airdrop['host_id'], airdrop['asset_id'])
                view.participants = airdrop.get('participants', [])
                view.message = message
                try:
                    await message.edit(view=view)
                except Exception:
                    pass

                self.bot.loop.create_task(self._run_nft_airdrop(airdrop, view))
                logger.info(f"Resumed NFT raffle {airdrop['message_id']}")
            except Exception as e:
                logger.warning(f"Could not resume NFT raffle {airdrop.get('message_id')}: {e}")
                # Message/channel gone — finish it headless (no view to edit)
                # so the locked NFT doesn't stay stuck forever.
                try:
                    await self._finish_nft_airdrop(airdrop, view=None)
                except Exception as e2:
                    logger.error(f"Failed to headlessly resolve orphaned NFT raffle: {e2}")

    async def _irreversible_block(self):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
            for rpc in WAX_TOKEN_RPC:
                try:
                    async with session.get(rpc + "/v1/chain/get_info", ssl=ssl_context) as response:
                        response.raise_for_status()
                        info = await response.json()
                        if info.get("chain_id") == "1064487b3cd1a897ce03ae5b6a865651747e2e152090f99c1d19d44e01aea5a4":
                            return int(info["last_irreversible_block_num"])
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
                    continue
        raise NFTActionError("WAX confirmation is temporarily unavailable. Your deposit will be checked again.")

    async def _get_nft_transfers(self, account):
        return await self.novopangea.api("/transfers", {"recipient": account, "limit": 100,
                                                       "order": "desc", "sort": "created"})

    def _sync_get_user_nfts(self, user_id: str):
        rows = list(self.user_nfts.find(inventory_query(user_id)).sort("deposited_at", -1))
        return market.pinned(self.bot.db, user_id, rows) if hasattr(self, "bot") else rows

    async def _scan_deposits(self, **kwargs):
        blocked = await _load_blocked_collections(self.bot.db, strict=True)
        self._blocked_collections = blocked
        credited = await self.deposits.scan(blocked, **kwargs)
        for nft in credited:
            uid = nft["user_id"]
            await self._notify_user(int(uid), nft["name"], nft["asset_id"], "Deposit")
            await self._log_nft_deposit(nft, uid)
        for uid in {nft["user_id"] for nft in credited}:
            try:
                await self._sync_user_nft_roles(uid)
            except Exception:
                logger.exception("Could not update roles after NFT deposit")
        return credited

    async def refresh_deposits(self):
        # Show stored inventory even when an indexer is unavailable or catching up.
        if self.deposits.lock.locked():
            return False
        try:
            await asyncio.wait_for(self._scan_deposits(), timeout=12)
            return True
        except (NFTActionError, asyncio.TimeoutError):
            return False

    def _sync_get_nft_by_asset(self, asset_id: str, user_id: str):
        if self.user_nfts is not None:
            nft = self.user_nfts.find_one({"asset_id": asset_id, "user_id": user_id})
            if nft:
                return nft
            return self.user_nfts.find_one({"asset_id": asset_id, "owner": user_id})
        return None

    async def _transfer_nft_atomic(self, asset_id: str, from_account: str, to_account: str, memo: str = "") -> dict:
        if not WAX_PRIVATE_KEY:
            return {"success": False, "error": "No private key configured"}

        if not PNYTELOPE_AVAILABLE:
            return {"success": False, "error": "pyntelope not installed"}

        return await asyncio.to_thread(self._send_nft_atomic, asset_id, from_account, to_account, memo)

    def _send_nft_atomic(self, asset_id: str, from_account: str, to_account: str, memo: str) -> dict:
        try:
            import pyntelope

            net = pyntelope.WaxMainnet()

            data = [
                pyntelope.Data(name="from", value=pyntelope.types.Name(from_account)),
                pyntelope.Data(name="to", value=pyntelope.types.Name(to_account)),
                pyntelope.Data(
                    name="asset_ids",
                    value=pyntelope.types.Array(
                        type_=pyntelope.types.Uint64,
                        values=[pyntelope.types.Uint64(int(asset_id))]
                    )
                ),
                pyntelope.Data(name="memo", value=pyntelope.types.String(memo))
            ]

            auth = pyntelope.Authorization(
                actor=from_account,
                permission="active"
            )

            action = pyntelope.Action(
                account="atomicassets",
                name="transfer",
                data=data,
                authorization=[auth]
            )

            raw_tx = pyntelope.Transaction(actions=[action])
            linked_tx = raw_tx.link(net=net)
            signed_tx = linked_tx.sign(key=WAX_PRIVATE_KEY)

            result = signed_tx.send()

            logger.info(f"NFT transfer result: {result}")

            if result and 'transaction_id' in result:
                return {
                    "success": True,
                    "transaction_id": result['transaction_id'],
                    "result": result
                }
            else:
                return {"success": False, "error": "Transfer failed", "details": str(result)}

        except Exception as e:
            logger.error(f"Error in NFT transfer: {e}")
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}

    async def _notify_user(self, user_id: int, nft_name: str, asset_id: str, action: str):
        try:
            user = await self.bot.fetch_user(user_id)
            embed = discord.Embed(
                title=f"🎨 NFT {action}!",
                description=f"**{nft_name}** (ID: {asset_id})",
                color=SUCCESS_COLOR
            )
            embed.add_field(name="Action", value=action, inline=True)
            embed.add_field(name="Asset ID", value=f"```{asset_id}```", inline=False)
            embed.set_footer(text="DTEMPEST NFT")
            await user.send(embed=embed)
            logger.info(f"Notified user {user_id} about NFT {action}: {nft_name}")
        except Exception as e:
            logger.error(f"Failed to notify user {user_id}: {e}")

    async def _log_nft_deposit(self, nft_data: dict, user_id: str):
        """Posts every NFT deposit to the same log channel the token
        deposit system already uses (TIPRAIN_LOG_CHANNEL_ID) — one shared
        activity feed instead of a second channel to configure."""
        log_channel_id = int(os.getenv("TIPRAIN_LOG_CHANNEL_ID", "0"))
        log_channel = self.bot.get_channel(log_channel_id) if log_channel_id else None
        if not log_channel:
            return
        try:
            collection_display = nft_data.get("collection_display") or nft_data.get("collection", "Unknown")
            embed = discord.Embed(
                title="🎨 NFT Deposit",
                description=f"<@{user_id}> deposited **{nft_data.get('name', 'Unnamed NFT')}**",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="Collection", value=collection_display, inline=True)
            embed.add_field(name="Asset ID", value=f"`{nft_data.get('asset_id')}`", inline=True)
            image = _nft_image(nft_data)
            if image:
                embed.set_thumbnail(url=image)
            embed.set_footer(text="DTEMPEST NFT Log")
            await log_channel.send(embed=embed)
        except Exception as e:
            logger.warning(f"NFT deposit log error: {e}")

    async def _log_nft_sale(self, nft_data: dict, buyer_id: str, seller_id: str, price: float, token: str):
        """Same shared activity-feed channel as deposits — marketplace
        sales are just as worth a permanent, visible record."""
        log_channel_id = int(os.getenv("TIPRAIN_LOG_CHANNEL_ID", "0"))
        log_channel = self.bot.get_channel(log_channel_id) if log_channel_id else None
        if not log_channel:
            return
        try:
            collection_display = nft_data.get("collection_display") or nft_data.get("collection", "Unknown")
            embed = discord.Embed(
                title="🛒 NFT Sold",
                description=f"<@{seller_id}> sold **{nft_data.get('name', 'Unnamed NFT')}** to <@{buyer_id}>",
                color=discord.Color.gold(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="Collection", value=collection_display, inline=True)
            embed.add_field(name="Price", value=f"{price} {token}", inline=True)
            embed.add_field(name="Asset ID", value=f"`{nft_data.get('asset_id')}`", inline=True)
            image = _nft_image(nft_data)
            if image:
                embed.set_thumbnail(url=image)
            embed.set_footer(text="DTEMPEST NFT Market")
            await log_channel.send(embed=embed)
        except Exception as e:
            logger.warning(f"NFT sale log error: {e}")

    async def _notify_sale(self, seller_id: str, buyer_id: str, nft_data: dict, price: float, token: str):
        nft_name = nft_data.get("name", "Unnamed NFT")
        asset_id = nft_data.get("asset_id", "")
        try:
            seller = await self.bot.fetch_user(int(seller_id))
            embed = discord.Embed(
                title="💰 Your NFT Sold!",
                description=f"**{nft_name}** (ID: {asset_id}) sold for **{price} {token}**, credited to your balance.",
                color=SUCCESS_COLOR
            )
            embed.set_footer(text="DTEMPEST NFT Market")
            await seller.send(embed=embed)
        except Exception as e:
            logger.debug(f"Could not DM seller {seller_id}: {e}")
        try:
            buyer = await self.bot.fetch_user(int(buyer_id))
            embed = discord.Embed(
                title="🎉 Purchase Complete!",
                description=f"You bought **{nft_name}** (ID: {asset_id}) for **{price} {token}**. It's in `/nft balance` now.",
                color=SUCCESS_COLOR
            )
            embed.set_footer(text="DTEMPEST NFT Market")
            await buyer.send(embed=embed)
        except Exception as e:
            logger.debug(f"Could not DM buyer {buyer_id}: {e}")

    async def _reconcile_nft_withdrawals(self):
        pending = await asyncio.to_thread(lambda: list(self.user_nfts.find(
            {"status": "withdraw_pending", "withdrawal_id": {"$exists": True}}
        )))
        by_recipient = {}
        for nft in pending:
            by_recipient.setdefault(nft["withdraw_to"], []).append(nft)
        for recipient, assets in by_recipient.items():
            transfers = await self._get_nft_transfers(recipient)
            by_memo = {tx.get("memo"): tx for tx in transfers
                       if (tx.get("sender_name") or tx.get("sender")) == WAX_ACCOUNT
                       and (tx.get("recipient_name") or tx.get("recipient")) == recipient}
            for nft in assets:
                withdrawal_id = nft["withdrawal_id"]
                tx = by_memo.get(f"DCORE NFT withdrawal {withdrawal_id}")
                if not tx or not any(str(asset.get("asset_id")) == str(nft["asset_id"])
                                     for asset in tx.get("assets", [])):
                    continue
                result = await asyncio.to_thread(self.user_nfts.update_one,
                    {"_id": nft["_id"], "status": "withdraw_pending", "withdrawal_id": withdrawal_id},
                    {"$set": {"status": "withdrawn",
                              "withdrawn_at": datetime.fromtimestamp(int(tx["created_at_time"]) / 1000, timezone.utc).isoformat(),
                              "transaction_id": tx.get("txid") or tx.get("transaction_id")},
                     "$push": {"nft_history": self._nft_event("withdrawal", nft["user_id"], None)}},
                )
                if result.modified_count:
                    await self._sync_user_nft_roles(nft["user_id"])

    @tasks.loop(seconds=60)
    async def check_nft_deposits(self):
        try:
            await self._scan_deposits(background=True)
        except Exception:
            logger.exception("NFT deposit scan will retry automatically")

        try:
            if self.user_nfts is not None:
                purchases = await asyncio.to_thread(lambda: list(self.user_nfts.find(
                    {"status": "market_sold_pending", "purchase.id": {"$exists": True}}
                )))
                for nft in purchases:
                    try:
                        await self._complete_nft_purchase(nft)
                    except Exception:
                        logger.exception("Could not resume NFT purchase %s", nft["purchase"]["id"])

            if self.user_nfts is not None:
                try:
                    await self._reconcile_nft_withdrawals()
                except Exception:
                    logger.exception("Could not reconcile NFT withdrawals")

            try:
                await self._process_nft_events()
            except Exception:
                logger.exception("Could not process NFT events")

        except Exception:
            logger.exception("Could not resume all NFT operations")

    @check_nft_deposits.before_loop
    async def before_deposit_scan(self):
        await self.bot.wait_until_ready()

    # -------------------------------------------------
    # /nft <subcommand> — grouped under one short root
    # command instead of separate /nft_deposit,
    # /nft_withdraw, etc. so it's easy to remember and
    # Discord's autocomplete shows all of them together.
    # -------------------------------------------------
    @commands.hybrid_group(name="nft", description="Manage your WAX NFTs.")
    async def nft_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🎨 NFT Commands",
                description=(
                    "/nft profile · /nft offer trade · /nft store wish · /nft launch calendar\n"
                    "`/nft deposit` - Get your permanent WAX NFT memo\n"
                    "`/nft balance` - View your NFTs\n"
                    "`/nft withdraw` - Send an NFT out\n"
                    "`/nft claim` - Recheck a deposit by asset ID\n"
                    "`/nft info` - Look up an NFT\n"
                    "`/nft pending` - Check your pending deposits\n"
                    "`/nft collections` - Any collection welcome (see blocked list)\n"
                    "`/nft sell` - List one of your NFTs for sale\n"
                    "`/nft unlist` - Cancel your listing\n"
                    "`/nft market` - Browse NFTs for sale\n"
                    "`/nft buy` - Buy a listed NFT\n"
                    "`/nft airdrop` · `/nft raffle` · `/nft gift`\n"
                    "`/nft store browse` · `/nft offer list` · `/nft bundle browse`\n"
                    "`/nft follow` · `/nft history`\n"
                    "`/nft launch list` · `/nft passport show` · `/nft album sets`"
                ),
                color=EMBED_COLOR
            )
            embed.set_footer(text="DTEMPEST NFT")
            await ctx.send(embed=embed)

    @nft_group.command(name="deposit", description="Get your permanent WAX NFT deposit memo")
    async def nft_deposit(self, ctx: commands.Context):
        await ctx.defer(ephemeral=True)
        try:
            memo = await asyncio.to_thread(self.deposits.memos.get, str(ctx.author.id))
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        embed = discord.Embed(title="DCORE · NFT deposit", color=EMBED_COLOR,
            description="Send one or more **WAX AtomicAssets NFTs** from any wallet. "
                        "Reuse this exact memo every time. It never expires.")
        embed.add_field(name="WAX account", value=f"`{WAX_ACCOUNT}`", inline=False)
        embed.add_field(name="Your permanent NFT memo", value=f"```{memo}```", inline=False)
        embed.add_field(name="After sending", inline=False,
            value="Check `/nft balance` after confirmation. If a piece is missing, use `/nft claim` "
                  "with its asset ID. Do not send it again.")
        embed.set_footer(text="NFTs only · Use /deposit for tokens · /nft collections for restrictions")
        if ctx.interaction is None and ctx.guild is not None:
            try:
                await ctx.author.send(embed=embed)
                return await ctx.send("I sent your NFT deposit instructions by DM.")
            except discord.Forbidden:
                return await ctx.send("Use `/nft deposit` to see your memo privately.")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="claim", description="Recheck a WAX NFT deposit against your memo and asset ID")
    async def nft_claim(self, ctx: commands.Context, asset_id: str):
        await ctx.defer(ephemeral=True)
        user_id = str(ctx.author.id)
        asset_id = asset_id.strip()
        try:
            await self._scan_deposits(asset_id=asset_id, requested_by=user_id)
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        row = await asyncio.to_thread(self.user_nfts.find_one, {**inventory_query(user_id), "asset_id": asset_id})
        if row:
            return await ctx.send(f"`{asset_id}` is in your `/nft balance` ({row['status']}).", ephemeral=True)
        await ctx.send("No confirmed deposit matched your account. Check the asset ID and memo. "
                       f"If it was already sent, do not resend it. [Contact support]({SUPPORT_URL}) with the transaction ID.",
                       ephemeral=True)

    async def _available_nft_choices(self, interaction: discord.Interaction, current: str):
        if self.user_nfts is None:
            return []
        query = {"user_id": str(interaction.user.id), "status": "deposited"}
        if current.strip():
            pattern = {"$regex": re.escape(current.strip()), "$options": "i"}
            query["$or"] = [{"asset_id": pattern}, {"name": pattern}]
        assets = await asyncio.to_thread(
            lambda: list(self.user_nfts.find(query, {"asset_id": 1, "name": 1}).limit(25))
        )
        return [
            discord.app_commands.Choice(
                name=f"{(asset.get('name') or 'Unnamed NFT')[:75]} · {asset['asset_id']}",
                value=str(asset["asset_id"]),
            )
            for asset in assets if asset.get("asset_id")
        ]

    @nft_group.command(name="withdraw", description="Send an NFT to an external WAX wallet")
    @discord.app_commands.autocomplete(asset_id=_available_nft_choices)
    async def nft_withdraw(self, ctx: commands.Context, asset_id: str, wax_address: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        nft = await loop.run_in_executor(None, self._sync_get_nft_by_asset, asset_id, user_id)

        if nft is None:
            embed = discord.Embed(title="❌ Not Found", description=f"You don't own: {asset_id}", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        nft_user_id = nft.get("user_id", "")

        if not nft_user_id and nft.get("owner", "") == user_id:
            await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
                {"asset_id": asset_id},
                {"$set": {"user_id": user_id, "owner": WAX_ACCOUNT}}
            ))
            nft_user_id = user_id
            nft["user_id"] = user_id
            nft["owner"] = WAX_ACCOUNT
            logger.info(f"Fixed NFT record: {asset_id} - owner set to {WAX_ACCOUNT}, user_id set to {user_id}")

        if nft_user_id != user_id:
            embed = discord.Embed(
                title="❌ Cannot Withdraw",
                description=f"Not registered to you — it belongs to: {nft_user_id}",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if nft.get("status") == "airdrop_locked":
            embed = discord.Embed(
                title="❌ Locked in a Raffle",
                description="This NFT is currently up for grabs in an active raffle — you can't withdraw it until that ends (or if nobody joins).",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if nft.get("status") == "market_locked":
            embed = discord.Embed(
                title="❌ Listed for Sale",
                description="This NFT is currently listed on the marketplace — use `/nft unlist` before withdrawing it.",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if nft.get("status") == "auction_locked":
            await ctx.send("This NFT is reserved for an auction. Check the auction status before withdrawing.", ephemeral=True)
            return

        wax_address = wax_address.strip().lower()
        if not re.fullmatch(r"[a-z1-5.]{1,12}", wax_address) or wax_address == WAX_ACCOUNT:
            await ctx.send("❌ Enter a valid external WAX account.", ephemeral=True)
            return
        if not WAX_PRIVATE_KEY or not PNYTELOPE_AVAILABLE:
            await ctx.send("❌ Automatic NFT withdrawals are currently unavailable.", ephemeral=True)
            return

        withdrawal_id = uuid4().hex
        withdrawal_lock = {"_id": nft["_id"], "withdrawal_id": withdrawal_id,
                           "status": "withdraw_pending"}
        reserved = await asyncio.to_thread(
            self.user_nfts.update_one,
            {"_id": nft["_id"], "user_id": user_id, "status": {"$in": ["deposited", "claimed"]}},
            {"$set": {"status": "withdraw_pending", "withdrawal_id": withdrawal_id,
                      "withdraw_to": wax_address,
                      "withdraw_requested_at": datetime.now(timezone.utc).isoformat()}},
        )
        if not reserved.modified_count:
            await ctx.send("❌ This NFT is unavailable or already has a pending withdrawal.", ephemeral=True)
            return

        transfer_result = await self._transfer_nft_atomic(
            asset_id=asset_id,
            from_account=WAX_ACCOUNT,
            to_account=wax_address,
            memo=f"DCORE NFT withdrawal {withdrawal_id}"
        )

        if transfer_result.get("success"):
            transaction_id = transfer_result.get("transaction_id", "N/A")

            await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
                withdrawal_lock,
                {"$set": {
                    "status": "withdrawn",
                    "withdraw_to": wax_address,
                    "withdrawn_at": datetime.now(timezone.utc).isoformat(),
                    "transaction_id": transaction_id
                }, "$push": {"nft_history": self._nft_event("withdrawal", user_id, None)}}
            ))
            await self._sync_user_nft_roles(user_id)

            explorer_url = f"https://waxblock.io/transaction/{transaction_id}"

            embed = discord.Embed(
                title="✅ Sent!",
                description="Your NFT is on its way.",
                color=SUCCESS_COLOR
            )
            embed.add_field(name="Asset ID", value=f"```{asset_id}```", inline=True)
            embed.add_field(name="To", value=f"```{wax_address}```", inline=True)
            embed.add_field(name="Transaction", value=f"[{transaction_id[:16]}...]({explorer_url})", inline=False)
            embed.set_footer(text="DTEMPEST NFT")
            await ctx.send(embed=embed, ephemeral=True)
            logger.info(f"NFT withdrawn: {asset_id} -> {wax_address} (user: {user_id})")
        else:
            embed = discord.Embed(
                title="📤 Queued",
                description="WAX did not confirm the transfer. The NFT stays locked while the bot checks transfer history.",
                color=WARNING_COLOR
            )
            embed.add_field(name="Asset ID", value=f"```{asset_id}```", inline=True)
            embed.add_field(name="Name", value=nft.get('name', 'Unknown'), inline=True)
            embed.add_field(name="To", value=f"```{wax_address}```", inline=False)
            embed.set_footer(text="DTEMPEST NFT")
            await ctx.send(embed=embed, ephemeral=True)
            logger.info(f"Withdrawal queued (manual): User {user_id} -> {wax_address}, asset: {asset_id}")

    # ------------------------------------------------------------------
    # Marketplace — off-chain P2P listings. The NFT never leaves the bot's
    # custody (same vault every deposit already sits in), so a sale is just
    # two off-chain ledger updates: token balance moves buyer -> seller,
    # and the NFT doc's user_id moves seller -> buyer. No on-chain transfer,
    # no gas, instant settlement — same reasoning as tips/swaps already
    # being purely off-chain between two bot users.
    # ------------------------------------------------------------------
    @nft_group.command(name="sell", description="List one of your NFTs for sale on the marketplace")
    @discord.app_commands.describe(
        asset_id="The NFT to sell (see /nft balance)",
        price="Asking price",
        token="Token symbol you want to be paid in"
    )
    @discord.app_commands.autocomplete(asset_id=_available_nft_choices)
    async def nft_sell(self, ctx: commands.Context, asset_id: str, price: float, token: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        if not math.isfinite(price) or price <= 0:
            await ctx.send("❌ Price must be positive.", ephemeral=True)
            return

        token = token.upper()
        token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
        if not token_info:
            await ctx.send(f"❌ Token **{token}** not found. Use `/supported` to see available tokens.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()

        # Atomic lock: only succeeds if the caller currently owns it free and
        # clear — same guard /nft airdrop uses, prevents listing something
        # already listed, in a raffle, pending, or blocked.
        nft = await loop.run_in_executor(
            None,
            lambda: self.user_nfts.find_one_and_update(
                {"asset_id": asset_id, "user_id": user_id, "status": "deposited"},
                {"$set": {
                    "status": "market_locked",
                    "list_price": price,
                    "list_token": token,
                    "listed_at": datetime.now(timezone.utc).isoformat(),
                    "listing_id": uuid4().hex,
                    "store_guild": str(ctx.guild.id) if ctx.guild else None,
                }, "$unset": {"listing_expires": ""}},
                return_document=True
            )
        )

        if not nft:
            embed = discord.Embed(
                title="❌ Can't List That",
                description=f"You don't own an available NFT with ID `{asset_id}` (check `/nft balance` — it must not already be listed, in a raffle, pending, or blocked).",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title="🛒 Listed for Sale!",
            description=f"**{nft.get('name', 'Unnamed NFT')}** is now on the marketplace.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Price", value=f"{price} {token}", inline=True)
        embed.add_field(name="Asset ID", value=f"`{asset_id}`", inline=True)
        image = _nft_image(nft)
        if image:
            embed.set_thumbnail(url=image)
        embed.set_footer(text="Anyone can buy it with /nft buy • Cancel anytime with /nft unlist")
        await ctx.send(embed=embed)
        logger.info(f"NFT listed: {asset_id} by {user_id} for {price} {token}")

    @nft_group.command(name="unlist", description="Cancel your NFT marketplace listing")
    @discord.app_commands.describe(asset_id="The NFT to unlist")
    async def nft_unlist(self, ctx: commands.Context, asset_id: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        nft = await loop.run_in_executor(
            None,
            lambda: self.user_nfts.find_one_and_update(
                {"asset_id": asset_id, "user_id": user_id, "status": "market_locked"},
                {"$set": {"status": "deposited"}, "$unset": REMOVE_LISTING},
                return_document=True
            )
        )

        if not nft:
            embed = discord.Embed(
                title="❌ Not Listed",
                description=f"You don't have an active listing with ID `{asset_id}`.",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title="✅ Unlisted",
            description=f"**{nft.get('name', 'Unnamed NFT')}** is back in your collection, off the marketplace.",
            color=SUCCESS_COLOR
        )
        await ctx.send(embed=embed, ephemeral=True)
        logger.info(f"NFT unlisted: {asset_id} by {user_id}")

    @nft_group.command(name="market", description="Browse NFTs currently for sale")
    @discord.app_commands.describe(collection="Filter by collection name (optional)")
    async def nft_market(self, ctx: commands.Context, collection: str = None,
                         token: str = None, min_price: float = None, max_price: float = None,
                         rarity: str = None, max_age_days: int = None, template: str = None):
        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        query = {"status": "market_locked", **active_deadline()}
        if collection:
            query["collection"] = collection.lower()

        if token:
            query["list_token"] = token.strip().upper()
        prices = {"$gte": min_price, "$lte": max_price}
        prices = {key: value for key, value in prices.items() if value is not None}
        if (any(not math.isfinite(value) or value < 0 for value in prices.values())
                or (min_price is not None and max_price is not None and min_price > max_price)):
            await ctx.send("❌ Enter a valid price range.", ephemeral=True)
            return
        if prices:
            query["list_price"] = prices

        try:
            market.filters(query, rarity, max_age_days)
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        if template:
            query["template_id"] = template.strip()
        async with _loading_gallery(ctx, "Loading NFT market…", "Checking listings and prices.") as message:
            count = await asyncio.to_thread(self.user_nfts.count_documents, query)
            if not count:
                await message.edit(content="📭 No listings match these filters.")
                return
            view = NFTMarketPaginationView(self.user_nfts, query, count, GALLERY_PAGE_SIZE, gallery=self.gallery)
            await _show_gallery(message, view, await view.market_page(0))

    async def _complete_nft_purchase(self, nft):
        purchase = nft["purchase"]
        purchase_id = purchase["id"]
        token = purchase["token"]
        price = purchase["price"]
        lock = {"_id": nft["_id"], "status": "market_sold_pending", "purchase.id": purchase_id}
        debit_marker = f"_nft_purchase_debits.{purchase_id}"
        credit_marker = f"_nft_purchase_credits.{purchase_id}"
        balance = {"$ifNull": [f"${token}", 0]}
        can_pay = {"$gte": [balance, price]}

        # Persist the debit decision with the balance change so overlapping retries agree.
        buyer = await asyncio.to_thread(
            self.wallets.find_one_and_update,
            {"_id": purchase["wallet_id"], debit_marker: {"$exists": False}},
            [{"$set": {token: {"$cond": [can_pay, {"$subtract": [balance, price]}, balance]},
                       debit_marker: can_pay}}],
            projection={debit_marker: 1}, return_document=True,
        )
        if buyer is None:
            buyer = await asyncio.to_thread(
                self.wallets.find_one, {"_id": purchase["wallet_id"]}, {debit_marker: 1}
            )
        if not buyer or purchase_id not in buyer.get("_nft_purchase_debits", {}):
            raise RuntimeError("Buyer wallet or debit record is missing")
        if not buyer["_nft_purchase_debits"][purchase_id]:
            await asyncio.to_thread(self.user_nfts.update_one, lock,
                                    {"$set": {"status": "market_locked"}, "$unset": {"purchase": ""}})
            return None

        await asyncio.to_thread(self.wallets.update_one,
                                {"user_id": purchase["seller"]},
                                [{"$set": {
                                    token: {"$cond": [{"$eq": [f"${credit_marker}", True]}, balance,
                                                     {"$add": [balance, price]}]},
                                    credit_marker: True,
                                }}], upsert=True)
        tx_hash = await create_onchain_tx(
            asyncio.get_running_loop(), self.bot.transactions_collection,
            tx_type="nft_sale", from_addr=purchase["buyer"], to_addr=purchase["seller"],
            token_symbol=token, amount=price, precision=purchase["precision"],
            description=f"NFT purchase: {nft.get('name', 'Unnamed NFT')} ({nft['asset_id']})",
            guild_id=purchase["guild_id"], channel_id=purchase["channel_id"],
            operation_id=purchase_id, extra={"asset_ids": [nft["asset_id"]]},
        )
        result = await asyncio.to_thread(self.user_nfts.update_one, lock, {
            "$set": {"user_id": purchase["buyer"], "status": "deposited",
                     "last_sale_price": price, "last_sale_token": token,
                     "sold_at": datetime.now(timezone.utc).isoformat(), "sold_to": purchase["buyer"]},
            "$unset": {**REMOVE_LISTING, "purchase": ""},
            "$push": {"nft_history": self._nft_event("sale", purchase["seller"], purchase["buyer"])},
        })
        if result.modified_count:
            await self._sync_user_nft_roles(purchase["buyer"])
            await self._sync_user_nft_roles(purchase["seller"])
        return tx_hash

    @nft_group.command(name="buy", description="Buy an NFT that's listed on the marketplace")
    @discord.app_commands.describe(asset_id="The NFT to buy (see /nft market)")
    async def nft_buy(self, ctx: commands.Context, asset_id: str):
        await self._buy_nft(ctx, asset_id)

    async def _buy_nft(self, ctx, asset_id, snapshot=None):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        nft = await loop.run_in_executor(None, lambda: self.user_nfts.find_one(
            {"asset_id": asset_id, "status": "market_locked", **active_deadline()}))

        if snapshot and (not nft or any(nft.get(field) != snapshot.get(field) for field in
                                      ("_id", "listing_id", "listed_at", "user_id", "list_price", "list_token"))):
            await ctx.send("This listing changed. Refresh the store before buying.", ephemeral=True)
            return
        if not nft:
            embed = discord.Embed(
                title="❌ Not Listed",
                description=f"No active listing with ID `{asset_id}` — check `/nft market`.",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        seller_id = nft.get("user_id")
        if seller_id == user_id:
            await ctx.send("❌ That's your own listing — use `/nft unlist` instead.", ephemeral=True)
            return

        price = nft.get("list_price")
        token = nft.get("list_token")
        if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            await ctx.send("❌ This listing has an invalid price. Ask the seller to list it again.", ephemeral=True)
            return
        token_info = next((t for t in self.bot.tokens if t['symbol'].upper() == token), None)
        if not token_info:
            await ctx.send(f"❌ **{token}** is no longer a supported token — this listing can't be completed. Ask the seller to `/nft unlist`.", ephemeral=True)
            return

        usd_str = ""
        try:
            p = await get_token_price(token_info)
            if p and p > 0:
                usd_str = f" (≈${price * p:.4f})"
        except Exception:
            pass

        confirm_embed = discord.Embed(
            title="🛒 Confirm Purchase",
            description=f"Buy **{nft.get('name', 'Unnamed NFT')}** from <@{seller_id}>?",
            color=EMBED_COLOR
        )
        confirm_embed.add_field(name="Price", value=f"**{price} {token}**{usd_str}", inline=True)
        confirm_embed.add_field(name="Asset ID", value=f"`{asset_id}`", inline=True)
        image = _nft_image(nft)
        if image:
            confirm_embed.set_thumbnail(url=image)
        confirm_embed.set_footer(text="This confirmation expires in 30 seconds.")

        view = NFTBuyConfirmView(ctx.author)
        msg = await ctx.send(embed=confirm_embed, view=view, ephemeral=True)
        await view.wait()

        if view.value is not True:
            content = "❌ Purchase cancelled." if view.value is False else "⏱️ Confirmation timed out — nothing was charged."
            try:
                await msg.edit(content=content, embed=None, view=None)
            except Exception:
                pass
            return

        buyer = await asyncio.to_thread(self.wallets.find_one, {"user_id": user_id}, {"_id": 1})
        if not buyer:
            await msg.edit(content="❌ Create a wallet before buying an NFT.", embed=None, view=None)
            return

        purchase = {
            "id": uuid4().hex, "buyer": user_id, "wallet_id": buyer["_id"],
            "seller": seller_id, "price": price, "token": token,
            "precision": token_info.get("precision", 8),
            "guild_id": ctx.guild.id if ctx.guild else None, "channel_id": ctx.channel.id,
        }
        listing = {key: nft.get(key) for key in
                   ("_id", "user_id", "listed_at", "listing_id", "list_price", "list_token")}
        listing["status"] = "market_locked"
        listing.update(active_deadline())
        locked = await asyncio.to_thread(
            self.user_nfts.find_one_and_update, listing,
            {"$set": {"status": "market_sold_pending", "purchase": purchase}},
            return_document=True,
        )
        if not locked:
            await msg.edit(content="❌ The listing changed. Open a new confirmation. Nothing was charged.",
                           embed=None, view=None)
            return

        try:
            tx_hash = await self._complete_nft_purchase(locked)
        except Exception:
            logger.exception("NFT purchase %s will be retried", purchase["id"])
            await msg.edit(content="Purchase pending. The bot will resume it automatically.",
                           embed=None, view=None)
            return
        if not tx_hash:
            await msg.edit(content="❌ Insufficient balance. Nothing was charged.", embed=None, view=None)
            return

        result_embed = discord.Embed(
            title="✅ Purchase Complete!",
            description=f"**{locked.get('name', 'Unnamed NFT')}** is now yours.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        result_embed.add_field(name="Paid", value=f"{price} {token}", inline=True)
        result_embed.add_field(name="Seller", value=f"<@{seller_id}>", inline=True)
        result_embed.add_field(name="Asset ID", value=f"`{asset_id}`", inline=False)
        image = _nft_image(locked)
        if image:
            result_embed.set_thumbnail(url=image)
        result_embed.set_footer(text=f"TX: {tx_hash[:12]}… • DTEMPEST NFT Market")
        try:
            await msg.edit(content=None, embed=result_embed, view=None)
        except Exception:
            pass

        await self._notify_sale(seller_id, user_id, locked, price, token)
        await self._log_nft_sale(locked, user_id, seller_id, price, token)

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "nft_sale", {
                "buyer_id": user_id,
                "seller_id": seller_id,
                "asset_id": asset_id,
                "price": price,
                "token": token,
                "tx_id": tx_hash,
            })
        except Exception:
            pass

        logger.info(f"NFT sold: {asset_id} {seller_id} -> {user_id} for {price} {token}")

    @nft_group.command(name="airdrop", description="Raffle off one of your NFTs")
    @discord.app_commands.describe(asset_id="The NFT to raffle (see /nft balance)", duration="Duration (e.g., 30s, 5m, 2h)")
    async def nft_airdrop(self, ctx: commands.Context, asset_id: str, duration: str, public_profile: bool = False):
        if public_profile and not self._can_share_raffle(ctx):
            await ctx.send("Post in a public text channel to show this raffle on your creator page.", ephemeral=True)
            return
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        try:
            duration_seconds = parse_airdrop_duration(duration)
        except ValueError as e:
            await ctx.send(f"❌ {e}", ephemeral=True)
            return
        if duration_seconds < 15:
            await ctx.send("❌ Minimum raffle duration is 15 seconds.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()

        # Atomic lock: only succeeds if the caller currently owns it free and
        # clear (status "deposited") — prevents two /nft airdrop calls on the
        # same asset racing each other, and blocks it from being withdrawn
        # or claimed elsewhere while the raffle is live.
        nft = await loop.run_in_executor(
            None,
            lambda: self.user_nfts.find_one_and_update(
                {"asset_id": asset_id, "user_id": user_id, "status": "deposited"},
                {"$set": {"status": "airdrop_locked"}},
                return_document=True
            )
        )

        if not nft:
            embed = discord.Embed(
                title="❌ Can't Raffle That",
                description=f"You don't own an available NFT with ID `{asset_id}` (check `/nft balance` — it must not already be in another raffle, pending, or blocked).",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        nft_name = nft.get("name", "Unnamed NFT")
        collection_display = nft.get("collection_display") or nft.get("collection", "Unknown")
        image = _nft_image(nft)

        end_time = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)

        embed = discord.Embed(
            title="🎉 An NFT raffle appears!",
            description=(
                f"<@{user_id}> is giving away **{nft_name}**!\n\n"
                f"📁 Collection: **{collection_display}**\n"
                f"🏷️ Asset: `{asset_id}`\n\n"
                f"Click below to enter — one lucky winner takes it all."
            ),
            color=0xFFD700,
            timestamp=end_time
        )
        embed.add_field(name="🎟️ Entries", value="0", inline=True)
        embed.add_field(name="⏰ Ends", value=f"<t:{int(end_time.timestamp())}:R>", inline=True)
        if image:
            embed.set_image(url=image)
        embed.set_footer(text="DTEMPEST NFT Raffle")

        message = await ctx.send(embed=embed)

        view = NFTAirdropView(self, user_id, asset_id)
        view.message = message
        await message.edit(view=view)

        airdrop_data = {
            "message_id": str(message.id),
            "channel_id": str(ctx.channel.id),
            "asset_id": asset_id,
            "host_id": user_id,
            "public_profile": public_profile,
            "guild_id": str(ctx.guild.id) if ctx.guild else None,
            "prize_names": [nft_name],
            "duration": duration_seconds,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "participants": [],
        }
        await loop.run_in_executor(None, lambda: self.bot.db['nft_airdrops'].insert_one(airdrop_data))

        self.bot.loop.create_task(self._run_nft_airdrop(airdrop_data, view))
        logger.info(f"NFT raffle started by {user_id}: {asset_id} for {duration}")

    async def _run_nft_airdrop(self, airdrop: dict, view: "NFTAirdropView"):
        start_time = datetime.fromisoformat(airdrop['start_time'])
        duration = airdrop['duration']

        while True:
            remaining = duration - (datetime.now(timezone.utc) - start_time).total_seconds()
            if remaining <= 0:
                break
            # A little drama near the end instead of just vanishing — the
            # embed flips to "drawing winner" right as time runs out.
            await asyncio.sleep(min(30, max(1, remaining)))

        await self._finish_nft_airdrop(airdrop, view)

    async def _finish_nft_airdrop(self, airdrop: dict, view: "NFTAirdropView" = None):
        loop = asyncio.get_event_loop()
        message_id = airdrop['message_id']
        asset_id = airdrop['asset_id']
        host_id = airdrop['host_id']

        doc = await loop.run_in_executor(
            None, lambda: self.bot.db['nft_airdrops'].find_one({"message_id": message_id})
        )
        participants = doc.get('participants', []) if doc else []

        nft = await loop.run_in_executor(None, lambda: self.user_nfts.find_one({"asset_id": asset_id}))
        nft_name = (nft or {}).get("name", "the NFT")
        collection_display = (nft or {}).get("collection_display") or (nft or {}).get("collection", "Unknown")
        image = _nft_image(nft or {})

        if not participants:
            # Nobody entered — unlock it back to the host, nothing to undo
            # on-chain since this is all custodial bookkeeping.
            await loop.run_in_executor(
                None, lambda: self.user_nfts.update_one({"asset_id": asset_id}, {"$set": {"status": "deposited"}})
            )
            if view and view.message:
                embed = discord.Embed(
                    title="😢 Raffle Ended — No Entries",
                    description=f"Nobody joined in time. **{nft_name}** stays with <@{host_id}>.",
                    color=discord.Color.orange()
                )
                if image:
                    embed.set_thumbnail(url=image)
                try:
                    await view.message.edit(embed=embed, view=None)
                except Exception:
                    pass
            await loop.run_in_executor(None, lambda: self.bot.db['nft_airdrops'].delete_one({"message_id": message_id}))
            logger.info(f"NFT raffle {message_id} ended with no entries, unlocked back to {host_id}")
            return

        winner_id = random.choice(participants)

        await loop.run_in_executor(
            None,
            lambda: self.user_nfts.update_one(
                {"asset_id": asset_id},
                {"$set": {
                    "user_id": winner_id,
                    "owner": WAX_ACCOUNT,
                    "status": "deposited",
                    "won_from_raffle": True,
                    "raffle_host": host_id,
                    "raffle_won_at": datetime.now(timezone.utc).isoformat(),
                }, "$push": {"nft_history": self._nft_event("raffle", host_id, winner_id)}}
            )
        )
        # Host may lose a collection-role if this was their last one from
        # it; winner may gain one — sync both, not just the winner.
        await self._sync_user_nft_roles(host_id)
        await self._sync_user_nft_roles(winner_id)

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "airdrop", {
                "user_id": host_id,
                "amount": 1,
                "symbol": nft_name,
                "participant_count": len(participants),
                "message_id": message_id,
            })
        except Exception as e:
            logger.warning(f"Webhook dispatch error (nft airdrop): {e}")

        if view and view.message:
            embed = discord.Embed(
                title="🏆 We have a winner!",
                description=(
                    f"🎉 <@{winner_id}> just won **{nft_name}** from <@{host_id}>'s raffle!\n\n"
                    f"📁 Collection: **{collection_display}**\n"
                    f"🎟️ {len(participants)} entered — congrats!\n\n"
                    f"Check it out with `/nft balance`."
                ),
                color=discord.Color.gold(),
                timestamp=datetime.now(timezone.utc)
            )
            if image:
                embed.set_image(url=image)
            embed.set_footer(text="DTEMPEST NFT Raffle")
            try:
                await view.message.edit(embed=embed, view=None)
                await view.message.reply(f"🎊 Congratulations <@{winner_id}>!")
            except Exception:
                pass

        try:
            await self._notify_user(int(winner_id), nft_name, asset_id, "Raffle Won")
        except Exception:
            pass

        await loop.run_in_executor(None, lambda: self.bot.db['nft_airdrops'].delete_one({"message_id": message_id}))
        logger.info(f"NFT raffle {message_id} finished: {asset_id} -> winner {winner_id} ({len(participants)} entries)")

    def _nft_event(self, kind, sender, recipient):
        return {"kind": kind, "from": sender, "to": recipient,
                "at": datetime.now(timezone.utc).isoformat()}

    async def _open_owned_nft(self, interaction, asset_id):
        await interaction.response.defer(ephemeral=True, thinking=True)
        nft = await asyncio.to_thread(self.user_nfts.find_one,
                                      {"asset_id": asset_id, "user_id": str(interaction.user.id)})
        if not nft:
            await interaction.followup.send("This NFT is no longer in your inventory.", ephemeral=True)
            return
        embed = discord.Embed(title=str(nft.get("name") or "NFT")[:256],
                              description=f"`{asset_id}` · **{nft.get('status', 'unknown')}**",
                              color=EMBED_COLOR)
        image = _nft_image(nft)
        if image:
            embed.set_image(url=image)
        view = discord.ui.View()
        uid = str(interaction.user.id)
        pins = await asyncio.to_thread(self.bot.db["nft_favorites"].find_one, {"_id": uid}) or {}
        pinned = asset_id in pins.get("pins", [])
        button = Button(label="Unpin favorite" if pinned else "Pin favorite", style=discord.ButtonStyle.primary)

        async def toggle(click):
            if str(click.user.id) != uid:
                return await click.response.send_message("Open your own inventory.", ephemeral=True)
            try:
                await asyncio.to_thread(market.pin, self.bot.db, uid, asset_id, not pinned)
            except NFTActionError as exc:
                return await click.response.send_message(str(exc), ephemeral=True)
            button.disabled = True
            await click.response.edit_message(content="Saved. Refresh /nft balance to see your six latest pins.", view=view)

        button.callback = toggle
        view.add_item(button)
        if nft.get("status") == "deposited":
            view.add_item(GiftRecipient(self, asset_id))
            embed.add_field(name="Actions", value=f"`/nft sell {asset_id}` · `/nft airdrop {asset_id}` · `/nft withdraw {asset_id}`")
        await interaction.followup.send(embed=embed, view=view if view.children else None, ephemeral=True)

    @nft_group.command(name="gift", description="Give one of your NFTs to another Discord member")
    @discord.app_commands.autocomplete(asset_id=_available_nft_choices)
    async def nft_gift(self, ctx, asset_id: str, recipient: discord.Member, message: str = "", surprise: bool = False):
        await self._gift_nft(ctx, asset_id, recipient, message, surprise)

    async def _gift_nft(self, ctx, asset_id, recipient, message="", surprise=False):
        if len(message) > 400:
            return await ctx.send("Use up to 400 characters.", ephemeral=True)
        sender, receiver = str(ctx.author.id), str(recipient.id)
        if sender == receiver or recipient.bot:
            await ctx.send("Choose another person to receive the NFT.", ephemeral=True)
            return
        query = {"asset_id": asset_id, "user_id": sender, "status": "deposited"}
        nft = await asyncio.to_thread(self.user_nfts.find_one, query)
        if not nft:
            await ctx.send("That NFT is unavailable.", ephemeral=True)
            return
        if not await confirm_nft_action(ctx, discord.Embed(
            title="Confirm NFT gift", description=f"Give **{nft.get('name', 'NFT')}** (`{asset_id}`) to {recipient.mention}?" + (f"\nGift card by DM · {discord.utils.escape_markdown(message)}" if surprise or message else "")
        )):
            return
        query["_id"] = nft["_id"]
        result = await asyncio.to_thread(self.user_nfts.update_one, query,
            {"$set": {"user_id": receiver}, "$push": {"nft_history": self._nft_event("gift", sender, receiver)}})
        if not result.modified_count:
            await ctx.send("That NFT is no longer available.", ephemeral=True)
            return
        notice = ""
        if surprise or message:
            delivered = await market.gift_card(recipient, ctx.author, nft, message)
            notice = " Surprise card delivered." if delivered else " Card DM unavailable. The NFT was transferred."
        await ctx.send(f"Gift sent to {recipient.mention}." + notice, ephemeral=True)
        await self._sync_user_nft_roles(sender)
        await self._sync_user_nft_roles(receiver)

    @nft_group.command(name="profile", description="View a collector showcase or opt in to sharing your collection stats")
    async def nft_profile(self, ctx, member: discord.User = None, public: bool = None):
        await market.profile(self, ctx, member, public)

    @nft_group.group(name="store", description="Browse and configure NFT stores")
    async def nft_store(self, ctx):
        if ctx.invoked_subcommand is None:
            await self._show_nft_store(ctx)

    @nft_store.command(name="wish", description="Manage private market alerts by asset ID or template ID")
    async def nft_wish(self, ctx, action: Literal["list", "add", "remove"] = "list",
                       kind: Literal["asset", "template"] = "asset", target: str = None):
        await market.wishlist(self, ctx, action, kind, target)

    @nft_store.command(name="browse", description="Browse the server store or a creator's catalog")
    async def nft_store_browse(self, ctx, creator: discord.User = None):
        await ctx.defer(ephemeral=True)
        await self._show_nft_store(ctx, creator)

    @nft_store.command(name="profile", description="Share, publish or hide your public DCORE creator page")
    async def nft_store_profile(self, ctx, public: bool = None):
        await ctx.defer(ephemeral=True)
        user_id = str(ctx.author.id)
        profiles = self.bot.db["nft_creator_profiles"]
        if public is not None:
            await asyncio.to_thread(profiles.update_one, {"_id": user_id}, {"$set": {
                "public": public, "name": ctx.author.display_name[:80],
                "avatar": str(ctx.author.display_avatar.with_size(128).url),
            }}, upsert=True)
        profile = await asyncio.to_thread(profiles.find_one, {"_id": user_id}, {"public": 1})
        if not profile or not profile.get("public"):
            await ctx.send("Your creator page is private. Use `/nft store profile public:True` to share your active listings and opted-in raffles.", ephemeral=True)
            return
        await ctx.send(f"Your public creator page: {DASHBOARD_URL.rstrip('/')}/creators/{user_id}", ephemeral=True)

    @staticmethod
    def _can_share_raffle(ctx):
        return bool(ctx.guild and isinstance(ctx.channel, discord.TextChannel)
                    and ctx.channel.permissions_for(ctx.guild.default_role).view_channel
                    and ctx.channel.permissions_for(ctx.guild.default_role).read_message_history)

    async def _store_payload(self, listings, store=None, page=0, pages=1):
        """Use the same artwork cache and layout for catalogs and purchase previews."""
        preview = store is None
        embed = discord.Embed(color=GALLERY_COLOR)
        if preview:
            nft = listings[0]
            embed.description = (f"**{listing_price(nft)}** · Seller <@{nft['user_id']}>"
                                 f" · Asset ID `{nft['asset_id']}`")
        else:
            embed.title = store["name"]
            embed.description = store.get("description") or None
            if not listings:
                embed.description = ((embed.description or "") + "\nNo NFTs listed yet.").strip()
                if store.get("banner"):
                    embed.set_image(url=store["banner"])
                return embed, None
            if store.get("banner"):
                embed.set_thumbnail(url=store["banner"])
            if store.get("collections"):
                embed.description = ((embed.description or "") + "\nFeatured · " + ", ".join(store["collections"])).strip()
            picks = [r["asset_id"] for r in listings if r["asset_id"] in store.get("products", [])]
            if picks:
                embed.add_field(name="Staff picks", value=" · ".join(picks), inline=False)
            if pages > 1:
                embed.set_footer(text=f"Page {page + 1}/{pages}")

        cards = [{"nft": row, "price": listing_price(row)} for row in listings]
        alt = []
        for card in cards:
            row = card["nft"]
            name = str(row.get("name") or "NFT")[:80]
            details = (f"{row.get('collection') or 'Unknown'} · Mint #{row.get('mint') or '—'}"
                       f" · {card['price']} · ID {row['asset_id']}")
            alt.append(f"{name} · {details}")
        try:
            data = await self.gallery.render(cards, page, pages)
            file = discord.File(data, filename="nft-store.jpg", description=" | ".join(alt)[:1024])
        except Exception:
            logger.exception("Could not render NFT store gallery")
            for text in alt:
                name, _, details = text.partition(" · ")
                embed.add_field(name=name or "NFT", value=details[:1024], inline=False)
            return embed, None
        embed.set_image(url="attachment://nft-store.jpg")
        return embed, file

    async def _send_store(self, ctx, embed, file, view):
        try:
            options = {"file": file} if file else {}
            await ctx.send(embed=embed, view=view if view.children else None, ephemeral=True, **options)
        finally:
            if file:
                file.close()

    async def _show_nft_store(self, ctx, creator=None):
        query = {"status": "market_locked", **active_deadline()}
        if creator:
            query["user_id"] = str(creator.id)
            store = {"name": f"{creator.display_name}'s NFT store"}
        elif ctx.guild:
            store = await asyncio.to_thread(self.bot.db["nft_stores"].find_one, {"_id": str(ctx.guild.id)})
            if not store:
                await ctx.send("This server has no NFT store. Use /nft store setup to create one.", ephemeral=True)
                return
            scope = [{"store_guild": str(ctx.guild.id)}]
            if store.get("collections"):
                scope.append({"collection": {"$in": store["collections"]}})
            query["$or"] = scope
        else:
            await ctx.send("Choose a creator or open the store from a server.", ephemeral=True)
            return
        count = await asyncio.to_thread(self.user_nfts.count_documents, query)
        view = NFTMarketPaginationView(self.user_nfts, query, count, GALLERY_PAGE_SIZE, store=(self, store))
        embed, file = await view.store_page(0)
        await self._send_store(ctx, embed, file, view)

    @nft_store.command(name="setup", description="Configure the server store and post its entry button")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def nft_store_setup(self, ctx, name: str, channel: discord.TextChannel,
                              banner: str = None, featured: str = "", description: str = "",
                              products: str = "", cover: Literal["lantern", "orbit"] = None):
        try:
            products = asset_ids(products) if products.strip() else []
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        if len(products) > 5 or len(description) > 600 or (banner and cover):
            return await ctx.send("Choose one cover, up to five featured asset IDs and a description up to 600 characters.", ephemeral=True)
        collections = list(dict.fromkeys(part.strip().lower() for part in featured.split(",") if part.strip()))
        if not name.strip() or len(name) > 100 or len(collections) > 10 or any(
            not re.fullmatch(r"[a-z1-5.]{1,12}", item) for item in collections
        ) or (banner and not re.fullmatch(r"https://[^\s]{1,450}", banner)):
            await ctx.send("Use a name up to 100 characters, an HTTPS banner URL and up to 10 WAX collections.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        if products:
            scope = [{"store_guild": str(ctx.guild.id)}, {"collection": {"$in": collections}}]
            choices = await asyncio.to_thread(lambda: list(self.user_nfts.find({
                "status": "market_locked", **active_deadline(), "$or": scope, "asset_id": {"$in": products}}, {"asset_id": 1})))
            if {r["asset_id"] for r in choices} != set(products):
                return await ctx.send("Choose active listings in this server or its featured collections.", ephemeral=True)
        await asyncio.to_thread(self.bot.db["nft_stores"].update_one, {"_id": str(ctx.guild.id)},
            {"$set": {"name": name.strip(), "banner": banner, "collections": collections, "channel": channel.id,
                      "products": products, "description": description.strip(), "cover": cover}},
            upsert=True)
        embed = discord.Embed(title=name, description=description.strip() or "Browse listings and buy NFTs from the store.", color=EMBED_COLOR)
        if banner:
            embed.set_image(url=banner)
        try:
            if cover:
                from contextlib import closing
                filename = cover + ".png"
                embed.set_image(url="attachment://" + filename)
                with closing(discord.File(market.ART / filename, filename=filename)) as art:
                    post = await channel.send(embed=embed, file=art, view=self.nft_store_panel)
                if post.attachments:
                    await asyncio.to_thread(self.bot.db["nft_stores"].update_one,
                        {"_id": str(ctx.guild.id), "cover": cover},
                        {"$set": {"banner": post.attachments[0].url}})
            else:
                await channel.send(embed=embed, view=self.nft_store_panel)
        except discord.HTTPException:
            await ctx.send("Store saved. I couldn't post its button in the selected channel.", ephemeral=True)
            return
        await ctx.send(f"Store published in {channel.mention}.", ephemeral=True)

    def _nft_price(self, price, token):
        token = token.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,12}", token) or not any(
            item["symbol"].upper() == token for item in self.bot.tokens
        ) or not math.isfinite(price) or price <= 0:
            raise NFTActionError("Enter a positive price and a supported token.")
        return token

    def _owned_nft_batch(self, owner, ids, session, collection=None, *, exclude_kept=False):
        query = {"asset_id": {"$in": ids}, "user_id": owner, "status": "deposited"}
        if exclude_kept:
            query["keep_owner"] = {"$ne": owner}
        if collection:
            query["collection"] = collection.strip().lower()
        nfts = list(self.user_nfts.find(query, session=session))
        if len(nfts) != len(ids):
            message = "At least one NFT is unavailable, belongs to another user or is outside the collection."
            if exclude_kept:
                message += " Unmark any protected copies first."
            raise NFTActionError(message)
        return nfts

    @nft_store.command(name="publish", description="List multiple NFTs from one collection at the same unit price")
    async def nft_store_publish(self, ctx, collection: str, assets: str, price: float, token: str):
        await ctx.defer(ephemeral=True)
        owner = str(ctx.author.id)
        try:
            ids = asset_ids(assets)
            token = self._nft_price(price, token)
            if not collection.strip():
                raise NFTActionError("Enter the collection name.")
            def publish(session):
                for nft in self._owned_nft_batch(owner, ids, session, collection, exclude_kept=True):
                    self.user_nfts.update_one({"_id": nft["_id"]}, {"$set": {
                        "status": "market_locked", "list_price": price, "list_token": token,
                        "listing_id": uuid4().hex, "listed_at": datetime.now(timezone.utc).isoformat(),
                        "store_guild": str(ctx.guild.id) if ctx.guild else None,
                    }, "$unset": {"listing_expires": ""}}, session=session)
            await nft_transaction(self.bot.db, publish)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Listed {len(ids)} NFTs at {price} {token} each. See /nft store browse.", ephemeral=True)

    @nft_store.command(name="price", description="Change the price of one of your listed NFTs")
    async def nft_store_price(self, ctx, asset_id: str, price: float, token: str):
        try:
            token = self._nft_price(price, token)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        result = await asyncio.to_thread(self.user_nfts.update_one,
            {"asset_id": asset_id, "user_id": str(ctx.author.id), "status": "market_locked", **active_deadline(),
             "$or": [{"list_price": {"$ne": price}}, {"list_token": {"$ne": token}}]},
            {"$set": {"list_price": price, "list_token": token, "listing_id": uuid4().hex,
                      "listed_at": datetime.now(timezone.utc).isoformat()}})
        await ctx.send("Price updated." if result.modified_count else "No matching listing or price change.", ephemeral=True)

    @nft_group.group(name="offer", description="Make and manage offers on listed NFTs")
    async def nft_offer(self, ctx):
        if ctx.invoked_subcommand is None:
            await ctx.send("Use /nft offer make, counter, list, accept, reject, trade or respond.", ephemeral=True)

    @nft_offer.command(name="make", description="Make a timed offer on a listing (1–168 hours)")
    async def nft_offer_make(self, ctx, asset_id: str, price: float, token: str, hours: int = 24):
        if not 1 <= hours <= 168:
            return await ctx.send("Choose 1–168 hours.", ephemeral=True)
        try:
            token = self._nft_price(price, token)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        buyer = str(ctx.author.id)
        listing = await asyncio.to_thread(self.user_nfts.find_one,
            {"asset_id": asset_id, "status": "market_locked", "user_id": {"$ne": buyer}, **active_deadline()})
        if not listing:
            await ctx.send("Choose an active listing from another seller.", ephemeral=True)
            return
        offer_id = uuid4().hex
        await asyncio.to_thread(self.bot.db["nft_offers"].insert_one, {
            "_id": offer_id, "seller": listing["user_id"], "buyer": buyer, "asset_id": asset_id,
            "snapshot": {key: listing.get(key) for key in ("_id", "listed_at", "listing_id")},
            "price": price, "token": token, "status": "open",
            "expires": exchange.expiry(hours), "turn": listing["user_id"], "revision": uuid4().hex,
            "history": [{"by": buyer, "price": price, "token": token, "at": exchange.now().isoformat()}],
        })
        await ctx.send(f"Offer sent. ID: `{offer_id}`. The seller can find it with /nft offer list.", ephemeral=True)

    @nft_offer.command(name="trade", description="Exchange 1–5 NFT IDs per side, separated by commas")
    async def nft_trade(self, ctx, member: discord.Member, give: str, receive: str, hours: int = 24):
        await exchange.propose(self, ctx, member, give, receive, hours)

    @nft_offer.command(name="respond", description="Review and confirm or cancel a direct NFT exchange")
    async def nft_respond(self, ctx, trade_id: str, action: Literal["accept", "cancel"]):
        await exchange.respond(self, ctx, trade_id, action)

    @nft_offer.command(name="counter", description="Counter the latest offer with new terms")
    async def nft_counter(self, ctx, offer_id: str, price: float, token: str, hours: int = 24):
        uid = str(ctx.author.id)
        orders = self.bot.db["nft_offers"]
        row = await asyncio.to_thread(orders.find_one, exchange.open_query(offer_id, uid))
        if not row or exchange.turn(row) != uid:
            return await ctx.send("No active offer awaiting your response.", ephemeral=True)
        try:
            token = self._nft_price(price, token)
            exchange.expiry(hours)
            card = discord.Embed(title="Confirm new terms", description=exchange.terms(
                {**row, "price": price, "token": token}, uid) + f" · Valid for {hours} hours")
            if not await confirm_nft_action(ctx, card):
                return
            await asyncio.to_thread(exchange.counter, orders, row, uid, price, token, hours)
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        await ctx.send("Counteroffer saved. Track it in /nft offer list.", ephemeral=True)
        await exchange.notify(self.bot, row["buyer"] if uid == row["seller"] else row["seller"],
                              f"New counteroffer for NFT {row['asset_id']} · /nft offer list")

    @nft_offer.command(name="list", description="Active offers, exchanges or full negotiation by offer ID")
    async def nft_offer_list(self, ctx, offer_id: str = None):
        user = str(ctx.author.id)
        now = exchange.now().isoformat()
        orders = self.bot.db["nft_offers"]
        parties = [{"buyer": user}, {"seller": user}]
        if offer_id:
            row = await asyncio.to_thread(orders.find_one, {"_id": offer_id, "$or": parties})
            if not row:
                return await ctx.send("Offer not found.", ephemeral=True)
            history = row.get("history") or [{**row, "by": row["buyer"]}]
            status = "expired" if row["status"] == "open" and row["expires"] <= now else row["status"]
            text = [f"NFT {row['asset_id']} · {status} · expires {row['expires'][:16]} UTC"]
            text.extend(f"{i}. <@{r['by']}> · {r['price']} {r['token']} · {r.get('at','')[:16]}" for i, r in enumerate(history, 1))
        else:
            active = {"status": "open", "expires": {"$gt": now}}
            offers = await asyncio.to_thread(lambda: list(orders.find({**active, "$or": parties}).sort("expires", 1).limit(12)))
            trades = await asyncio.to_thread(lambda: list(self.bot.db["nft_trades"].find({
                **active, "$or": [{"sender": user}, {"recipient": user}]}).sort("expires", 1).limit(10)))
            text = [f"{r['_id']} · {exchange.terms(r, user)} · {'Your turn' if exchange.turn(r) == user else 'Waiting'} · {r['expires'][:16]} UTC" for r in offers]
            text.extend(f"Trade {r['_id']} · <@{r['sender']}> → <@{r['recipient']}> · {r['expires'][:16]} UTC" for r in trades)
        await ctx.send(embed=discord.Embed(title="NFT negotiations", description="\n".join(text) or "No active offers or exchanges."),
                       ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @nft_offer.command(name="reject", description="Decline a received offer or cancel your own")
    async def nft_offer_reject(self, ctx, offer_id: str):
        user = str(ctx.author.id)
        result = await asyncio.to_thread(self.bot.db["nft_offers"].update_one,
            {"_id": offer_id, "$or": [{"buyer": user}, {"seller": user}], "status": "open"},
            {"$set": {"status": "closed"}})
        await ctx.send("Offer closed." if result.modified_count else "No matching offer.", ephemeral=True)

    def _nft_checkout(self, order, assets, session):
        buyer, seller = order["buyer"], order["seller"]
        token, price = order["token"], order["price"]
        self._nft_price(price, token)
        debit = self.wallets.update_one({"user_id": buyer, token: {"$gte": price}},
                                        {"$inc": {token: -price}}, session=session)
        if not debit.modified_count:
            raise NFTActionError("The buyer has insufficient balance.")
        self.wallets.update_one({"user_id": seller}, {"$inc": {token: price}}, upsert=True, session=session)
        for asset in assets:
            self.user_nfts.update_one({"_id": asset["_id"]}, {
                "$set": {"user_id": buyer, "status": "deposited"},
                "$unset": {"bundle_id": "", **REMOVE_LISTING},
                "$push": {"nft_history": self._nft_event("sale", seller, buyer)},
            }, session=session)
        now = datetime.now(timezone.utc)
        receipt = hashlib.sha256(f"nft:{order['_id']}".encode()).hexdigest()
        self.bot.transactions_collection.insert_one({
            "_id": receipt, "tx_hash": receipt, "type": "nft_sale", "status": "confirmed",
            "user_id": buyer, "from": buyer, "to": seller, "token": token, "amount": price,
            "timestamp": now.isoformat(), "timestamp_epoch": int(now.timestamp()),
            "asset_ids": [asset["asset_id"] for asset in assets],
        }, session=session)

    @nft_offer.command(name="accept", description="Accept an offer and settle it at the offered price")
    async def nft_offer_accept(self, ctx, offer_id: str):
        orders = self.bot.db["nft_offers"]
        uid = str(ctx.author.id)
        offer = await asyncio.to_thread(orders.find_one, exchange.open_query(offer_id, uid))
        if not offer or exchange.turn(offer) != uid:
            return await ctx.send("No active offer awaiting your response.", ephemeral=True)
        selector = exchange.offer_selector(offer, uid)
        if not await confirm_nft_action(ctx, discord.Embed(title="Accept NFT offer?",
                description=exchange.terms(offer, uid) + "?")):
            return
        def settle(session):
            selector["expires"]["$gt"] = datetime.now(timezone.utc).isoformat()
            current = orders.find_one(selector, session=session)
            if not current:
                raise NFTActionError("This offer expired or the terms changed. Review /nft offer list.")
            asset = self.user_nfts.find_one({**current["snapshot"], "user_id": current["seller"],
                                             "status": "market_locked", **active_deadline()}, session=session)
            if not asset:
                raise NFTActionError("The listing changed. Ask for a new offer.")
            self._nft_checkout(current, [asset], session)
            if not orders.update_one(selector, {"$set": {"status": "accepted"}}, session=session).modified_count:
                raise NFTActionError("Offer changed. Nothing transferred.")
        await self._settle_nft_order(ctx, offer, settle)

    async def _settle_nft_order(self, ctx, order, settle):
        try:
            await nft_transaction(self.bot.db, settle)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Purchase completed for {order['price']} {order['token']}.", ephemeral=True)
        await self._sync_user_nft_roles(order["buyer"])
        await self._sync_user_nft_roles(order["seller"])

    @nft_group.group(name="bundle", description="Create and buy NFT bundles")
    async def nft_bundle(self, ctx):
        if ctx.invoked_subcommand is None:
            await ctx.send("Use /nft bundle create, browse, buy or cancel.", ephemeral=True)

    @nft_bundle.command(name="create", description="List 2–20 NFTs together for a total price")
    async def nft_bundle_create(self, ctx, name: str, assets: str, price: float, token: str):
        await ctx.defer(ephemeral=True)
        seller = str(ctx.author.id)
        bundle_id = uuid4().hex
        try:
            ids = asset_ids(assets)
            token = self._nft_price(price, token)
            if len(ids) < 2 or not name.strip() or len(name) > 80:
                raise NFTActionError("Use a name up to 80 characters and at least two NFTs.")
            def create(session):
                nfts = self._owned_nft_batch(seller, ids, session, exclude_kept=True)
                self.bot.db["nft_bundles"].insert_one({
                    "_id": bundle_id, "name": name, "seller": seller, "price": price, "token": token,
                    "assets": ids, "status": "open", "created": datetime.now(timezone.utc).isoformat(),
                    "preview": _nft_image(nfts[0]),
                }, session=session)
                for nft in nfts:
                    self.user_nfts.update_one({"_id": nft["_id"]},
                        {"$set": {"status": "bundle_locked", "bundle_id": bundle_id}}, session=session)
            await nft_transaction(self.bot.db, create)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Bundle listed. ID: `{bundle_id}`.", ephemeral=True)

    @nft_bundle.command(name="browse", description="See recent NFT bundles and their total prices")
    async def nft_bundle_browse(self, ctx):
        await ctx.defer(ephemeral=True)
        bundles = await asyncio.to_thread(lambda: list(self.bot.db["nft_bundles"].find(
            {"status": "open"}).sort("created", -1).limit(10)))
        embed = discord.Embed(title="NFT Bundles", description="Buy with /nft bundle buy." if bundles else "No bundles yet.")
        for bundle in bundles:
            embed.add_field(name=bundle["name"], value=f"{len(bundle['assets'])} NFTs · **{bundle['price']} {bundle['token']}**\n`{bundle['_id']}`", inline=False)
        if bundles and bundles[0].get("preview"):
            embed.set_thumbnail(url=bundles[0]["preview"])
        await ctx.send(embed=embed, ephemeral=True)

    @nft_bundle.command(name="buy", description="Buy all NFTs in a bundle together")
    async def nft_bundle_buy(self, ctx, bundle_id: str):
        db = self.bot.db["nft_bundles"]
        buyer = str(ctx.author.id)
        bundle = await asyncio.to_thread(db.find_one, {"_id": bundle_id, "status": "open", "seller": {"$ne": buyer}})
        if not bundle:
            await ctx.send("Choose an active bundle from another seller.", ephemeral=True)
            return
        if not await confirm_nft_action(ctx, discord.Embed(title=bundle["name"],
            description=f"Buy {len(bundle['assets'])} NFTs for **{bundle['price']} {bundle['token']}**?\n" +
            " · ".join(f"`{asset}`" for asset in bundle["assets"]))):
            return
        def settle(session):
            current = db.find_one({"_id": bundle_id, "status": "open"}, session=session)
            if not current:
                raise NFTActionError("That bundle is no longer available.")
            nfts = list(self.user_nfts.find({"bundle_id": bundle_id, "status": "bundle_locked",
                                           "user_id": bundle["seller"]}, session=session))
            if {nft["asset_id"] for nft in nfts} != set(bundle["assets"]):
                raise NFTActionError("Some NFTs in the bundle are unavailable.")
            self._nft_checkout({**bundle, "buyer": buyer}, nfts, session)
            db.update_one({"_id": bundle_id}, {"$set": {"status": "sold", "buyer": buyer}}, session=session)
        await self._settle_nft_order(ctx, {**bundle, "buyer": buyer}, settle)

    @nft_bundle.command(name="cancel", description="Unlist your bundle and unlock its NFTs")
    async def nft_bundle_cancel(self, ctx, bundle_id: str):
        await ctx.defer(ephemeral=True)
        seller = str(ctx.author.id)
        def cancel(session):
            result = self.bot.db["nft_bundles"].update_one(
                {"_id": bundle_id, "status": "open", "seller": seller},
                {"$set": {"status": "cancelled"}}, session=session)
            if not result.modified_count:
                raise NFTActionError("No matching active bundle of yours.")
            self.user_nfts.update_many({"bundle_id": bundle_id, "status": "bundle_locked", "user_id": seller},
                {"$set": {"status": "deposited"}, "$unset": {"bundle_id": ""}}, session=session)
        try:
            await nft_transaction(self.bot.db, cancel)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send("Bundle cancelled.", ephemeral=True)

    @nft_group.command(name="raffle", description="Raffle several NFTs with a winner count and optional role")
    @commands.guild_only()
    async def nft_raffle(self, ctx, assets: str, winners: int, minutes: int, role: discord.Role = None,
                         public_profile: bool = False):
        if public_profile and not self._can_share_raffle(ctx):
            await ctx.send("Post in a public text channel to show this raffle on your creator page.", ephemeral=True)
            return
        try:
            ids = asset_ids(assets)
            if not 1 <= winners <= len(ids) or not 1 <= minutes <= 10080:
                raise NFTActionError("Choose 1 winner per prize at most and a duration from 1 minute to 7 days.")
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        host = str(ctx.author.id)
        raffle_id = uuid4().hex
        nfts = await asyncio.to_thread(lambda: list(self.user_nfts.find(
            {"asset_id": {"$in": ids}, "user_id": host, "status": "deposited"})))
        if len(nfts) != len(ids):
            await ctx.send("One or more NFTs are unavailable.", ephemeral=True)
            return
        deadline = datetime.now(timezone.utc) + timedelta(minutes=minutes)
        role_id = str(role.id) if role else None
        embed = discord.Embed(title="NFT Raffle",
            description=f"{winners} winner(s) · Closes <t:{int(deadline.timestamp())}:R>\n" +
                        (f"Required role: {role.mention}\n" if role else "") +
                        "\n".join(f"• {str(nft.get('name') or 'NFT')[:55]} · `{nft['asset_id']}`" for nft in nfts))
        if not await confirm_nft_action(ctx, embed):
            return
        raffles = self.bot.db["nft_multi_raffles"]
        def reserve(session):
            for nft in self._owned_nft_batch(host, ids, session):
                self.user_nfts.update_one({"_id": nft["_id"]},
                    {"$set": {"status": "multi_raffle_locked", "raffle_id": raffle_id}}, session=session)
            raffles.insert_one({
                "_id": raffle_id, "host": host, "winners": winners, "assets": ids,
                "role": role_id, "channel": ctx.channel.id, "guild": ctx.guild.id, "entrants": [],
                "status": "open", "closes": deadline.isoformat(),
                "public_profile": public_profile,
                "prize_names": [str(nft.get("name") or "NFT")[:80] for nft in nfts],
            }, session=session)
        try:
            await nft_transaction(self.bot.db, reserve)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        try:
            # Use the real channel so a slash command's private confirmation stays private.
            message = await ctx.channel.send(embed=embed, view=self.nft_raffle_panel,
                                             allowed_mentions=discord.AllowedMentions.none())
            await asyncio.to_thread(raffles.update_one, {"_id": raffle_id, "status": "open"},
                                    {"$set": {"message": message.id}})
        except discord.HTTPException:
            await asyncio.to_thread(raffles.update_one, {"_id": raffle_id},
                                    {"$set": {"closes": datetime.now(timezone.utc).isoformat()}})
            await ctx.send("The raffle could not be posted. Its NFTs will be released by the raffle worker.", ephemeral=True)
            return
        await ctx.send(f"Raffle published: {message.jump_url}", ephemeral=True)

    async def _join_multi_raffle(self, interaction):
        raffles = self.bot.db["nft_multi_raffles"]
        member = interaction.user
        roles = [str(role.id) for role in getattr(member, "roles", [])]
        user = str(member.id)
        if member.bot:
            await interaction.followup.send("Bots can't enter this raffle.", ephemeral=True)
            return
        result = await asyncio.to_thread(raffles.update_one, {
            "message": interaction.message.id, "guild": interaction.guild_id, "status": "open",
            "closes": {"$gt": datetime.now(timezone.utc).isoformat()}, "host": {"$ne": user},
            "role": {"$in": [None, *roles]}, "entrants": {"$ne": user},
        }, {"$addToSet": {"entrants": user}})
        await interaction.followup.send("You're entered!" if result.modified_count else
            "You already entered, don't meet the role requirement, or this raffle is closed.",
            ephemeral=True)

    async def _draw_multi_raffle(self, raffle_id):
        raffles = self.bot.db["nft_multi_raffles"]
        def draw(session):
            raffle = raffles.find_one({"_id": raffle_id, "status": "open",
                "closes": {"$lte": datetime.now(timezone.utc).isoformat()}}, session=session)
            if not raffle:
                return
            winners = random.SystemRandom().sample(raffle["entrants"], min(raffle["winners"], len(raffle["entrants"])))
            host = raffle["host"]
            for index, asset_id in enumerate(raffle["assets"]):
                recipient = winners[index % len(winners)] if winners else host
                update = {"$set": {"user_id": recipient, "status": "deposited"}, "$unset": {"raffle_id": ""}}
                if winners:
                    update["$push"] = {"nft_history": self._nft_event("raffle", host, recipient)}
                result = self.user_nfts.update_one({"asset_id": asset_id, "user_id": host,
                    "raffle_id": raffle_id, "status": "multi_raffle_locked"}, update, session=session)
                if not result.modified_count:
                    raise NFTActionError("A raffle prize is missing or has changed.")
            raffles.update_one({"_id": raffle_id}, {"$set": {"status": "closed", "selected": winners}},
                               session=session)
        await nft_transaction(self.bot.db, draw)

    async def _publish_raffle_result(self, raffle):
        if raffle.get("message"):
            channel = self.bot.get_partial_messageable(raffle["channel"])
            message = channel.get_partial_message(raffle["message"])
            winners = ", ".join(f"<@{winner}>" for winner in raffle["selected"])
            try:
                await message.edit(embed=discord.Embed(title="NFT Raffle Closed", description=
                    f"Winners: {winners}" if winners else "No entries. The prizes returned to the host."), view=None,
                    allowed_mentions=discord.AllowedMentions.none())
            except (discord.NotFound, discord.Forbidden):
                pass
        for user in [raffle["host"], *raffle["selected"]]:
            await self._sync_user_nft_roles(user)
        await asyncio.to_thread(self.bot.db["nft_multi_raffles"].update_one,
                                {"_id": raffle["_id"]}, {"$set": {"announced": True}})

    @nft_group.command(name="follow", description="Get DM alerts about new listings or price changes in a collection")
    async def nft_follow(self, ctx, collection: str, delivery: Literal["immediate", "daily"] = None):
        collection = collection.strip().lower()
        if not re.fullmatch(r"[a-z1-5.]{1,12}", collection):
            await ctx.send("Enter a valid WAX collection name.", ephemeral=True)
            return
        user = str(ctx.author.id)
        update = {"$setOnInsert": {"user": user, "collection": collection, "generation": uuid4().hex,
                                   "cursor": datetime.now(timezone.utc).isoformat(), "tie": ""}}
        if delivery:
            update["$set"] = {"delivery": delivery}
        await asyncio.to_thread(self.bot.db["nft_follows"].update_one, {"_id": f"{user}:{collection}"}, update, upsert=True)
        await ctx.send(f"Following `{collection}`. Choose `daily` for the 00:00 UTC summary or "
                       "`immediate` for priority alerts. Keep your Discord DMs open.", ephemeral=True)

    @nft_group.command(name="unfollow", description="Stop DM alerts for a collection")
    async def nft_unfollow(self, ctx, collection: str):
        key = f"{ctx.author.id}:{collection.strip().lower()}"
        await asyncio.to_thread(self.bot.db["nft_follows"].delete_one,
                                {"_id": key})
        await asyncio.to_thread(self.bot.db["alert_digest_events"].delete_many,
                                {"owner": str(ctx.author.id), "source": f"nft:{key}", "sent": False})
        await ctx.send("Collection alerts disabled.", ephemeral=True)

    async def _send_nft_alerts(self):
        follows = self.bot.db["nft_follows"]
        subscriptions = await asyncio.to_thread(lambda: list(follows.find({})))
        for sub in subscriptions:
            query = {"collection": sub["collection"], "status": "market_locked", "listing_id": {"$exists": True},
                     **active_deadline(),
                     "$or": [{"listed_at": {"$gt": sub["cursor"]}},
                             {"listed_at": sub["cursor"], "listing_id": {"$gt": sub["tie"]}}]}
            rows = await asyncio.to_thread(lambda: list(self.user_nfts.find(query)
                                                        .sort([("listed_at", 1), ("listing_id", 1)]).limit(10)))
            if not rows:
                continue
            text = "\n".join(f"• {str(row.get('name') or 'NFT')[:55]} · {row['list_price']} {row['list_token']} · `{row['asset_id']}`" for row in rows)
            try:
                due = None if sub.get("delivery") == "daily" else await quiet_delivery(self.bot.db, sub["user"], "nft")
                if sub.get("delivery") == "daily" or due:
                    source = f"nft:{sub['_id']}"
                    for row in rows:
                        await enqueue_digest(self.bot.db, sub["user"], source,
                            f"{source}:{sub.get('generation', '')}:{row['listing_id']}:{row['listed_at']}",
                            f"`{sub['collection']}` · {str(row.get('name') or 'NFT')[:55]} · "
                            f"{row['list_price']} {row['list_token']} · `{row['asset_id']}`",
                            subscription_id=sub["_id"], generation=sub.get("generation"), due=due)
                else:
                    user = self.bot.get_user(int(sub["user"])) or await self.bot.fetch_user(int(sub["user"]))
                    await user.send(f"New or updated listings in `{sub['collection']}`\n{text}",
                                    allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.NotFound):
                # Skip undeliverable alerts so they do not accumulate indefinitely.
                pass
            except discord.HTTPException:
                continue
            last = rows[-1]
            await asyncio.to_thread(follows.update_one,
                {"_id": sub["_id"], "cursor": sub["cursor"], "tie": sub["tie"]},
                {"$set": {"cursor": last["listed_at"], "tie": last["listing_id"]}})

    async def _process_nft_events(self):
        raffles = self.bot.db["nft_multi_raffles"]
        now = datetime.now(timezone.utc).isoformat()
        due = await asyncio.to_thread(lambda: list(raffles.find(
            {"status": "open", "closes": {"$lte": now}}, {"_id": 1}).limit(25)))
        for raffle in due:
            try:
                await self._draw_multi_raffle(raffle["_id"])
            except Exception:
                logger.exception("Could not close raffle %s", raffle["_id"])
        closed = await asyncio.to_thread(lambda: list(raffles.find(
            {"status": "closed", "announced": {"$ne": True}}).limit(25)))
        for raffle in closed:
            try:
                await self._publish_raffle_result(raffle)
            except Exception:
                logger.exception("Could not publish raffle %s", raffle["_id"])
        try:
            await market.wish_alerts(self.bot)
        except Exception:
            logger.exception("Wishlist checks will resume on the next scan")
        await self._send_nft_alerts()

    @nft_group.group(name="launch", description="NovoPangea launches and countdown reminders")
    @commands.guild_only()
    async def nft_launch(self, ctx):
        if ctx.invoked_subcommand is None:
            await self.nft_launch_list.callback(self, ctx)

    @nft_launch.command(name="create", description="Publish a launch card with an optional NFT template selection")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def nft_launch_create(self, ctx, name: str, starts: str, price: str, requirements: str,
                                url: str, templates: str = "", advance_minutes: int = 60,
                                required_role: discord.Role = None):
        from tools.novopangea import launch_time, template_ids, safe_https, launch_embed, launch_view
        await ctx.defer(ephemeral=True)
        try:
            date = launch_time(starts)
            if not name.strip() or len(name) > 100 or not price.strip() or len(price) > 100 or not requirements.strip() or len(requirements) > 500:
                raise NFTActionError("Use a name up to 100 characters, announced price up to 100 and requirements up to 500.")
            if not safe_https(url) or not 1 <= advance_minutes <= 10080:
                raise NFTActionError("Use an HTTPS project URL and a reminder lead time from 1 minute to 7 days.")
            selected = await self.novopangea.templates(template_ids(templates)) if templates.strip() else []
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        row = {"_id": uuid4().hex, "guild": ctx.guild.id, "channel": ctx.channel.id,
               "creator": str(ctx.author.id), "name": name.strip(), "starts": date.isoformat(),
               "price": price.strip(), "requirements": requirements.strip(), "url": url,
               "templates": selected, "advance": advance_minutes, "cancelled": False,
               "required_role": required_role.id if required_role else None}
        await asyncio.to_thread(self.bot.db["novo_launches"].insert_one, row)
        try:
            message = await ctx.channel.send(embed=launch_embed(row), view=launch_view(row["_id"]),
                                             allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await asyncio.to_thread(self.bot.db["novo_launches"].update_one, {"_id": row["_id"]},
                                    {"$set": {"cancelled": True}})
            await ctx.send("Could not publish the launch. Check my channel permissions.", ephemeral=True)
            return
        await asyncio.to_thread(self.bot.db["novo_launches"].update_one, {"_id": row["_id"]},
                                {"$set": {"message": message.id}})
        await ctx.send(f"Launch published: {message.jump_url}", ephemeral=True)

    @nft_launch.command(name="list", description="See upcoming launches in this server")
    @commands.guild_only()
    async def nft_launch_list(self, ctx):
        await ctx.defer(ephemeral=True)
        rows = await asyncio.to_thread(lambda: list(self.bot.db["novo_launches"].find(
            {"guild": ctx.guild.id, "cancelled": False, "starts": {"$gt": datetime.now(timezone.utc).isoformat()}}
        ).sort("starts", 1).limit(15)))
        lines = [f"**{row['name']}** · <t:{int(datetime.fromisoformat(row['starts']).timestamp())}:R>\n`{row['_id']}`" for row in rows]
        await ctx.send("\n".join(lines) or "No upcoming launches in this server.", ephemeral=True)

    @nft_launch.command(name="calendar", description="See this server's launches by month (YYYY-MM) with your reminders")
    @commands.guild_only()
    async def nft_calendar(self, ctx, month: str = None, page: int = 1):
        await ctx.defer(ephemeral=True)
        try:
            first = datetime.strptime(month or exchange.now().strftime("%Y-%m"), "%Y-%m").replace(tzinfo=timezone.utc)
            end = (first + timedelta(days=32)).replace(day=1)
        except (ValueError, OverflowError):
            return await ctx.send("Use a month such as 2027-01.", ephemeral=True)
        if not 1 <= page <= 100:
            return await ctx.send("Choose page 1–100.", ephemeral=True)
        def load():
            launches = list(self.bot.db["novo_launches"].find({"guild": ctx.guild.id, "cancelled": False,
                "starts": {"$gte": first.isoformat(), "$lt": end.isoformat()}})
                .sort([("starts", 1), ("_id", 1)]).skip((page - 1) * 12).limit(13))
            reminders = {r["launch_id"]: r for r in self.bot.db["novo_launch_reminders"].find({
                "user_id": str(ctx.author.id), "active": True, "launch_id": {"$in": [r["_id"] for r in launches]}})}
            return launches, reminders
        rows, reminders = await asyncio.to_thread(load)
        embed = discord.Embed(title=f"Launch calendar · {first:%B %Y} UTC · {page}", color=EMBED_COLOR,
                              description="Use /nft launch remind with the ID and minutes before launch." if rows else "No launches on this page.")
        for row in rows[:12]:
            starts = datetime.fromisoformat(row["starts"])
            sub = reminders.get(row["_id"])
            note = f" · {sub['status']} ({sub.get('minutes', row['advance'])} min)" if sub else ""
            embed.add_field(name=f"{starts:%d %b} · {row['name']}", value=f"<t:{int(starts.timestamp())}:F>{note}\n{row['_id']}", inline=False)
        if len(rows) > 12:
            embed.set_footer(text=f"More launches · page {page + 1}")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_launch.command(name="remind", description="Set a personal DM 1–10080 minutes before launch, or 0 to cancel")
    @commands.guild_only()
    async def nft_remind(self, ctx, launch_id: str, minutes: int):
        await ctx.defer(ephemeral=True)
        row = await asyncio.to_thread(self.bot.db["novo_launches"].find_one,
            {"_id": launch_id, "guild": ctx.guild.id, "cancelled": False})
        if not row or not 0 <= minutes <= 10080:
            return await ctx.send("Choose a launch in this server and 0–10080 minutes.", ephemeral=True)
        due = datetime.fromisoformat(row["starts"]).timestamp() - minutes * 60
        if minutes and due <= exchange.now().timestamp():
            return await ctx.send("That reminder time has passed. Choose a shorter lead time.", ephemeral=True)
        uid = str(ctx.author.id)
        await asyncio.to_thread(self.bot.db["novo_launch_reminders"].update_one, {"_id": f"{launch_id}:{uid}"},
            {"$set": {"launch_id": launch_id, "user_id": uid, "minutes": minutes, "active": bool(minutes),
                      "generation": uuid4().hex, "due": due, "status": "scheduled" if minutes else "cancelled"},
             "$unset": {"lease": "", "lease_until": ""}}, upsert=True)
        await ctx.send(f"Reminder set for <t:{int(due)}:F>." if minutes else "Reminder cancelled.", ephemeral=True)

    @nft_launch.command(name="show", description="Open a launch card and subscribe to its reminder")
    @commands.guild_only()
    async def nft_launch_show(self, ctx, launch_id: str):
        from tools.novopangea import launch_embed, launch_view
        await ctx.defer(ephemeral=True)
        row = await asyncio.to_thread(self.bot.db["novo_launches"].find_one,
                                      {"_id": launch_id, "guild": ctx.guild.id, "cancelled": False})
        if not row:
            await ctx.send("No active launch with that ID in this server.", ephemeral=True)
            return
        await ctx.send(embed=launch_embed(row), view=launch_view(launch_id), ephemeral=True)

    @nft_launch.command(name="cancel", description="Cancel a launch and its pending reminders")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def nft_launch_cancel(self, ctx, launch_id: str):
        await ctx.defer(ephemeral=True)
        row = await asyncio.to_thread(self.bot.db["novo_launches"].find_one,
                                      {"_id": launch_id, "guild": ctx.guild.id, "cancelled": False})
        if not row:
            await ctx.send("No active launch with that ID in this server.", ephemeral=True)
            return
        await asyncio.to_thread(self.bot.db["novo_launches"].update_one, {"_id": launch_id},
                                {"$set": {"cancelled": True}})
        await asyncio.to_thread(self.bot.db["novo_launch_reminders"].update_many, {"launch_id": launch_id},
                                {"$set": {"active": False, "status": "cancelled"}})
        if row.get("message"):
            try:
                message = self.bot.get_partial_messageable(row["channel"]).get_partial_message(row["message"])
                await message.edit(embed=discord.Embed(title=row["name"], description="This launch was cancelled."),
                                   view=None)
            except discord.HTTPException:
                pass
        await ctx.send("Launch cancelled.", ephemeral=True)

    @nft_launch.command(name="checkin", description="Record your check-in during the first day of a launch")
    @commands.guild_only()
    async def nft_launch_checkin(self, ctx, launch_id: str):
        await ctx.defer(ephemeral=True)
        row = await asyncio.to_thread(self.bot.db["novo_launches"].find_one,
                                      {"_id": launch_id, "guild": ctx.guild.id, "cancelled": False})
        now = datetime.now(timezone.utc)
        if not row or not datetime.fromisoformat(row["starts"]) <= now <= datetime.fromisoformat(row["starts"]) + timedelta(days=1):
            await ctx.send("Check-in opens at the launch and lasts 24 hours.", ephemeral=True)
            return
        if row.get("required_role") and not ctx.author.get_role(row["required_role"]):
            await ctx.send("You need the launch's required role to check in.", ephemeral=True)
            return
        user_id = str(ctx.author.id)
        await asyncio.to_thread(self.bot.db["novo_launch_checkins"].update_one, {"_id": f"{launch_id}:{user_id}"},
            {"$setOnInsert": {"launch_id": launch_id, "user_id": user_id, "at": now.isoformat()}}, upsert=True)
        await ctx.send("Check-in recorded in your passport.", ephemeral=True)

    @nft_group.group(name="passport", description="Your NovoPangea passport and privacy choices")
    async def nft_passport(self, ctx):
        if ctx.invoked_subcommand is None:
            await self.nft_passport_show.callback(self, ctx)

    @nft_passport.command(name="link", description="Start an ownership check for your external WAX account")
    async def nft_passport_link(self, ctx, account: str):
        await ctx.defer(ephemeral=True)
        try:
            nonce = await self.novopangea.start_link(str(ctx.author.id), account.strip().lower())
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        embed = discord.Embed(title="Verify your WAX account", description=
            f"Within 30 minutes, transfer **one NFT from your own account `{account}`** to "
            f"the DCORE vault **`{WAX_ACCOUNT}`** with this exact memo:\n```{nonce}```\n"
            "The NFT will be deposited into your DCORE inventory after verification. "
            "Use a supported, non-blocked collection. You can later withdraw it through /nft withdraw.\n\n"
            "After the transfer is indexed and DCORE scans the deposit, run **/nft passport confirm**. "
            "Verification requires MongoDB transactions.")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_passport.command(name="confirm", description="Verify your NFT transfer and link the WAX account")
    async def nft_passport_confirm(self, ctx):
        await ctx.defer(ephemeral=True)
        try:
            account = await self.novopangea.confirm_link(str(ctx.author.id))
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send(f"Verified **{account}**. Your NFT is in your DCORE inventory. Open /nft passport show or /nft album show.",
                       ephemeral=True)

    @nft_passport.command(name="unlink", description="Remove your external WAX account from the passport")
    async def nft_passport_unlink(self, ctx):
        await ctx.defer(ephemeral=True)
        try:
            await self.novopangea.unlink(str(ctx.author.id))
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send("External WAX account unlinked. Your passport is private.", ephemeral=True)

    @nft_passport.command(name="privacy", description="Choose which passport sections other members can see")
    async def nft_passport_privacy(self, ctx, public: bool, collection: bool = False,
                                   events: bool = False, achievements: bool = False, account: bool = False):
        await ctx.defer(ephemeral=True)
        await asyncio.to_thread(self.bot.db["novo_passports"].update_one, {"_id": str(ctx.author.id)},
            {"$set": {"public": public, "show_collection": collection, "show_events": events,
                      "show_achievements": achievements, "show_account": account}}, upsert=True)
        await ctx.send("Passport privacy choices saved. Unselected sections stay private.", ephemeral=True)

    @nft_passport.command(name="show", description="View your passport or the sections another member shares")
    async def nft_passport_show(self, ctx, member: discord.User = None):
        await ctx.defer(ephemeral=True)
        member = member or ctx.author
        card = await self.passport_card(member.id, member.display_name, own=member.id == ctx.author.id)
        if card is None:
            await ctx.send("That member's passport is private.", ephemeral=True)
            return
        await ctx.send(embed=card, ephemeral=True)

    async def passport_card(self, member_id, display_name, *, own=False):
        from tools.novopangea import COLLECTION
        user_id = str(member_id)
        profile = await asyncio.to_thread(self.bot.db["novo_passports"].find_one, {"_id": user_id}) or {}
        if not own and not profile.get("public"):
            return None
        card = discord.Embed(title=f"{display_name[:90]}'s NovoPangea passport", color=EMBED_COLOR)
        if own or profile.get("show_account"):
            card.add_field(name="Verified WAX account", value=profile.get("wax_account") or "Not linked", inline=False)
        needs_collection = own or profile.get("show_collection") or profile.get("show_achievements")
        owned = None
        if needs_collection:
            try:
                _, owned = await self.novopangea.holdings(user_id)
            except NFTActionError:
                card.add_field(name="Collection data", value="WAX NFT data is temporarily unavailable.", inline=False)
        if (own or profile.get("show_collection")) and owned is not None:
            card.add_field(name=COLLECTION, value=f"{len(owned)} NFTs · {len(set(owned.values()) - {''})} different templates", inline=False)
        if own or profile.get("show_events"):
            checkins = await asyncio.to_thread(self.bot.db["novo_launch_checkins"].count_documents, {"user_id": user_id})
            entries = await asyncio.to_thread(self.bot.db["nft_multi_raffles"].count_documents, {"entrants": user_id})
            card.add_field(name="Community participation", value=f"{checkins} launch check-ins · {entries} multi-prize raffle entries", inline=False)
        if own or profile.get("show_achievements"):
            certificate = await asyncio.to_thread(self.bot.db["academy_certificates"].find_one,
                                                 {"user_id": user_id, "earned_at": {"$exists": True}}, {"_id": 1})
            achievements = []
            if profile.get("wax_account"):
                achievements.append("Verified WAX account")
            if owned:
                achievements.append("NovoPangea collector")
                sets = await asyncio.to_thread(lambda: list(self.bot.db["novo_album_sets"].find({}).limit(25)))
                held = set(owned.values())
                achievements.extend(f"Album complete: {row['name']}" for row in sets
                                    if all(template["id"] in held for template in row["templates"]))
            if certificate:
                achievements.append("Crypto Academy graduate")
            card.add_field(name="Achievements", value="\n".join(achievements)[:1000] or "No achievements recorded yet.", inline=False)
        if not card.fields:
            card.description = "This member has a public passport with no sections shared."
        if own:
            card.set_footer(text="Choose what others see with /nft passport privacy")
        return card

    @nft_group.group(name="album", description="Collect template sets from novopangeaio")
    async def nft_album(self, ctx):
        if ctx.invoked_subcommand is None:
            await self.nft_album_sets.callback(self, ctx)

    @nft_album.command(name="define", description="Project owner: define a NovoPangea template set")
    async def nft_album_define(self, ctx, set_id: str, name: str, templates: str):
        from tools.novopangea import template_ids
        if not self._is_bot_owner(ctx.author.id):
            await ctx.send("Only the DCORE project owner can define official album sets.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", set_id) or not name.strip() or len(name) > 80:
            await ctx.send("Use a short lowercase set ID and a name up to 80 characters.", ephemeral=True)
            return
        try:
            selected = await self.novopangea.templates(template_ids(templates))
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await asyncio.to_thread(self.bot.db["novo_album_sets"].update_one, {"_id": set_id},
            {"$set": {"name": name.strip(), "templates": selected}}, upsert=True)
        await ctx.send(f"Album **{name}** saved. Open it with /nft album show set_id:{set_id}", ephemeral=True)

    @nft_album.command(name="sets", description="List the template sets defined by the NovoPangea project")
    async def nft_album_sets(self, ctx):
        await ctx.defer(ephemeral=True)
        rows = await asyncio.to_thread(lambda: list(self.bot.db["novo_album_sets"].find({}).limit(25)))
        await ctx.send("\n".join(f"**{row['name']}** · {len(row['templates'])} templates · `{row['_id']}`" for row in rows)
                       or "No official album sets have been defined yet.", ephemeral=True)

    @nft_album.command(name="show", description="See the pieces you hold and the templates missing from a set")
    async def nft_album_show(self, ctx, set_id: str = None):
        from tools.novopangea import MissingFollowButton
        if not set_id:
            await self.nft_album_sets.callback(self, ctx)
            return
        await ctx.defer(ephemeral=True)
        user_id = str(ctx.author.id)
        try:
            row, missing, _ = await self.novopangea.album(user_id, set_id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        missing_ids = {template["id"] for template in missing}
        card = discord.Embed(title=row["name"], color=EMBED_COLOR,
            description=f"**{len(row['templates']) - len(missing)}/{len(row['templates'])} templates collected**\n"
                        "Includes your DCORE inventory and the external WAX account verified in your passport.")
        sources = await asyncio.to_thread(market.sources, self.bot.db, missing)
        for template in row["templates"]:
            tid = str(template["id"])
            location = ""
            if template["id"] in missing_ids:
                location = "\n" + sources.get(tid, f"[Check AtomicHub](https://wax.atomichub.io/market?collection_name=novopangeaio&template_id={tid})")
            card.add_field(name=("Missing · " if template["id"] in missing_ids else "Collected · ") + template["name"],
                           value=f"Template `{tid}`{location}", inline=False)
        view = discord.ui.View(timeout=300)
        if missing:
            view.add_item(MissingFollowButton(self.novopangea, user_id, set_id))
        await ctx.send(embed=card, view=view if view.children else None, ephemeral=True)

    @nft_album.command(name="follow", description="Notify me about market listings for missing album pieces")
    async def nft_album_follow(self, ctx, set_id: str):
        await ctx.defer(ephemeral=True)
        try:
            await self.novopangea.follow_album(str(ctx.author.id), set_id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await ctx.send("Missing-piece alerts enabled. Keep Discord DMs open.", ephemeral=True)

    @nft_album.command(name="unfollow", description="Disable missing-piece alerts for an album")
    async def nft_album_unfollow(self, ctx, set_id: str):
        await ctx.defer(ephemeral=True)
        await asyncio.to_thread(self.bot.db["novo_album_follows"].delete_one,
                                {"_id": f"{ctx.author.id}:{set_id}"})
        await ctx.send("Album alerts disabled.", ephemeral=True)

    @tasks.loop(seconds=60)
    async def novopangea_tick(self):
        try:
            await self.novopangea.launch_reminders()
        except Exception:
            logger.exception("NovoPangea launch reminders failed")

    @novopangea_tick.before_loop
    async def before_novopangea_tick(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=180)
    async def novopangea_album_tick(self):
        try:
            await self.novopangea.album_alerts()
        except Exception:
            logger.exception("NovoPangea album alerts failed")

    @novopangea_album_tick.before_loop
    async def before_novopangea_album_tick(self):
        await self.bot.wait_until_ready()


    @nft_group.command(name="history", description="See recent NFT activity and pending withdrawals")
    async def nft_history(self, ctx):
        await ctx.defer(ephemeral=True)
        user = str(ctx.author.id)
        def load():
            pending = list(self.user_nfts.find({"user_id": user, "status": "withdraw_pending"},
                                               {"asset_id": 1, "withdraw_to": 1}).limit(10))
            events = list(self.user_nfts.aggregate([
                {"$match": {"$or": [{"nft_history.from": user}, {"nft_history.to": user}]}},
                {"$unwind": "$nft_history"},
                {"$match": {"$or": [{"nft_history.from": user}, {"nft_history.to": user}]}},
                {"$sort": {"nft_history.at": -1}}, {"$limit": 15},
                {"$project": {"asset_id": 1, "nft_history": 1}},
            ]))
            return pending, events
        pending, events = await asyncio.to_thread(load)
        embed = discord.Embed(title="Your NFT History", description="\n".join(
            f"`{row['nft_history']['at'][:10]}` · {row['nft_history']['kind'].title()} · `{row['asset_id']}`"
            for row in events) or "No recorded NFT activity yet.")
        if pending:
            embed.add_field(name="Pending withdrawals", value="\n".join(
                f"`{row['asset_id']}` → `{row.get('withdraw_to', 'unknown')}`" for row in pending), inline=False)
        await ctx.send(embed=embed, ephemeral=True)


    @nft_group.command(name="balance", description="View your NFT collection")
    async def nft_balance(self, ctx: commands.Context):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        async with _loading_gallery(ctx, "Loading your NFTs…", "Preparing your gallery and artwork.",
                                    ephemeral=True) as message:
            refreshed = await self.refresh_deposits()
            nfts = await asyncio.to_thread(self._sync_get_user_nfts, user_id)
            from tools.nft_inventory import NFTInventoryView
            view = NFTInventoryView(ctx, nfts, self)
            view.sync_pending = not refreshed
            await _show_gallery(message, view, await view.payload())

    @nft_group.command(name="info", description="Look up a specific NFT")
    async def nft_info(self, ctx: commands.Context, asset_id: str):
        await ctx.defer(ephemeral=True)
        if not re.fullmatch(r"[1-9][0-9]{0,18}", asset_id):
            return await ctx.send("Enter a numeric WAX asset ID.", ephemeral=True)
        try:
            nft = await self.novopangea.api("/assets/" + asset_id)
        except NFTActionError as exc:
            history = await asyncio.to_thread(market.sales, self.bot.db, asset_id)
            return await ctx.send(embed=discord.Embed(title=f"NFT {asset_id} · DCORE sales",
                description=f"{exc}\n{history}", color=EMBED_COLOR), ephemeral=True)
        if str(nft.get("asset_id")) != asset_id:
            return await ctx.send("WAX could not confirm that asset ID.", ephemeral=True)
        collection = nft.get("collection") or {}
        embed = discord.Embed(title=str(nft.get("name") or "NFT")[:256], color=EMBED_COLOR)
        embed.add_field(name="Asset ID", value=asset_id)
        embed.add_field(name="Individual sales · DCORE · last 30", value=await asyncio.to_thread(
            market.sales, self.bot.db, asset_id), inline=False)
        embed.add_field(name="Collection", value=collection.get("collection_name") or "Unknown")
        embed.add_field(name="On-chain owner", value=nft.get("owner") or "Unknown")
        if image := _nft_image(nft):
            embed.set_image(url=image)
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="pending", description="Check your own pending WAX NFT deposits")
    async def nft_pending(self, ctx: commands.Context):
        await ctx.defer(ephemeral=True)
        uid = str(ctx.author.id)
        refreshed = await self.refresh_deposits()
        def pending_for_user():
            memo = self.deposits.memos.get(uid)
            return list(self.user_nfts.find({"$or": [
                {"status": "pending_claim", "user_id": None, "deposit_memo": memo},
                {"status": "blocked", "attempted_by": uid}
            ]}, {"asset_id": 1, "status": 1}).limit(10))
        pending = await asyncio.to_thread(pending_for_user)
        embed = discord.Embed(title="DCORE · Your pending NFTs", color=EMBED_COLOR)
        embed.description = ("Check `/nft balance` for confirmed deposits." if refreshed else
                             "WAX check pending. Showing stored records.")
        for row in pending:
            label = "Blocked collection · Contact support" if row["status"] == "blocked" else "Recheck with /nft claim"
            embed.add_field(name=str(row["asset_id"]), value=label, inline=False)
        if not pending:
            embed.add_field(name="No pending records", value="Missing a deposit? Use `/nft claim` with the asset ID.")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="collections", description="This vault takes any WAX collection — see what's blocked, if anything")
    async def nft_collections(self, ctx: commands.Context):
        blocked = await _load_blocked_collections(self.bot.db)
        embed = discord.Embed(
            title="🌐 Multi-Collection Vault",
            description="Any WAX AtomicAssets collection can be deposited here — no allowlist.",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        if blocked:
            embed.add_field(name="🚫 Blocked", value="\n".join(f"📁 {c}" for c in blocked), inline=False)
        else:
            embed.add_field(name="🚫 Blocked", value="None — fully open.", inline=False)
        embed.set_footer(text="DTEMPEST NFT")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.group(name="role", description="Auto-give a role to whoever owns an NFT from a collection (server admin)")
    async def nft_role_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.nft_role_list.callback(self, ctx)

    @nft_role_group.command(name="set", description="Configure an NFT holder role with a minimum count and optional template")
    @commands.has_guild_permissions(manage_guild=True, manage_roles=True)
    @commands.guild_only()
    async def nft_role_set(self, ctx: commands.Context, collection_name: str, role: discord.Role,
                           min_count: int = 1, template_id: str = None,
                           source: Literal["both", "wallet", "vault"] = "both"):
        await ctx.defer(ephemeral=True)
        collection_name = collection_name.strip().lower()
        try:
            validate_role(ctx, role)
            if not re.fullmatch(r"[a-z1-5.]{1,12}", collection_name) or not 1 <= min_count <= 10000:
                raise NFTActionError("Enter a valid WAX collection name and a minimum count from 1 to 10,000.")
            if template_id and not re.fullmatch(r"[0-9]{1,20}", template_id):
                raise NFTActionError("Enter a numeric template ID.")
            path = f"/templates/{collection_name}/{template_id}" if template_id else f"/collections/{collection_name}"
            metadata = await self.novopangea.api(path)
            if not isinstance(metadata, dict):
                raise NFTActionError("Could not validate that WAX collection or template.")
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        await asyncio.to_thread(self.bot.db["nft_guild_roles"].update_one,
            {"_id": f"{ctx.guild.id}:{collection_name}"},
            {"$set": {"guild_id": str(ctx.guild.id), "collection": collection_name,
                      "role_id": str(role.id), "min_count": min_count, "template_id": template_id,
                      "source": source, "revision": uuid4().hex, "configured_by": str(ctx.author.id),
                      "configured_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
        self.holder_roles.next_sweep = 0
        await ctx.send(f"Holder role configured: **{collection_name}** → {role.mention}. "
                       f"Minimum: {min_count} NFT(s). Source: **{source}**."
                       + (f" Template: `{template_id}`." if template_id else "")
                       + "\nExternal wallets must be verified through /nft passport link. "
                         "DCORE checks hourly and removes the role when requirements are no longer met. "
                         "Use a role dedicated to automatic eligibility.", ephemeral=True,
                       allowed_mentions=discord.AllowedMentions.none())

    @nft_role_group.command(name="check", description="Refresh your NFT holder and liquidity roles in this server")
    @commands.guild_only()
    async def nft_role_check(self, ctx: commands.Context):
        await ctx.defer(ephemeral=True)
        results = await self.holder_roles.interactive_check(str(ctx.author.id), ctx.guild.id)
        if ctx.interaction:
            await ctx.send(embed=await self.holder_roles.member_status(ctx.guild, ctx.author.id), ephemeral=True,
                           allowed_mentions=discord.AllowedMentions.none())
        else:
            await ctx.send("Role check complete. Use /nft role status to see your private results."
                           if results else "No eligibility roles are configured in this server.")

    @nft_role_group.command(name="status", description="Privately inspect your holder and liquidity checks")
    @commands.guild_only()
    async def nft_role_status(self, ctx, role: discord.Role = None):
        if not ctx.interaction:
            await ctx.send("Use /nft role status to see your results privately.")
            return
        await ctx.defer(ephemeral=True)
        embed = await self.holder_roles.member_status(ctx.guild, ctx.author.id, role.id if role else None)
        await ctx.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @nft_role_group.command(name="remove", description="Stop auto-granting a role for a collection (admin)")
    @commands.has_guild_permissions(manage_guild=True, manage_roles=True)
    async def nft_role_remove(self, ctx: commands.Context, collection_name: str):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return

        collection_name = collection_name.strip().lower()
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_guild_roles'].delete_one({"_id": f"{ctx.guild.id}:{collection_name}"})
        )

        if result.deleted_count == 0:
            await ctx.send(f"No auto-role configured for `{collection_name}` in this server.", ephemeral=True)
            return

        await ctx.send(f"🗑️ Auto-role for **{collection_name}** removed. Existing members keep the role until it's manually taken away.")
        logger.info(f"NFT auto-role removed in guild {ctx.guild.id}: {collection_name}")

    @nft_role_group.command(name="list", description="View this server's NFT auto-role config")
    async def nft_role_list(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        configs = await loop.run_in_executor(
            None,
            lambda: list(self.bot.db['nft_guild_roles'].find({"guild_id": str(ctx.guild.id)}))
        )

        embed = discord.Embed(title="🎭 NFT Auto-Roles — This Server", color=EMBED_COLOR, timestamp=datetime.now(timezone.utc))
        if not configs:
            embed.description = "None configured yet. Admins: `/nft role set <collection> <role>`."
        else:
            lines = []
            for cfg in configs:
                role = ctx.guild.get_role(int(cfg.get("role_id", 0)))
                role_text = role.mention if role else "*(role deleted)*"
                lines.append(f"📁 **{cfg.get('collection')}** → {role_text} · "
                             f"minimum {cfg.get('min_count', 1)} · source {cfg.get('source', 'vault')}"
                             + (f" · template {cfg['template_id']}" if cfg.get('template_id') else ""))
            embed.description = "\n".join(lines)[:4000]
        embed.set_footer(text="DCORE · NOVODIGITAL")
        await ctx.send(embed=embed, ephemeral=True)

    async def _sync_user_nft_roles(self, user_id: str):
        await self.holder_roles.sync_user(str(user_id))

    @tasks.loop(seconds=30)
    async def holder_role_tick(self):
        # Web purchases enqueue only after a successful MongoDB commit.
        try:
            jobs = self.bot.db["nft_role_refresh"]
            for job in await asyncio.to_thread(lambda: list(jobs.find({}).limit(10))):
                for uid in job["users"]:
                    await self._sync_user_nft_roles(uid)
                await asyncio.to_thread(jobs.delete_one, {"_id": job["_id"]})
        except Exception:
            logger.exception("Web NFT role refresh will retry")
        # Complete hourly passes in small batches; do not wait an hour between batches.
        try:
            await self.holder_roles.sweep()
        except Exception:
            logger.exception("Holder / liquidity role reconciliation failed")

    @holder_role_tick.before_loop
    async def before_holder_role_tick(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_group(name="lp_role", description="Configure roles for verified WAX Alcor liquidity providers")
    @commands.guild_only()
    async def lp_role(self, ctx):
        await self.lp_role_list.callback(self, ctx)

    @lp_role.command(name="set", description="Assign a role for an Alcor WAX pool with an optional USD principal minimum")
    @commands.has_guild_permissions(manage_guild=True, manage_roles=True)
    @commands.guild_only()
    async def lp_role_set(self, ctx, pool_id: int, role: discord.Role, min_usd: float = 0.0,
                          in_range_only: bool = False):
        await ctx.defer(ephemeral=True)
        try:
            validate_role(ctx, role)
            if pool_id < 1 or pool_id > 2**53 - 1 or not math.isfinite(min_usd) or min_usd < 0:
                raise NFTActionError("Use a positive pool ID and a non-negative USD minimum.")
            pool = await self.holder_roles.pool(pool_id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        pair = " / ".join(f"{pool[key]['symbol']}@{pool[key]['contract']}" for key in ("tokenA", "tokenB"))
        await asyncio.to_thread(self.bot.db["alcor_guild_roles"].update_one,
            {"_id": f"{ctx.guild.id}:{pool_id}"},
            {"$set": {"guild_id": str(ctx.guild.id), "pool_id": pool_id, "role_id": str(role.id),
                      "min_usd": min_usd, "in_range_only": in_range_only, "pair": pair,
                      "revision": uuid4().hex, "configured_by": str(ctx.author.id)}}, upsert=True)
        self.holder_roles.position_cache.pop(str(pool_id), None)
        self.holder_roles.next_sweep = 0
        await ctx.send(f"Liquidity role configured: pool **{pool_id} · {pair}** → {role.mention}.\n"
                       f"Minimum principal: **{min_usd:g} USD**, excluding unclaimed fees. "
                       f"In-range positions only: **{in_range_only}**.\n"
                       "Every hour, DCORE checks open positions owned by the WAX account verified in your passport. "
                       "The role is removed when the configured liquidity requirements are no longer met. "
                       "Use /lp_role check to refresh your roles. Use a dedicated eligibility role.",
                       ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @lp_role.command(name="remove", description="Stop managing this pool's role; members keep their existing roles")
    @commands.has_guild_permissions(manage_guild=True, manage_roles=True)
    @commands.guild_only()
    async def lp_role_remove(self, ctx, pool_id: int):
        result = await asyncio.to_thread(self.bot.db["alcor_guild_roles"].delete_one,
                                         {"_id": f"{ctx.guild.id}:{pool_id}"})
        await ctx.send("Liquidity rule removed. Existing roles are kept for manual management."
                       if result.deleted_count else "No rule for that pool in this server.", ephemeral=True)

    @lp_role.command(name="list", description="View this server's WAX Alcor liquidity role requirements")
    @commands.guild_only()
    async def lp_role_list(self, ctx):
        await ctx.defer(ephemeral=True)
        rules = await asyncio.to_thread(lambda: list(self.bot.db["alcor_guild_roles"].find(
            {"guild_id": str(ctx.guild.id)}).limit(30)))
        lines = [f"Pool **{row['pool_id']}** · {row.get('pair', '')} → <@&{row['role_id']}> · "
                 f"minimum {row.get('min_usd', 0):g} USD · in-range only: {row.get('in_range_only', False)}"
                 for row in rules]
        await ctx.send("\n".join(lines)[:1900] or "No liquidity roles configured.", ephemeral=True,
                       allowed_mentions=discord.AllowedMentions.none())

    @lp_role.command(name="check", description="Refresh your NFT holder and liquidity roles in this server")
    @commands.guild_only()
    async def lp_role_check(self, ctx):
        await self.nft_role_check.callback(self, ctx)

    @lp_role.command(name="status", description="Privately inspect your holder and liquidity checks")
    @commands.guild_only()
    async def lp_role_status(self, ctx, role: discord.Role = None):
        await self.nft_role_status.callback(self, ctx, role)

    @nft_group.command(name="block", description="Block an NFT collection from being credited (bot owner only)", with_app_command=False)
    async def nft_block_collection(self, ctx: commands.Context, collection_name: str):
        """Add a collection to the DB-based blocklist. Bot owner only — this
        isn't a per-server setting, it affects every server the bot is in."""
        if not self._is_bot_owner(ctx.author.id):
            return
        await ctx.defer(ephemeral=True)
        collection_name = collection_name.strip().lower()
        if not collection_name:
            await ctx.send("Collection name can't be empty.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_config'].find_one({"_id": "blocked_collections"})
        )

        current = doc.get("collections", []) if doc else []
        if collection_name in current:
            await ctx.send(f"`{collection_name}` is already blocked.", ephemeral=True)
            return

        current.append(collection_name)
        await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_config'].update_one(
                {"_id": "blocked_collections"},
                {"$set": {"collections": current}},
                upsert=True
            )
        )

        self._blocked_collections = await _load_blocked_collections(self.bot.db)

        embed = discord.Embed(
            title="🚫 Collection Blocked",
            description=f"`{collection_name}` will no longer be credited on deposit.",
            color=WARNING_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Total Blocked", value=str(len(self._blocked_collections)), inline=True)
        embed.add_field(name="List", value=", ".join(self._blocked_collections), inline=False)
        embed.set_footer(text="DTEMPEST NFT Admin")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="unblock", description="Unblock a previously blocked NFT collection (bot owner only)", with_app_command=False)
    async def nft_unblock_collection(self, ctx: commands.Context, collection_name: str):
        """Remove a collection from the DB-based blocklist. Bot owner only —
        same reasoning as /nft block, this is global, not per-server."""
        if not self._is_bot_owner(ctx.author.id):
            return
        await ctx.defer(ephemeral=True)
        collection_name = collection_name.strip().lower()
        if not collection_name:
            await ctx.send("Collection name can't be empty.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_config'].find_one({"_id": "blocked_collections"})
        )

        current = doc.get("collections", []) if doc else []
        if collection_name not in current:
            await ctx.send(f"`{collection_name}` isn't blocked (it may come from an env var instead).", ephemeral=True)
            return

        current.remove(collection_name)
        await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_config'].update_one(
                {"_id": "blocked_collections"},
                {"$set": {"collections": current}},
                upsert=True
            )
        )

        self._blocked_collections = await _load_blocked_collections(self.bot.db)

        embed = discord.Embed(
            title="✅ Collection Unblocked",
            description=f"`{collection_name}` can be deposited again.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Total Blocked", value=str(len(self._blocked_collections)), inline=True)
        embed.add_field(name="List", value=", ".join(self._blocked_collections) if self._blocked_collections else "None", inline=False)
        embed.set_footer(text="DTEMPEST NFT Admin")
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(NFTWallet(bot))
