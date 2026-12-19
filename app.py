# app.py — DCORE BOT v2.1 | POWERED BY DTEMPEST ECOSYSTEM
if __name__ == "__main__":
    from start_all import entry, on_stop
    entry("discord")

import discord
from discord.ext import commands, tasks
from discord import ButtonStyle
from discord.ui import View, Button
from pymongo import UpdateOne
import logging
import json
from datetime import datetime, timezone
import os
import math
import asyncio
import threading
import atexit
from dotenv import load_dotenv
from tools.admin_access import configured_ids
from tools.guild_policy import GUILD_CONFIG_DEFAULTS, read_policy
from tools.shared_database import PROJECT_ENV, open_database
from tools.dataIO import fileIO
from tools.ratelimit import rate_limiter
from tools.startup_ui import send_startup_notice
from tools.runtime_metrics import show_http_request
from tools.token_presence import rotate_token_presence
from tools.wallet_channel_log import WALLET_LOG_CHANNEL_ID
import importlib
import traceback
from web3 import Web3  # <-- AÑADIDO
from web3.middleware import geth_poa_middleware
load_dotenv(PROJECT_ENV)

# -------------------------------------------------
# Logging
# -------------------------------------------------
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logging.getLogger("httpx").addFilter(show_http_request)
logger = logging.getLogger("__main__")

def startup_status(stage):
    """Keep a local, credential-free startup checkpoint for this worker."""
    logger.info("Discord startup: %s", stage)
    try:
        path = PROJECT_ENV.parent / ".dcore-live" / "discord.status"
        path.write_text(f"{os.getpid()} {stage}\n", encoding="utf-8")
    except OSError:
        logger.warning("Unable to save the local Discord startup checkpoint.")

# -------------------------------------------------
# Discord Setup
# -------------------------------------------------
intents = discord.Intents.default()
intents.typing = True
intents.members = True
intents.message_content = True
intents.guild_messages = True

config_location = fileIO("config/config.json", "load")
Shards = config_location["Shards"]
DefaultPrefix = config_location.get("Prefix", ".")

_prefix_cache = {}

async def get_prefix(bot, message):
    if message.guild is None:
        return DefaultPrefix
    guild_id = str(message.guild.id)
    if guild_id in _prefix_cache:
        return _prefix_cache[guild_id]
    if hasattr(bot, 'prefixes_collection'):
        loop = asyncio.get_event_loop()
        doc = await loop.run_in_executor(
            None,
            lambda: bot.prefixes_collection.find_one({"guild_id": guild_id})
        )
        if doc:
            _prefix_cache[guild_id] = doc.get("prefix", DefaultPrefix)
            return _prefix_cache[guild_id]
    return DefaultPrefix

bot = commands.AutoShardedBot(shard_count=Shards, command_prefix=get_prefix, intents=intents)
bot._prefix_cache = _prefix_cache
bot.remove_command('help')

