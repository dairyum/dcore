import discord
from discord.ext import commands, tasks
from discord.ui import Button, View
import aiohttp
import asyncio
import os
import sys
import logging
import random
import re
import ssl
import certifi
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from price import get_token_price
from cogs.mine import create_onchain_tx

load_dotenv()

logger = logging.getLogger(__name__)

try:
    import pyntelope
    PNYTELOPE_AVAILABLE = True
except ImportError:
    PNYTELOPE_AVAILABLE = False
    logger.warning("pyntelope not installed - automatic NFT transfers disabled")

ssl_context = ssl.create_default_context(cafile=certifi.where())

WAX_ACCOUNT = "tempestgame1"
WAX_NFT_CONTRACT = "atomicassets"
WAX_PRIVATE_KEY = os.getenv("WAX_PRIVATE_KEY", "")

# Multi-collection by design: this is a general WAX NFT vault, not tied to
# one project — ANY AtomicAssets collection can be deposited. NFT_BLOCKED_COLLECTIONS
# is just an opt-in safety valve for admins to reject specific bad-actor
# collections (spam/scam mints) if that's ever needed; empty by default.
NFT_BLOCKED_COLLECTIONS = [c.strip() for c in os.getenv("NFT_BLOCKED_COLLECTIONS", "").split(",") if c.strip()]


async def _load_blocked_collections(db) -> list:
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

DEPOSIT_TIMEOUT_MINUTES = 5
VERIFICATION_INTERVAL = 30

# Only transfers newer than this count toward "pending deposit" matching —
# without it, every 60s poll re-scanned the account's last ~100 lifetime
# transfers (including deposits from months ago, long since claimed or
# withdrawn) and logged them as "pending", which was pure noise since a real
# deposit is only ever valid for DEPOSIT_TIMEOUT_MINUTES anyway.
NFT_TRANSFER_LOOKBACK_SECONDS = 30 * 60

# An RPC that just failed (timeout, DNS failure, 5xx) is skipped for this
# long on the NEXT call instead of being retried first every single time —
# one dead endpoint in the list no longer means paying its full timeout on
# every collection, every 60s poll, forever. It's still retried after the
# cooldown in case it comes back.
RPC_FAIL_COOLDOWN_SECONDS = 300
_rpc_cooldown_until = {}


def _rpc_candidates(rpc_list):
    """Same endpoints, healthy ones first — a recently-failed endpoint is
    pushed to the back instead of removed, so it's naturally retried once
    every other endpoint has also been tried (or once its cooldown expires)."""
    import time
    now = time.time()
    ready = [r for r in rpc_list if _rpc_cooldown_until.get(r, 0) <= now]
    cooling = [r for r in rpc_list if _rpc_cooldown_until.get(r, 0) > now]
    return ready + cooling


def _rpc_mark_failed(rpc):
    import time
    _rpc_cooldown_until[rpc] = time.time() + RPC_FAIL_COOLDOWN_SECONDS


def _rpc_mark_ok(rpc):
    _rpc_cooldown_until.pop(rpc, None)

EMBED_COLOR = discord.Color.from_rgb(255, 20, 147)
SUCCESS_COLOR = discord.Color.from_rgb(87, 242, 135)
ERROR_COLOR = discord.Color.from_rgb(255, 107, 107)
WARNING_COLOR = discord.Color.from_rgb(255, 193, 7)


def generate_memo(length: int = 8) -> str:
    return ''.join([str(random.randint(0, 9)) for _ in range(length)])


def format_time_remaining(seconds: float) -> str:
    total_seconds = int(seconds)
    days = total_seconds // (24 * 3600)
    total_seconds %= (24 * 3600)
    hours = total_seconds // 3600
    total_seconds %= 3600
    minutes = total_seconds // 60
    secs = total_seconds % 60

    time_parts = []
    if days > 0:
        time_parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours > 0:
        time_parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes > 0:
        time_parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs > 0 or (days == 0 and hours == 0 and minutes == 0):
        time_parts.append(f"{secs} second{'s' if secs != 1 else ''}")

    if len(time_parts) == 1:
        return time_parts[0]
    elif len(time_parts) == 2:
        return f"{time_parts[0]} and {time_parts[1]}"
    else:
        return f"{time_parts[0]}, {time_parts[1]}, and {time_parts[2]}"


def parse_airdrop_duration(duration_str: str) -> int:
    """Same Xs/Xm/Xh grammar as the token /airdrop command, kept local so
    this cog doesn't depend on load order with cogs/airdrop.py."""
    if not re.match(r'^\d+[smh]$', duration_str):
        raise ValueError("Invalid duration. Use Xs, Xm, or Xh (e.g., 30s, 5m, 2h).")
    unit = duration_str[-1]
    value = int(duration_str[:-1])
    return value * {'s': 1, 'm': 60, 'h': 3600}[unit]


