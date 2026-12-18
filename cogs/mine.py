import discord
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View, Button
import time
import math
import random
from typing import Literal
from tools import mine_expedition as expedition
from tools.mine_station import open_station, station_info, team_text
from tools.mine_dashboard import draw_dashboard, draw_mining_stats
import asyncio
import hashlib
from types import SimpleNamespace
from datetime import datetime, timezone, timedelta
import logging
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError
from tools.ratelimit import rate_limiter, is_cooldown_exempt
from tools.mine_card_gen import HARDWARE, MINT, UPGRADE_CAPS, generate_mine_card, workshop_image
from tools.mine_panels import (
    draw_comparison, draw_decorations, draw_hardware, draw_postcard,
    draw_server_drive, draw_streak, draw_trophy, send_panel,
)
from tools.levelup_ui import prepare_levelup
from tools.mine_terminal import show_mining_rig, publish_mining_result, send_workshop_art
from tools.mine_leaderboard import MiningLeaderboardView, leaderboard_page, send_leaderboard
from tools.nft_gallery import GALLERY_COLOR
from tools.cache_utils import LRUCache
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

def forecast(levels, level, network, average):
    """Expected output per 24 hours of steady mining in one server."""
    fx = {k: v["effect"](levels.get(k, 0)) for k, v in UPGRADES.items()}
    rank = get_rank(level)
    rate = 86400 / fx["speed"]
    expected = rate * average * network * fx["efficiency"] * (1 + 2 * (fx["luck"] + rank["luck_bonus"]))
    return expected, rate * 30 * fx["xp_boost"] * (1 + rank["xp_bonus"])


def suggested_part(levels, level, network):
    base, xp = forecast(levels, level, network, 1)
    options = []
    for key, spec in UPGRADES.items():
        current = levels.get(key, 0)
        if current >= spec["max_level"]:
            continue
        output, new_xp = forecast({**levels, key: current + 1}, level, network, 1)
        cost = int(spec["base_cost"] * spec["cost_multiplier"] ** current)
        options.append(((output / base - 1) / cost, (new_xp / xp - 1) / cost, key))
    if not options:
        return "All parts maxed"
    gain, _, key = max(options)
    next_level = levels.get(key, 0) + 1
    return f"{HARDWARE[key][0]} Lv {next_level}" + (" · XP" if not gain else " · output/NOVO")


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


def period_controls(view, user_id, command, selected, options, *, replace_attachments=False):
    """Switch the current message in place, preserving the invoking member."""
    for value, label in options:
        button = Button(label=label, disabled=value == selected, row=1,
                        style=discord.ButtonStyle.primary if value == selected else discord.ButtonStyle.secondary)

        async def choose(interaction, choice=value):
            if interaction.user.id != user_id:
                return await interaction.response.send_message("Open your own mining report.", ephemeral=True)
            await interaction.response.defer()
            ctx = interaction_context(interaction)
            async def edit(*, file=None, **kwargs):
                if replace_attachments:
                    kwargs["attachments"] = [file] if file else []
                return await interaction.edit_original_response(**kwargs)

            ctx.send = edit if replace_attachments else interaction.edit_original_response
            await command(ctx, choice)
            view.stop()

        button.callback = choose
        view.add_item(button)
    return view


