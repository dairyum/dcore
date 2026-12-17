import discord
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View, Button
import time
import random
import asyncio
import hashlib
from types import SimpleNamespace
from datetime import datetime, timezone, timedelta
import logging
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError
from tools.ratelimit import rate_limiter, is_cooldown_exempt
from tools.mine_card_gen import HARDWARE, MINT, UPGRADE_CAPS, generate_mine_card, hardware_card, workshop_image, workshop_postcard
from tools.levelup_ui import prepare_levelup
from tools.mine_terminal import show_mining_rig, publish_mining_result, send_workshop_art
from tools.mine_decor import (
    BLUEPRINT_DAYS_FIELD, DECORATIONS, LAST_RARE_FIELD, RARE_COUNT_FIELD,
    decoration_progress, equipped_decorations, owned_decorations,
    room_decorations, unlocked_decorations, workshop_credit_fields,
)
from tools.help_branding import emoji, prepare_emojis
from tools.nft_actions import confirm as confirm_purchase, interaction_context, transaction as upgrade_transaction, NFTActionError
from tools.runtime_metrics import runtime_metrics

logger = logging.getLogger(__name__)

BOT_ID = "bot"

# Admin exempt from mining cooldowns (both the wallet-based and rate-limiter checks)
NO_COOLDOWN_USER_ID = "1336351686167629967"

COLORS = {
    'primary': 0x00BFFF,
    'success': 0x00FF00,
    'mining': 0xFFA500,
    'legendary': 0xFF00FF,
    'error': 0xFF0000,
    'gold': 0xFFD700,
    'silver': 0xC0C0C0,
    'bronze': 0xCD7F32
}

LEVEL_RANKS = [
    {"name": "Novice", "min_level": 1, "xp_bonus": 0.0, "luck_bonus": 0.0, "title": ""},
    {"name": "Miner", "min_level": 5, "xp_bonus": 0.05, "luck_bonus": 0.0, "title": ""},
    {"name": "Veteran", "min_level": 10, "xp_bonus": 0.10, "luck_bonus": 0.0, "title": "⛏️ Veteran Miner"},
    {"name": "Elite", "min_level": 20, "xp_bonus": 0.15, "luck_bonus": 0.01, "title": "⛏️ Veteran Miner"},
    {"name": "Legend", "min_level": 30, "xp_bonus": 0.20, "luck_bonus": 0.02, "title": "🌟 Legendary Miner"},
]

def get_rank(level):
    rank = LEVEL_RANKS[0]
    for r in LEVEL_RANKS:
        if level >= r["min_level"]:
            rank = r
    return rank

# ===== UPGRADES SYSTEM =====
UPGRADE_TOKEN_SYMBOL = "NOVO"
UPGRADE_TOKEN_URL = "https://alcor.exchange/v/wax/swap?input=wax-eosio.token&output=novo-tokens.novo"

UPGRADES = {
    "efficiency": {
        "name": "Mining Efficiency",
        "emoji": "⚡",
        "description": "Increases mining rewards by 10% per level",
        "max_level": UPGRADE_CAPS['efficiency'],
        "base_cost": 80,
        "cost_multiplier": 1.5,
        "effect": lambda level: 1 + (level * 0.10)
    },
    "speed": {
        "name": "Mining Speed",
        "emoji": "🚀",
        "description": "-5 min cooldown per level (35 min minimum)",
        "max_level": UPGRADE_CAPS['speed'],
        "base_cost": 200,
        "cost_multiplier": 2.0,
        "effect": lambda level: max(2100, 3600 - (level * 300))
    },
    "luck": {
        "name": "Lucky Miner",
        "emoji": "🍀",
        "description": "Increases chance of rare drops by 5% per level",
        "max_level": UPGRADE_CAPS['luck'],
        "base_cost": 300,
        "cost_multiplier": 2.5,
        "effect": lambda level: 0.03 + (level * 0.05)
    },
    "xp_boost": {
        "name": "XP Boost",
        "emoji": "📈",
        "description": "+100% XP per level (2x at Lv1, 6x at Lv5)",
        "max_level": UPGRADE_CAPS['xp_boost'],
        "base_cost": 80,
        "cost_multiplier": 2.5,
        "effect": lambda level: 1 + level
    },
}

UPGRADE_ICONS = {'efficiency': 'mine_efficiency', 'speed': 'mine_speed',
                 'luck': 'mine_luck', 'xp_boost': 'mine_xp'}

WORKSHOP_COLOR = int(MINT[1:], 16)
HARDWARE_ALIASES = {part[0].lower(): key for key, part in HARDWARE.items()}
mining_stats = {}


def hardware_loadout(levels):
    return ' · '.join(f'**{part[0]}** Lv {levels.get(key, 0)}' for key, part in HARDWARE.items())


def upgrade_comparison(upgrade_id, current):
    upgrade = UPGRADES[upgrade_id]
    before, after = upgrade['effect'](current), upgrade['effect'](min(current + 1, upgrade['max_level']))
    if upgrade_id == 'speed':
        return f'Cooldown: **{before / 60:g} min → {after / 60:g} min**'
    if upgrade_id == 'luck':
        return f'Rare-drop base chance: **{before:.0%} → {after:.0%}** (rank bonuses apply separately)'
    label = 'Reward multiplier' if upgrade_id == 'efficiency' else 'XP multiplier'
    return f'{label}: **{before:g}× → {after:g}×**'

DTEM_CHAIN_ID = "dtempest-chain-v1"


def compute_event_tx_hash(tx_type, from_addr, to_addr, token_symbol, amount, nonce, timestamp):
    raw = f"{DTEM_CHAIN_ID}:event:{tx_type}:{from_addr}:{to_addr}:{token_symbol}:{amount}:{nonce}:{timestamp}"
    return hashlib.sha256(raw.encode()).hexdigest()


async def create_onchain_tx(loop, transactions_collection, tx_type, from_addr, to_addr, token_symbol, amount, precision=6, description="", guild_id=None, channel_id=None, extra=None, operation_id=None):
    nonce = random.randint(100000, 999999)
    ts = datetime.now(timezone.utc)
    ts_iso = ts.isoformat()
    ts_epoch = int(ts.timestamp())
    tx_hash = compute_event_tx_hash(tx_type, from_addr, to_addr, token_symbol, amount, nonce, ts_iso)
    if operation_id is not None:
        tx_hash = hashlib.sha256(f"{DTEM_CHAIN_ID}:{tx_type}:{operation_id}".encode()).hexdigest()
    tx_doc = {
        "_id": tx_hash,
        "tx_hash": tx_hash,
        "block_number": None,
        "block_hash": None,
        "chain_id": DTEM_CHAIN_ID,
        "type": tx_type,
        "from": from_addr,
        "to": to_addr,
        "amount": amount,
        "token": token_symbol,
        "precision": precision,
        "nonce": nonce,
        "timestamp": ts_iso,
        "timestamp_epoch": ts_epoch,
        "status": "confirmed",
        "confirmations": 0,
        "gas_used": 0,
        "description": description,
        "user_id": to_addr if tx_type in ("faucet", "vote", "mine") else from_addr,
        "guild_id": str(guild_id) if guild_id else None,
        "channel_id": str(channel_id) if channel_id else None,
    }
    if extra:
        tx_doc.update(extra)
    if operation_id is None:
        await loop.run_in_executor(None, lambda: transactions_collection.insert_one(tx_doc))
    else:
        await loop.run_in_executor(None, lambda: transactions_collection.update_one(
            {"_id": tx_hash}, {"$setOnInsert": tx_doc}, upsert=True
        ))
    return tx_hash


