import discord
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View, Button
import time
import random
import asyncio
import json
import hashlib
import os
import struct
from datetime import datetime, timezone, timedelta
import aiohttp
import ssl
import certifi
import logging
from tools.ratelimit import rate_limiter
from tools.mine_card_gen import generate_mine_card

logger = logging.getLogger(__name__)

BOT_ID = "bot"
DASHBOARD_URL = os.getenv("DASHBOARD_BASE_URL", "https://bot.dtempest.site")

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
UPGRADES = {
    "efficiency": {
        "name": "Mining Efficiency",
        "emoji": "⚡",
        "description": "Increases mining rewards by 10% per level",
        "max_level": 10,
        "base_cost": 80,
        "cost_multiplier": 1.5,
        "effect": lambda level: 1 + (level * 0.10)
    },
    "speed": {
        "name": "Mining Speed",
        "emoji": "🚀",
        "description": "-5 min cooldown per level (35 min minimum)",
        "max_level": 5,
        "base_cost": 200,
        "cost_multiplier": 2.0,
        "effect": lambda level: max(2100, 3600 - (level * 300))
    },
    "luck": {
        "name": "Lucky Miner",
        "emoji": "🍀",
        "description": "Increases chance of rare drops by 5% per level",
        "max_level": 5,
        "base_cost": 300,
        "cost_multiplier": 2.5,
        "effect": lambda level: 0.03 + (level * 0.05)
    },
    "xp_boost": {
        "name": "XP Boost",
        "emoji": "📈",
        "description": "+100% XP per level (2x at Lv1, 6x at Lv5)",
        "max_level": 5,
        "base_cost": 80,
        "cost_multiplier": 2.5,
        "effect": lambda level: 1 + level
    },
}

mining_stats = {}

DTEM_CHAIN_ID = "dtempest-chain-v1"
DTEM_CHAIN_VERSION = 1


def compute_tx_hash(block_number, prev_hash, nonce, miner_id, reward_symbol, reward_amount, timestamp):
    raw = f"{DTEM_CHAIN_ID}:{block_number}:{prev_hash}:{nonce}:{miner_id}:{reward_symbol}:{reward_amount}:{timestamp}"
    return hashlib.sha256(raw.encode()).hexdigest()


def compute_block_hash(block_number, prev_hash, merkle_root, timestamp, nonce):
    raw = f"{DTEM_CHAIN_ID}:block:{block_number}:{prev_hash}:{merkle_root}:{timestamp}:{nonce}"
    return hashlib.sha256(raw.encode()).hexdigest()


def compute_merkle_root(tx_hashes):
    if not tx_hashes:
        return hashlib.sha256(b"empty").hexdigest()
    if len(tx_hashes) == 1:
        return hashlib.sha256(tx_hashes[0].encode()).hexdigest()
    layer = [h.encode() for h in tx_hashes]
    while len(layer) > 1:
        next_layer = []
        for i in range(0, len(layer), 2):
            left = layer[i]
            right = layer[i + 1] if i + 1 < len(layer) else left
            next_layer.append(hashlib.sha256(left + right).digest())
        layer = next_layer
    return layer[0].hex()


async def seed_genesis_block(loop, mining_collection):
    existing = await loop.run_in_executor(
        None, lambda: mining_collection.find_one({"_id": "block:0"})
    )
    if existing:
        return
    genesis_hash = hashlib.sha256(f"{DTEM_CHAIN_ID}:genesis".encode()).hexdigest()
    genesis_doc = {
        "_id": "block:0",
        "block_number": 0,
        "chain_id": DTEM_CHAIN_ID,
        "chain_version": DTEM_CHAIN_VERSION,
        "hash": genesis_hash,
        "prev_hash": "0" * 64,
        "merkle_root": hashlib.sha256(b"genesis").hexdigest(),
        "nonce": 0,
        "timestamp": datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc).isoformat(),
        "timestamp_epoch": 1735689600,
        "miner": "GENESIS",
        "miner_rank": "Genesis",
        "miner_level": 0,
        "guild_id": None,
        "channel_id": None,
        "transactions": [],
        "tx_count": 0,
        "reward": {"symbol": "DTEM", "amount": 0, "precision": 6},
        "xp_gain": 0,
        "streak": 0,
        "upgrades_snapshot": {},
        "size_bytes": 0,
        "gas_used": 0,
    }
    await loop.run_in_executor(None, lambda: mining_collection.insert_one(genesis_doc))