class MiningDashboardView(discord.ui.View):
    def __init__(self, bot, user_id):
        super().__init__(timeout=120)
        self.bot = bot
        self.user_id = user_id

        start_btn = discord.ui.Button(label="Start rig", emoji=emoji(bot, "mining"), style=discord.ButtonStyle.success, custom_id="mine_start")
        start_btn.callback = self.mine_callback
        self.add_item(start_btn)

        stats_btn = discord.ui.Button(label="Stats", emoji=emoji(bot, "stats"), style=discord.ButtonStyle.primary, custom_id="mine_stats")
        stats_btn.callback = self.stats_callback
        self.add_item(stats_btn)

        upgrades_btn = discord.ui.Button(label="Hardware", emoji=emoji(bot, "mine_upgrades"), style=discord.ButtonStyle.primary, custom_id="mine_upgrades")
        upgrades_btn.callback = self.upgrades_callback
        self.add_item(upgrades_btn)

        decor_btn = Button(label="Decorations", style=discord.ButtonStyle.primary)
        decor_btn.callback = self.decor_callback
        self.add_item(decor_btn)

        streak_btn = discord.ui.Button(label="Streak", emoji=emoji(bot, "levelup"), style=discord.ButtonStyle.primary, custom_id="mine_streak")
        streak_btn.callback = self.streak_callback
        self.add_item(streak_btn)

        compare_btn = discord.ui.Button(label="Compare", emoji=emoji(bot, "reputation"), style=discord.ButtonStyle.secondary, custom_id="mine_compare")
        compare_btn.callback = self.compare_callback
        self.add_item(compare_btn)

        boost_btn = discord.ui.Button(label="Boost", emoji=emoji(bot, "mine_speed"), style=discord.ButtonStyle.secondary, custom_id="mine_boost")
        boost_btn.callback = self.boost_callback
        self.add_item(boost_btn)

        leaderboard_btn = discord.ui.Button(label="Leaderboard", emoji=emoji(bot, "levelup"), style=discord.ButtonStyle.secondary, custom_id="mine_leaderboard")
        leaderboard_btn.callback = self.leaderboard_callback
        self.add_item(leaderboard_btn)

        trophy_btn = Button(label="Trophy case", style=discord.ButtonStyle.secondary)
        trophy_btn.callback = self.trophy_callback
        self.add_item(trophy_btn)

        postcard_btn = Button(label="Postcard", style=discord.ButtonStyle.secondary)
        postcard_btn.callback = self.postcard_callback
        self.add_item(postcard_btn)
        station = Button(label="Station & prestige", style=discord.ButtonStyle.success)
        station.callback = self.station_callback
        self.add_item(station)

    async def station_callback(self, interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("Open your own /minedash.", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("The station is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await open_station(interaction_context(interaction), cog)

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
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining stats are temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        await cog.mine_stats(interaction_context(interaction))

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
        await cog.show_decor(interaction.user.id, interaction_context(interaction).send,
                             name=interaction.user.display_name)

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
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining streak is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        await cog.mine_streak(interaction_context(interaction))

    async def compare_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining comparison is temporarily unavailable.", ephemeral=True)
            return
        if not interaction.guild:
            await interaction.response.send_message("Use `/mine_compare @user` in a server to select another miner.",
                                                    ephemeral=True)
            return
        picker = discord.ui.UserSelect(placeholder="Choose a miner")
        view = View(timeout=120)
        view.add_item(picker)

        async def compare_selected(selection):
            if str(selection.user.id) != self.user_id:
                await selection.response.send_message("Open your own mining dashboard.", ephemeral=True)
                return
            target = picker.values[0]
            if target.bot:
                await selection.response.send_message("Choose a player to compare with.", ephemeral=True)
                return
            await selection.response.defer(ephemeral=True, thinking=True)
            await cog.show_comparison(interaction_context(selection), target, ephemeral=True)

        picker.callback = compare_selected
        await interaction.response.send_message("Choose a miner to compare hardware and estimated production.",
                                                view=view, ephemeral=True)

    async def boost_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Server drive is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await cog.team_status(interaction_context(interaction), ephemeral=True)

    async def leaderboard_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog is None:
            await interaction.response.send_message("Mining leaderboard is temporarily unavailable.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        await cog.mine_leaderboard(interaction_context(interaction))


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
                    await self.cog.show_decor(self.user_id, edit, craft=decor_key, name=interaction.user.display_name)
                else:
                    await self.cog.show_decor(self.user_id, edit, change=(decor_key, equip), name=interaction.user.display_name)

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
        self.leaderboard_names = LRUCache(max_size=512)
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
        """Read committed mining stats, including purchases made on another worker."""
        loop = asyncio.get_event_loop()
        db_stats = await loop.run_in_executor(None, lambda: self.bot.mining_collection.find_one({"user_id": user_id}))
        if db_stats:
            stats = {
                "shields": db_stats.get("shields", 0),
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

    async def show_decor(self, user_id, send, *, change=None, craft=None, name="Mining workshop"):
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
        embed = discord.Embed(title="DCORE · Decorations", color=GALLERY_COLOR)
        embed.set_footer(text="Blueprints count distinct UTC mining days. Crafting is free.")
        details = embed.copy()
        details.description = (f"{progress['blocks']:,} blocks · {progress['streak']:,} day best streak · "
                               f"{progress['days']:,} distinct mining days")
        items = []
        for key, item in DECORATIONS.items():
            status = 'Locked'
            if key in equipped:
                status = 'Equipped'
            elif key in owned:
                status = 'Crafted' if item.is_blueprint else 'Unlocked'
            elif key in unlocked:
                status = 'Ready to craft'
            items.append((key, status))
            details.add_field(name=f'{item.name} · {item.category}',
                              value=f'**{status}** · {min(progress[item.metric], item.target):,}/{item.target:,} {item.unit}',
                              inline=False)
        view = DecorationView(self, user_id, unlocked, owned, equipped)
        await send_panel(SimpleNamespace(send=send), embed, details, "dcore-decorations.jpg", draw_decorations,
                         name, record.get("upgrades") or {}, room_decorations(record, progress),
                         progress, items, view=view, ephemeral=True)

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
        embed = discord.Embed(title='DCORE · Trophy case', color=GALLERY_COLOR)
        embed.description = ('Your first rare block adds this trophy to the workshop.' if not count
                             else 'Your trophy is on display in the workshop.')
        embed.add_field(name='Rare blocks found', value=f'{count:,}', inline=True)
        embed.add_field(name='Last rare block', value=f'<t:{last}:F>' if last else 'None recorded yet', inline=True)
        embed.set_footer(text='Counts include blocks recorded since trophy tracking began.')
        last_date = datetime.fromtimestamp(last, timezone.utc).strftime("%d %b %Y · %H:%M UTC") if last else None
        await send_panel(ctx, embed, embed.copy(), "dcore-trophy-case.jpg", draw_trophy,
                         ctx.author.display_name, record.get("upgrades") or {}, room_decorations(record, progress),
                         count, last_date, ephemeral=True)

    async def show_postcard(self, ctx):
        try:
            record, progress = await self.room_progress(str(ctx.author.id))
            queued = time.monotonic()
            def render():
                started = time.monotonic()
                return draw_postcard(ctx.author.display_name, record.get("upgrades") or {},
                                     room_decorations(record, progress), progress["blocks"]), started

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

        if not all(map(math.isfinite, (min_reward, max_reward))) or min_reward >= max_reward:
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
        symbol = token.get('symbol', 'NOVO').upper() if isinstance(token, dict) else 'NOVO'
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

    async def start_rig(self, interaction):
        await interaction.response.defer(thinking=True)
        ctx = interaction_context(interaction)
        ctx.bot = self.bot
        ctx.mining_request = str(interaction.id)
        await self.mine(ctx)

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
            await asyncio.to_thread(self.bot.wallets_collection.update_one, {"user_id": user_id},
                                    {"$setOnInsert": user_wallet}, upsert=True)
            user_wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": user_id})

        # Get user stats (always loaded from DB via get_user_stats)
        user_stats = await self.get_user_stats(user_id)
        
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

        if not overclock_charges and not is_cooldown_exempt(user_id):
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

        if user_id in self.active_mining_sessions:
            await ctx.send("A block is already in progress.", ephemeral=True)
            return
        self.active_mining_sessions[user_id] = True
        try:
            await self._mine_block(ctx, user_wallet, user_stats, upgrades, cd_scope, cd_command, cooldown)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
        except Exception:
            logger.exception("Mining request failed")
            await ctx.send("Check /mine_stats and your balance before trying again.", ephemeral=True)
        finally:
            self.active_mining_sessions.pop(user_id, None)

    async def _mine_block(self, ctx, user_wallet, user_stats, upgrades, cd_scope, cd_command, cooldown):
        user_id = str(ctx.author.id)
        loop = asyncio.get_running_loop()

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

        msg = await show_mining_rig(ctx, hardware_loadout(upgrades), upgrades, decorations)
        rank_xp_bonus = 1 + rank["xp_bonus"]
        xp_base = random.randint(20, 40) * UPGRADES["xp_boost"]["effect"](upgrades.get("xp_boost", 0)) * rank_xp_bonus
        request = getattr(ctx, "mining_request", None) or str((getattr(ctx, "interaction", None) or ctx.message).id)
        params = dict(uid=user_id, scope=cd_scope, channel=str(ctx.channel.id),
                      now=datetime.now(timezone.utc), request=request, cooldown=cooldown,
                      exempt=is_cooldown_exempt(user_id), symbol=reward_symbol, amount=reward_amount,
                      xp_base=xp_base, lucky=lucky, critical=random.random() < .08,
                      item=expedition.discovery(random.random()), overclock_roll=random.random())
        try:
            result = await upgrade_transaction(self.bot.db, lambda session: expedition.settle(self.bot, session, **params))
        except Exception:
            if msg:
                try:
                    await msg.edit(content="Mining could not be confirmed. Check your balance.", embeds=[], attachments=[])
                except discord.HTTPException:
                    pass
            raise
        mining_stats.pop(user_id, None)
        rate_limiter.record_use(user_id, cd_command)
        try:
            updated_user, saved = result["wallet"], result["record"]
            current_level, xp_gain = updated_user["level"], result["xp"]
            level_up, total_blocks = result["leveled"], result["height"]
            max_xp = self.bot.calculate_xp_for_level(current_level)
            overclock_triggered, used_overclock = result["triggered"], result["used"]
            overclock_charges = updated_user["overclock_charges"]
            current_room_progress = decoration_progress(saved, updated_user)
            new_decor = unlocked_decorations(current_room_progress) - unlocked_decorations(room_progress)
            decorations = room_decorations(saved, current_room_progress)
            streak = saved["streak"]
            streak_milestone = streak % 7 == 0 or streak in (3, 5, 10, 30, 60, 90, 100, 180, 365)
            bonus_parts = []
            for label, factor in (("rank", rank_xp_bonus), ("streak", result["factor"])):
                if factor > 1:
                    bonus_parts.append(f"+{factor - 1:.0%} {label}")
            if result["team"] >= expedition.GOAL:
                bonus_parts.append("+25% server")
            xp_bonus_text = " · ".join(bonus_parts)
            prec = reward_token.get("precision", 4)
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

            if result["critical"]:
                title, color = "DCORE · Critical block", COLORS["gold"]
            success_embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
            success_embed.add_field(name='Wallet credited', value=f'**+{reward_text}**', inline=True)
            success_embed.add_field(name='Progress', value=f'**+{xp_gain} XP** · Level **{current_level}**', inline=True)
            if overclock_triggered:
                success_embed.description = "⚡ Overclock unlocked. **3 charges** ready."
            elif overclock_charges > 0:
                success_embed.description = f"⚡ Overclock active — **{overclock_charges}** charges left"

            if result["notes"]:
                success_embed.add_field(name="Expedition", value="\n".join(result["notes"]), inline=False)
            if result["team"]:
                success_embed.add_field(name="Server drive", value=team_text(result["team"]), inline=False)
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

        except Exception:
            logger.exception("Block credited but receipt delivery failed")
            receipt = f"Block #{result['height']} credited · +{reward_amount:.8g} {reward_symbol} · +{result['xp']} XP"
            if msg is not None:
                try:
                    await msg.edit(content=receipt, embeds=[], attachments=[])
                    return
                except discord.HTTPException:
                    logger.warning("Could not update the mining message", exc_info=True)
            await ctx.send(receipt)

    # ===== MINEDASH COMMAND =====
    @commands.hybrid_command(name="minedash", description="🎮 Open your personal mining dashboard")
    async def minedash(self, ctx: commands.Context):
        """Open an interactive mining dashboard"""
        if getattr(ctx, 'interaction', None):
            await ctx.defer()
        user_id = str(ctx.author.id)
        wallet, global_stats = await asyncio.gather(
            asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": user_id}),
            asyncio.to_thread(self.bot.mining_collection.find_one, {"_id": "global_stats"}),
        )
        wallet = wallet or {}
        mining_points = wallet.get("mining_points", 0)
        level = wallet.get("level", 1)
        total_blocks = (global_stats or {}).get("total_blocks", 0)
        record, progress = await self.room_progress(user_id, wallet)
        upgrades = record.get("upgrades") or {}
        team_blocks = await self.team_blocks(ctx.guild.id) if ctx.guild else None

        embed = discord.Embed(title="DCORE · Mining workshop", color=GALLERY_COLOR)
        embed.set_author(name=ctx.author.display_name, icon_url=ctx.author.display_avatar.url)
        details = embed.copy()
        details.add_field(name="Miner level", value=str(level), inline=True)
        details.add_field(name="Blocks mined", value=f"{mining_points:,}", inline=True)
        details.add_field(name="Network height", value=f"#{total_blocks:,}", inline=True)
        details.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)
        station_info(details, record)
        if team_blocks is not None:
            details.add_field(name="Server drive", value=team_text(team_blocks), inline=False)
        alt = "\n".join(f"{field.name}: {field.value.replace('**', '')}" for field in details.fields)

        try:
            art = await asyncio.to_thread(draw_dashboard, ctx.author.display_name, level, mining_points,
                                          total_blocks, upgrades, record, room_decorations(record, progress), team_blocks)
        except (OSError, ValueError):
            logger.exception("Could not render mining dashboard")
            art = None

        await send_workshop_art(ctx, embed, art, "dcore-minedash.jpg", description=alt[:1024],
                                fallback_embed=details, view=MiningDashboardView(self.bot, user_id))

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
        record, progress = await self.room_progress(user_id)
        levels = record.get("upgrades") or {}
        embed = discord.Embed(
            title="DCORE · Hardware",
            description="Choose a component to review its next level before paying in NOVO.",
            color=GALLERY_COLOR,
        )
        view = HardwareView(self, ctx.author.id)
        config = await self.get_server_mining_config(ctx.guild.id) if getattr(ctx, "guild", None) else None
        if config and any(t["symbol"] == config["token_symbol"] for t in self.tokens):
            average = (float(config["min_reward"]) + float(config["max_reward"])) / 2
            unit = config["token_symbol"]
        else:
            average, unit = 1, "base rewards"
        wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": user_id}) or {}
        level = wallet.get("level", 1)
        network = await self.get_reward_multiplier()
        before, before_xp = forecast(levels, level, network, average)
        details = embed.copy()
        details.add_field(name="24h simulator · one server",
            value=f"Now **{before:.5g} {unit}** · ~{before_xp:.0f} XP\n"
                  "Continuous mining at current network tier, including average lucky drops. "
                  "Excludes temporary boosts, overclock and streaks. A base reward is one normal random payout.",
            inline=False)
        suggestion = suggested_part(levels, level, network)
        details.set_footer(text="Suggested next part · " + suggestion)
        embed.set_footer(text="24h estimate · One server · Excludes temporary boosts, overclock and streaks")
        parts = []
        for key, (component, effect, _, _) in HARDWARE.items():
            current = levels.get(key, 0)
            maximum = UPGRADES[key]["max_level"]
            cost = self.calculate_upgrade_cost(key, current) if current < maximum else None
            status = f"**{cost:,} NOVO** · {upgrade_comparison(key, current)}" if cost is not None else "**Max level**"
            value = f"Lv {current}/{maximum} · {status}"
            estimate = None
            if cost is not None:
                output, xp = forecast({**levels, key: current + 1}, level, network, average)
                estimate = f"{output:.5g} {unit} · ~{xp:.0f} XP/day"
                value += f"\nAfter upgrade · {estimate}"
            parts.append((key, current, maximum, cost, estimate))
            details.add_field(name=f"{component} · {effect}", value=value, inline=False)
            view.add_upgrade(key, component, cost is None)
        await send_panel(ctx, embed, details, "dcore-hardware.jpg", draw_hardware, ctx.author.display_name,
                         levels, record, room_decorations(record, progress), parts,
                         f"{before:.5g} {unit} · ~{before_xp:.0f} XP", suggestion, view=view, ephemeral=True)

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

    async def team_blocks(self, guild_id):
        key = expedition.team_id(guild_id, datetime.now(timezone.utc).date())
        row = await asyncio.to_thread(self.bot.db["mine_teams"].find_one, {"_id": key}) or {}
        return row.get("blocks", 0)

    async def team_status(self, ctx, *, ephemeral=False):
        blocks = await self.team_blocks(ctx.guild.id) if ctx.guild else None
        record, progress = await self.room_progress(str(ctx.author.id))
        embed = discord.Embed(title="DCORE · Server drive",
                              description=team_text(blocks) if blocks is not None else "Server drives are available in servers only.",
                              color=GALLERY_COLOR)
        details = embed.copy()
        details.add_field(name="Personal boost", value="Use /mine_boost with 1–24 hours for double token rewards. "
                        "The server XP bonus is free and automatic.")
        await send_panel(ctx, embed, details, "dcore-server-drive.jpg", draw_server_drive,
                         getattr(ctx.guild, "name", "Server") if ctx.guild else "Direct messages",
                         record.get("upgrades") or {}, record, room_decorations(record, progress), blocks,
                         ephemeral=ephemeral)

    @commands.hybrid_command(name="mine_boost", description="View the server XP drive or buy a personal reward boost")
    async def mine_boost(self, ctx: commands.Context, hours: int = None):
        if hours is None:
            if getattr(ctx, "interaction", None):
                await ctx.defer()
            return await self.team_status(ctx)
        if not 1 <= hours <= 24:
            return await ctx.send("Hours must be between 1 and 24.")
        token = next((t for t in self.tokens if t.get("is_reward_eligible")), None)
        if not token:
            return await ctx.send("No reward token available.")
        uid, cost, symbol = str(ctx.author.id), hours * 5, token["symbol"]
        if not await confirm_purchase(ctx, discord.Embed(title="Extend personal boost?",
                description=f"Double token rewards for {hours} h · Pay **{cost} {symbol}**. Server XP is free.")):
            return

        def apply(session):
            key = {"user_id": uid}
            old = self.bot.mining_collection.find_one(key, session=session) or {}
            until = int(max(time.time(), old.get("boost_end_time", 0))) + hours * 3600
            paid = self.bot.wallets_collection.update_one({**key, symbol: {"$gte": cost}},
                {"$inc": {symbol: -cost}}, session=session)
            if not paid.modified_count:
                raise NFTActionError(f"Not enough {symbol}.")
            self.bot.mining_collection.update_one(key, {"$set": {"boost_end_time": until,
                "boost_multiplier": 2}}, upsert=True, session=session)
            return until

        try:
            until = await upgrade_transaction(self.bot.db, apply)
        except NFTActionError as exc:
            return await ctx.send(str(exc), ephemeral=True)
        await ctx.send(f"Double mining rewards until <t:{until}:f> · Paid {cost} {symbol}.", ephemeral=True)

    # ===== STATS COMMAND =====
    @commands.hybrid_command(name='mine_stats', description='View your mining statistics')
    async def mine_stats(self, ctx: commands.Context, days: Literal[7, 15, 30] = 7):
        """View detailed mining stats"""
        if getattr(ctx, "interaction", None):
            await ctx.defer()
        if days not in (7, 15, 30):
            return await ctx.send("Choose 7, 15 or 30 days.")

        uid = str(ctx.author.id)
        today = datetime.now(timezone.utc).date()
        wallet, production = await asyncio.gather(
            asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": uid}),
            asyncio.to_thread(expedition.production_data, self.bot.db, uid, today, days),
        )
        wallet = wallet or {}
        record, progress = await self.room_progress(uid, wallet)
        upgrades = record.get("upgrades") or {}
        mining_points = wallet.get("mining_points", 0)
        level = wallet.get("level", 1)
        xp = wallet.get("xp", 0)
        streak = record.get("streak", 0)
        rank = get_rank(level)

        bonuses = [f"+{round(rank[key] * 100)}% {label}" for key, label in
                   (("xp_bonus", "XP"), ("luck_bonus", "Luck")) if rank[key] > 0]
        bonus_text = " · ".join(bonuses) if bonuses else "None"
        remaining = max(0, math.ceil(record.get("boost_end_time", 0) - time.time()))
        boost = None
        if remaining:
            hours, minutes = divmod(math.ceil(remaining / 60), 60)
            boost = f'{record.get("boost_multiplier", 2):g}× rewards · {hours}h {minutes}m remaining'

        embed = discord.Embed(title=f"Mining stats · {ctx.author.display_name}", color=GALLERY_COLOR)
        embed.description = f"{days} days · UTC · Tracking starts with your first expedition block"
        details = embed.copy()
        details.add_field(name="Rank", value=f"{rank['name']} · Level {level}", inline=True)
        details.add_field(name="Total blocks", value=f"{mining_points:,}", inline=True)
        details.add_field(name="XP", value=f"{xp:,}", inline=True)
        details.add_field(name="Current streak", value=f"{streak} {'day' if streak == 1 else 'days'}", inline=True)
        details.add_field(name=f"Daily production · {days} days", value=expedition.production_text(*production), inline=False)
        details.add_field(name="Rank bonuses", value=bonus_text, inline=True)
        details.add_field(name="Installed hardware", value=hardware_loadout(upgrades), inline=False)
        if boost:
            details.add_field(name="Active boost", value=boost, inline=False)

        start, values, tokens = production
        daily = " · ".join(f"{start + timedelta(days=i):%d %b} {value}" for i, value in enumerate(values))
        rewards = " · ".join(f"{count:.6g} {symbol}" for symbol, count in sorted(tokens.items())) or "No rewards"
        alt = (f"{rank['name']} · Level {level} · {mining_points:,} lifetime blocks · {xp:,} XP · Streak: {streak} days. "
               f"Blocks per day (UTC): {daily}. Rewards: {rewards}.")

        try:
            art = await asyncio.to_thread(draw_mining_stats, ctx.author.display_name, level, rank["name"],
                                          mining_points, xp, streak, upgrades, record,
                                          room_decorations(record, progress), production, bonus_text, boost)
        except (OSError, ValueError):
            logger.exception("Could not render mining stats")
            art = None

        view = period_controls(View(timeout=180), ctx.author.id, self.mine_stats, days,
                               [(n, f"{n} days") for n in (7, 15, 30)], replace_attachments=True)
        await send_workshop_art(ctx, embed, art, "dcore-mine-stats.jpg", description=alt[:1024],
                                fallback_embed=details, view=view)

    # ===== COMPARE COMMAND =====
    @commands.hybrid_command(name='mine_compare', description='Compare mining stats with others')
    async def mine_compare(self, ctx: commands.Context, user: discord.Member = None):
        if getattr(ctx, "interaction", None):
            await ctx.defer()
        await self.show_comparison(ctx, user or ctx.author)

    async def show_comparison(self, ctx, target, *, ephemeral=False):
        async def load(member):
            uid = str(member.id)
            wallet = await asyncio.to_thread(self.bot.wallets_collection.find_one, {"user_id": uid}) or {}
            record, progress = await self.room_progress(uid, wallet)
            return wallet, record, progress

        first, second, network = await asyncio.gather(load(ctx.author), load(target), self.get_reward_multiplier())
        embed = discord.Embed(title="DCORE · Mining comparison", color=GALLERY_COLOR)
        embed.set_footer(text="24h continuous operation · Includes average lucky blocks · Excludes boosts and streak bonuses")
        details = embed.copy()
        players = []
        for member, (wallet, record, _) in ((ctx.author, first), (target, second)):
            level = wallet.get("level", 1)
            blocks = wallet.get("mining_points", 0)
            streak = record.get("streak", 0)
            parts = record.get("upgrades") or {}
            output, xp = forecast(parts, level, network, 1)
            efficiency = f"{UPGRADES['efficiency']['effect'](parts.get('efficiency', 0)):.0%}"
            cooldown = UPGRADES["speed"]["effect"](parts.get("speed", 0)) / 60
            suggestion = suggested_part(parts, level, network)
            hardware = [(component, parts.get(key, 0), UPGRADES[key]["max_level"])
                        for key, (component, _, _, _) in HARDWARE.items()]
            players.append((member.display_name, level, blocks, streak, hardware,
                            efficiency, cooldown, output, xp, suggestion))
            lines = " · ".join(f"{part} Lv {current}/{cap}" for part, current, cap in hardware)
            details.add_field(name=member.display_name, value=(
                f"Level {level} · {blocks:,} blocks · {streak} day streak\n{lines}\n"
                f"{efficiency} efficiency · {cooldown:g} min cooldown\n"
                f"~{output:.1f} base rewards/day · ~{xp:.0f} XP/day\nNext · {suggestion}"
            ), inline=True)
        _, record, progress = first
        await send_panel(ctx, embed, details, "dcore-comparison.jpg", draw_comparison,
                         ctx.author.display_name, record, room_decorations(record, progress), players,
                         ephemeral=ephemeral)

    # ===== STREAK COMMAND =====
    @commands.hybrid_command(name='mine_streak', description='View your mining streak')
    async def mine_streak(self, ctx: commands.Context):
        if getattr(ctx, "interaction", None):
            await ctx.defer()
        record, progress = await self.room_progress(str(ctx.author.id))
        streak = record.get("streak", 0)
        shields = record.get("shields", 0)
        last_mined = record.get("last_mine_date") or "No blocks yet"
        bonus = round((expedition.streak_factor(streak) - 1) * 100)
        milestone = next(((days, round((factor - 1) * 100))
                          for days, factor in expedition.STREAK_TIERS if days > streak), None)

        embed = discord.Embed(title="DCORE · Mining streak", color=GALLERY_COLOR)
        details = embed.copy()
        details.add_field(name="Current streak", value=f"{streak} {'day' if streak == 1 else 'days'}", inline=True)
        details.add_field(name="XP bonus", value=f"+{bonus}%", inline=True)
        details.add_field(name="Last mined", value=last_mined, inline=True)
        details.add_field(name="Streak shields", value=f"**{shields}/3** · Covers one missed UTC day. "
                          "Earn one every 7 streak days, find one in a chest or craft one for 5 workshop credits.",
                          inline=False)
        details.add_field(name="Next milestone",
                          value=f"{milestone[0]} days · +{milestone[1]}% XP" if milestone else "Maximum milestone reached.",
                          inline=False)
        await send_panel(ctx, embed, details, "dcore-streak.jpg", draw_streak, ctx.author.display_name,
                         record.get("upgrades") or {}, record, room_decorations(record, progress),
                         streak, shields, last_mined, bonus, milestone)

    # ===== LEADERBOARD COMMAND =====
    async def leaderboard_name(self, guild, user_id):
        fallback = f"User#{user_id}" if user_id else "Unknown miner"
        try:
            member_id = int(user_id)
        except (TypeError, ValueError):
            return fallback
        member = guild.get_member(member_id) if isinstance(guild, discord.Guild) else None
        user = member or self.bot.get_user(member_id)
        if user is not None:
            return " ".join(user.display_name.split()) or fallback

        cached = self.leaderboard_names.get(member_id)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        try:
            user = await asyncio.wait_for(self.bot.fetch_user(member_id), timeout=3)
        except discord.NotFound:
            self.leaderboard_names[member_id] = (fallback, time.monotonic() + 300)
            return fallback
        except (discord.HTTPException, TimeoutError):
            return fallback
        name = " ".join(user.display_name.split()) or fallback
        self.leaderboard_names[member_id] = (name, time.monotonic() + 900)
        return name

    @commands.hybrid_command(name='mine_leaderboard', description='🏆 View top miners')
    async def mine_leaderboard(self, ctx: commands.Context,
                               period: Literal["week", "month", "season", "all"] = "all"):
        if getattr(ctx, "interaction", None):
            await ctx.defer()
        today = datetime.now(timezone.utc).date()
        if period == "all":
            top_miners = await asyncio.to_thread(lambda: list(self.bot.wallets_collection.find(
                {"mining_points": {"$gt": 0}}, {"user_id": 1, "mining_points": 1, "level": 1}
            ).sort([("mining_points", -1), ("user_id", 1)]).limit(200)))
            caption = "All time"
        else:
            top_miners = await asyncio.to_thread(expedition.standings, self.bot.db, period, today)
            caption = f"{period.title()} · since {expedition.period_start(period, today)} UTC"
            if period == "season":
                caption += f" · Q{(today.month - 1) // 3 + 1}"

        def periods(view):
            return period_controls(view, ctx.author.id, self.mine_leaderboard, period,
                                   [("week", "Week"), ("month", "Month"), ("season", "Season"), ("all", "All time")],
                                   replace_attachments=True)

        if not top_miners:
            embed = discord.Embed(title="Mining leaderboard", color=GALLERY_COLOR,
                                  description=f"{caption}\nNo blocks recorded for this period.")
            await ctx.send(embed=embed, view=periods(View(timeout=180)))
            return

        total_miners = len(top_miners)
        per_page = 10
        total_pages = (total_miners + per_page - 1) // per_page
        global_stats = await asyncio.to_thread(self.bot.mining_collection.find_one, {"_id": "global_stats"})
        network_height = global_stats.get("total_blocks", 0) if global_stats else 0

        async def page_fn(page):
            start = page * per_page
            miners = top_miners[start:start + per_page]
            names = await asyncio.gather(
                *(self.leaderboard_name(ctx.guild, miner.get("user_id", "")) for miner in miners)
            )
            rows = []
            for position, (miner, name) in enumerate(zip(miners, names), start=start + 1):
                blocks = miner.get("mining_points", 0)
                level = miner.get("level", 1)
                rows.append((position, name, blocks, level, get_rank(level)["name"]))
            return await leaderboard_page(rows, caption, page, total_pages, total_miners, network_height)

        view = MiningLeaderboardView(ctx.author, page_fn, total_pages) if total_pages > 1 else View(timeout=180)
        await send_leaderboard(ctx.send, await page_fn(0), periods(view))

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