# -------------------------------------------------
# Constants
# -------------------------------------------------
ADMIN_IDS = configured_ids("ADMIN_ID")
ADMIN_ID = next(iter(ADMIN_IDS), None)
LOG_SERVER_ID = int(os.getenv("LOG_SERVER_ID"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID"))
ERROR_LOG_CHANNEL_ID = int(os.getenv("ERROR_LOG_CHANNEL_ID"))
MAIN_WALLET_ID = os.getenv("MAIN_WALLET_ID")
FEE_RECIPIENT_ID = os.getenv("FEE_RECIPIENT_ID")

# Attach to bot object for use in cogs
bot.admin_ids = ADMIN_IDS
bot.admin_id = ADMIN_ID
bot.log_server_id = LOG_SERVER_ID
bot.log_channel_id = LOG_CHANNEL_ID
bot.error_log_channel_id = ERROR_LOG_CHANNEL_ID
bot.main_wallet_id = MAIN_WALLET_ID
bot.fee_recipient_id = FEE_RECIPIENT_ID

# -------------------------------------------------
# === GLOBAL LEVELING SYSTEM ===
# -------------------------------------------------
def calculate_xp_for_level(level):
    """Calculates required XP for a given level."""
    return int(100 * (level ** 1.5))

async def add_xp(user_id, amount):
    """Adds XP to a user and handles level up."""
    loop = asyncio.get_event_loop()
    user_id = str(user_id)
    
    user_doc = await loop.run_in_executor(None, lambda: bot.wallets_collection.find_one({"user_id": user_id}))
    if not user_doc: return False
    
    current_xp = user_doc.get('xp', 0)
    current_level = user_doc.get('level', 1)
    new_xp = current_xp + amount
    
    level_up = False
    next_level_xp = calculate_xp_for_level(current_level)
    
    while new_xp >= next_level_xp:
        current_level += 1
        new_xp -= next_level_xp
        next_level_xp = calculate_xp_for_level(current_level)
        level_up = True
        
    await loop.run_in_executor(None, lambda: bot.wallets_collection.update_one(
        {"user_id": user_id},
        {"$set": {"xp": new_xp, "level": current_level}}
    ))
    return level_up, current_level

bot.add_xp = add_xp
bot.calculate_xp_for_level = calculate_xp_for_level

async def leave_unwanted_guild(guild, bot):
    config = getattr(bot, 'guild_config', GUILD_CONFIG_DEFAULTS)
    whitelisted = set(config.get("whitelisted", []))
    blacklisted = set(config.get("blacklisted", []))
    minimum_members = config.get("minimum_members", 100)
    bye_message = config.get("bye_message", "BYE BYE")

    if guild.id in whitelisted:
        return False
    if guild.id in blacklisted or (guild.member_count and guild.member_count < minimum_members):
        for channel in guild.text_channels:
            if channel.permissions_for(guild.me).send_messages:
                try:
                    await channel.send(bye_message, allowed_mentions=discord.AllowedMentions.none())
                except Exception:
                    pass
                break
        await asyncio.sleep(1)
        await guild.leave()
        logger.info(f"Left guild: {guild.name} ({guild.id}) — Members: {guild.member_count}")
        return True
    return False
starttime = datetime.now(timezone.utc)
Version = "2.1"

# -------------------------------------------------
# MongoDB
# -------------------------------------------------
db = open_database()
bot.db = db
bot.starttime = starttime
bot.wallets_collection = db['wallets']
bot.timelines_collection = db['timelines']
bot.character_collection = db['character']
bot.airdrops_collection = db['airdrops']
bot.trivia_drops_collection = db['trivia_drops']
bot.rain_schedules_collection = db['rain_schedules']
bot.tiprain_requests_collection = db['tiprain_requests']
bot.vip_members = db['vip_members']
bot.tokens_collection = db['tokens']
bot.command_usage_collection = db['command_usage']
bot.transactions_collection = db['transactions']
bot.token_flow_collection = db['token_flow']
bot.guilds_collection = db['servers']
bot.mining_collection = db['mining']
bot.prefixes_collection = db['server_prefixes']
bot.config_collection = db['bot_config']

# -------------------------------------------------
# Indexes
# -------------------------------------------------
def ensure_mongo_indexes():
    """Crea los indices que faltan. Sin esto casi toda consulta por user_id y
    los loops de notificacion hacen COLLSCAN sobre toda la coleccion, que es
    lo que dispara el consumo de Atlas."""
    specs = [
        ("studio_reminders", [("state", 1), ("due", 1)], {}),
        ("studio_faq", [("guild", 1)], {}),
        ("studio_links", [("purge_at", 1)], {"expireAfterSeconds": 0}),
        ("mine_claims", [("created", 1)], {"expireAfterSeconds": 7 * 86400}),
        ("mine_daily", [("day", 1), ("user_id", 1)], {}),
        ("mine_daily", [("user_id", 1), ("day", 1)], {}),
        ("wax_withdrawals", [("state", 1), ("next_check", 1)], {}),
        ("wallets", [("user_id", 1)], {}),
        ("wallets", [("address", 1)], {}),
        # Cooldown de mineria por (usuario, servidor) — ver cogs/mine.py
        ("mine_cooldowns", [("user_id", 1), ("guild_id", 1)], {"unique": True}),
        ("mine_cooldowns", [("ready_notification_sent", 1), ("last_mined", 1)],
         {"partialFilterExpression": {"ready_notification_sent": False}}),
        ("wallets", [("vote_notification_sent", 1), ("vote_block", 1)],
         {"partialFilterExpression": {"vote_notification_sent": False}}),
        ("mining", [("user_id", 1)], {}),
        ("transactions", [("user_id", 1)], {}),
        ("transactions", [("user_id", 1), ("timestamp", -1)], {}),
        ("wallet_operation_receipts", [("user_id", 1), ("status", 1), ("created", -1)], {}),
        ("wallet_operation_receipts", [("user_id", 1), ("created", -1)], {}),
        ("wallet_operation_receipts", [("kind", 1), ("status", 1), ("created", -1)], {}),
        ("transactions", [("from", 1), ("timestamp", -1)], {}),
        ("transactions", [("recipient_ids", 1), ("timestamp", -1)], {}),
        ("transactions", [("type", 1), ("status", 1), ("timestamp", -1)], {}),
        ("wallet_deposit_reviews", [("status", 1), ("created", -1)], {}),
        ("wallet_log_failures", [("created", 1)], {"expireAfterSeconds": 30 * 86400}),
        # Se actualizan en CADA comando / cada deposito-retiro (track_* helpers):
        ("command_usage", [("date", 1), ("command", 1)], {}),
        ("token_flow", [("date", 1), ("symbol", 1)], {}),
        # NFT: se consulta mucho por asset_id / user_id / status
        ("user_nfts", [("asset_id", 1)], {}),
        ("user_nfts", [("user_id", 1)], {}),
        ("user_nfts", [("status", 1)], {}),
        ("user_nfts", [("status", 1), ("listing_expires", 1)], {}),
        ("nft_auctions", [("state", 1), ("ends", 1)], {}),
        ("nft_auctions", [("guild_id", 1), ("state", 1), ("ends", 1)], {}),
        ("nft_coupons", [("seller", 1), ("active", 1), ("expires", 1)], {}),
        ("web3_board", [("guild_id", 1), ("kind", 1), ("active", 1), ("created", -1)], {}),
        ("web3_funds", [("guild_id", 1), ("kind", 1), ("state", 1)], {}),
        ("web3_funds", [("state", 1)], {}),
        ("web3_snapshots", [("guild_id", 1), ("created", -1)], {}),
        ("web3_proposals", [("guild_id", 1), ("created", -1)], {}),
        ("tiprain_requests", [("status", 1)], {}),
    ]
    for coll, keys, opts in specs:
        try:
            db[coll].create_index(keys, **opts)
        except Exception as e:
            logger.error(f"Index creation failed for {coll} {keys}: {e}")
    logger.info("Mongo indexes ensured")

ensure_mongo_indexes()

# -------------------------------------------------
# === TRACKING HELPERS (buffered in memory) ===
# -------------------------------------------------
# track_* se llama en CADA comando / cada deposito-retiro. Antes era una
# escritura a Mongo por llamada; ahora se acumula en memoria y se vuelca con
# bulk_write cada 60s. Reduce muchisimo las requests a Atlas.
_cmd_usage_buffer = {}   # (date, command) -> {"count": n, "users": {uid: n}}
_token_flow_buffer = {}  # (date, symbol)  -> {"total_in": x, "total_out": y}
_buffer_lock = threading.Lock()
_flush_stop = threading.Event()


def _today_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def track_command_usage(command_name, user_id=None):
    with _buffer_lock:
        entry = _cmd_usage_buffer.setdefault(
            (_today_utc(), command_name), {"count": 0, "users": {}}
        )
        entry["count"] += 1
        if user_id:
            uid = str(user_id)
            entry["users"][uid] = entry["users"].get(uid, 0) + 1


async def track_token_flow(symbol, amount, direction):  # direction: "in" or "out"
    with _buffer_lock:
        entry = _token_flow_buffer.setdefault(
            (_today_utc(), symbol), {"total_in": 0.0, "total_out": 0.0}
        )
        key = f"total_{direction}"
        entry[key] = entry.get(key, 0.0) + amount


def flush_usage_buffers():
    """Vuelca los buffers a Mongo con bulk_write (upsert + $inc)."""
    with _buffer_lock:
        cmd_items = list(_cmd_usage_buffer.items())
        _cmd_usage_buffer.clear()
        flow_items = list(_token_flow_buffer.items())
        _token_flow_buffer.clear()

    try:
        if cmd_items:
            ops = []
            for (date, command), data in cmd_items:
                inc = {"count": data["count"]}
                for uid, n in data["users"].items():
                    inc[f"users.{uid}"] = n
                ops.append(UpdateOne({"command": command, "date": date}, {"$inc": inc}, upsert=True))
            bot.command_usage_collection.bulk_write(ops, ordered=False)
        if flow_items:
            ops = []
            for (date, symbol), data in flow_items:
                inc = {k: v for k, v in data.items() if v}
                if inc:
                    ops.append(UpdateOne({"symbol": symbol, "date": date}, {"$inc": inc}, upsert=True))
            if ops:
                bot.token_flow_collection.bulk_write(ops, ordered=False)
    except Exception as e:
        logger.error(f"Usage buffer flush failed: {e}")
        # No perder datos: devolver lo acumulado al buffer para el proximo intento.
        with _buffer_lock:
            for (date, command), data in cmd_items:
                entry = _cmd_usage_buffer.setdefault((date, command), {"count": 0, "users": {}})
                entry["count"] += data["count"]
                for uid, n in data["users"].items():
                    entry["users"][uid] = entry["users"].get(uid, 0) + n
            for (date, symbol), data in flow_items:
                entry = _token_flow_buffer.setdefault((date, symbol), {"total_in": 0.0, "total_out": 0.0})
                for k, v in data.items():
                    entry[k] = entry.get(k, 0.0) + v


def _usage_flush_loop():
    while not _flush_stop.is_set():
        _flush_stop.wait(60)
        flush_usage_buffers()


bot.track_command_usage = track_command_usage
bot.track_token_flow = track_token_flow
bot.flush_usage_buffers = flush_usage_buffers

atexit.register(flush_usage_buffers)
threading.Thread(target=_usage_flush_loop, daemon=True, name="usage-flush").start()

# -------------------------------------------------
# === GESTIÓN DE TOKENS (DB + CACHÉ) ===
# -------------------------------------------------
def load_tokens_to_cache():
    """Carga tokens desde MongoDB a la caché del bot."""
    try:
        db_tokens = list(bot.tokens_collection.find({}, {'_id': 0}))
        if db_tokens:
            bot.tokens = db_tokens
            logger.info(f"Tokens cargados desde MongoDB → {len(bot.tokens)} listos")
        else:
            # Fallback a tokens.json para la primera migración
            try:
                with open("tokens.json", "r", encoding="utf-8") as f:
                    json_tokens = json.load(f)
                if json_tokens:
                    bot.tokens_collection.insert_many(json_tokens)
                    bot.tokens = list(bot.tokens_collection.find({}, {'_id': 0}))
                    logger.info(f"tokens.json migrados a MongoDB → {len(bot.tokens)} tokens")
                else:
                    bot.tokens = []
            except FileNotFoundError:
                bot.tokens = []
                logger.warning("tokens.json no encontrado y MongoDB vacío.")
        
    except Exception as e:
        logger.error(f"Error cargando tokens: {e}")
        bot.tokens = []

bot.load_tokens_to_cache = load_tokens_to_cache
load_tokens_to_cache()

# -------------------------------------------------
# === REDES WEB3 (PARA FUTUROS ERC20) ===
# -------------------------------------------------
alchemy_key = os.getenv('ALCHEMY_BASE_KEY')
bot.networks = {
    "ethereum": {"web3": Web3(Web3.HTTPProvider("https://cloudflare-eth.com"))},
    "polygon": {"web3": Web3(Web3.HTTPProvider("https://polygon-bor-rpc.publicnode.com"))},
    "base": {"web3": Web3(Web3.HTTPProvider(f"https://base-mainnet.g.alchemy.com/v2/{alchemy_key}"))},
    "base-sepolia": {"web3": Web3(Web3.HTTPProvider("https://sepolia.base.org"))},
    "bnb": {"web3": Web3(Web3.HTTPProvider("https://bsc-dataseed.binance.org/"))},
    "litecoin": {"rpc_url": "https://litecoin.altcoinexplorer.org/api"},
    "banano": {"rpc_url": os.getenv("BANANO_RPC_URL", "https://kaliumapi.appditto.com/api")},
}

# POA middleware not needed in web3 v7+ (auto-detected)

# -------------------------------------------------
# === ABI ERC20 (PARA FUTUROS TOKENS) ===
# -------------------------------------------------
bot.erc20_abi = [
    {
        "inputs": [{"internalType": "address", "name": "owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function"
    }
]

# -------------------------------------------------
# Universal Logging
# -------------------------------------------------
async def log_transaction_event(user_id, action, token_symbol, amount, address=None, status="success", error=None, tx_hash=None):
    if LOG_CHANNEL_ID == WALLET_LOG_CHANNEL_ID and action in {"deposit", "withdraw"} and status == "success":
        return  # Already handled by the dedicated wallet channel log.
    log_server = bot.get_guild(LOG_SERVER_ID)
    if not log_server: return
    log_channel = log_server.get_channel(LOG_CHANNEL_ID)
    if not log_channel: return

    try:
        user = await bot.fetch_user(int(user_id))
    except:
        user = None

    embed = discord.Embed(
        title=f"Transaction {action.capitalize()}",
        color=discord.Color.green() if status == "success" else discord.Color.red(),
        timestamp=datetime.now(timezone.utc)
    )
    embed.add_field(name="User", value=f"{user} ({user_id})" if user else user_id)
    embed.add_field(name="Action", value=action.capitalize())
    embed.add_field(name="Token", value=token_symbol)
    embed.add_field(name="Amount", value=f"{amount:.8f}")
    if address:
        embed.add_field(name="Address", value=f"`{address}`")
    if tx_hash:
        embed.add_field(name="Tx", value=f"[View](https://waxblock.io/transaction/{tx_hash})", inline=False)
    if error:
        embed.add_field(name="Error", value=error, inline=False)
    embed.set_footer(text="Tempest Bot v2.1")

    try:
        await log_channel.send(embed=embed)
    except Exception as e:
        logger.error(f"Log failed: {e}")

bot.log_transaction_event = log_transaction_event

# -------------------------------------------------
# HOT RELOAD COGS (RECARGA SIN APAGAR EL BOT)
# -------------------------------------------------
async def reload_all_cogs():
    from tools.retired_commands import unload_retired_commands
    await unload_retired_commands(bot)
    bot._extension_load_failures = []
    for filename in os.listdir('./cogs'):
        if filename.endswith('.py') and not filename.startswith('_'):
            cog_name = f"cogs.{filename[:-3]}"
            try:
                if cog_name == "cogs.deposit" and (PROJECT_ENV.parent / ".dcore-live" / "deposit.disabled").is_file():
                    if cog_name in bot.extensions:
                        await bot.unload_extension(cog_name)
                    logger.warning("Local deposit cog disabled: command, monitors and sweeps skipped")
                    continue
                if cog_name in bot.extensions:
                    await bot.reload_extension(cog_name)
                    logger.info(f"Reloaded: {cog_name}")
                else:
                    await bot.load_extension(cog_name)
                    logger.info(f"Loaded: {cog_name}")
            except Exception as e:
                bot._extension_load_failures.append(cog_name)
                logger.error(f"Failed to reload {cog_name}: {e}")
                traceback.print_exc()

# -------------------------------------------------
# Global Error Handler
# -------------------------------------------------
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound) or getattr(ctx, "nft_sales_error_handled", False):
        return
    
    # Prepara el reporte de error
    error_channel = bot.get_channel(bot.error_log_channel_id)
    if error_channel:
        embed = discord.Embed(
            title="🛑 CRITICAL COMMAND ERROR",
            color=0xFF0000,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="Command", value=f"`{ctx.command}`" if ctx.command else "Unknown", inline=True)
        embed.add_field(name="User", value=f"{ctx.author} ({ctx.author.id})", inline=True)
        embed.add_field(name="Guild", value=f"{ctx.guild.name} ({ctx.guild.id})" if ctx.guild else "DMs", inline=True)
        
        # Formatear el traceback
        error_msg = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        if len(error_msg) > 1000:
            error_msg = error_msg[:997] + "..."
            
        embed.add_field(name="Error Traceback", value=f"```py\n{error_msg}\n```", inline=False)
        embed.set_footer(text=f"DTEMPEST Emergency Protocol v{Version}")
        
        await error_channel.send(embed=embed)
    
    # Log local
    logger.error(f"Error in command {ctx.command}: {error}")
    # Opcional: responder al usuario si es un error manejable
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ You don't have permission to do that.", ephemeral=True)

# -------------------------------------------------
# Status Rotation
# -------------------------------------------------
@tasks.loop(minutes=10)
async def rotate_status():
    await rotate_token_presence(bot)


@tasks.loop(minutes=5)
async def update_bot_stats():
    raw_latency = bot.latency * 1000
    latency = int(raw_latency) if raw_latency != float('inf') and not math.isnan(raw_latency) else 0
    
    config = getattr(bot, 'guild_config', GUILD_CONFIG_DEFAULTS)
    whitelisted = set(config.get("whitelisted", []))
    blacklisted = set(config.get("blacklisted", []))
    minimum_members = config.get("minimum_members", 100)

    try:
        valid_guilds = [g for g in bot.guilds if g.id in whitelisted or (g.id not in blacklisted and g.member_count >= minimum_members)]
        total_users = sum(g.member_count for g in valid_guilds)
        total_channels = sum(len(g.channels) for g in valid_guilds)
        
        now_iso = datetime.now(timezone.utc).isoformat()
        bot.db['bot_stats'].update_one(
            {"_id": "stats"},
            {"$set": {
                "guilds": len(valid_guilds),
                "users": total_users,
                "channels": total_channels,
                "latency": latency,
                "updated_at": now_iso
            }},
            upsert=True
        )
        bot.db['service_heartbeats'].update_one(
            {"_id": "discord"},
            {"$set": {"updated_at": now_iso, "detail": f"{len(valid_guilds)} servers, {latency}ms"}},
            upsert=True
        )
    except Exception as e:
        logger.error(f"Error updating bot stats: {e}")

@rotate_status.before_loop
async def before_rotate_status():
    await bot.wait_until_ready()


@update_bot_stats.before_loop
async def before_update_bot_stats():
    await bot.wait_until_ready()

# -------------------------------------------------
# on_ready
# -------------------------------------------------
policy_lock = asyncio.Lock()


async def load_guild_config():
    async with policy_lock:
        bot.guild_config = await asyncio.to_thread(read_policy, bot.config_collection)


@tasks.loop(seconds=15)
async def refresh_policy():
    try:
        await load_guild_config()
    except Exception:
        logger.exception("Could not refresh server rules. Keeping the last valid policy.")


@bot.event
async def on_ready():
    startup_status("ready")
    logger.info(f"Bot online: {bot.user} ({bot.user.id})")

    await load_guild_config()
    if not refresh_policy.is_running():
        refresh_policy.start()

    if not rotate_status.is_running():
        rotate_status.start()
    if not update_bot_stats.is_running():
        update_bot_stats.start()

    config = getattr(bot, 'guild_config', GUILD_CONFIG_DEFAULTS)
    whitelisted = set(config.get("whitelisted", []))
    blacklisted = set(config.get("blacklisted", []))
    minimum_members = config.get("minimum_members", 100)
    valid_guilds = [g for g in bot.guilds if g.id in whitelisted or (g.id not in blacklisted and g.member_count >= minimum_members)]
    total_users = sum(g.member_count for g in valid_guilds)
    
    # Calculate total commands (Prefix + Slash)
    total_text_commands = len(bot.commands)
    total_slash_commands = len(bot.tree.get_commands())

    channel = bot.get_channel(LOG_CHANNEL_ID)
    if channel:
        await send_startup_notice(channel, bot, version=Version, started_at=starttime,
            servers=len(valid_guilds), users=total_users,
            text_commands=total_text_commands, slash_commands=total_slash_commands)

    logger.info("Bot ready. Command registration is handled automatically.")

    # Leave unwanted guilds on startup
    for guild in bot.guilds[:]:
        await leave_unwanted_guild(guild, bot)

@bot.event
async def on_guild_join(guild):
    await asyncio.sleep(2)
    await load_guild_config()
    left = await leave_unwanted_guild(guild, bot)
    if not left:
        logger.info(f"Joined guild: {guild.name} ({guild.id}) — Members: {guild.member_count}")

# -------------------------------------------------
# Load cogs
# -------------------------------------------------
async def load_extensions():
    await reload_all_cogs()

# -------------------------------------------------
# Main
# -------------------------------------------------
async def main():
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        startup_status("missing_token")
        logger.critical("DISCORD_BOT_TOKEN no encontrado en las variables de entorno!")
        raise EnvironmentError("Se requiere el token del bot")

    async with bot:  # Esta es la forma moderna y segura
        loop = asyncio.get_running_loop()
        on_stop(lambda: asyncio.run_coroutine_threadsafe(bot.close(), loop))
        startup_status("loading_extensions")
        await load_extensions()
        if not bot.is_closed():
            startup_status("connecting")
            try:
                await bot.start(token)
            except discord.LoginFailure:
                startup_status("login_failed")
                raise

if __name__ == "__main__":
    asyncio.run(main())