def compute_event_tx_hash(tx_type, from_addr, to_addr, token_symbol, amount, nonce, timestamp):
    raw = f"{DTEM_CHAIN_ID}:event:{tx_type}:{from_addr}:{to_addr}:{token_symbol}:{amount}:{nonce}:{timestamp}"
    return hashlib.sha256(raw.encode()).hexdigest()


async def create_onchain_tx(loop, transactions_collection, tx_type, from_addr, to_addr, token_symbol, amount, precision=6, description="", guild_id=None, channel_id=None, extra=None):
    nonce = random.randint(100000, 999999)
    ts = datetime.now(timezone.utc)
    ts_iso = ts.isoformat()
    ts_epoch = int(ts.timestamp())
    tx_hash = compute_event_tx_hash(tx_type, from_addr, to_addr, token_symbol, amount, nonce, ts_iso)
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
    await loop.run_in_executor(None, lambda: transactions_collection.insert_one(tx_doc))
    return tx_hash


async def create_block_document(loop, mining_collection, transactions_collection, user_id, reward_symbol, reward_amount, reward_token, total_blocks, xp_gain, current_level, rank_name, streak, upgrades, guild_id, channel_id):
    await seed_genesis_block(loop, mining_collection)
    block_number = total_blocks
    nonce = random.randint(100000, 999999)
    ts = datetime.now(timezone.utc)
    ts_iso = ts.isoformat()
    ts_epoch = int(ts.timestamp())

    prev_block = await loop.run_in_executor(
        None,
        lambda: mining_collection.find_one({"_id": "last_block"}, {"hash": 1})
    )
    prev_hash = prev_block.get("hash", "0" * 64) if prev_block else "0" * 64

    tx_hash = compute_tx_hash(block_number, prev_hash, nonce, user_id, reward_symbol, reward_amount, ts_iso)

    merkle_root = compute_merkle_root([tx_hash])
    block_hash = compute_block_hash(block_number, prev_hash, merkle_root, ts_iso, nonce)

    block_doc = {
        "_id": f"block:{block_number}",
        "block_number": block_number,
        "chain_id": DTEM_CHAIN_ID,
        "chain_version": DTEM_CHAIN_VERSION,
        "hash": block_hash,
        "prev_hash": prev_hash,
        "merkle_root": merkle_root,
        "nonce": nonce,
        "timestamp": ts_iso,
        "timestamp_epoch": ts_epoch,
        "miner": user_id,
        "miner_rank": rank_name,
        "miner_level": current_level,
        "guild_id": str(guild_id) if guild_id else None,
        "channel_id": str(channel_id) if channel_id else None,
        "transactions": [tx_hash],
        "tx_count": 1,
        "reward": {
            "symbol": reward_symbol,
            "amount": reward_amount,
            "precision": reward_token.get("precision", 6) if reward_token else 6,
        },
        "xp_gain": xp_gain,
        "streak": streak,
        "upgrades_snapshot": {k: v for k, v in upgrades.items() if v > 0} if upgrades else {},
        "size_bytes": 0,
        "gas_used": 0,
    }

    tx_doc = {
        "_id": tx_hash,
        "tx_hash": tx_hash,
        "block_number": block_number,
        "block_hash": block_hash,
        "chain_id": DTEM_CHAIN_ID,
        "type": "mine",
        "from": "DTEMPEST_PROTOCOL",
        "to": user_id,
        "amount": reward_amount,
        "token": reward_symbol,
        "precision": reward_token.get("precision", 6) if reward_token else 6,
        "nonce": nonce,
        "timestamp": ts_iso,
        "timestamp_epoch": ts_epoch,
        "status": "confirmed",
        "confirmations": 1,
        "gas_used": 0,
        "description": f"Mining reward - Block #{block_number}",
        "user_id": user_id,
    }

    await loop.run_in_executor(None, lambda: mining_collection.insert_one(block_doc))
    await loop.run_in_executor(None, lambda: transactions_collection.insert_one(tx_doc))
    await loop.run_in_executor(None, lambda: mining_collection.update_one(
        {"_id": "last_block"}, {"$set": {"hash": block_hash, "block_number": block_number}}, upsert=True
    ))

    return tx_hash, block_hash