class CommandButtons(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        self.mine_again_button.emoji = emoji(bot, 'mining')
        self.balance_button.emoji = emoji(bot, 'faucet_balance')

    async def invoke_command(self, interaction: discord.Interaction, command_name: str):
        command = self.bot.get_command(command_name)
        if not command: return
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        try: await command.invoke(ctx)
        except: pass

    @discord.ui.button(label="Mine Again", style=discord.ButtonStyle.success, emoji="⛏️")
    async def mine_again_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await self.invoke_command(interaction, "mine")

    @discord.ui.button(label="Balance", style=discord.ButtonStyle.primary, emoji="💳")
    async def balance_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        await self.invoke_command(interaction, "balance")


class MiningResultView(discord.ui.View):
    def __init__(self, bot, user_id):
        super().__init__(timeout=3600)
        self.bot = bot
        self.user_id = user_id
        icons = {'mine_again_btn': 'mining', 'mine_upgrades_btn': 'mine_upgrades',
                 'mine_vote_btn': 'vote', 'mine_earns_btn': 'mine_earns',
                 'mine_changelog_btn': 'mine_changelog'}
        for button in self.children:
            if button.custom_id in icons:
                button.emoji = emoji(bot, icons[button.custom_id])

    @discord.ui.button(label="Mine Again", style=discord.ButtonStyle.success, custom_id="mine_again_btn")
    async def mine_again(self, interaction: discord.Interaction, button: Button):
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining is temporarily unavailable.", ephemeral=True)
            return
        await cog.start_rig(interaction)

    @discord.ui.button(label="Hardware", style=discord.ButtonStyle.primary, custom_id="mine_upgrades_btn")
    async def upgrades(self, interaction: discord.Interaction, button: Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your session.", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await cog.show_hardware(interaction_context(interaction))
        else:
            await interaction.response.send_message("❌ Mining cog not found.", ephemeral=True)

    @discord.ui.button(label="Vote", style=discord.ButtonStyle.secondary, custom_id="mine_vote_btn")
    async def vote(self, interaction: discord.Interaction, button: Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your session.", ephemeral=True)
            return
        cog = self.bot.get_cog("VoteCommand")
        if cog:
            await interaction.response.defer()
            try:
                ctx = await self.bot.get_context(interaction.message)
                ctx.author = interaction.user
                await cog.vote(ctx)
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Vote cog not found. Use `/vote` manually.", ephemeral=True)

    @discord.ui.button(label="Earns", style=discord.ButtonStyle.secondary, custom_id="mine_earns_btn")
    async def earns(self, interaction: discord.Interaction, button: Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your session.", ephemeral=True)
            return
        cog = self.bot.get_cog("Earns")
        if cog:
            await interaction.response.defer()
            try:
                ctx = await self.bot.get_context(interaction.message)
                ctx.author = interaction.user
                await cog.earns(ctx)
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Earns cog not found. Use the earns command manually.", ephemeral=True)

    @discord.ui.button(label="Changelog", style=discord.ButtonStyle.secondary, custom_id="mine_changelog_btn")
    async def changelog_btn(self, interaction: discord.Interaction, button: Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your session.", ephemeral=True)
            return
        cog = self.bot.get_cog("Changelog")
        if cog:
            await interaction.response.defer()
            try:
                ctx = await self.bot.get_context(interaction.message)
                ctx.author = interaction.user
                await cog.changelog(ctx)
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Changelog cog not found. Use `/changelog` manually.", ephemeral=True)


class MiningDashboardView(discord.ui.View):
    def __init__(self, bot, user_id):
        super().__init__(timeout=120)
        self.bot = bot
        self.user_id = user_id

        start_btn = discord.ui.Button(label="Start rig", emoji=emoji(bot, "mining"), style=discord.ButtonStyle.success, custom_id="mine_start")
        start_btn.callback = self.mine_callback
        self.add_item(start_btn)

        stats_btn = discord.ui.Button(label="STATS", emoji=emoji(bot, "stats"), style=discord.ButtonStyle.primary, custom_id="mine_stats")
        stats_btn.callback = self.stats_callback
        self.add_item(stats_btn)

        upgrades_btn = discord.ui.Button(label="Hardware", emoji=emoji(bot, "mine_upgrades"), style=discord.ButtonStyle.primary, custom_id="mine_upgrades")
        upgrades_btn.callback = self.upgrades_callback
        self.add_item(upgrades_btn)

        decor_btn = Button(label="Decorations", style=discord.ButtonStyle.primary)
        decor_btn.callback = self.decor_callback
        self.add_item(decor_btn)

        streak_btn = discord.ui.Button(label="STREAK", emoji=emoji(bot, "levelup"), style=discord.ButtonStyle.primary, custom_id="mine_streak")
        streak_btn.callback = self.streak_callback
        self.add_item(streak_btn)

        compare_btn = discord.ui.Button(label="COMPARE", emoji=emoji(bot, "reputation"), style=discord.ButtonStyle.secondary, custom_id="mine_compare")
        compare_btn.callback = self.compare_callback
        self.add_item(compare_btn)

        boost_btn = discord.ui.Button(label="BOOST", emoji=emoji(bot, "mine_speed"), style=discord.ButtonStyle.secondary, custom_id="mine_boost")
        boost_btn.callback = self.boost_callback
        self.add_item(boost_btn)

        leaderboard_btn = discord.ui.Button(label="LEADERBOARD", emoji=emoji(bot, "levelup"), style=discord.ButtonStyle.secondary, custom_id="mine_leaderboard")
        leaderboard_btn.callback = self.leaderboard_callback
        self.add_item(leaderboard_btn)

        trophy_btn = Button(label="Trophy case", style=discord.ButtonStyle.secondary)
        trophy_btn.callback = self.trophy_callback
        self.add_item(trophy_btn)

        postcard_btn = Button(label="Postcard", style=discord.ButtonStyle.secondary)
        postcard_btn.callback = self.postcard_callback
        self.add_item(postcard_btn)

    async def mine_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining is temporarily unavailable.", ephemeral=True)
            return
        await cog.start_rig(interaction)

    async def stats_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.defer()
        command = self.bot.get_command("mine_stats")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)

    async def upgrades_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Hardware is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await cog.show_hardware(interaction_context(interaction))

    async def decor_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your workshop.", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Decorations are temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await cog.show_decor(interaction.user.id, interaction_context(interaction).send)

    async def open_room_panel(self, interaction, method):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("Open your own workshop with /minedash.", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("The workshop is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await getattr(cog, method)(interaction_context(interaction))

    async def trophy_callback(self, interaction):
        await self.open_room_panel(interaction, 'show_trophy_case')

    async def postcard_callback(self, interaction):
        await self.open_room_panel(interaction, 'show_postcard')

    async def streak_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.defer()
        command = self.bot.get_command("mine_streak")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)

    async def compare_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.send_message("Mention a user to compare with: `/mine_compare @user`", ephemeral=True)

    async def boost_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.send_message("Use `/mine_boost <hours>` to activate a boost!", ephemeral=True)

    async def leaderboard_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.defer()
        command = self.bot.get_command("mine_leaderboard")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)


class DecorationView(discord.ui.View):
    def __init__(self, cog, user_id, unlocked, owned, equipped):
        super().__init__(timeout=180)
        self.cog = cog
        self.user_id = user_id
        for key, item in DECORATIONS.items():
            wear = key not in equipped
            craft = item.is_blueprint and key not in owned
            action = 'Craft' if craft else 'Equip' if wear else 'Remove'
            label = f'{action} {item.category}'
            button = Button(label=label, style=discord.ButtonStyle.primary, disabled=key not in unlocked)

            async def choose(interaction, decor_key=key, equip=wear, make=craft):
                await interaction.response.defer()

                async def edit(*, embed, view, file=None, **kwargs):
                    return await interaction.edit_original_response(
                        embed=embed, view=view, attachments=[file] if file else [])

                if make:
                    await self.cog.show_decor(self.user_id, edit, craft=decor_key)
                else:
                    await self.cog.show_decor(self.user_id, edit, change=(decor_key, equip))

            button.callback = choose
            self.add_item(button)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Open your own workshop to change its decor.", ephemeral=True)
            return False
        return True


class HardwareView(discord.ui.View):
    def __init__(self, cog, user_id):
        super().__init__(timeout=180)
        self.cog = cog
        self.user_id = user_id
        self.add_item(Button(label="Get NOVO", style=discord.ButtonStyle.link, url=UPGRADE_TOKEN_URL, row=1))

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open /mine_upgrades to use your own workbench.", ephemeral=True)
        return False

    def add_upgrade(self, key, label, maxed):
        button = Button(label=label, style=discord.ButtonStyle.primary, row=0,
                        emoji=emoji(self.cog.bot, UPGRADE_ICONS[key]), disabled=maxed)

        async def choose(interaction):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.cog.buy_hardware(interaction_context(interaction), key)

        button.callback = choose
        self.add_item(button)


class MiningSimulator(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active_mining_sessions = {}
        self.config_mine_col = bot.db['config_mine']
        # One doc per (user, server): each server has its own mining cooldown
        self.cooldowns_col = bot.db['mine_cooldowns']
        self.check_mining_time.start()

    async def cog_load(self):
        self._emoji_task = None
        if self.bot.is_ready():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._emoji_task is None or self._emoji_task.done():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    def cog_unload(self):
        self.check_mining_time.cancel()
        task = getattr(self, '_emoji_task', None)
        if task and not task.done():
            task.cancel()

    @property
    def tokens(self): return getattr(self.bot, 'tokens', [])

    async def get_user_stats(self, user_id: str) -> dict:
        """Load user mining stats from DB with in-memory cache.
        Always loads from DB on first access (fixes data loss on restart)."""
        if user_id in mining_stats:
            return mining_stats[user_id]
        loop = asyncio.get_event_loop()
        db_stats = await loop.run_in_executor(None, lambda: self.bot.mining_collection.find_one({"user_id": user_id}))
        if db_stats:
            stats = {
                "total_blocks": db_stats.get("total_blocks", 0),
                "total_earnings": db_stats.get("total_mined", 0),
                "streak": db_stats.get("streak", 0),
                "last_mine_date": db_stats.get("last_mine_date"),
                "upgrades": {key: level for key, level in (db_stats.get("upgrades") or {}).items()
                             if key in UPGRADES},
                "boost_end_time": db_stats.get("boost_end_time", 0),
                "boost_multiplier": db_stats.get("boost_multiplier", 1),
            }
        else:
            stats = {
                "total_blocks": 0,
                "total_earnings": 0,
                "streak": 0,
                "last_mine_date": None,
                "upgrades": {},
                "boost_end_time": 0,
                "boost_multiplier": 1,
            }
        mining_stats[user_id] = stats
        return stats

    async def room_progress(self, user_id, wallet=None):
        def read():
            record = self.bot.mining_collection.find_one({'user_id': user_id}) or {}
            wallet_data = wallet
            if wallet_data is None:
                wallet_data = self.bot.wallets_collection.find_one(
                    {'user_id': user_id},
                    {'mining_points': 1, BLUEPRINT_DAYS_FIELD: 1, RARE_COUNT_FIELD: 1, LAST_RARE_FIELD: 1},
                )
            return record, decoration_progress(record, wallet_data)

        return await asyncio.to_thread(read)

    async def show_decor(self, user_id, send, *, change=None, craft=None):
        record, progress = await self.room_progress(str(user_id))
        unlocked = unlocked_decorations(progress)
        owned = owned_decorations(record, unlocked)
        if craft in unlocked and craft not in owned and DECORATIONS[craft].is_blueprint:
            await asyncio.to_thread(self.craft_decoration, str(user_id), craft, record)
        elif change and change[0] in owned:
            key, equip = change
            await asyncio.to_thread(
                self.bot.mining_collection.update_one,
                {'user_id': str(user_id)},
                {'$set': {f'room_decor.{key}': equip}, '$max': {'best_streak': progress['streak']}},
                upsert=True,
            )
        if craft or change:
            record, progress = await self.room_progress(str(user_id))
            unlocked = unlocked_decorations(progress)
            owned = owned_decorations(record, unlocked)
        equipped = equipped_decorations(record, progress)
        embed = discord.Embed(
            title="DCORE · Room decorations", color=WORKSHOP_COLOR,
            description=(f"**{progress['blocks']:,} blocks mined** · **{progress['streak']:,} day best streak**\n"
                         f"**{progress['days']:,} different mining days** recorded for blueprints (UTC)."),
        )
        for key, item in DECORATIONS.items():
            status = 'Locked'
            if key in equipped:
                status = 'Equipped'
            elif key in owned:
                status = 'Crafted' if item.is_blueprint else 'Unlocked'
            elif key in unlocked:
                status = 'Blueprint ready to craft'
            embed.add_field(name=f'{item.name} · {item.category}',
                            value=f'**{status}** · {item.target:,} {item.unit}', inline=False)
        embed.set_footer(text='Blueprints use days recorded since workshop missions began. Crafting is free.')
        view = DecorationView(self, user_id, unlocked, owned, equipped)
        await self.send_rig_room(SimpleNamespace(send=send), embed, record.get('upgrades', {}),
                                 decorations=room_decorations(record, progress), view=view, ephemeral=True)

    def craft_decoration(self, user_id, key, record):
        collection = self.bot.mining_collection
        player = {'user_id': user_id}
        if not record:
            collection.update_one(player, {'$setOnInsert': player}, upsert=True)
        flag = f'room_crafted.{key}'
        collection.update_one({**player, flag: {'$ne': True}},
                              {'$set': {flag: True, f'room_decor.{key}': True}})

    async def show_trophy_case(self, ctx):
        record, progress = await self.room_progress(str(ctx.author.id))
        count, last = progress['rare_blocks'], progress['last_rare_at']
        embed = discord.Embed(title='DCORE · Rare block trophy', color=COLORS['gold'])
        embed.description = ('Your first rare block adds this trophy to the workshop.' if not count
                             else 'Your trophy is on display in the workshop.')
        embed.add_field(name='Rare blocks found', value=f'{count:,}', inline=True)
        embed.add_field(name='Last rare block', value=f'<t:{last}:F>' if last else 'None recorded yet', inline=True)
        embed.set_footer(text='Counts include blocks recorded since trophy tracking began.')
        await self.send_rig_room(ctx, embed, record.get('upgrades', {}),
                                 decorations=room_decorations(record, progress), ephemeral=True)

    async def show_postcard(self, ctx):
        try:
            record, progress = await self.room_progress(str(ctx.author.id))
            queued = time.monotonic()
            def render():
                started = time.monotonic()
                return workshop_postcard(ctx.author.display_name, record.get('upgrades', {}),
                                         room_decorations(record, progress)), started

            art, started = await asyncio.to_thread(render)
            runtime_metrics.observe("mine.postcard_wait", started - queued)
            runtime_metrics.observe("mine.postcard_render", time.monotonic() - started)
        except (OSError, ValueError, PyMongoError):
            runtime_metrics.observe("mine.postcard_render", failed=True)
            logger.exception('Workshop postcard unavailable')
            await ctx.send('Your workshop postcard is temporarily unavailable.', ephemeral=True)
            return
        with art:
            file = discord.File(art, filename='dcore-workshop-postcard.png',
                                description='Personalized DCORE workshop postcard')
            try:
                await ctx.send(file=file, ephemeral=True)
            except discord.Forbidden:
                await ctx.send('Discord could not attach your postcard in this channel.', ephemeral=True)
            finally:
                file.close()

    async def get_server_mining_config(self, guild_id):
        """Obtiene la configuración de minería para un servidor específico"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.config_mine_col.find_one({'guild_id': str(guild_id)}))

    @commands.command(name="mine_config", description="Configure server-specific mining rewards (Admin only)")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(
        token="Token symbol (e.g. AGAR)",
        min_reward="Minimum reward amount",
        max_reward="Maximum reward amount"
    )
    async def mine_config(self, ctx: commands.Context, token: str, min_reward: float, max_reward: float):
        """Comando para configurar la minería en el servidor"""
        token = token.upper()
        # Verificar si el token existe
        token_info = next((t for t in self.tokens if t['symbol'] == token), None)
        if not token_info:
            await ctx.send(f"❌ Token {token} not found in global registry.", ephemeral=True)
            return

        if min_reward >= max_reward:
            await ctx.send("❌ Min reward must be less than max reward.", ephemeral=True)
            return

        if min_reward < 0:
            await ctx.send("❌ Reward cannot be negative.", ephemeral=True)
            return

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.config_mine_col.update_one(
            {'guild_id': str(ctx.guild.id)},
            {'$set': {
                'token_symbol': token,
                'min_reward': min_reward,
                'max_reward': max_reward,
                'updated_at': datetime.now(timezone.utc).isoformat(),
                'updated_by': str(ctx.author.id)
            }},
            upsert=True
        ))

        embed = discord.Embed(
            title="⚙️ Mining Configured",
            description=f"Mining in **{ctx.guild.name}** has been updated!",
            color=COLORS['success'],
            timestamp=datetime.now(timezone.utc)
        )
        # Formatear a 4 decimales para asegurar que se vea bien el rango configurado
        range_text = f"`{min_reward:.4f}` - `{max_reward:.4f}`"
        embed.add_field(name="Token", value=f"{token_info.get('emoji', '🪙')} {token}", inline=True)
        embed.add_field(name="Range", value=range_text, inline=True)
        embed.set_footer(text="If bot balance runs out, mining will fail for this token.")
        
        await ctx.send(embed=embed)

    @commands.command(name="mine_config_reset", description="Reset server mining to default random (Admin only)")
    @commands.has_permissions(administrator=True)
    async def mine_config_reset(self, ctx: commands.Context):
        """Resetear configuración de minería del servidor"""
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.config_mine_col.delete_one({'guild_id': str(ctx.guild.id)}))
        await ctx.send("✅ Mining configuration reset to global random fallback.")

    def format_quantity(self, amount, token):
        prec = token.get('precision', 4) if isinstance(token, dict) else 4
        symbol = token.get('symbol', 'DTEM').upper() if isinstance(token, dict) else 'DTEM'
        return f"{amount:.{prec}f} {symbol}"

    async def get_reward_multiplier(self, user_stats=None):
        loop = asyncio.get_event_loop()
        mining_doc = await loop.run_in_executor(
            None,
            lambda: self.bot.mining_collection.find_one({'_id': 'global_stats'}) or {}
        )
        total_blocks = mining_doc.get('total_blocks', 0)
        tier = total_blocks // 10000
        base = max(1.0 / (1 + tier), 0.1)

        if user_stats:
            eff_level = user_stats.get("upgrades", {}).get("efficiency", 0)
            base *= UPGRADES["efficiency"]["effect"](eff_level)

            if user_stats.get("boost_end_time", 0) > time.time():
                base *= user_stats.get("boost_multiplier", 1)

        return base

    def create_progress_bar(self, current, total, length=15, fill='🟦', empty='⬛'):
        filled = int((current / total) * length) if total > 0 else 0
        return fill * filled + empty * (length - filled)

    def calculate_upgrade_cost(self, upgrade_id, current_level):
        upgrade = UPGRADES[upgrade_id]
        return int(upgrade["base_cost"] * (upgrade["cost_multiplier"] ** current_level))

    async def update_streak(self, user_id):
        stats = await self.get_user_stats(user_id)
        today = datetime.now(timezone.utc).date().isoformat()
        last_mine = stats.get("last_mine_date")

        if last_mine is None:
            stats["streak"] = 1
        elif last_mine != today:
            yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
            if last_mine == yesterday:
                stats["streak"] += 1
            else:
                stats["streak"] = 1

        stats["last_mine_date"] = today
        return stats["streak"]

    async def start_rig(self, interaction):
        await interaction.response.defer(thinking=True)
        await self.mine(interaction_context(interaction))

    async def show_cooldown(self, ctx, remaining, where, upgrades):
        ready = int(time.time() + remaining) + 1
        embed = discord.Embed(title="DCORE · Rig cooling down", color=COLORS['gold'],
                              description=f"Ready to mine again {where} <t:{ready}:R>.")
        embed.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)
        await ctx.send(embed=embed, ephemeral=True)

    # ===== MAIN MINING COMMAND =====
    @commands.hybrid_command(name='mine', description='Start your mining PC and earn a block reward')
    async def mine(self, ctx: commands.Context):
        # Defer for slash commands to prevent timeout during animations
        if getattr(ctx, 'interaction', None):
            await ctx.defer()
        
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()

        # Rate limit ban check (spam protection)
        is_banned, ban_remaining = rate_limiter.is_banned(user_id, "mine")
        if is_banned:
            mins, secs = divmod(ban_remaining, 60)
            await ctx.send(
                embed=discord.Embed(
                    title="🛡️ Mining Ban",
                    description=f"You are temporarily banned from mining for {int(mins)}m {int(secs)}s due to spam.\nTry again later.",
                    color=discord.Color.red()
                ),
                ephemeral=True
            )
            return

        user_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user_id}))
        if not user_wallet:
            user_wallet = {'user_id': user_id, 'xp': 0, 'level': 1}
            for t in self.tokens:
                user_wallet[t['symbol']] = 0.0
            await loop.run_in_executor(None, lambda: self.bot.wallets_collection.insert_one(user_wallet))

        # Get user stats (always loaded from DB via get_user_stats)
        user_stats = await self.get_user_stats(user_id)
        
        if user_id in self.active_mining_sessions:
            await ctx.send("⚠️ Node already active!", ephemeral=True)
            return

        # Get upgrade levels
        upgrades = dict(user_stats.get("upgrades", {}))

        # Overclock check
        overclock_charges = user_wallet.get('overclock_charges', 0)

        # Cooldown is per server: mining here doesn't block mining in another
        # server. DMs share a single "dm" scope.
        cd_scope = str(ctx.guild.id) if ctx.guild else "dm"
        cd_command = f"mine:{cd_scope}"
        cd_doc = await loop.run_in_executor(None, lambda: self.cooldowns_col.find_one(
            {'user_id': user_id, 'guild_id': cd_scope}
        ))
        # No per-server record yet: fall back to the old global timestamp so the
        # switch doesn't hand out a free reset in every server at once.
        last_mined = cd_doc.get('last_mined', 0.0) if cd_doc else user_wallet.get('last_mined', 0.0)

        # Speed upgrade reduces cooldown
        speed_level = upgrades.get("speed", 0)
        cooldown = UPGRADES["speed"]["effect"](speed_level)

        # If user has overclock charges, skip cooldown check
        # FIX: Use atomic decrement — only deduct if charges > 0
        # This prevents consuming a charge if mining fails later
        used_overclock = False
        if overclock_charges > 0 and not is_cooldown_exempt(user_id):
            oc_result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
                {'user_id': user_id, 'overclock_charges': {'$gt': 0}},
                {'$inc': {'overclock_charges': -1}},
                return_document=True
            ))
            if oc_result:
                used_overclock = True
                overclock_charges = oc_result.get('overclock_charges', 0)

        if not used_overclock and user_id != NO_COOLDOWN_USER_ID and not is_cooldown_exempt(user_id):
            # Wallet-based cooldown check (respects speed upgrade)
            if last_mined > 0 and time.time() - last_mined < cooldown:
                rem = cooldown - (time.time() - last_mined)
                where = "in this server" if ctx.guild else "here"
                await self.show_cooldown(ctx, rem, where, upgrades)
                return

            # Rate limiter cooldown check (spam protection, uses dynamic cooldown)
            in_cooldown, cd_remaining = rate_limiter.check_cooldown(user_id, cd_command, cooldown)
            if in_cooldown:
                where = "in this server" if ctx.guild else "here"
                await self.show_cooldown(ctx, cd_remaining, where, upgrades)
                return

        self.active_mining_sessions[user_id] = True

        def get_val(doc, key):
            if not doc: return 0.0
            return doc.get(key, doc.get('balances', {}).get(key, 0.0))

        # --- SERVER CONFIG ---
        server_config = None
        if ctx.guild:
            server_config = await self.get_server_mining_config(ctx.guild.id)

        reward_symbol = None
        reward_token = None
        base_reward = 0.0

        if server_config:
            reward_symbol = server_config['token_symbol']
            reward_token = next((t for t in self.tokens if t['symbol'] == reward_symbol), None)
            if not reward_token:
                server_config = None

        if not server_config:
            bot_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': BOT_ID}))
            available = []
            for t in self.tokens:
                symbol = t['symbol']
                balance = get_val(bot_wallet, symbol)
                if balance > 0 and t.get('is_reward_eligible'):
                    available.append(t)

            if not available:
                del self.active_mining_sessions[user_id]
                await ctx.send("🚫 Liquidity pool dry! Please wait for a refill.", ephemeral=True)
                return

            reward_token = random.choice(available)
            reward_symbol = reward_token['symbol']

        # Calculate reward
        if server_config:
            base_reward = random.uniform(float(server_config['min_reward']), float(server_config['max_reward']))
        elif reward_symbol.upper() == "WAX":
            base_reward = random.uniform(0.001, 0.01)
        else:
            base_reward = random.uniform(0.01, 0.05)

        # Apply multipliers
        luck_level = upgrades.get("luck", 0)
        luck_chance = UPGRADES["luck"]["effect"](luck_level)

        # Rank luck bonus (Elite +1%, Legend +2%)
        user_level = user_wallet.get('level', 1)
        rank = get_rank(user_level)
        luck_chance += rank["luck_bonus"]

        lucky = False
        if random.random() < luck_chance:
            base_reward *= 3
            lucky = True

        reward_amount = base_reward * await self.get_reward_multiplier(user_stats)
        try:
            room_record, room_progress = await self.room_progress(user_id, user_wallet)
        except PyMongoError:
            logger.warning('Room decorations unavailable for mining receipt', exc_info=True)
            room_record, room_progress = {}, decoration_progress(user_stats, user_wallet)
        decorations = room_decorations(room_record, room_progress)

        # FIX: Atomic deduction from bot wallet — race condition safe
        bot_wallet_after = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
            {'user_id': BOT_ID, reward_symbol: {'$gte': reward_amount}},
            {'$inc': {reward_symbol: -reward_amount}},
            return_document=True
            ))

        if not bot_wallet_after:
            del self.active_mining_sessions[user_id]
            await ctx.send(f"🚫 Liquidity for **{reward_symbol}** is dry! Please wait for a refill.", ephemeral=True)
            return

        try:
            msg = await show_mining_rig(ctx, hardware_loadout(upgrades), upgrades, decorations)

            # Process mining - increment global block counter in MongoDB
            result = await loop.run_in_executor(None, lambda: self.bot.mining_collection.find_one_and_update(
                {'_id': 'global_stats'},
                {'$inc': {'total_blocks': 1}},
                upsert=True,
                return_document=True
            ))
            total_blocks = result.get('total_blocks', 1) if result else 1

            # XP boost upgrade
            xp_level = upgrades.get("xp_boost", 0)
            xp_multiplier = UPGRADES["xp_boost"]["effect"](xp_level)

            # Rank XP bonus
            rank_xp_bonus = 1.0 + rank["xp_bonus"]

            # Streak XP bonus (progressive)
            streak = user_stats.get("streak", 0)
            streak_xp_bonus = 1.0
            if streak >= 365:
                streak_xp_bonus = 2.0
            elif streak >= 100:
                streak_xp_bonus = 1.5
            elif streak >= 60:
                streak_xp_bonus = 1.35
            elif streak >= 30:
                streak_xp_bonus = 1.2
            elif streak >= 14:
                streak_xp_bonus = 1.15
            elif streak >= 7:
                streak_xp_bonus = 1.1
            elif streak >= 3:
                streak_xp_bonus = 1.05

            xp_gain = int(random.randint(20, 40) * xp_multiplier * rank_xp_bonus * streak_xp_bonus)

            level_up, current_level = await self.bot.add_xp(user_id, xp_gain)

            # Record milestones atomically with the reward, before rendering any receipts.
            credit_update = workshop_credit_fields(user_wallet, datetime.now(timezone.utc), lucky)
            credit_update.setdefault('$inc', {}).update({reward_symbol: reward_amount, 'mining_points': 1})
            credited_wallet = await asyncio.to_thread(
                self.bot.wallets_collection.find_one_and_update,
                {'user_id': user_id}, credit_update, return_document=ReturnDocument.AFTER,
            )

            # Start this server's cooldown (other servers are unaffected)
            await loop.run_in_executor(None, lambda: self.cooldowns_col.update_one(
                {'user_id': user_id, 'guild_id': cd_scope},
                {'$set': {
                    'last_mined': time.time(),
                    'channel_id': str(ctx.channel.id),
                    'ready_notification_sent': False
                }},
                upsert=True
            ))

            # Update user stats
            user_stats = mining_stats[user_id]
            previous_streak = user_stats.get("streak", 0)
            user_stats["total_blocks"] += 1
            user_stats["total_earnings"] += reward_amount
            await self.update_streak(user_id)

            # Streak milestone display
            streak_bonus_text = ""
            current_streak = user_stats.get("streak", 0)

            if current_streak > 0 and current_streak % 7 == 0:
                streak_bonus_text = f"\n🎉 Streak Milestone! {current_streak} days!"
            elif current_streak in (3, 5, 10, 14, 21, 30, 60, 90, 100, 180, 365):
                streak_bonus_text = f"\n🔥 Streak Milestone! {current_streak} days!"

            # Save to MongoDB for dashboard
            saved_streak = room_progress['streak']
            best_streak = max(previous_streak, current_streak, saved_streak)
            try:
                await loop.run_in_executor(None, lambda: self.bot.mining_collection.update_one(
                    {'user_id': user_id},
                    {'$set': {
                        'total_mined': user_stats.get('total_earnings', 0),
                        'total_blocks': user_stats.get('total_blocks', 0),
                        'streak': user_stats.get('streak', 0),
                        'last_mine_date': user_stats.get('last_mine_date'),
                        'boost_end_time': user_stats.get('boost_end_time', 0)
                    }, '$max': {'best_streak': best_streak}},
                    upsert=True
                ))
                saved_streak = best_streak
            except Exception as e:
                logger.error(f"Error saving mining stats to MongoDB: {e}")

            current_room_progress = decoration_progress(
                {'total_blocks': user_stats['total_blocks'], 'best_streak': saved_streak}, credited_wallet)
            new_decor = unlocked_decorations(current_room_progress) - unlocked_decorations(room_progress)
            decorations = room_decorations(room_record, current_room_progress)

            # Overclock event (3% chance)
            overclock_triggered = False
            if overclock_charges == 0 and random.random() < 0.03:
                overclock_triggered = True
                await loop.run_in_executor(None, lambda: self.bot.wallets_collection.update_one({'user_id': user_id}, {'$set': {'overclock_charges': 3}}))

            updated_user = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user_id}))
            max_xp = self.bot.calculate_xp_for_level(current_level)

            streak = user_stats.get("streak", 0)
            streak_milestone = bool(streak_bonus_text)

            bonus_parts = []
            if rank_xp_bonus > 1.0:
                bonus_parts.append(f"+{int((rank_xp_bonus - 1) * 100)}% rank")
            if streak_xp_bonus > 1.0:
                bonus_parts.append(f"+{int((streak_xp_bonus - 1) * 100)}% streak")
            xp_bonus_text = " · ".join(bonus_parts)

            prec = reward_token.get('precision', 4) if isinstance(reward_token, dict) else 4
            reward_text = f"{reward_amount:.{prec}f} {reward_symbol.upper()}"

            card_buf = None
            try:
                card_buf = await loop.run_in_executor(None, lambda: generate_mine_card(
                    username=ctx.author.display_name,
                    avatar_url=ctx.author.display_avatar.url,
                    block_number=total_blocks,
                    reward_text=reward_text,
                    xp_gained=xp_gain,
                    xp_bonus_text=xp_bonus_text,
                    streak_days=streak,
                    streak_milestone=streak_milestone,
                    level=current_level,
                    current_xp=updated_user.get('xp', 0),
                    max_xp=max_xp,
                    level_up=level_up,
                    lucky=lucky,
                    overclock=overclock_triggered or used_overclock,
                    upgrades=upgrades,
                    decorations=decorations,
                ))
            except Exception:
                logger.exception("Mining credited; workshop receipt unavailable, using text receipt")

            title = "DCORE · Mining complete"
            color = 0x6BF0BB
            if lucky and (overclock_triggered or used_overclock):
                title = "DCORE · Lucky block + overclock"
                color = COLORS['gold']
            elif lucky:
                title = "DCORE · Lucky block mined"
                color = COLORS['gold']
            elif overclock_triggered:
                title = "DCORE · Overclock unlocked"
                color = COLORS['legendary']
            elif used_overclock:
                title = "DCORE · Overclocked block"
                color = COLORS['legendary']

            success_embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
            success_embed.add_field(name='Wallet credited', value=f'**+{reward_text}**', inline=True)
            success_embed.add_field(name='Progress', value=f'**+{xp_gain} XP** · Level **{current_level}**', inline=True)
            if overclock_triggered:
                success_embed.description = "⚡ Overclock unlocked. **3 charges** ready."
            elif overclock_charges > 0:
                success_embed.description = f"⚡ Overclock active — **{overclock_charges}** charges left"

            if new_decor:
                names = ', '.join(f'{item.name} {item.category}' + (' blueprint' if item.is_blueprint else '')
                                  for key, item in DECORATIONS.items() if key in new_decor)
                success_embed.add_field(name='Workshop unlocks',
                                        value=f'**{names}** · Open **Decorations** in `/minedash`.', inline=False)
            if lucky and current_room_progress['rare_blocks'] == 1:
                success_embed.add_field(name='Rare trophy unlocked',
                                        value='Your trophy is on display. Open **Trophy case** in `/minedash`.', inline=False)

            fname = f"mine_{user_id}_{total_blocks}.gif"
            if card_buf:
                success_embed.set_image(url=f"attachment://{fname}")

            success_embed.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)
            success_embed.set_footer(text=f"DCORE Workshop · Block #{total_blocks:,}")

            view = MiningResultView(self.bot, ctx.author.id)
            result_embeds = [success_embed]
            result_files = [discord.File(card_buf, filename=fname,
                            description='Top-down mining room with the hardware used for this block')] if card_buf else []
            try:
                if level_up:
                    level_embed, level_files = await prepare_levelup(
                        self.bot, ctx.author, current_level, get_rank(current_level)['name'],
                        updated_user.get('xp', 0), max_xp, user_level)
                    result_embeds.append(level_embed)
                    result_files.extend(level_files)
                await publish_mining_result(ctx, msg, result_embeds, result_files, view)
            finally:
                for attachment in result_files:
                    attachment.close()
                if card_buf:
                    card_buf.close()

            # Record successful use for rate limiting
            rate_limiter.record_use(user_id, cd_command)

        except Exception as e:
            import traceback
            logger.error(f"Mining error: {e}\n{traceback.format_exc()}")
            await ctx.send(f"🚫 Core malfunction: {str(e)[:100]}")
        finally:
            if user_id in self.active_mining_sessions:
                del self.active_mining_sessions[user_id]

    # ===== MINEDASH COMMAND =====
    @commands.hybrid_command(name="minedash", description="🎮 Open your personal mining dashboard")
    async def minedash(self, ctx: commands.Context):
        """Open an interactive mining dashboard"""
        if getattr(ctx, 'interaction', None):
            await ctx.defer()
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        
        # Get user stats (async way)
        user_wallet = await loop.run_in_executor(
            None, 
            lambda: self.bot.wallets_collection.find_one({'user_id': user_id})
        )
        
        # Get mining stats
        mining_points = user_wallet.get('mining_points', 0) if user_wallet else 0
        level = user_wallet.get('level', 1) if user_wallet else 1
        mining_stats_doc = await loop.run_in_executor(
            None,
            lambda: self.bot.mining_collection.find_one({'_id': 'global_stats'}) or {}
        )
        total_blocks = mining_stats_doc.get('total_blocks', 0)
        
        upgrades = (await self.get_user_stats(user_id)).get("upgrades", {})
        embed = discord.Embed(title="DCORE · Mining workshop", color=WORKSHOP_COLOR)
        embed.set_author(name=ctx.author.display_name, icon_url=ctx.author.display_avatar.url)
        embed.add_field(name="Miner level", value=str(level), inline=True)
        embed.add_field(name="Blocks mined", value=f"{mining_points:,}", inline=True)
        embed.add_field(name="Network height", value=f"#{total_blocks:,}", inline=True)
        embed.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)
        await self.send_rig_room(ctx, embed, upgrades, view=MiningDashboardView(self.bot, user_id))

    async def send_rig_room(self, ctx, embed, upgrades, *, decorations=None, **kwargs):
        try:
            if decorations is None:
                record, progress = await self.room_progress(str(ctx.author.id))
                decorations = room_decorations(record, progress)
            artwork = await asyncio.to_thread(workshop_image, upgrades, decorations)
        except (OSError, ValueError, PyMongoError):
            logger.exception('Workshop artwork unavailable')
            artwork = None
        await send_workshop_art(ctx, embed, artwork, 'dcore-workshop.jpg',
                                description='Top-down DCORE room with the player’s mining PC and hardware slots',
                                **kwargs)

    @commands.hybrid_command(name='mine_upgrades', description='Compare and shop for mining PC hardware')
    async def mine_upgrades(self, ctx: commands.Context):
        if getattr(ctx, 'interaction', None):
            await ctx.defer(ephemeral=True)
        await self.show_hardware(ctx)

    async def show_hardware(self, ctx):
        user_id = str(ctx.author.id)
        levels = (await self.get_user_stats(user_id)).get("upgrades", {})
        embed = discord.Embed(
            title="DCORE · Hardware",
            description="Choose a component to review its next level before paying in NOVO.",
            color=WORKSHOP_COLOR,
        )
        view = HardwareView(self, ctx.author.id)
        parts = []
        for key, (component, effect, _, _) in HARDWARE.items():
            current = levels.get(key, 0)
            maximum = UPGRADES[key]["max_level"]
            cost = self.calculate_upgrade_cost(key, current) if current < maximum else None
            parts.append((key, current, maximum, cost))
            status = f"**{cost:,} NOVO** · {upgrade_comparison(key, current)}" if cost is not None else "**Max level**"
            embed.add_field(name=f"{emoji(self.bot, UPGRADE_ICONS[key])} {component} · {effect}",
                            value=f"Lv {current}/{maximum} · {status}", inline=False)
            view.add_upgrade(key, component, cost is None)
        try:
            artwork = await asyncio.to_thread(hardware_card, parts)
        except (OSError, ValueError):
            logger.exception('Hardware catalog artwork unavailable')
            artwork = None
        await send_workshop_art(ctx, embed, artwork, 'dcore-hardware.png',
                                description='Pixel-art GPU, CPU, RAM and cooling upgrades with levels and prices',
                                view=view, ephemeral=True)

    # ===== UPGRADE COMMAND =====
    @commands.hybrid_command(name='mine_upgrade', description='Install a mining PC upgrade with NOVO')
    @app_commands.describe(upgrade_type='GPU, CPU, RAM or Cooling')
    async def mine_upgrade(self, ctx: commands.Context, upgrade_type: str):
        if getattr(ctx, 'interaction', None):
            await ctx.defer(ephemeral=True)
        await self.buy_hardware(ctx, upgrade_type)

    @mine_upgrade.autocomplete('upgrade_type')
    async def hardware_options(self, interaction: discord.Interaction, current: str):
        query = current.strip().casefold()
        return [
            app_commands.Choice(name=f'{component} · {effect}', value=component.lower())
            for key, (component, effect, _, _) in HARDWARE.items()
            if query in f'{key} {component} {effect}'.casefold()
        ]

    async def buy_hardware(self, ctx, upgrade_type):
        user_id = str(ctx.author.id)
        upgrade_type = upgrade_type.strip().lower()
        upgrade_type = HARDWARE_ALIASES.get(upgrade_type, upgrade_type)
        if upgrade_type not in UPGRADES:
            await ctx.send("Choose GPU, CPU, RAM or Cooling, or open /mine_upgrades.", ephemeral=True)
            return

        upgrade = UPGRADES[upgrade_type]
        component, _, accent, _ = HARDWARE[upgrade_type]
        user_stats = await self.get_user_stats(user_id)
        current_level = user_stats.get("upgrades", {}).get(upgrade_type, 0)

        if current_level >= upgrade["max_level"]:
            await ctx.send(f"Your {component} is already at max level.", ephemeral=True)
            return

        cost = self.calculate_upgrade_cost(upgrade_type, current_level)
        if not any(token.get('symbol', '').upper() == UPGRADE_TOKEN_SYMBOL for token in self.tokens):
            await ctx.send("NOVO is currently unavailable for equipment purchases.", ephemeral=True)
            return

        if not await confirm_purchase(ctx, discord.Embed(
            title=f"Install {component} upgrade?",
            description=f"Level **{current_level} → {current_level + 1}**\n{upgrade_comparison(upgrade_type, current_level)}\n\nCost: **{cost:,} NOVO**",
            color=int(accent[1:], 16),
        )):
            return

        pay_symbol = UPGRADE_TOKEN_SYMBOL
        def purchase(session):
            record = self.bot.mining_collection.find_one({'user_id': user_id}, session=session)
            if (record or {}).get('upgrades', {}).get(upgrade_type, 0) != current_level:
                raise NFTActionError('Your upgrade level changed. Open /mine_upgrades and confirm again.')
            debit = self.bot.wallets_collection.update_one(
                {'user_id': user_id, pay_symbol: {'$gte': cost}}, {'$inc': {pay_symbol: -cost}}, session=session)
            if not debit.modified_count:
                raise NFTActionError(f'Not enough balance. Need {cost} NOVO.')
            if record:
                self.bot.mining_collection.update_one({'_id': record['_id']},
                    {'$set': {f'upgrades.{upgrade_type}': current_level + 1}}, session=session)
            else:
                self.bot.mining_collection.insert_one({'user_id': user_id,
                    'upgrades': {upgrade_type: current_level + 1}}, session=session)
        try:
            await upgrade_transaction(self.bot.db, purchase)
        except NFTActionError as exc:
            mining_stats.pop(user_id, None)
            await ctx.send(str(exc), ephemeral=True)
            return
        levels = user_stats.setdefault('upgrades', {})
        levels[upgrade_type] = current_level + 1
        embed = discord.Embed(
            title=f"DCORE · {component} installed",
            description=f"Level **{current_level + 1}** · {upgrade_comparison(upgrade_type, current_level)}",
            color=int(accent[1:], 16),
        )
        embed.add_field(name="Paid", value=f"{cost:,} {pay_symbol}", inline=True)
        await self.send_rig_room(ctx, embed, levels, ephemeral=True)

    # ===== BOOST COMMAND =====
    @commands.hybrid_command(name='mine_boost', description='Buy a temporary mining boost')
    async def mine_boost(self, ctx: commands.Context, hours: int):
        """Buy a temporary boost (1-24 hours)"""
        if hours < 1 or hours > 24:
            await ctx.send("❌ Hours must be between 1 and 24!")
            return
        
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        
        # Calculate cost: 5 tokens per hour
        cost = hours * 5

        primary_token = next((t for t in self.tokens if t.get('is_reward_eligible')), None)
        if not primary_token:
            await ctx.send("❌ No reward token available!")
            return

        # FIX: Atomic deduction — only succeeds if balance >= cost
        pay_symbol = primary_token['symbol']
        result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
            {'user_id': user_id, pay_symbol: {'$gte': cost}},
            {'$inc': {pay_symbol: -cost}},
            return_document=True
        ))

        if not result:
            await ctx.send(f"❌ Not enough balance! Need {cost} {pay_symbol}")
            return
        
        # Apply boost
        user_stats = await self.get_user_stats(user_id)
        user_stats["boost_end_time"] = time.time() + (hours * 3600)
        user_stats["boost_multiplier"] = 2  # 2x rewards
        
        # Save boost to MongoDB immediately
        try:
            await loop.run_in_executor(None, lambda: self.bot.mining_collection.update_one(
                {'user_id': user_id},
                {'$set': {
                    'boost_end_time': user_stats.get('boost_end_time', 0),
                    'boost_multiplier': user_stats.get('boost_multiplier', 1),
                    'total_mined': user_stats.get('total_earnings', 0),
                    'total_blocks': user_stats.get('total_blocks', 0)
                }},
                upsert=True
            ))
        except Exception as e:
            logger.error(f"Error saving boost to MongoDB: {e}")
        
        embed = discord.Embed(
            title="🚀 Mining Boost Activated!",
            description=f"You now have **{hours} hours** of 2x mining rewards!",
            color=COLORS['gold']
        )
        embed.add_field(name="Cost", value=f"{cost} {primary_token['symbol']}", inline=True)
        embed.add_field(name="Multiplier", value="2x rewards", inline=True)

        await ctx.send(embed=embed)

    # ===== STATS COMMAND =====
    @commands.hybrid_command(name='mine_stats', description='View your mining statistics')
    async def mine_stats(self, ctx: commands.Context):
        """View detailed mining stats"""
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        
        user_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user_id}) or {})
        user_stats = await self.get_user_stats(user_id)
        upgrades = user_stats.get("upgrades", {})
        
        mining_points = user_wallet.get('mining_points', 0)
        level = user_wallet.get('level', 1)
        xp = user_wallet.get('xp', 0)
        streak = user_stats.get("streak", 0)
        
        # Calculate total earnings
        total_earnings = user_stats.get("total_earnings", 0)
        
        embed = discord.Embed(
            title=f"DCORE · Rig stats for {ctx.author.display_name}",
            color=WORKSHOP_COLOR
        )

        rank = get_rank(level)
        rank_info = f"**{rank['name']}** (Level {level})"
        if rank['title']:
            rank_info += f"\n{rank['title']}"

        embed.add_field(name="🎖️ Rank", value=rank_info, inline=True)
        embed.add_field(name="📊 Total Blocks", value=f"{mining_points:,}", inline=True)
        embed.add_field(name="📈 XP", value=xp, inline=True)

        rank_bonuses = []
        if rank['xp_bonus'] > 0:
            rank_bonuses.append(f"+{int(rank['xp_bonus'] * 100)}% XP")
        if rank['luck_bonus'] > 0:
            rank_bonuses.append(f"+{int(rank['luck_bonus'] * 100)}% Luck")
        rank_bonus_text = ", ".join(rank_bonuses) if rank_bonuses else "None"

        embed.add_field(name="🔥 Current Streak", value=f"{streak} days", inline=True)
        embed.add_field(name="💰 Total Earned", value=f"{total_earnings:.4f}", inline=True)
        embed.add_field(name="⚡ Rank Bonuses", value=rank_bonus_text, inline=True)
        
        embed.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)

        # Check boost
        if user_stats.get("boost_end_time", 0) > time.time():
            remaining = int(user_stats["boost_end_time"] - time.time())
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60
            embed.add_field(name="🚀 Active Boost", value=f"{hours}h {minutes}m remaining (2x)", inline=False)
        
        await ctx.send(embed=embed)

    # ===== COMPARE COMMAND =====
    @commands.hybrid_command(name='mine_compare', description='Compare mining stats with others')
    async def mine_compare(self, ctx: commands.Context, user: discord.Member = None):
        """Compare mining stats with another user"""
        target_user = user if user else ctx.author
        
        loop = asyncio.get_event_loop()
        
        # Get both users' stats
        user1_id = str(ctx.author.id)
        user2_id = str(target_user.id)
        
        user1_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user1_id}))
        user2_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user2_id}))

        user1_stats = await self.get_user_stats(user1_id)
        user2_stats = await self.get_user_stats(user2_id)
        
        # Get values
        def get_stats(wallet, stats):
            return {
                "blocks": wallet.get('mining_points', 0),
                "level": wallet.get('level', 1),
                "streak": stats.get("streak", 0),
            }
        
        stats1 = get_stats(user1_wallet, user1_stats)
        stats2 = get_stats(user2_wallet, user2_stats)
        
        embed = discord.Embed(
            title="📊 Mining Comparison",
            description=f"**{ctx.author.display_name}** vs **{target_user.display_name}**",
            color=COLORS['primary']
        )
        
        # Blocks
        s1_blocks = "⭐" if stats1["blocks"] > stats2["blocks"] else ""
        s2_blocks = "⭐" if stats2["blocks"] > stats1["blocks"] else ""
        embed.add_field(
            name="⛏️ Total Blocks",
            value=f"{ctx.author.display_name}: {stats1['blocks']:,} {s1_blocks}\n{target_user.display_name}: {stats2['blocks']:,} {s2_blocks}",
            inline=False
        )
        
        # Level
        s1_level = "⭐" if stats1["level"] > stats2["level"] else ""
        s2_level = "⭐" if stats2["level"] > stats1["level"] else ""
        embed.add_field(
            name="⭐ Level",
            value=f"{ctx.author.display_name}: {stats1['level']} {s1_level}\n{target_user.display_name}: {stats2['level']} {s2_level}",
            inline=False
        )
        
        # Streak
        s1_streak = "🔥" if stats1["streak"] > stats2["streak"] else ""
        s2_streak = "🔥" if stats2["streak"] > stats1["streak"] else ""
        embed.add_field(
            name="🔥 Streak",
            value=f"{ctx.author.display_name}: {stats1['streak']} days {s1_streak}\n{target_user.display_name}: {stats2['streak']} days {s2_streak}",
            inline=False
        )
        
        await ctx.send(embed=embed)

    # ===== STREAK COMMAND =====
    @commands.hybrid_command(name='mine_streak', description='View your mining streak')
    async def mine_streak(self, ctx: commands.Context):
        """View mining streak info"""
        user_id = str(ctx.author.id)
        stats = await self.get_user_stats(user_id)
        
        streak = stats.get("streak", 0)
        last_mine = stats.get("last_mine_date")
        
        embed = discord.Embed(
            title=f"🔥 Mining Streak - {streak} Days",
            color=COLORS['gold']
        )
        
        if last_mine:
            embed.add_field(name="Last Mined", value=last_mine, inline=True)
        
        streak_tiers = [
            (365, "100% XP", "2x XP forever"),
            (100, "50% XP", "Legendary streak"),
            (60, "35% XP", "Diamond streak"),
            (30, "20% XP", "Monthly streak"),
            (14, "15% XP", "Two-week streak"),
            (7, "10% XP", "Weekly streak"),
            (3, "5% XP", "Getting started"),
        ]

        current_bonus = "0%"
        for threshold, bonus_label, _ in streak_tiers:
            if streak >= threshold:
                current_bonus = bonus_label
                break

        embed.add_field(name="Current Bonus", value=current_bonus, inline=True)

        milestones = {
            3: "📅 3 days - 5% XP bonus",
            7: "📅 7 days - 10% XP bonus",
            14: "📅 14 days - 15% XP bonus",
            30: "📅 30 days - 20% XP bonus",
            60: "📅 60 days - 35% XP bonus",
            100: "📅 100 days - 50% XP bonus",
            365: "📅 365 days - 100% XP bonus",
        }

        next_milestone = None
        for m in sorted(milestones.keys()):
            if m > streak:
                next_milestone = milestones[m]
                break

        if next_milestone:
            embed.add_field(name="Next Milestone", value=next_milestone, inline=False)
        else:
            embed.add_field(name="Next Milestone", value="🏆 Max streak reached!", inline=False)
        
        await ctx.send(embed=embed)

    # ===== LEADERBOARD COMMAND =====
    @commands.hybrid_command(name='mine_leaderboard', description='🏆 View top miners')
    async def mine_leaderboard(self, ctx: commands.Context):
        """View the mining leaderboard"""
        await ctx.defer()
        
        # Get top miners from database
        loop = asyncio.get_event_loop()
        top_miners = await loop.run_in_executor(
            None,
            lambda: list(self.bot.wallets_collection.find(
                {'mining_points': {'$gt': 0}}
            ).sort('mining_points', -1).limit(200))
        )
        
        if not top_miners:
            await ctx.send("❌ No miners found yet. Be the first to mine!")
            return

        total_miners = len(top_miners)
        per_page = 10
        total_pages = max(1, (total_miners + per_page - 1) // per_page)

        global_stats = await loop.run_in_executor(
            None,
            lambda: self.bot.mining_collection.find_one({'_id': 'global_stats'})
        )
        network_height = global_stats.get('total_blocks', 0) if global_stats else 0

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

        def page_fn(page):
            start = page * per_page
            chunk = top_miners[start:start + per_page]

            embed = discord.Embed(
                title="🏆 MINING LEADERBOARD",
                description=f"Top miners on DTEMPEST Chain • Page {page + 1}/{total_pages}",
                color=discord.Color.gold(),
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/dYL5x5k/logo.png")

            leaderboard_text = ""
            for idx, miner in enumerate(chunk, start=start):
                user_id = miner.get('user_id', '')
                blocks = miner.get('mining_points', 0)
                level = miner.get('level', 1)

                user = None
                try:
                    user = self.bot.get_user(int(user_id)) if user_id else None
                except (TypeError, ValueError):
                    pass
                username = user.display_name if user else f"User#{user_id}"

                rank = get_rank(level)
                rank_title = f" {rank['title']}" if rank['title'] else ""
                medal = medals[idx] if idx < len(medals) else f"**{idx + 1}.**"
                leaderboard_text += f"{medal} **{username}**{rank_title}\n"
                leaderboard_text += f" 📊 {blocks:,} blocks | Level {level} ({rank['name']})\n\n"

            embed.add_field(
                name="⛏️ Top Miners",
                value=leaderboard_text or "No miners found.",
                inline=False
            )
            embed.set_footer(text=f"Page {page + 1}/{total_pages} • {total_miners} total miners • Network Height: #{network_height:,}")
            return embed, total_pages

        from tools.pagination import PaginatedEmbedView
        embed, _ = page_fn(0)
        if total_pages <= 1:
            await ctx.send(embed=embed)
        else:
            view = PaginatedEmbedView(ctx.author, page_fn, total_pages=total_pages)
            await ctx.send(embed=embed, view=view)

    @tasks.loop(seconds=120)
    async def check_mining_time(self):
        """Monitorea el tiempo de minería y notifica cuando el cooldown termina."""
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        try:
            # Buscar cooldowns (uno por usuario y servidor) aun sin notificar
            # FIX: Limit to 50 per cycle to avoid scanning entire collection
            query = {"ready_notification_sent": False}
            users_to_check = await loop.run_in_executor(None, lambda: list(self.cooldowns_col.find(query).sort("last_mined", 1).limit(50)))

            # Una sola consulta para las mejoras de todos los usuarios del lote
            # (antes: un find_one por usuario = hasta 50 consultas extra).
            user_ids = list({u["user_id"] for u in users_to_check})
            stats_by_id = {}
            if user_ids:
                mining_docs = await loop.run_in_executor(
                    None,
                    lambda: list(self.bot.mining_collection.find({"user_id": {"$in": user_ids}})),
                )
                stats_by_id = {d.get("user_id"): d for d in mining_docs}

            for user_doc in users_to_check:
                user_id = user_doc["user_id"]
                last_mined = user_doc.get("last_mined", 0)
                channel_id = user_doc.get("channel_id")

                m_stats = stats_by_id.get(user_id)
                upgrades = m_stats.get("upgrades", {}) if m_stats else {}
                
                speed_level = upgrades.get("speed", 0)
                cooldown = UPGRADES["speed"]["effect"](speed_level)

                if time.time() - last_mined >= cooldown:
                    # El tiempo se cumplió! Notificar.
                    channel = self.bot.get_channel(int(channel_id)) if channel_id else None
                    if channel:
                        try:
                            await channel.send(f"⛏️ <@{user_id}> you can now mine again!")
                        except Exception as e:
                            logger.error(f"Error sending mine notification to {user_id}: {e}")

                    # Marcar como notificado para evitar bucles
                    await loop.run_in_executor(None, lambda doc_id=user_doc["_id"]: self.cooldowns_col.update_one(
                        {"_id": doc_id},
                        {"$set": {"ready_notification_sent": True}}
                    ))

        except Exception as e:
            logger.error(f"Error in check_mining_time loop: {e}")

    @check_mining_time.before_loop
    async def before_check_mining_time(self): await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(MiningSimulator(bot))