class NFTDepositManager:
    """Generates the deposit memo and shows it immediately — no extra
    button click needed — then polls in the background and follows up
    on the same ctx once something arrives (or times out)."""

    def __init__(self, bot, ctx: commands.Context, user_id: str, db, blocked_collections: list):
        self.bot = bot
        self.ctx = ctx
        self.user_id = user_id
        self.db = db
        self.blocked_collections = blocked_collections

    async def _get_blocked_collections(self) -> list:
        """Dynamically load blocked collections, merging DB and env."""
        return await _load_blocked_collections(self.db)

    async def start(self):
        loop = asyncio.get_event_loop()
        pending = await loop.run_in_executor(
            None,
            lambda: self.db['nft_pending_deposits'].find_one({
                'user_id': self.user_id,
                'status': 'pending'
            })
        )

        if pending:
            expiration = datetime.fromisoformat(pending['expiration_time'])
            now = datetime.now(timezone.utc)
            if expiration > now:
                remaining = (expiration - now).total_seconds()
                memo = pending['memo']
                embed = discord.Embed(
                    title="📥 NFT Deposit (still pending)",
                    description=(
                        f"You already have an active deposit memo — send your NFT(s) from "
                        f"**any WAX wallet** to:\n **`{WAX_ACCOUNT}`**\n\n"
                        f"**Memo:** **`{memo}`**\n\n"
                        f"⏳ Time left: **{format_time_remaining(remaining)}**"
                    ),
                    color=discord.Color.gold(),
                    timestamp=datetime.now(timezone.utc)
                )
                embed.set_footer(text="Checking automatically...")
                await self.ctx.send(embed=embed, ephemeral=True)
                return
            else:
                await loop.run_in_executor(
                    None,
                    lambda: self.db['nft_pending_deposits'].delete_many({
                        'user_id': self.user_id,
                        'status': 'pending'
                    })
                )

        memo = generate_memo()
        expiration_time = datetime.now(timezone.utc) + timedelta(minutes=DEPOSIT_TIMEOUT_MINUTES)

        await loop.run_in_executor(
            None,
            lambda: self.db['nft_pending_deposits'].update_one(
                {'user_id': self.user_id},
                {'$set': {
                    'memo': memo,
                    'bot_wax_address': WAX_ACCOUNT,
                    'expiration_time': expiration_time.isoformat(),
                    'status': 'pending'
                }},
                upsert=True
            )
        )

        logger.info(f"Generated deposit memo {memo} for user {self.user_id}")

        embed = discord.Embed(
            title="📥 NFT Deposit",
            description=(
                f"Send your NFT(s) from **any WAX wallet** to:\n"
                f" **`{WAX_ACCOUNT}`**\n\n"
                f"**Memo:** **`{memo}`**\n\n"
                f"You have **{DEPOSIT_TIMEOUT_MINUTES} minutes** to send it.\n\n"
                f"🌐 **Any WAX collection accepted** — mix and match, this vault isn't picky.\n\n"
                f"⚠️ Use the exact 8-digit memo above — that's how we know it's yours, no matter which wallet you send from.\n"
                f"⚠️ You can send more than one NFT in the same transfer."
            ),
            color=discord.Color.gold(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text="Checking automatically...")

        await self.ctx.send(embed=embed, ephemeral=True)

        self.bot.loop.create_task(self.verify_deposit(self.user_id, memo))

    async def verify_deposit(self, user_id: str, memo: str):
        await asyncio.sleep(VERIFICATION_INTERVAL)
        max_attempts = (DEPOSIT_TIMEOUT_MINUTES * 60) // VERIFICATION_INTERVAL
        loop = asyncio.get_event_loop()

        for attempt in range(max_attempts):
            try:
                pending = await loop.run_in_executor(
                    None,
                    lambda: self.db['nft_pending_deposits'].find_one({
                        'user_id': user_id,
                        'memo': memo,
                        'status': 'pending'
                    })
                )

                if not pending:
                    logger.info(f"No pending deposit found for user {user_id}")
                    return

                blocked_collections = await self._get_blocked_collections()

                deposited_assets = []
                blocked_assets = []

                # One query, no collection AND no sender filter — like the
                # WAX token deposit system, the memo alone identifies whose
                # deposit this is. The user can send from whichever WAX
                # wallet actually holds the NFT; nothing here needs to know
                # or match that address in advance.
                transfers = None
                for rpc in _rpc_candidates(WAX_NFT_RPC):
                    try:
                        url = f'{rpc}/transfers?recipient={WAX_ACCOUNT}&memo={memo}&page=1&limit=50'
                        async with aiohttp.ClientSession(
                            connector=aiohttp.TCPConnector(ssl=ssl_context),
                            timeout=aiohttp.ClientTimeout(total=20)
                        ) as session:
                            async with session.get(url) as response:
                                if response.status == 200:
                                    data = await response.json()
                                    if data and 'data' in data:
                                        _rpc_mark_ok(rpc)
                                        transfers = data['data']
                                        break
                                _rpc_mark_failed(rpc)
                    except Exception as e:
                        logger.warning(f"NFT deposit verification error on {rpc}: {e}")
                        _rpc_mark_failed(rpc)
                        continue

                for transfer in (transfers or []):
                    if not (transfer['recipient_name'] == WAX_ACCOUNT and
                            transfer['memo'] == memo):
                        continue

                    for asset in transfer.get('assets', []):
                        asset_id = asset.get('asset_id')
                        if not asset_id:
                            continue

                        template_id = str(asset.get('template', {}).get('template_id', '0'))
                        nft_name = asset.get('name', 'Unnamed NFT')
                        collection = asset.get('collection', {}).get('collection_name', 'unknown')
                        collection_display = asset.get('collection', {}).get('name') or collection

                        if collection in blocked_collections:
                            # The on-chain transfer already happened — there's
                            # no undoing that — so this still gets a record
                            # (status "blocked", no user_id/ownership) instead
                            # of vanishing with zero trace. An admin can
                            # unblock the collection or hand it back manually.
                            logger.warning(f"NFT {asset_id} from blocked collection {collection} received, not assigned to a user")
                            await loop.run_in_executor(
                                None,
                                lambda: self.db['user_nfts'].update_one(
                                    {"asset_id": str(asset_id)},
                                    {"$set": {
                                        'asset_id': str(asset_id),
                                        'name': nft_name,
                                        'collection': collection,
                                        'collection_display': collection_display,
                                        'status': 'blocked',
                                        'deposited_at': datetime.now(timezone.utc).isoformat(),
                                        'attempted_by': user_id,
                                        'deposit_memo': memo,
                                    }},
                                    upsert=True
                                )
                            )
                            blocked_assets.append({'name': nft_name, 'collection': collection_display})
                            continue

                        already_deposited = await loop.run_in_executor(
                            None,
                            lambda aid=str(asset_id): self.db['user_nfts'].find_one({"asset_id": aid})
                        )

                        if already_deposited:
                            logger.info(f"NFT {asset_id} already deposited, skipping")
                            continue

                        nft_data = {
                            'asset_id': str(asset_id),
                            'template_id': template_id,
                            'name': nft_name,
                            'collection': collection,
                            'collection_display': collection_display,
                            'image': (asset.get('data') or {}).get('img') or (asset.get('data') or {}).get('image'),
                            'deposited_at': datetime.now(timezone.utc).isoformat(),
                            'user_id': user_id,
                            'status': 'deposited',
                            'deposit_memo': memo
                        }

                        await loop.run_in_executor(
                            None,
                            lambda: self.db['user_nfts'].update_one(
                                {"asset_id": str(asset_id)},
                                {"$set": nft_data},
                                upsert=True
                            )
                        )

                        deposited_assets.append(nft_data)
                        logger.info(f"NFT deposited: User={user_id}, Asset={asset_id}, Collection={collection}")

                if deposited_assets:
                    wallet_cog = self.bot.get_cog("NFTWallet")
                    if wallet_cog:
                        await wallet_cog._sync_user_nft_roles(user_id)
                        for nft_data in deposited_assets:
                            await wallet_cog._log_nft_deposit(nft_data, user_id)

                if deposited_assets or blocked_assets:
                    await loop.run_in_executor(
                        None,
                        lambda: self.db['nft_pending_deposits'].update_one(
                            {'user_id': user_id, 'memo': memo},
                            {'$set': {'status': 'completed'}}
                        )
                    )

                    try:
                        count = len(deposited_assets)
                        if count == 0:
                            msg = "🚫 **Nothing credited.** Every NFT in that transfer was from a blocked collection."
                        elif count == 1:
                            a = deposited_assets[0]
                            msg = (
                                f"✅ **Deposit complete!**\n\n"
                                f"📦 {a['name']}\n"
                                f"🏷️ Asset: `{a['asset_id']}`\n"
                                f"📁 Collection: **{a['collection_display']}**"
                            )
                        else:
                            lines = [f"✅ **{count} NFTs deposited!**\n"]
                            for a in deposited_assets[:10]:
                                lines.append(f"📦 {a['name']} — `{a['asset_id']}` ({a['collection_display']})")
                            if count > 10:
                                lines.append(f"...and {count - 10} more")
                            msg = "\n".join(lines)

                        if blocked_assets:
                            msg += (
                                f"\n\n🚫 {len(blocked_assets)} NFT(s) came from a blocked collection — "
                                f"they arrived but were **not** credited to you. Contact an admin."
                            )

                        await self.ctx.send(msg, ephemeral=True)
                    except Exception as e:
                        logger.error(f"Error sending followup: {e}")

                    return

            except Exception as e:
                logger.error(f"Error verifying deposit (attempt {attempt + 1}): {e}")
                await asyncio.sleep(VERIFICATION_INTERVAL)
                continue

            await asyncio.sleep(VERIFICATION_INTERVAL)

        await loop.run_in_executor(
            None,
            lambda: self.db['nft_pending_deposits'].delete_one({'user_id': user_id, 'memo': memo})
        )
        logger.info(f"Deposit timeout for user {user_id} with memo {memo}")

        try:
            await self.ctx.send(
                f"⏰ **Timed out.** No deposit seen within {DEPOSIT_TIMEOUT_MINUTES} minutes — try again.",
                ephemeral=True
            )
        except Exception as e:
            logger.error(f"Error sending timeout message: {e}")


IPFS_GATEWAY = "https://ipfs.io/ipfs/"


def _nft_image(nft_data: dict):
    """Both deposit paths store the asset's image slightly differently —
    the interactive one under 'image', the background poller under the raw
    asset blob's nested data.data.img — so check both instead of picking one
    and missing half. AtomicAssets stores images as bare IPFS CIDs, not full
    URLs, so a plain CID needs a gateway prefix before Discord can render it."""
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

    def __init__(self, ctx, nfts: list, per_page: int = 9):
        super().__init__(timeout=180)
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

        pending_count = sum(1 for n in self.nfts if n.get("status") == "pending_claim")

        embed = discord.Embed(
            title=f"🎨 Your NFTs ({len(self.nfts)})",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        if pending_count:
            embed.description = f"⏳ {pending_count} awaiting claim — use `/nft pending` to see them."

        thumb = next((_nft_image(n) for n in page_nfts if _nft_image(n)), None)
        if thumb:
            embed.set_thumbnail(url=thumb)

        for nft_data in page_nfts:
            status = nft_data.get("status", "")
            status_emoji = "⏳" if status == "pending_claim" else "✅"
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


class NFTMarketPaginationView(View):
    """Browsing the marketplace isn't gated to one user like /nft balance —
    anyone can page through active listings, so there's no _check_user here."""

    def __init__(self, listings: list, per_page: int = 6):
        super().__init__(timeout=180)
        self.listings = listings
        self.per_page = per_page
        self.current_page = 0
        self.total_pages = max(1, (len(listings) + per_page - 1) // per_page)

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

    def get_embed_for_page(self, page: int) -> discord.Embed:
        start = page * self.per_page
        page_listings = self.listings[start:start + self.per_page]

        embed = discord.Embed(
            title=f"🛒 NFT Marketplace ({len(self.listings)} listed)",
            description="Buy with `/nft buy <asset_id>` — sell yours with `/nft sell`.",
            color=EMBED_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        thumb = next((_nft_image(n) for n in page_listings if _nft_image(n)), None)
        if thumb:
            embed.set_thumbnail(url=thumb)

        for nft_data in page_listings:
            collection = nft_data.get("collection_display") or nft_data.get("collection", "Unknown")
            price = nft_data.get("list_price")
            token = nft_data.get("list_token")
            embed.add_field(
                name=f"🎨 {nft_data.get('name', 'Unnamed')[:100]}",
                value=(
                    f"📁 {collection}\n"
                    f"💰 **{price} {token}**\n"
                    f"👤 <@{nft_data.get('user_id')}>\n"
                    f"`{nft_data.get('asset_id')}`"
                ),
                inline=True
            )

        embed.set_footer(text=f"DTEMPEST NFT Market • Page {page + 1}/{self.total_pages}")
        return embed

    async def _safe_edit(self, interaction: discord.Interaction):
        embed = self.get_embed_for_page(self.current_page)
        try:
            await interaction.response.edit_message(embed=embed, view=self)
        except discord.InteractionResponded:
            await interaction.edit_original_response(embed=embed, view=self)
        except discord.NotFound:
            pass

    async def prev_page(self, interaction: discord.Interaction):
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await self._safe_edit(interaction)

    async def next_page(self, interaction: discord.Interaction):
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await self._safe_edit(interaction)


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
        self.processed_nft_transfers = set()
        self.last_checked_block = 0
        self._blocked_collections = NFT_BLOCKED_COLLECTIONS
        self.check_nft_deposits.start()
        self.bot.loop.create_task(self._resume_nft_airdrops())
        logger.info("NFT Wallet System initialized — multi-collection (any WAX collection accepted)")

        if not WAX_PRIVATE_KEY:
            logger.warning("WAX_PRIVATE_KEY not found in environment - automatic withdrawals disabled")
        else:
            logger.info("WAX_PRIVATE_KEY found - automatic withdrawals enabled")

    def _is_bot_owner(self, user_id) -> bool:
        # discord.py's commands.is_owner() depends on bot.owner_id/owner_ids
        # being set (or falls back to whatever Discord's Developer Portal
        # says owns the app), neither of which is configured here — same gap
        # already fixed the same way for /healthcheck and friends elsewhere
        # in this bot. Check against the actual owner IDs directly instead.
        return str(user_id) == str(getattr(self.bot, "admin_id", "")) or str(user_id) == "1336351686167629967"

    async def cog_load(self):
        self._blocked_collections = await _load_blocked_collections(self.bot.db)
        if self._blocked_collections:
            logger.info(f"NFT Wallet System loaded — blocked collections: {self._blocked_collections}")
        else:
            logger.info("NFT Wallet System loaded — no blocked collections, fully open")

    async def cog_unload(self):
        self.check_nft_deposits.cancel()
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

    async def _make_api_call(self, url: str, payload: dict):
        for rpc in _rpc_candidates(WAX_NFT_RPC):
            try:
                full_url = f"{rpc}{url}" if not url.startswith("http") else url
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                    async with session.post(full_url, json=payload) as resp:
                        if resp.status == 200:
                            _rpc_mark_ok(rpc)
                            return await resp.json()
                        _rpc_mark_failed(rpc)
            except Exception as e:
                logger.warning(f"WAX API error on {rpc}: {e}")
                _rpc_mark_failed(rpc)
                continue
        return None

    async def _get_account_nfts(self, account: str, collection_filter: str = None):
        endpoint = "/assets"
        payload = {
            "owner": account,
            # No pagination here — if the bot's holdings in one collection
            # ever exceeded this, older assets silently stopped showing up
            # in the background reconciliation loop. The API accepts up to
            # 1000/page (confirmed live), which comfortably covers even a
            # single 100+ NFT deposit of the same template.
            "limit": 1000,
            "order": "desc",
            "sort": "created"
        }

        if collection_filter:
            payload["collection_name"] = collection_filter

        for rpc in _rpc_candidates(WAX_NFT_RPC):
            try:
                url = f"{rpc}{endpoint}"
                logger.debug(f"Querying NFT API: {url} with owner: {account}, collection: {collection_filter}")
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                    async with session.get(url, params=payload) as resp:
                        logger.debug(f"NFT API response status: {resp.status}")
                        if resp.status == 200:
                            data = await resp.json()
                            if "data" in data:
                                _rpc_mark_ok(rpc)
                                logger.debug(f"Found {len(data['data'])} NFTs in account {account} via {rpc}")
                                return data["data"]
                        _rpc_mark_failed(rpc)
            except Exception as e:
                logger.warning(f"WAX NFT API error on {rpc}: {e}")
                _rpc_mark_failed(rpc)
                continue

        logger.error("All NFT API endpoints failed")
        return []

    async def _get_nft_transfers(self, account: str, collection_filter: str = None):
        endpoint = "/transfers"
        payload = {
            "recipient": account,
            # Unlike /assets, this endpoint hard-caps at 100 (confirmed live —
            # anything higher is a 400). Not a problem for a single large
            # deposit though: one transfer of 100 NFTs is still just ONE
            # transfer record here, however many assets it carries.
            "limit": 100,
            "order": "desc",
            "sort": "created"
        }

        if collection_filter:
            payload["collection_name"] = collection_filter

        for rpc in _rpc_candidates(WAX_NFT_RPC):
            try:
                url = f"{rpc}{endpoint}"
                logger.debug(f"Querying NFT Transfers API: {url}")
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                    async with session.get(url, params=payload) as resp:
                        logger.debug(f"NFT Transfers API response status: {resp.status}")
                        if resp.status == 200:
                            data = await resp.json()
                            if "data" in data:
                                _rpc_mark_ok(rpc)
                                return data["data"]
                        _rpc_mark_failed(rpc)
            except Exception as e:
                logger.warning(f"WAX NFT transfers API error on {rpc}: {e}")
                _rpc_mark_failed(rpc)
                continue

        logger.error("All NFT Transfers API endpoints failed")
        return []

    def _sync_update_nft(self, asset_id: str, data: dict):
        if self.user_nfts is not None:
            self.user_nfts.update_one({"asset_id": asset_id}, {"$set": data}, upsert=True)

    def _sync_get_user(self, user_id: str):
        return self.wallets.find_one({"user_id": user_id})

    def _get_balance(self, wallet, token):
        if not wallet:
            return 0.0
        return wallet.get(token, wallet.get('balances', {}).get(token, 0.0))

    def _sync_get_user_nfts(self, user_id: str):
        if self.user_nfts is not None:
            result = list(self.user_nfts.find({"user_id": user_id}))
            return result if result else []
        return []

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

    @tasks.loop(seconds=60)
    async def check_nft_deposits(self):
        if not self.bot.is_ready():
            return

        self._blocked_collections = await _load_blocked_collections(self.bot.db)
        logger.debug("Checking NFT deposits...")

        loop = asyncio.get_event_loop()

        try:
            existing_asset_ids = set()
            if self.user_nfts is not None:
                try:
                    existing_nfts = await loop.run_in_executor(
                        None,
                        lambda: list(self.user_nfts.find({}, {"asset_id": 1}))
                    )
                    existing_asset_ids = {str(nft["asset_id"]) for nft in existing_nfts if "asset_id" in nft}
                    logger.debug(f"Already have {len(existing_asset_ids)} NFTs in database")
                except Exception as e:
                    logger.error(f"Error getting existing NFTs: {e}")

            asset_id_to_memo = {}
            transfer_count = 0
            cutoff_ms = (datetime.now(timezone.utc).timestamp() - NFT_TRANSFER_LOOKBACK_SECONDS) * 1000

            # One call, no collection filter — any WAX collection is fair game.
            actions = await self._get_nft_transfers(WAX_ACCOUNT)

            for transfer in actions:
                try:
                    # Deposits are only ever valid for DEPOSIT_TIMEOUT_MINUTES
                    # — a transfer older than the lookback window is history,
                    # not something actively pending, no matter how its memo
                    # looks. Without this, months-old already-processed
                    # transfers kept getting re-scanned and logged every poll.
                    # Results are sorted newest-first (order=desc), so once
                    # we hit one that's too old, every transfer after it
                    # in this page is too, and we're done.
                    created_ms = float(transfer.get("created_at_time", 0) or 0)
                    if created_ms < cutoff_ms:
                        break

                    memo = str(transfer.get("memo", "")).strip()
                    is_valid_memo = len(memo) == 8 and memo.isdigit()

                    if is_valid_memo and "assets" in transfer:
                        for asset in transfer["assets"]:
                            aid = str(asset.get("asset_id"))
                            if aid:
                                asset_id_to_memo[aid] = memo
                                transfer_count += 1
                except Exception as e:
                    logger.warning(f"Error processing transfer action: {e}")
                    continue

            if transfer_count > 0:
                logger.info(f"NFT: {transfer_count} pending transfer(s) found (last {NFT_TRANSFER_LOOKBACK_SECONDS // 60}m)")

            new_deposits = 0

            # Same here — one call across every collection the bot's wallet
            # currently holds anything in.
            nfts = await self._get_account_nfts(WAX_ACCOUNT)

            for nft in (nfts or []):
                asset_id = str(nft.get("asset_id"))

                if asset_id in existing_asset_ids:
                    continue

                nft_name = nft.get("name") or "Unnamed NFT"
                collection_obj = nft.get("collection", {}) or {}
                collection = collection_obj.get("collection_name") or collection_obj.get("name") or "unknown"
                collection_display = collection_obj.get("name") or collection

                is_blocked = collection in self._blocked_collections

                owner_id = None
                found_memo = asset_id_to_memo.get(asset_id)

                if found_memo and self.wallets is not None:
                    user_doc = await loop.run_in_executor(
                        None,
                        lambda: self.wallets.find_one({"wax_memo": found_memo})
                    )

                    if user_doc:
                        owner_id = str(user_doc["user_id"])

                nft_data = {
                    "asset_id": asset_id,
                    "name": nft_name,
                    "collection": collection,
                    "collection_display": collection_display,
                    "owner": WAX_ACCOUNT,
                    "user_id": None,
                    "status": "pending_claim",
                    "deposited_at": datetime.now(timezone.utc).isoformat(),
                    "data": nft
                }

                if is_blocked:
                    # Already transferred on-chain — record it as blocked
                    # rather than silently ignoring it, same as the
                    # interactive deposit path.
                    nft_data["status"] = "blocked"
                    if found_memo:
                        nft_data["attempted_by"] = owner_id
                elif owner_id:
                    nft_data["user_id"] = owner_id
                    nft_data["status"] = "deposited"
                    nft_data["deposit_memo"] = found_memo

                await loop.run_in_executor(None, self._sync_update_nft, asset_id, nft_data)

                self.processed_nft_transfers.add(asset_id)
                new_deposits += 1

                if is_blocked:
                    logger.warning(f"NFT pending_claim skipped — blocked collection: {collection} ({asset_id})")
                elif owner_id:
                    logger.info(f"NFT deposited: {nft_name} ({asset_id}) -> user {owner_id}")
                    try:
                        await self._notify_user(int(owner_id), nft_name, asset_id, "Deposit")
                    except Exception as e:
                        logger.error(f"Error notifying user: {e}")
                    try:
                        await self._sync_user_nft_roles(owner_id)
                    except Exception as e:
                        logger.error(f"Error syncing NFT auto-roles: {e}")
                    try:
                        await self._log_nft_deposit(nft_data, owner_id)
                    except Exception as e:
                        logger.error(f"Error logging NFT deposit: {e}")
                else:
                    logger.info(f"NFT pending claim: {asset_id}")

            if new_deposits > 0:
                logger.info(f"NFT: processed {new_deposits} new deposit(s)")
            else:
                logger.debug("NFT: no new deposits")

        except Exception as e:
            logger.error(f"Error checking NFT deposits: {e}")
            import traceback
            traceback.print_exc()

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
                    "`/nft deposit` - Get a deposit memo\n"
                    "`/nft balance` - View your NFTs\n"
                    "`/nft withdraw` - Send an NFT out\n"
                    "`/nft claim` - Claim an unassigned deposit\n"
                    "`/nft info` - Look up an NFT\n"
                    "`/nft pending` - See unclaimed deposits\n"
                    "`/nft collections` - Any collection welcome (see blocked list)\n"
                    "`/nft sell` - List one of your NFTs for sale\n"
                    "`/nft unlist` - Cancel your listing\n"
                    "`/nft market` - Browse NFTs for sale\n"
                    "`/nft buy` - Buy a listed NFT\n"
                    "`/nft airdrop` - Raffle off one of your NFTs"
                ),
                color=EMBED_COLOR
            )
            embed.set_footer(text="DTEMPEST NFT")
            await ctx.send(embed=embed)

    @nft_group.command(name="deposit", description="Get your WAX NFT deposit memo")
    async def nft_deposit(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        await ctx.defer(ephemeral=True)

        manager = NFTDepositManager(
            bot=self.bot,
            ctx=ctx,
            user_id=user_id,
            db=self.bot.db,
            blocked_collections=await _load_blocked_collections(self.bot.db)
        )
        await manager.start()

    @nft_group.command(name="claim", description="Claim a pending NFT deposit")
    async def nft_claim(self, ctx: commands.Context, asset_id: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()

        nft = await loop.run_in_executor(
            None,
            lambda: self.user_nfts.find_one({"asset_id": asset_id, "status": "pending_claim"})
        )

        if not nft:
            embed = discord.Embed(title="❌ Not Found", description=f"No pending NFT: {asset_id}", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        user_doc = await loop.run_in_executor(None, self._sync_get_user, user_id)
        user_memo = user_doc.get("wax_memo", "") if user_doc else ""
        nft_memo = nft.get("deposit_memo", "")

        if not user_memo or user_memo != nft_memo:
            embed = discord.Embed(
                title="❌ Cannot Claim",
                description="This NFT isn't linked to your wallet — only whoever deposited it can claim it.",
                color=ERROR_COLOR
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
            {"asset_id": asset_id},
            {"$set": {"user_id": user_id, "owner": user_id, "status": "claimed", "claimed_at": datetime.now(timezone.utc).isoformat()}}
        ))
        await self._sync_user_nft_roles(user_id)

        embed = discord.Embed(
            title="✅ Claimed!",
            description=f"You now own: **{nft.get('name', 'Unnamed NFT')}**",
            color=SUCCESS_COLOR
        )
        embed.add_field(name="Asset ID", value=f"```{asset_id}```", inline=False)
        embed.add_field(name="Collection", value=nft.get("collection", "Unknown"), inline=True)
        embed.set_footer(text="DTEMPEST NFT")
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="withdraw", description="Send an NFT to an external WAX wallet")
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

        transfer_result = await self._transfer_nft_atomic(
            asset_id=asset_id,
            from_account=WAX_ACCOUNT,
            to_account=wax_address,
            memo=f"Withdrawal for user {user_id}"
        )

        if transfer_result.get("success"):
            transaction_id = transfer_result.get("transaction_id", "N/A")

            await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
                {"asset_id": asset_id, "user_id": user_id},
                {"$set": {
                    "status": "withdrawn",
                    "withdraw_to": wax_address,
                    "withdrawn_at": datetime.now(timezone.utc).isoformat(),
                    "transaction_id": transaction_id
                }}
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
            await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
                {"asset_id": asset_id, "user_id": user_id},
                {"$set": {
                    "status": "withdraw_pending",
                    "withdraw_to": wax_address,
                    "withdraw_requested_at": datetime.now(timezone.utc).isoformat()
                }}
            ))

            embed = discord.Embed(
                title="📤 Queued",
                description="Couldn't send automatically — queued for manual processing by an admin.",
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
    async def nft_sell(self, ctx: commands.Context, asset_id: str, price: float, token: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        if price <= 0:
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
                }},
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
                {"$set": {"status": "deposited"}, "$unset": {"list_price": "", "list_token": "", "listed_at": ""}},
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
    async def nft_market(self, ctx: commands.Context, collection: str = None):
        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        await ctx.defer()
        loop = asyncio.get_event_loop()
        query = {"status": "market_locked"}
        if collection:
            query["collection"] = collection.lower()

        listings = await loop.run_in_executor(None, lambda: list(self.user_nfts.find(query).sort("listed_at", -1)))

        if not listings:
            suffix = f" in collection `{collection}`" if collection else ""
            await ctx.send(f"📭 No NFTs currently listed for sale{suffix}.")
            return

        view = NFTMarketPaginationView(listings)
        await ctx.send(embed=view.get_embed_for_page(0), view=view)

    @nft_group.command(name="buy", description="Buy an NFT that's listed on the marketplace")
    @discord.app_commands.describe(asset_id="The NFT to buy (see /nft market)")
    async def nft_buy(self, ctx: commands.Context, asset_id: str):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        nft = await loop.run_in_executor(None, lambda: self.user_nfts.find_one({"asset_id": asset_id, "status": "market_locked"}))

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

        # Re-lock atomically at execution time — the listing could've sold
        # to someone else, or been unlisted, in the time the user spent
        # looking at the confirm dialog.
        locked = await loop.run_in_executor(
            None,
            lambda: self.user_nfts.find_one_and_update(
                {"asset_id": asset_id, "status": "market_locked"},
                {"$set": {"status": "market_sold_pending"}},
                return_document=True
            )
        )
        if not locked:
            await msg.edit(content="❌ Someone else just bought this (or the listing was cancelled) — nothing was charged.", embed=None, view=None)
            return

        seller_id = locked.get("user_id")
        price = locked.get("list_price")
        token = locked.get("list_token")

        # Atomic debit — only succeeds if the buyer's balance actually covers it
        debit = await loop.run_in_executor(
            None,
            lambda: self.wallets.find_one_and_update(
                {"user_id": user_id, token: {"$gte": price}},
                {"$inc": {token: -price}},
                return_document=True
            )
        )

        if not debit:
            # Roll back the lock so the listing isn't lost to a failed purchase
            await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
                {"asset_id": asset_id}, {"$set": {"status": "market_locked"}}
            ))
            buyer_wallet = await loop.run_in_executor(None, lambda: self.wallets.find_one({"user_id": user_id}))
            bal = self._get_balance(buyer_wallet, token)
            await msg.edit(
                content=f"❌ Insufficient balance — you have `{bal} {token}`, need `{price} {token}`. Nothing was charged.",
                embed=None, view=None
            )
            return

        # Credit seller (always succeeds — upsert)
        await loop.run_in_executor(None, lambda: self.wallets.update_one(
            {"user_id": seller_id}, {"$inc": {token: price}}, upsert=True
        ))

        # Finalize off-chain ownership transfer
        await loop.run_in_executor(None, lambda: self.user_nfts.update_one(
            {"asset_id": asset_id},
            {
                "$set": {
                    "user_id": user_id,
                    "status": "deposited",
                    "last_sale_price": price,
                    "last_sale_token": token,
                    "sold_at": datetime.now(timezone.utc).isoformat(),
                    "sold_to": user_id,
                },
                "$unset": {"list_price": "", "list_token": "", "listed_at": ""}
            }
        ))

        await self._sync_user_nft_roles(user_id)
        await self._sync_user_nft_roles(seller_id)

        tx_hash = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="nft_sale", from_addr=user_id, to_addr=seller_id,
            token_symbol=token, amount=price,
            precision=token_info.get('precision', 8),
            description=f"NFT purchase: {locked.get('name', 'Unnamed NFT')} ({asset_id})",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id
        )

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
    async def nft_airdrop(self, ctx: commands.Context, asset_id: str, duration: str):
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
                }}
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

    @nft_group.command(name="balance", description="View your NFT collection")
    async def nft_balance(self, ctx: commands.Context):
        user_id = str(ctx.author.id)

        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Database Error", description="NFT database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        nfts = await loop.run_in_executor(None, self._sync_get_user_nfts, user_id)

        if nfts is None or len(nfts) == 0:
            embed = discord.Embed(title="🎨 Your NFTs", description="None yet — try `/nft deposit`.", color=EMBED_COLOR)
            embed.set_footer(text="DTEMPEST NFT")
            await ctx.send(embed=embed, ephemeral=True)
            return

        view = NFTBalancePaginationView(ctx, nfts)
        await ctx.send(embed=view.get_embed_for_page(0), view=view, ephemeral=True)

    @nft_group.command(name="info", description="Look up a specific NFT")
    async def nft_info(self, ctx: commands.Context, asset_id: str):
        payload = {"asset_ids": [asset_id]}

        for rpc in WAX_NFT_RPC:
            try:
                url = f"{rpc}/atomicassets/getassets"
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                    async with session.post(url, json=payload) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if data.get("assets"):
                                nft = data["assets"][0]
                                nft_name = nft.get("name") or "Unnamed"
                                collection = nft.get("collection", {}).get("name", "Unknown")
                                owner = nft.get("owner", "Unknown")

                                embed = discord.Embed(title=f"🎨 {nft_name}", color=EMBED_COLOR)
                                embed.add_field(name="Asset ID", value=f"```{asset_id}```", inline=False)
                                embed.add_field(name="Collection", value=collection, inline=True)
                                embed.add_field(name="Owner", value=f"```{owner}```", inline=True)

                                if "data" in nft:
                                    img = nft["data"].get("img") or nft["data"].get("image")
                                    if img:
                                        embed.set_image(url=img)

                                embed.set_footer(text="DTEMPEST NFT")
                                await ctx.send(embed=embed, ephemeral=True)
                                return
            except Exception as e:
                logger.warning(f"NFT info API error: {e}")
                continue

        embed = discord.Embed(title="❌ Not Found", description=f"No NFT: {asset_id}", color=ERROR_COLOR)
        await ctx.send(embed=embed, ephemeral=True)

    @nft_group.command(name="pending", description="See unclaimed NFT deposits")
    async def nft_pending(self, ctx: commands.Context):
        if self.user_nfts is None:
            embed = discord.Embed(title="❌ Error", description="Database not ready.", color=ERROR_COLOR)
            await ctx.send(embed=embed, ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        pending = await loop.run_in_executor(
            None,
            lambda: list(self.user_nfts.find({"status": "pending_claim"}))
        )

        embed = discord.Embed(title="⏳ Unclaimed NFTs", color=EMBED_COLOR)

        if not pending:
            embed.add_field(name="Info", value="Nothing pending — try `/nft deposit`.", inline=False)
        else:
            for nft in pending[:5]:
                embed.add_field(
                    name=f"📦 {nft.get('name', 'Unnamed')}",
                    value=f"ID: ```{nft.get('asset_id')}```\nClaim with `/nft claim {nft.get('asset_id')}`",
                    inline=False
                )

        embed.set_footer(text="DTEMPEST NFT")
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
            await self.nft_role_list(ctx)

    @nft_role_group.command(name="set", description="Give a role automatically to owners of a collection (admin)")
    @commands.has_permissions(manage_guild=True)
    @discord.app_commands.describe(collection_name="WAX collection name", role="Role to grant/remove automatically")
    async def nft_role_set(self, ctx: commands.Context, collection_name: str, role: discord.Role):
        if not ctx.guild:
            await ctx.send("❌ This only works in a server.", ephemeral=True)
            return

        collection_name = collection_name.strip().lower()
        if not collection_name:
            await ctx.send("Collection name can't be empty.", ephemeral=True)
            return

        if role >= ctx.guild.me.top_role:
            await ctx.send(
                f"❌ I can't manage **{role.name}** — it's above my highest role. Move my role above it first.",
                ephemeral=True
            )
            return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.bot.db['nft_guild_roles'].update_one(
                {"_id": f"{ctx.guild.id}:{collection_name}"},
                {"$set": {
                    "guild_id": str(ctx.guild.id),
                    "collection": collection_name,
                    "role_id": str(role.id),
                    "configured_by": str(ctx.author.id),
                    "configured_at": datetime.now(timezone.utc).isoformat(),
                }},
                upsert=True
            )
        )

        embed = discord.Embed(
            title="✅ Auto-Role Set",
            description=f"Anyone holding an NFT from **{collection_name}** gets {role.mention} automatically — and loses it if they no longer do.",
            color=SUCCESS_COLOR,
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text="DTEMPEST NFT • Server config")
        await ctx.send(embed=embed)
        logger.info(f"NFT auto-role set in guild {ctx.guild.id}: {collection_name} -> role {role.id}")

    @nft_role_group.command(name="remove", description="Stop auto-granting a role for a collection (admin)")
    @commands.has_permissions(manage_guild=True)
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
                lines.append(f"📁 **{cfg.get('collection')}** → {role_text}")
            embed.description = "\n".join(lines)
        embed.set_footer(text="DTEMPEST NFT")
        await ctx.send(embed=embed, ephemeral=True)

    async def _sync_user_nft_roles(self, user_id: str):
        """Grants/revokes every configured auto-role across every server that
        shares this bot with the user, based on what they currently own —
        called after any deposit, claim, withdraw, or raffle win/loss."""
        if self.user_nfts is None or self.bot.db is None:
            return
        loop = asyncio.get_event_loop()

        # "claimed" (via /nft claim), "airdrop_locked" and "market_locked"
        # (still theirs, just temporarily unavailable) all count as owned —
        # only "pending_claim", "withdrawn" and "blocked" don't.
        owned_docs = await loop.run_in_executor(
            None,
            lambda: list(self.user_nfts.find(
                {"user_id": user_id, "status": {"$in": ["deposited", "claimed", "airdrop_locked", "market_locked"]}},
                {"collection": 1}
            ))
        )
        owned_collections = {d.get("collection") for d in owned_docs if d.get("collection")}

        configs = await loop.run_in_executor(None, lambda: list(self.bot.db['nft_guild_roles'].find({})))
        if not configs:
            return

        try:
            member_int_id = int(user_id)
        except (TypeError, ValueError):
            return

        for cfg in configs:
            try:
                guild = self.bot.get_guild(int(cfg.get("guild_id", 0)))
                if not guild:
                    continue
                member = guild.get_member(member_int_id)
                if not member:
                    continue
                role = guild.get_role(int(cfg.get("role_id", 0)))
                if not role:
                    continue

                has_role = role in member.roles
                should_have = cfg.get("collection") in owned_collections

                if should_have and not has_role:
                    await member.add_roles(role, reason="NFT collection auto-role")
                    logger.info(f"NFT auto-role: granted {role.name} to {user_id} in {guild.name}")
                elif not should_have and has_role:
                    await member.remove_roles(role, reason="No longer owns an NFT from this collection")
                    logger.info(f"NFT auto-role: removed {role.name} from {user_id} in {guild.name}")
            except discord.Forbidden:
                logger.warning(f"NFT auto-role: missing permission in guild {cfg.get('guild_id')}")
            except Exception as e:
                logger.warning(f"NFT auto-role sync error for {user_id}: {e}")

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