class CommandButtons(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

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

    @discord.ui.button(label="⛏️ Mine Again", style=discord.ButtonStyle.success, custom_id="mine_again_btn")
    async def mine_again(self, interaction: discord.Interaction, button: Button):
        command = self.bot.get_command("mine")
        if command:
            ctx = await self.bot.get_context(interaction.message)
            ctx.author = interaction.user
            await interaction.response.defer()
            try:
                await command.invoke(ctx)
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Mine command not found.", ephemeral=True)

    @discord.ui.button(label="📊 Upgrades", style=discord.ButtonStyle.primary, custom_id="mine_upgrades_btn")
    async def upgrades(self, interaction: discord.Interaction, button: Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your session.", ephemeral=True)
            return
        cog = self.bot.get_cog("MiningSimulator")
        if cog:
            await interaction.response.defer()
            try:
                ctx = await self.bot.get_context(interaction.message)
                ctx.author = interaction.user
                await cog.mine_upgrades(ctx)
            except Exception as e:
                await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Mining cog not found.", ephemeral=True)

    @discord.ui.button(label="🗳️ Vote", style=discord.ButtonStyle.secondary, custom_id="mine_vote_btn")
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

    @discord.ui.button(label="💰 Earns", style=discord.ButtonStyle.secondary, custom_id="mine_earns_btn")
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
            await interaction.response.send_message("❌ Earns cog not found. Use `/earns` manually.", ephemeral=True)

    @discord.ui.button(label="📝 Changelog", style=discord.ButtonStyle.secondary, custom_id="mine_changelog_btn")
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

        start_btn = discord.ui.Button(label="⛏️ START MINING", style=discord.ButtonStyle.success, custom_id="mine_start")
        start_btn.callback = self.mine_callback
        self.add_item(start_btn)

        stats_btn = discord.ui.Button(label="📊 STATS", style=discord.ButtonStyle.primary, custom_id="mine_stats")
        stats_btn.callback = self.stats_callback
        self.add_item(stats_btn)

        upgrades_btn = discord.ui.Button(label="⚡ UPGRADES", style=discord.ButtonStyle.primary, custom_id="mine_upgrades")
        upgrades_btn.callback = self.upgrades_callback
        self.add_item(upgrades_btn)

        streak_btn = discord.ui.Button(label="🔥 STREAK", style=discord.ButtonStyle.primary, custom_id="mine_streak")
        streak_btn.callback = self.streak_callback
        self.add_item(streak_btn)

        compare_btn = discord.ui.Button(label="⚔️ COMPARE", style=discord.ButtonStyle.secondary, custom_id="mine_compare")
        compare_btn.callback = self.compare_callback
        self.add_item(compare_btn)

        boost_btn = discord.ui.Button(label="🚀 BOOST", style=discord.ButtonStyle.secondary, custom_id="mine_boost")
        boost_btn.callback = self.boost_callback
        self.add_item(boost_btn)

        leaderboard_btn = discord.ui.Button(label="🏆 LEADERBOARD", style=discord.ButtonStyle.secondary, custom_id="mine_leaderboard")
        leaderboard_btn.callback = self.leaderboard_callback
        self.add_item(leaderboard_btn)

    async def mine_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.defer()
        command = self.bot.get_command("mine")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)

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
        await interaction.response.defer()
        command = self.bot.get_command("mine_upgrades")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)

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
        await interaction.response.send_message("Mention a user to compare with: `/mine compare @user`", ephemeral=True)

    async def boost_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.send_message("Use `/mine boost <hours>` to activate a boost!", ephemeral=True)

    async def leaderboard_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your dashboard!", ephemeral=True)
            return
        await interaction.response.defer()
        command = self.bot.get_command("mine_leaderboard")
        ctx = await self.bot.get_context(interaction.message)
        ctx.author = interaction.user
        await ctx.invoke(command)


