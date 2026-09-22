# app.py — DCORE BOT v2.1 | POWERED BY DTEMPEST ECOSYSTEM
import discord
from discord.ext import commands, tasks
from discord import ButtonStyle
from discord.ui import View, Button
from pymongo import MongoClient
import certifi
import logging
import json
from datetime import datetime, timezone
import os
import math
import asyncio
from dotenv import load_dotenv
from tools.dataIO import fileIO
from tools.ratelimit import rate_limiter
import importlib
import traceback
from web3 import Web3  # <-- AÑADIDO
from web3.middleware import geth_poa_middleware
load_dotenv()

# -------------------------------------------------
# Logging
# -------------------------------------------------
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("__main__")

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
ADMIN_ID = int(os.getenv("ADMIN_ID"))
LOG_SERVER_ID = int(os.getenv("LOG_SERVER_ID"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID"))
ERROR_LOG_CHANNEL_ID = int(os.getenv("ERROR_LOG_CHANNEL_ID"))
MAIN_WALLET_ID = os.getenv("MAIN_WALLET_ID")
FEE_RECIPIENT_ID = os.getenv("FEE_RECIPIENT_ID")

# Attach to bot object for use in cogs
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

GUILD_CONFIG_DEFAULTS = {
    "whitelisted": [1360699488309612795, 1432036336805613610, 1404016122059030538, 1391117963721048084,
                    1412231199367102618, 1356306196990001222, 1339542145778061364, 1293270336627802132,
                    1317400671414124644, 1355972684810555512, 1370115651796078653,
                    1280704703440879687, 1300165225848242318, 1339542145778061364],
    "blacklisted": [663058054182469664, 1324150758194548828],
    "minimum_members": 100,
    "bye_message": "BYE BYE"
}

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
                    await channel.send(bye_message)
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
mongo_client = MongoClient(
    os.getenv('MONGO_URI'),
    tlsCAFile=certifi.where()
)
db = mongo_client['tempest']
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
# === TRACKING HELPERS ===
# -------------------------------------------------
async def track_command_usage(command_name, user_id=None):
    loop = asyncio.get_event_loop()
    inc = {"count": 1}
    if user_id:
        inc[f"users.{user_id}"] = 1
    await loop.run_in_executor(None, lambda: bot.command_usage_collection.update_one(
        {"command": command_name, "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")},
        {"$inc": inc},
        upsert=True
    ))

async def track_token_flow(symbol, amount, direction): # direction: "in" or "out"
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, lambda: bot.token_flow_collection.update_one(
        {"symbol": symbol, "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")},
        {"$inc": {f"total_{direction}": amount}},
        upsert=True
    ))

bot.track_command_usage = track_command_usage
bot.track_token_flow = track_token_flow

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
    for filename in os.listdir('./cogs'):
        if filename.endswith('.py') and not filename.startswith('_'):
            cog_name = f"cogs.{filename[:-3]}"
            try:
                if cog_name in bot.extensions:
                    await bot.reload_extension(cog_name)
                    logger.info(f"Reloaded: {cog_name}")
                else:
                    await bot.load_extension(cog_name)
                    logger.info(f"Loaded: {cog_name}")
            except Exception as e:
                logger.error(f"Failed to reload {cog_name}: {e}")
                traceback.print_exc()

# Comando secreto solo para ti
@bot.command(name="reload", hidden=True)
@commands.is_owner()
async def reload_cogs(ctx):
    await ctx.message.delete()
    msg = await ctx.send("Recargando todos los cogs...")
    await bot.wait_until_ready()
    await reload_all_cogs()
    await msg.edit(content="Todos los cogs recargados! Sync slash commands...")
    try:
        await bot.tree.sync()
        await msg.edit(content="✅ Cogs recargados y slash commands sincronizados!")
    except Exception as e:
        await msg.edit(content=f"⚠️ Cogs recargados pero sync falló: {e}")
        logger.error(f"Tree sync failed: {e}")