class MiningSimulator(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.active_mining_sessions = {}
        self.config_mine_col = bot.db['config_mine']
        self.check_mining_time.start()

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
                "upgrades": db_stats.get("upgrades", {}),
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

# ===== MAIN MINING COMMAND =====
    @commands.hybrid_command(name='mine', description='⛏️ Start mining on DTEMPEST Chain.')
    async def mine(self, ctx: commands.Context):
        # Defer for slash commands to prevent timeout during animations
        if ctx.interaction:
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
        upgrades = user_stats.get("upgrades", {})

        # Overclock check
        overclock_charges = user_wallet.get('overclock_charges', 0)
        last_mined = user_wallet.get('last_mined', 0.0)

        # Speed upgrade reduces cooldown
        speed_level = upgrades.get("speed", 0)
        cooldown = UPGRADES["speed"]["effect"](speed_level)

        # If user has overclock charges, skip cooldown check
        # FIX: Use atomic decrement — only deduct if charges > 0
        # This prevents consuming a charge if mining fails later
        used_overclock = False
        if overclock_charges > 0:
            oc_result = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one_and_update(
                {'user_id': user_id, 'overclock_charges': {'$gt': 0}},
                {'$inc': {'overclock_charges': -1}},
                return_document=True
            ))
            if oc_result:
                used_overclock = True
                overclock_charges = oc_result.get('overclock_charges', 0)

        if not used_overclock and user_id != NO_COOLDOWN_USER_ID:
            # Wallet-based cooldown check (respects speed upgrade)
            if last_mined > 0 and time.time() - last_mined < cooldown:
                rem = cooldown - (time.time() - last_mined)
                await ctx.send(f"⏳ Cooling down: {int(rem//60)}m {int(rem%60)}s", ephemeral=True)
                return

            # Rate limiter cooldown check (spam protection, uses dynamic cooldown)
            in_cooldown, cd_remaining = rate_limiter.check_cooldown(user_id, "mine", cooldown)
            if in_cooldown:
                mins, secs = divmod(cd_remaining, 60)
                await ctx.send(
                    embed=discord.Embed(
                        title="⏳ Mining Cooldown",
                        description=f"Please wait {int(mins)}m {int(secs)}s before mining again.",
                        color=discord.Color.orange()
                    ),
                    ephemeral=True
                )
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
            # Animation
            embed = discord.Embed(title="⚡ DTEMPEST CORE MINER", color=COLORS['mining'], timestamp=datetime.now(timezone.utc))
            embed.set_author(name=f"Node ID: {user_id[-6:]}", icon_url=ctx.author.display_avatar.url)

            multiplier = await self.get_reward_multiplier(user_stats)

            phases = [
                ("🔍 SCANNING NET...", "\u001b[1;34m[STATUS] Searching for available peers...\n\u001b[0;32mConnect: 127.0.0.1:9050\nLatency: 12ms"),
                ("🔐 HASHING BLOCK...", f"\u001b[1;33m[WORK] Computing SHA-256 hashes...\n\u001b[0;32mNonce: {random.randint(100000,999999)}\nDiff: {multiplier:.2f}x"),
                ("🔨 VALIDATING...", "\u001b[1;35m[CORE] Verifying Merkle Root tree...\n\u001b[0;32mStatus: Block Validated\nBroadcasting: 100%"),
            ]

            msg = await ctx.send(embed=embed)

            for title, desc in phases:
                embed.description = f"```ansi\n\u001b[1;37m{title}\n{desc}\n```"
                await msg.edit(embed=embed)
                await asyncio.sleep(1.2)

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

            # Credit user (bot was already debited atomically above)
            await loop.run_in_executor(None, lambda: self.bot.wallets_collection.update_one(
                {'user_id': user_id},
                {
                    '$inc': {reward_symbol: reward_amount, 'mining_points': 1},
                    '$set': {
                        'last_mined': time.time(),
                        'last_mine_channel': str(ctx.channel.id),
                        'ready_notification_sent': False
                    }
                }
            ))

            # Log transaction & create block
            tx_hash, block_hash = await create_block_document(
                loop, self.bot.mining_collection, self.bot.transactions_collection,
                user_id, reward_symbol, reward_amount, reward_token,
                total_blocks, xp_gain, current_level,
                get_rank(user_wallet.get('level', 1))['name'],
                user_stats.get("streak", 0), upgrades,
                ctx.guild.id if ctx.guild else None,
                ctx.channel.id
            )

            # Update user stats
            user_stats = mining_stats[user_id]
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
            try:
                await loop.run_in_executor(None, lambda: self.bot.mining_collection.update_one(
                    {'user_id': user_id},
                    {'$set': {
                        'total_mined': user_stats.get('total_earnings', 0),
                        'total_blocks': user_stats.get('total_blocks', 0),
                        'streak': user_stats.get('streak', 0),
                        'last_mine_date': user_stats.get('last_mine_date'),
                        'upgrades': user_stats.get('upgrades', {}),
                        'boost_end_time': user_stats.get('boost_end_time', 0)
                    }},
                    upsert=True
                ))
            except Exception as e:
                logger.error(f"Error saving mining stats to MongoDB: {e}")

            # Overclock event (3% chance)
            overclock_triggered = False
            if overclock_charges == 0 and random.random() < 0.03:
                overclock_triggered = True
                await loop.run_in_executor(None, lambda: self.bot.wallets_collection.update_one({'user_id': user_id}, {'$set': {'overclock_charges': 3}}))

            # Final embed — the numbers get rendered into a Pillow card
            # image instead of a stack of text fields, for a more
            # professional/game-like result screen.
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
                overclock=overclock_triggered,
            ))

            title = "⛏️ Block Mined"
            color = COLORS['success']
            if lucky:
                title = "🍀 Lucky Drop!"
                color = COLORS['gold']
            elif overclock_triggered:
                title = "⚡ Overclock Detected!"
                color = COLORS['legendary']

            success_embed = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
            if overclock_charges > 0 and not overclock_triggered:
                success_embed.description = f"⚡ Overclock active — **{overclock_charges}** charges left"

            fname = f"mine_{user_id}_{total_blocks}.png"
            success_embed.set_image(url=f"attachment://{fname}")

            # Active upgrades, only shown if the user has any
            upgrade_lines = []
            eff_level = upgrades.get("efficiency", 0)
            spd_level = upgrades.get("speed", 0)
            lck_level = upgrades.get("luck", 0)
            xpb_level = upgrades.get("xp_boost", 0)
            if eff_level > 0:
                upgrade_lines.append(f"⚡ Efficiency Lv{eff_level} (+{eff_level * 10}%)")
            if spd_level > 0:
                cd_min = UPGRADES["speed"]["effect"](spd_level) // 60
                upgrade_lines.append(f"🚀 Speed Lv{spd_level} ({cd_min}m CD)")
            if lck_level > 0:
                luck_pct = int(UPGRADES["luck"]["effect"](lck_level) * 100)
                upgrade_lines.append(f"🍀 Luck Lv{lck_level} ({luck_pct}%)")
            if xpb_level > 0:
                upgrade_lines.append(f"📈 XP Boost Lv{xpb_level} ({xpb_level + 1}x)")
            if upgrade_lines:
                success_embed.add_field(name="🔧 Active Upgrades", value=" · ".join(upgrade_lines), inline=False)

            success_embed.add_field(
                name="🔗 Explorer",
                value=f"[Transaction]({DASHBOARD_URL}/explore/tx/{tx_hash}) · [Block #{total_blocks}]({DASHBOARD_URL}/explore/block/{total_blocks})",
                inline=False
            )
            success_embed.set_footer(text=f"DTEMPEST Chain  •  TX {tx_hash[:12]}…")

            view = MiningResultView(self.bot, ctx.author.id)
            await msg.edit(embed=success_embed, attachments=[discord.File(card_buf, filename=fname)], view=view)

            # Record successful use for rate limiting
            rate_limiter.record_use(user_id, "mine")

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
        
        # Create main dashboard embed
        embed = discord.Embed(
            title="⚡ DTEMPEST MINING DASHBOARD v2.0 ⚡",
            description="",
            color=discord.Color.from_rgb(0, 191, 255),
            timestamp=datetime.now(timezone.utc)
        )
        
        embed.set_author(
            name=f"⛏️ Miner: {ctx.author.display_name}",
            icon_url=ctx.author.display_avatar.url
        )
        
        # Stats row
        blocks_text = f"Blocks Mined: {mining_points:,}"
        level_text = f"Level: {level}"
        height_text = f"Network Height: #{total_blocks:,}"
        embed.add_field(
            name="📊 YOUR STATS",
            value=f"```yaml\n{blocks_text}\n{level_text}\n{height_text}```",
            inline=True
        )
        
        embed.add_field(
            name="⚡ QUICK ACTIONS",
            value="""```
Click the buttons below to:
• ⛏️ Start Mining
• 📊 View Stats
• ⚡ Buy Upgrades
• 🔥 Check Streak
• 🏆 Leaderboard
```""",
            inline=True
        )
        
        # Mining power indicator
        power_bar = "▓" * min(10, max(1, level // 5))
        power_text = f"Power: {power_bar} (Lvl {level})"
        embed.add_field(
            name="💎 MINING POWER",
            value=f"```{power_text}```",
            inline=False
        )
        
        embed.set_thumbnail(url="https://i.ibb.co/dYL5x5k/logo.png")
        embed.set_footer(text="DTEMPEST Mining System v2.0 | Click buttons below to interact")
        
        view = MiningDashboardView(self.bot, user_id)
        await ctx.send(embed=embed, view=view)

    # ===== UPGRADES COMMAND =====
    @commands.hybrid_command(name='mine_upgrades', description='View available mining upgrades')
    async def mine_upgrades(self, ctx: commands.Context):
        """View available upgrades"""
        user_id = str(ctx.author.id)
        user_stats = await self.get_user_stats(user_id)
        upgrades = user_stats.get("upgrades", {})
        
        embed = discord.Embed(
            title="⚡ Mining Upgrades",
            description=(
                "Purchase upgrades to enhance your mining capabilities!\n\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                "💡 Need more DTEM? [Buy DTEM on Alcor Exchange](https://alcor.exchange/v/wax/swap?input=wax-eosio.token&output=dtem-tempestgame1)\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            ),
            color=COLORS['gold']
        )
        
        for upg_id, upg in UPGRADES.items():
            current = upgrades.get(upg_id, 0)
            max_level = upg["max_level"]
            cost = self.calculate_upgrade_cost(upg_id, current)
            
            if current >= max_level:
                status = "✅ MAXED"
            else:
                status = f"💰 {cost:,} DTEM"
            
            embed.add_field(
                name=f"{upg['emoji']} {upg['name']} (Lvl {current}/{max_level})",
                value=f"{upg['description']}\n{status}",
                inline=False
            )
        
        embed.set_footer(text="Use /mine upgrade <type> to purchase!")
        
        view = View(timeout=60)
        buy_btn = discord.ui.Button(
            label="Buy DTEM",
            emoji="🛒",
            style=discord.ButtonStyle.link,
            url="https://alcor.exchange/v/wax/swap?input=wax-eosio.token&output=dtem-tempestgame1"
        )
        view.add_item(buy_btn)
        
        await ctx.send(embed=embed, view=view)

    # ===== UPGRADE COMMAND =====
    @commands.hybrid_command(name='mine_upgrade', description='Buy a mining upgrade')
    async def mine_upgrade(self, ctx: commands.Context, upgrade_type: str):
        """Buy a specific upgrade"""
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        
        upgrade_type = upgrade_type.lower()
        if upgrade_type not in UPGRADES:
            await ctx.send(f"❌ Invalid upgrade! Use: {', '.join(UPGRADES.keys())}")
            return
        
        upgrade = UPGRADES[upgrade_type]
        user_stats = await self.get_user_stats(user_id)
        upgrades = user_stats.get("upgrades", {})
        current_level = upgrades.get(upgrade_type, 0)
        
        if current_level >= upgrade["max_level"]:
            await ctx.send(f"❌ {upgrade['name']} is already at max level!")
            return

        cost = self.calculate_upgrade_cost(upgrade_type, current_level)

        # Use DTX or primary token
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

        user_stats["upgrades"][upgrade_type] = current_level + 1

        # Save upgrades to MongoDB immediately
        try:
            save_doc = {
                'upgrades': user_stats.get('upgrades', {}),
                'total_mined': user_stats.get('total_earnings', 0),
                'total_blocks': user_stats.get('total_blocks', 0),
                'boost_end_time': user_stats.get('boost_end_time', 0)
            }
            await loop.run_in_executor(None, lambda doc=save_doc: self.bot.mining_collection.update_one(
                {'user_id': user_id},
                {'$set': doc},
                upsert=True
            ))
        except Exception as e:
            logger.error(f"Error saving upgrade to MongoDB: {e}")
        
        new_level = current_level + 1
        effect = upgrade["effect"](new_level)
        
        embed = discord.Embed(
            title=f"✅ Upgrade Purchased!",
            description=f"You bought **{upgrade['name']}** to level {new_level}!",
            color=COLORS['success']
        )
        embed.add_field(name="Effect", value=upgrade["description"], inline=False)

        try:
            upgrade_tx = await create_onchain_tx(
                loop, self.bot.transactions_collection,
                tx_type="upgrade", from_addr=user_id, to_addr="DTEMPEST_PROTOCOL",
                token_symbol=pay_symbol, amount=cost,
                precision=primary_token.get('precision', 6) if primary_token else 6,
                description=f"Mining upgrade - {upgrade['name']} to level {new_level}",
                guild_id=ctx.guild.id if ctx.guild else None,
                channel_id=ctx.channel.id,
                extra={"upgrade_type": upgrade_type, "new_level": new_level}
            )
            embed.add_field(name="🔗 Explorer", value=f"[View Transaction](https://bot.dtempest.site/explore/tx/{upgrade_tx})", inline=False)
        except Exception:
            pass

        await ctx.send(embed=embed)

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
                    'upgrades': user_stats.get('upgrades', {}),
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

        try:
            boost_tx = await create_onchain_tx(
                loop, self.bot.transactions_collection,
                tx_type="boost", from_addr=user_id, to_addr="DTEMPEST_PROTOCOL",
                token_symbol=pay_symbol, amount=cost,
                precision=primary_token.get('precision', 6) if primary_token else 6,
                description=f"Mining boost - {hours}h 2x rewards",
                guild_id=ctx.guild.id if ctx.guild else None,
                channel_id=ctx.channel.id,
                extra={"hours": hours, "multiplier": 2}
            )
            embed.add_field(name="🔗 Explorer", value=f"[View Transaction](https://bot.dtempest.site/explore/tx/{boost_tx})", inline=False)
        except Exception:
            pass

        await ctx.send(embed=embed)

    # ===== STATS COMMAND =====
    @commands.hybrid_command(name='mine_stats', description='View your mining statistics')
    async def mine_stats(self, ctx: commands.Context):
        """View detailed mining stats"""
        user_id = str(ctx.author.id)
        loop = asyncio.get_event_loop()
        
        user_wallet = await loop.run_in_executor(None, lambda: self.bot.wallets_collection.find_one({'user_id': user_id}))
        user_stats = await self.get_user_stats(user_id)
        upgrades = user_stats.get("upgrades", {})
        
        mining_points = user_wallet.get('mining_points', 0)
        level = user_wallet.get('level', 1)
        xp = user_wallet.get('xp', 0)
        streak = user_stats.get("streak", 0)
        
        # Calculate total earnings
        total_earnings = user_stats.get("total_earnings", 0)
        
        embed = discord.Embed(
            title=f"⛏️ Mining Stats - {ctx.author.display_name}",
            color=COLORS['primary']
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
        
        # Show upgrades
        upgrades_text = ""
        for upg_id, upg in UPGRADES.items():
            lvl = upgrades.get(upg_id, 0)
            upgrades_text += f"{upg['emoji']} {upg['name']}: Lvl {lvl}/{upg['max_level']}\n"
        
        embed.add_field(name="⚡ Upgrades", value=upgrades_text or "No upgrades purchased", inline=False)
        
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
                "upgrades": sum(stats.get("upgrades", {}).values())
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

    @tasks.loop(seconds=60)
    async def check_mining_time(self):
        """Monitorea el tiempo de minería y notifica cuando el cooldown termina."""
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        try:
            # Buscar usuarios que no han sido notificados y tienen canal registrado
            # FIX: Limit to 50 per cycle to avoid scanning entire collection
            query = {
                "ready_notification_sent": False,
                "last_mined": {"$exists": True},
                "last_mine_channel": {"$exists": True}
            }
            users_to_check = await loop.run_in_executor(None, lambda: list(self.bot.wallets_collection.find(query).sort("last_mined", 1).limit(50)))

            for user_doc in users_to_check:
                user_id = user_doc["user_id"]
                last_mined = user_doc["last_mined"]
                channel_id = user_doc["last_mine_channel"]
                
                # Para el cooldown, intentamos obtener las mejoras reales de la base de datos
                # ya que mining_stats (memoria) puede estar vacío tras un reinicio
                m_stats = await loop.run_in_executor(None, lambda: self.bot.mining_collection.find_one({"user_id": user_id}))
                upgrades = m_stats.get("upgrades", {}) if m_stats else {}
                
                speed_level = upgrades.get("speed", 0)
                cooldown = UPGRADES["speed"]["effect"](speed_level)

                if time.time() - last_mined >= cooldown:
                    # El tiempo se cumplió! Notificar.
                    channel = self.bot.get_channel(int(channel_id))
                    if channel:
                        try:
                            await channel.send(f"⛏️ <@{user_id}> you can now mine again!")
                        except Exception as e:
                            logger.error(f"Error sending mine notification to {user_id}: {e}")
                    
                    # Marcar como notificado para evitar bucles
                    await loop.run_in_executor(None, lambda: self.bot.wallets_collection.update_one(
                        {"user_id": user_id},
                        {"$set": {"ready_notification_sent": True}}
                    ))

        except Exception as e:
            logger.error(f"Error in check_mining_time loop: {e}")

    @check_mining_time.before_loop
    async def before_check_mining_time(self): await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(MiningSimulator(bot))