# -------------------------------------------------
# Global Error Handler
# -------------------------------------------------
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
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
@tasks.loop(minutes=5)
async def rotate_status():
    raw_latency = bot.latency * 1000
    latency = int(raw_latency) if raw_latency != float('inf') and not math.isnan(raw_latency) else 0
    await bot.change_presence(activity=discord.Game(name=f"{DefaultPrefix}help | Latency: {latency}ms"))
    
    config = getattr(bot, 'guild_config', GUILD_CONFIG_DEFAULTS)
    whitelisted = set(config.get("whitelisted", []))
    blacklisted = set(config.get("blacklisted", []))
    minimum_members = config.get("minimum_members", 100)

    try:
        valid_guilds = [g for g in bot.guilds if g.id in whitelisted or (g.id not in blacklisted and g.member_count >= minimum_members)]
        total_users = sum(g.member_count for g in valid_guilds)
        total_channels = sum(len(g.channels) for g in valid_guilds)
        
        bot.db['bot_stats'].update_one(
            {"_id": "stats"},
            {"$set": {
                "guilds": len(valid_guilds),
                "users": total_users,
                "channels": total_channels,
                "latency": latency,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
    except Exception as e:
        logger.error(f"Error updating bot stats: {e}")

@rotate_status.before_loop
async def before_rotate_status():
    await bot.wait_until_ready()

# -------------------------------------------------
# on_ready
# -------------------------------------------------
async def load_guild_config():
    loop = asyncio.get_event_loop()
    config = await loop.run_in_executor(
        None,
        lambda: bot.config_collection.find_one({"_id": "guild_config"})
    )
    if config:
        bot.guild_config = config
    else:
        bot.guild_config = GUILD_CONFIG_DEFAULTS.copy()
        await loop.run_in_executor(
            None,
            lambda: bot.config_collection.insert_one({"_id": "guild_config", **bot.guild_config})
        )

@bot.event
async def on_ready():
    logger.info(f"Bot online: {bot.user} ({bot.user.id})")

    await load_guild_config()

    if not rotate_status.is_running():
        rotate_status.start()

    config = getattr(bot, 'guild_config', GUILD_CONFIG_DEFAULTS)
    whitelisted = set(config.get("whitelisted", []))
    blacklisted = set(config.get("blacklisted", []))
    minimum_members = config.get("minimum_members", 100)
    valid_guilds = [g for g in bot.guilds if g.id in whitelisted or (g.id not in blacklisted and g.member_count >= minimum_members)]
    total_users = sum(g.member_count for g in valid_guilds)
    
    # Calculate total commands (Prefix + Slash)
    total_text_commands = len(bot.commands)
    total_slash_commands = len(bot.tree.get_commands())
    total_commands = total_text_commands + total_slash_commands

    channel = bot.get_channel(LOG_CHANNEL_ID)
    if channel:
        avatar_url = bot.user.avatar.url if bot.user.avatar else bot.user.default_avatar.url
        embed = discord.Embed(
            title="🟢 DCORE Protocol Online",
            description=(
                f"`v{Version}` · **{round(bot.latency * 1000)}ms** · **{len(valid_guilds)}** servers · **{total_users:,}** users\n"
                f"**{total_commands}** commands · **{len(bot.tokens)}** tokens · **{len(bot.networks)}** networks"
            ),
            color=0x00F0FF,  # matches the dashboard's cyan brand accent
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_thumbnail(url=avatar_url)
        embed.set_footer(text=f"DCORE Protocol v{Version} · Started {starttime.strftime('%H:%M:%S UTC')}", icon_url=avatar_url)

        await channel.send(embed=embed)

    # NOTE: No auto-sync on startup to avoid hitting Discord's 200/day limit.
    # Use /sync scope:global or /sync scope:clean manually when needed.
    logger.info("Bot ready. Use /sync to update commands if needed.")

    # Leave unwanted guilds on startup
    for guild in bot.guilds[:]:
        await leave_unwanted_guild(guild, bot)

@bot.event
async def on_guild_join(guild):
    await asyncio.sleep(2)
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
        logger.critical("DISCORD_BOT_TOKEN no encontrado en las variables de entorno!")
        raise EnvironmentError("Se requiere el token del bot")

    async with bot:  # Esta es la forma moderna y segura
        await load_extensions()   # Cargamos los cogs antes de conectar
        await bot.start(token)    # Inicia el bot

if __name__ == "__main__":
    asyncio.run(main())