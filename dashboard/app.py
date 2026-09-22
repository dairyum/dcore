from flask import Flask, jsonify, request, redirect, session, url_for, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit
from pymongo import MongoClient
from bson import ObjectId
import certifi
import os
from dotenv import load_dotenv
from datetime import datetime, timezone, timedelta
from collections import defaultdict
import time
import math
import random
import requests
import secrets
import hashlib
import hmac
import base64
import json
import re
import struct
import threading
import eventlet

load_dotenv()

DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "")
DISCORD_REDIRECT_URI_LOCAL = os.getenv("DISCORD_REDIRECT_URI_LOCAL", "")
DASHBOARD_BASE_URL = os.getenv("DASHBOARD_BASE_URL", "")
SESSION_SECRET = os.getenv("DASHBOARD_SECRET_KEY", "")

app = Flask(__name__, static_folder='dist', static_url_path='')
app.secret_key = SESSION_SECRET
app.config['SESSION_COOKIE_SECURE'] = False
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)

CORS(app, origins=["http://localhost:5559", "http://127.0.0.1:5559", "https://bot.dtempest.site", "https://bot2.dtempest.online"], supports_credentials=True)

socketio = SocketIO(app, cors_allowed_origins=["http://localhost:5559", "http://127.0.0.1:5559", "https://bot.dtempest.site", "https://bot2.dtempest.online"], async_mode='threading')


def _derive_key(secret, salt=b'dtempest-session', length=32):
    return hashlib.pbkdf2_hmac('sha256', secret.encode(), salt, 100000, dklen=length)


SESSION_KEY = _derive_key(SESSION_SECRET)


def _encrypt_payload(data):
    iv = secrets.token_bytes(12)
    cipher = struct.pack('>Q', int(time.time())) + iv
    key = hashlib.sha256(SESSION_KEY + iv).digest()
    payload = json.dumps(data).encode()
    pad_len = 16 - (len(payload) % 16)
    payload += bytes([pad_len]) * pad_len
    xored = bytes(a ^ b for a, b in zip(payload, (key * (len(payload) // len(key) + 1))[:len(payload)]))
    mac = hmac.new(SESSION_KEY, iv + xored, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(mac + iv + xored).decode()


def _decrypt_payload(token):
    try:
        raw = base64.urlsafe_b64decode(token.encode())
        mac, iv, xored = raw[:16], raw[16:28], raw[28:]
        expected_mac = hmac.new(SESSION_KEY, iv + xored, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected_mac):
            return None
        key = hashlib.sha256(SESSION_KEY + iv).digest()
        payload = bytes(a ^ b for a, b in zip(xored, (key * (len(xored) // len(key) + 1))[:len(xored)]))
        pad_len = payload[-1]
        if pad_len < 1 or pad_len > 16:
            return None
        payload = payload[:-pad_len]
        return json.loads(payload.decode())
    except Exception:
        return None


def discord_token_exchange(code, redirect_uri):
    r = requests.post("https://discord.com/api/v10/oauth2/token", data={
        "client_id": DISCORD_CLIENT_ID,
        "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }, timeout=10)
    if r.status_code != 200:
        return None
    return r.json()


def discord_get_user(access_token):
    r = requests.get("https://discord.com/api/v10/users/@me", headers={
        "Authorization": f"Bearer {access_token}"
    }, timeout=10)
    if r.status_code != 200:
        return None
    return r.json()


def discord_get_guilds(access_token):
    try:
        r = requests.get("https://discord.com/api/v10/users/@me/guilds", headers={
            "Authorization": f"Bearer {access_token}"
        }, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []


def get_current_user():
    token = session.get('user_token')
    if not token:
        return None
    data = _decrypt_payload(token)
    if not data:
        session.pop('user_token', None)
        return None
    if data.get('expires_at', 0) < time.time():
        if data.get('refresh_token'):
            new_data = _refresh_discord_token(data['refresh_token'])
            if new_data:
                return new_data
        session.pop('user_token', None)
        return None
    return data


def _refresh_discord_token(refresh_token):
    try:
        r = requests.post("https://discord.com/api/v10/oauth2/token", data={
            "client_id": DISCORD_CLIENT_ID,
            "client_secret": DISCORD_CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }, timeout=10)
        if r.status_code != 200:
            return None
        td = r.json()
        user_data = discord_get_user(td['access_token'])
        if not user_data:
            return None
        payload = {
            'user_id': user_data['id'],
            'username': user_data['username'],
            'discriminator': user_data.get('discriminator', '0'),
            'avatar': user_data.get('avatar', ''),
            'access_token': td['access_token'],
            'refresh_token': td.get('refresh_token', ''),
            'expires_at': time.time() + td.get('expires_in', 604800) - 300,
        }
        session['user_token'] = _encrypt_payload(payload)
        session.permanent = True
        return payload
    except Exception:
        return None


def _get_redirect_uri():
    origin = request.headers.get('Origin', '') or request.headers.get('Referer', '') or ''
    if 'localhost' in origin or '127.0.0.1' in origin:
        return DISCORD_REDIRECT_URI_LOCAL
    return DISCORD_REDIRECT_URI


def _get_dashboard_url():
    origin = request.headers.get('Origin', '') or request.headers.get('Referer', '') or ''
    if 'localhost' in origin or '127.0.0.1' in origin:
        return 'http://localhost:5559'
    return DASHBOARD_BASE_URL


@app.route('/auth/discord')
def auth_discord():
    state = secrets.token_urlsafe(32)
    session['oauth_state'] = state
    redirect_uri = _get_redirect_uri()
    session['used_redirect_uri'] = redirect_uri
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return redirect(f"https://discord.com/api/v10/oauth2/authorize?{query}")


@app.route('/auth/callback')
def auth_callback():
    base_url = _get_dashboard_url()
    if request.args.get('error'):
        return redirect(f"{base_url}/login?error=denied")
    state = request.args.get('state')
    if not state or state != session.get('oauth_state'):
        return redirect(f"{base_url}/login?error=state_mismatch")
    code = request.args.get('code')
    if not code:
        return redirect(f"{base_url}/login?error=no_code")
    redirect_uri = session.pop('used_redirect_uri', DISCORD_REDIRECT_URI)
    token_data = discord_token_exchange(code, redirect_uri)
    if not token_data:
        return redirect(f"{base_url}/login?error=token_failed")
    user_data = discord_get_user(token_data['access_token'])
    if not user_data:
        return redirect(f"{base_url}/login?error=user_failed")
    session.pop('oauth_state', None)
    payload = {
        'user_id': user_data['id'],
        'username': user_data['username'],
        'discriminator': user_data.get('discriminator', '0'),
        'avatar': user_data.get('avatar', ''),
        'access_token': token_data['access_token'],
        'refresh_token': token_data.get('refresh_token', ''),
        'expires_at': time.time() + token_data.get('expires_in', 604800) - 300,
    }
    session['user_token'] = _encrypt_payload(payload)
    session.permanent = True
    return redirect(f"{base_url}/dashboard")


@app.route('/auth/logout')
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route('/api/me')
def api_me():
    user = get_current_user()
    if not user:
        return jsonify({"authenticated": False}), 401
    wallet = db['wallets'].find_one({'user_id': user['user_id']}, {'_id': 0})
    return jsonify({
        "authenticated": True,
        "user": {
            "id": user['user_id'],
            "username": user['username'],
            "discriminator": user['discriminator'],
            "avatar": user['avatar'],
            "avatar_url": f"https://cdn.discordapp.com/avatars/{user['user_id']}/{user['avatar']}.png" if user.get('avatar') else None,
        },
        "has_wallet": wallet is not None,
        "is_admin": _is_admin(user['user_id']),
    })


@app.route('/api/user/dashboard')
def api_user_dashboard():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    uid = user['user_id']
    wallets_col = db['wallets']
    transactions_col = db['transactions']
    mining_col = db['mining']
    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0}))
    all_prices = get_all_prices()
    price_map = {p['symbol']: p['price'] for p in all_prices if p.get('price')}
    wallet = wallets_col.find_one({'user_id': uid})
    balances = []
    total_usd = 0
    if wallet:
        balances_obj = wallet.get('balances', {})
        for t in token_list:
            sym = t['symbol']
            b_key = f"{sym}_{t['blockchain']}"
            amt = wallet.get(sym, balances_obj.get(sym, balances_obj.get(b_key, 0.0)))
            amt = float(amt) if amt else 0.0
            if amt > 0:
                usd_val = amt * price_map.get(sym, 0)
                total_usd += usd_val
                balances.append({
                    'symbol': sym,
                    'name': t.get('name', ''),
                    'emoji': t.get('emoji', ''),
                    'icon_url': t.get('icon_url', ''),
                    'blockchain': t.get('blockchain', ''),
                    'amount': amt,
                    'usd_value': round(usd_val, 4),
                    'price': price_map.get(sym, 0),
                    'precision': t.get('precision', 6),
                })
    balances.sort(key=lambda x: x.get('usd_value', 0), reverse=True)
    recent_tx = list(transactions_col.find(
        {"user_id": uid},
        {"_id": 0}
    ).sort("timestamp", -1).limit(25))
    mining_doc = mining_col.find_one({'user_id': uid})
    mining_stats = None
    if mining_doc:
        upgrades = mining_doc.get('upgrades', {})
        mining_stats = {
            'total_blocks': mining_doc.get('total_blocks', 0),
            'streak': mining_doc.get('streak', 0),
            'max_streak': mining_doc.get('max_streak', 0),
            'last_mine_date': mining_doc.get('last_mine_date', ''),
            'total_earned': mining_doc.get('total_earned', 0),
            'upgrades': upgrades,
        }
    deposit_addresses = {}
    if wallet:
        for chain_key in ['wax_account', 'evm_address', 'banano_account', 'tron_address', 'nano_address', 'solana_address']:
            addr = wallet.get(chain_key, '')
            if addr:
                deposit_addresses[chain_key] = addr
    level = wallet.get('level', 1) if wallet else 1
    xp = wallet.get('xp', 0) if wallet else 0
    rank_name = get_rank_name(level)
    return jsonify({
        "user": {
            "id": user['user_id'],
            "username": user['username'],
            "discriminator": user['discriminator'],
            "avatar": user['avatar'],
            "avatar_url": f"https://cdn.discordapp.com/avatars/{user['user_id']}/{user['avatar']}.png" if user.get('avatar') else None,
        },
        "wallet": {
            "level": level,
            "xp": xp,
            "rank": rank_name,
            "nft_verified": wallet.get('nft_verified', False) if wallet else False,
            "deposit_addresses": deposit_addresses,
        },
        "balances": balances,
        "total_usd": round(total_usd, 4),
        "recent_transactions": strip_nested(clean_mongo(recent_tx)),
        "mining": mining_stats,
        "level_ranks": LEVEL_RANKS,
        "upgrade_defs": UPGRADE_DEFS,
    })


def _xp_for_level(level):
    """XP requerida para subir de nivel (misma formula que el bot)."""
    try:
        return int(100 * (max(1, int(level)) ** 1.5))
    except (TypeError, ValueError):
        return 100


def _next_rank(level):
    """Siguiente rango alcanzable y su nivel minimo."""
    for r in LEVEL_RANKS:
        if r['min_level'] > level:
            return r['name'], r['min_level']
    return None, None


@app.route('/api/user/progress')
def api_user_progress():
    """Panel de progreso personal: nivel, metas y comandos mas usados."""
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    uid = user['user_id']

    wallet = db['wallets'].find_one({'user_id': uid})
    mining_doc = db['mining'].find_one({'user_id': uid})
    tx_col = db['transactions']

    level = int(wallet.get('level', 1)) if wallet else 1
    xp = float(wallet.get('xp', 0) or 0) if wallet else 0
    xp_for_next = _xp_for_level(level)
    xp_progress = min(100.0, (xp / xp_for_next) * 100) if xp_for_next > 0 else 100.0
    rank = get_rank_name(level)
    next_rank_name, next_rank_level = _next_rank(level)

    total_blocks = int(mining_doc.get('total_blocks', 0)) if mining_doc else 0
    streak = int(mining_doc.get('streak', 0)) if mining_doc else 0
    max_streak = int(mining_doc.get('max_streak', 0)) if mining_doc else 0
    total_earned = float(mining_doc.get('total_earned', 0) or 0) if mining_doc else 0

    streak_tiers = [7, 30, 90, 180, 365]
    next_tier = next((t for t in streak_tiers if t > streak), None)
    streak_progress = 0.0 if not next_tier else min(100.0, streak / next_tier * 100)

    # Comandos mas usados: desde transacciones por tipo + command_usage por usuario (nuevo campo)
    cmd_labels = {
        "mine": "/mine", "tip": "/tip", "tipa": "/tipa", "tiprain": "/tiprain",
        "faucet": "/faucet", "vote": "/vote", "upgrade": "/upgrade", "boost": "/boost",
        "deposit": "/deposit", "withdraw": "/withdraw", "compensate": "/comp", "order": "/trade",
    }
    counts = {}
    try:
        for row in tx_col.aggregate([
            {"$match": {"user_id": uid}},
            {"$group": {"_id": "$type", "count": {"$sum": 1}}}
        ]):
            if row.get("_id"):
                counts[row["_id"]] = int(row.get("count", 0))
    except Exception as e:
        app.logger.warning(f"progress tx aggregate error: {e}")

    per_user = {}
    try:
        for doc in db['command_usage'].find(
            {f"users.{uid}": {"$exists": True}},
            {"command": 1, f"users.{uid}": 1}
        ):
            cu = doc.get("users", {}).get(uid)
            if cu:
                per_user[doc.get("command", "")] = per_user.get(doc.get("command", ""), 0) + int(cu)
    except Exception as e:
        app.logger.warning(f"progress command_usage error: {e}")

    combined = {cmd_labels.get(t, "/" + str(t)): c for t, c in counts.items()}
    for cmd, c in per_user.items():
        combined["/" + cmd] = c

    top_commands = [
        {"command": cmd, "count": c}
        for cmd, c in sorted(combined.items(), key=lambda kv: kv[1], reverse=True)[:6]
    ]

    total_tx = sum(counts.values())
    total_tips = counts.get("tip", 0) + counts.get("tipa", 0) + counts.get("tiprain", 0)

    account_age_days = None
    if wallet and wallet.get('registered_at'):
        try:
            account_age_days = max(0, (datetime.now(timezone.utc) - wallet['registered_at']).days)
        except Exception:
            pass

    # Metas
    goals = []
    if xp_for_next > 0:
        goals.append({
            "title": f"Level {level + 1}",
            "progress": round(xp_progress, 1),
            "detail": f"{xp:,.0f}/{xp_for_next:,.0f} XP · {next_rank_name} @ Lv{next_rank_level}" if next_rank_name else f"{xp:,.0f}/{xp_for_next:,.0f} XP · MAX RANK",
            "icon": "fas fa-level-up-alt",
            "color": "#00d4ff",
        })
    if next_tier:
        goals.append({
            "title": f"Streak Tier {next_tier}d",
            "progress": round(streak_progress, 1),
            "detail": f"{streak}/{next_tier} days · x2 XP",
            "icon": "fas fa-fire",
            "color": "#ff8800",
        })
    blocks_goal = ((total_blocks // 100) + 1) * 100
    goals.append({
        "title": f"{blocks_goal} Blocks",
        "progress": round(min(100, total_blocks / blocks_goal * 100), 1),
        "detail": f"{total_blocks:,}/{blocks_goal:,} blocks",
        "icon": "fas fa-cube",
        "color": "#ffd700",
    })
    goals.sort(key=lambda g: g["progress"])

    return jsonify({
        "level": {
            "level": level, "xp": xp, "xp_for_next": xp_for_next,
            "progress_pct": round(xp_progress, 1), "rank": rank,
            "next_rank": next_rank_name, "next_rank_level": next_rank_level,
        },
        "mining": {
            "total_blocks": total_blocks, "streak": streak, "max_streak": max_streak,
            "next_streak_tier": next_tier, "streak_progress_pct": round(streak_progress, 1),
        },
        "top_commands": top_commands,
        "stats": {
            "total_transactions": total_tx, "total_tips": total_tips,
            "total_earned": total_earned, "account_age_days": account_age_days,
        },
        "goals": goals,
    })


def clean_mongo(doc):
    if isinstance(doc, dict):
        out = {}
        for k, v in doc.items():
            key = 'id' if k == '_id' else k
            out[key] = clean_mongo(v)
        return out
    if isinstance(doc, list):
        return [clean_mongo(i) for i in doc]
    if isinstance(doc, ObjectId):
        return str(doc)
    if isinstance(doc, datetime):
        return doc.isoformat()
    return doc


def strip_nested(doc):
    if isinstance(doc, dict):
        return {k: v for k, v in doc.items() if not isinstance(v, (dict, list))}
    if isinstance(doc, list):
        return [strip_nested(i) for i in doc]
    return doc

DISCORD_INVITE = os.getenv("DISCORD_INVITE", "https://discord.com/oauth2/authorize?client_id=1131700243071783013&permissions=582339613158470&integration_type=0&scope=bot")
SUPPORT_SERVER = os.getenv("SUPPORT_SERVER", "https://discord.gg/tempest")
TOPGG_URL = os.getenv("TOPGG_URL", "https://top.gg/bot/1131700243071783013")

mongo_client = MongoClient(os.getenv('MONGO_URI'), tlsCAFile=certifi.where())
db = mongo_client[os.getenv('MONGO_DB', 'tempest')]

ALCOR_WAX_TOKENS = {
    "WAX": "wax-eosio.token", "SHIT": "shit-meta33matrix", "DTX": "dtx-tempestgame1",
    "AGAR": "agar-token.agar", "HAZE": "haze-kushkings.gm", "BGT": "bgt-genie.bx",
    "NOVO": "novo-tokens.novo", "DTEM": "dtem-tempestgame1", "CTHULHU": "cthulhu-meta33matrix",
}

COINGECKO_IDS = {
    "ETH": "ethereum", "MATIC": "matic-network", "POLYGON": "matic-network",
    "BNB": "binancecoin", "LTC": "litecoin", "WAX": "wax", "BAN": "banano",
    "NANO": "nano", "XRP": "ripple", "XLM": "stellar", "SOL": "solana",
}

price_cache = {}


def fetch_wax_price(symbol):
    slug = ALCOR_WAX_TOKENS.get(symbol.upper())
    if not slug:
        return None, None
    try:
        r = requests.get(f"https://wax.alcor.exchange/api/v2/tokens/{slug}", timeout=8)
        if r.status_code == 200:
            d = r.json()
            price = float(d.get('usd_price', 0))
            change = d.get('change24')
            return price, float(change) if change is not None else None
    except Exception:
        pass
    return None, None


def fetch_coingecko_price(coin_id):
    try:
        r = requests.get(
            f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true",
            timeout=8
        )
        if r.status_code == 200:
            d = r.json().get(coin_id, {})
            return d.get('usd'), d.get('usd_24h_change')
    except Exception:
        pass
    return None, None


def get_all_prices():
    now = time.time()
    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0}))
    prices = []
    for t in token_list:
        sym = t.get('symbol', '')
        key = f"{t.get('blockchain', '')}:{sym}"
        cached = price_cache.get(key)
        if cached and (now - cached['ts']) < 3600:
            prices.append(cached)
            continue
        price = None
        change = None
        if t.get('blockchain') == 'wax':
            price, change = fetch_wax_price(sym)
        elif sym in COINGECKO_IDS:
            price, change = fetch_coingecko_price(COINGECKO_IDS[sym])
        elif t.get('contract_address'):
            chain_map = {'bnb': 'binance-smart-chain', 'polygon': 'polygon-pos', 'ethereum': 'ethereum'}
            network = chain_map.get(t.get('blockchain', ''), '')
            if network:
                try:
                    r = requests.get(
                        f"https://api.coingecko.com/api/v3/simple/token_price/{network}?contract_addresses={t['contract_address']}&vs_currencies=usd&include_24hr_change=true",
                        timeout=8
                    )
                    if r.status_code == 200:
                        d = list(r.json().values())
                        if d:
                            price = d[0].get('usd')
                            change = d[0].get('usd_24h_change')
                except Exception:
                    pass
        entry = {
            'symbol': sym, 'name': t.get('name', ''), 'emoji': t.get('emoji', ''),
            'blockchain': t.get('blockchain', ''), 'price': price or 0,
            'change_24h': round(change, 2) if change is not None else None,
            'ts': now,
        }
        if price is not None:
            price_cache[key] = entry
        prices.append(entry)
    return prices


@app.context_processor
def inject_globals():
    return {
        'now': datetime.now(timezone.utc),
        'discord_invite': DISCORD_INVITE,
        'support_server': SUPPORT_SERVER,
        'topgg_url': TOPGG_URL,
    }


COMMAND_SECTIONS = {
    "economy": {
        "name": "Economy & Wallet",
        "description": "Manage your tokens, deposits, withdrawals and tips",
        "icon": "fa-wallet",
        "commands": {
            "balance": {"desc": "Check your token balances", "example": "/balance"},
            "balance_history": {"desc": "View your transaction history", "example": "/balance_history"},
            "portfolio": {"desc": "Visual asset distribution chart", "example": "/portfolio"},
            "deposit": {"desc": "Get your deposit address", "example": "/deposit WAX"},
            "withdraw": {"desc": "Withdraw tokens to external wallet", "example": "/withdraw WAX 10 address"},
            "tip": {"desc": "Send tokens to another user, role or group", "example": "/tip @user 10 DTEM"},
            "tipa": {"desc": "Send an anonymous tip", "example": "/tipa @user 5 WAX"},
            "tiprain": {"desc": "Start a token rain event (admin)", "example": "/tiprain"},
            "faucet": {"desc": "Claim free random tokens (1h cooldown)", "example": "/faucet"},
            "vote": {"desc": "Vote on Top.gg for token rewards", "example": "/vote"},
            "register": {"desc": "Register your WAX wallet to use bot features", "example": "/register waxaccount.wam"},
            "mywallet": {"desc": "View your registered WAX wallet", "example": "/mywallet"},
        }
    },
    "mining": {
        "name": "Mining System",
        "description": "Mine blocks and climb the leaderboard",
        "icon": "fa-hammer",
        "commands": {
            "mine": {"desc": "Mine a block and earn tokens", "example": "/mine"},
            "mine_boost": {"desc": "Buy a temporary mining boost", "example": "/mine_boost 2"},
            "mine_stats": {"desc": "View your mining statistics", "example": "/mine_stats"},
            "mine_compare": {"desc": "Compare mining stats with another user", "example": "/mine_compare @user"},
            "mine_streak": {"desc": "View your mining streak", "example": "/mine_streak"},
            "mine_leaderboard": {"desc": "View top miners", "example": "/mine_leaderboard"},
            "mine_upgrades": {"desc": "View available mining upgrades", "example": "/mine_upgrades"},
            "mine_upgrade": {"desc": "Buy a specific upgrade", "example": "/mine_upgrade efficiency"},
            "minedash": {"desc": "Open the interactive mining dashboard", "example": "/minedash"},
            "mine_config": {"desc": "Configure server mining rewards (admin)", "example": "/mine_config"},
            "mine_config_reset": {"desc": "Reset server mining to default random (admin)", "example": "/mine_config_reset"},
        }
    },
    "social": {
        "name": "Social & Community",
        "description": "Polls, suggestions, reports and announcements",
        "icon": "fa-comments",
        "commands": {
            "poll create": {"desc": "Create a new poll", "example": "/poll create"},
            "poll close": {"desc": "Close an active poll", "example": "/poll close"},
            "poll results": {"desc": "View poll results", "example": "/poll results"},
            "poll list": {"desc": "List active polls in this server", "example": "/poll list"},
            "poll config": {"desc": "Configure poll settings (admin)", "example": "/poll config"},
            "pollvote": {"desc": "Vote in a poll by number", "example": "/pollvote 1"},
            "suggest": {"desc": "Submit a suggestion", "example": "/suggest Add more games"},
            "suggestions": {"desc": "View all suggestions", "example": "/suggestions"},
            "suggestmanage": {"desc": "Approve or reject a suggestion (mod)", "example": "/suggestmanage"},
            "report": {"desc": "Report a user to moderators", "example": "/report @user spam"},
            "reports": {"desc": "View recent reports (mod)", "example": "/reports"},
            "reportmanage": {"desc": "Handle a report (mod)", "example": "/reportmanage"},
            "announce": {"desc": "Send a styled announcement (mod)", "example": "/announce"},
            "giveaway": {"desc": "Start a token giveaway with auto draw (admin)", "example": "/giveaway DTEM 100 1 10"},
            "hug": {"desc": "Give someone a warm hug with a GIF", "example": "/hug @user"},
            "pet": {"desc": "Pet someone gently with a GIF", "example": "/pet @user"},
            "kiss": {"desc": "Send a kiss to someone with a GIF", "example": "/kiss @user"},
            "search": {"desc": "Search the web with sources and AI summary", "example": "/search bitcoin"},
            "socialconfig suggestions": {"desc": "Set the suggestions channel (admin)", "example": "/socialconfig suggestions"},
            "socialconfig reports": {"desc": "Set the reports channel (admin)", "example": "/socialconfig reports"},
            "socialconfig poll_expiry": {"desc": "Set poll expiry in hours (admin)", "example": "/socialconfig poll_expiry"},
            "socialconfig anonymous": {"desc": "Toggle anonymous poll voting (admin)", "example": "/socialconfig anonymous"},
            "socialconfig max_options": {"desc": "Set maximum poll options (admin)", "example": "/socialconfig max_options"},
        }
    },
    "ai": {
        "name": "AI & Images",
        "description": "Chat with AI and generate images",
        "icon": "fa-robot",
        "commands": {
            "ai": {"desc": "Chat with DTEMPEST AI", "example": "/ai What is crypto?"},
            "ai_clear": {"desc": "Clear AI conversation history", "example": "/ai_clear"},
            "ai_status": {"desc": "Check AI agent status", "example": "/ai_status"},
            "chat": {"desc": "Talk to DTempestV0 (Arcee AI)", "example": "/chat Hello"},
            "imagine": {"desc": "Generate an image with AI", "example": "/imagine a cyberpunk city"},
            "imagine_models": {"desc": "View available AI image models", "example": "/imagine_models"},
            "caption": {"desc": "Have the AI describe an uploaded image", "example": "/caption [attach image]"},
            "meme": {"desc": "Generate a random crypto meme with AI", "example": "/meme Bitcoin"},
        }
    },
    "tokens": {
        "name": "Tokens & Info",
        "description": "Supported tokens, prices and network info",
        "icon": "fa-coins",
        "commands": {
            "supported": {"desc": "List all supported tokens", "example": "/supported"},
            "sales": {"desc": "Check latest DTEM sales on Alcor", "example": "/sales"},
            "gas": {"desc": "Check gas prices on multiple chains", "example": "/gas"},
            "exchange": {"desc": "Convert between tokens and/or real currencies (USD, EUR, local currencies...)", "example": "/exchange 100 WAX USD"},
            "price": {"desc": "Check token price with 24h chart", "example": "/price WAX"},
            "compare": {"desc": "Compare prices of all configured tokens", "example": "/compare"},
            "floor": {"desc": "Check the floor price of a WAX NFT collection", "example": "/floor collection"},
            "qr": {"desc": "Generate a QR code from text or a URL", "example": "/qr https://dtempest.gg"},
            "toplp": {"desc": "Show top SHIT/WAX liquidity providers", "example": "/toplp"},
        }
    },
    "shop": {
        "name": "Role Shop & Custom Roles",
        "description": "Buy, sell, subscribe and gift server roles",
        "icon": "fa-store",
        "commands": {
            "roleshop": {"desc": "Browse purchasable roles", "example": "/roleshop"},
            "buyrole": {"desc": "Purchase a role from the shop", "example": "/buyrole role"},
            "buycolor": {"desc": "Purchase a custom-colored role", "example": "/buycolor #FF5733"},
            "subscribe": {"desc": "Subscribe to a role with auto-renewal", "example": "/subscribe role"},
            "unsubscribe": {"desc": "Cancel a role subscription", "example": "/unsubscribe role"},
            "giftrole": {"desc": "Gift a role to another user", "example": "/giftrole @user role"},
            "sellrole": {"desc": "Sell back a purchased role for a partial refund", "example": "/sellrole role"},
            "myroles": {"desc": "View your purchased roles", "example": "/myroles"},
            "rolesguide": {"desc": "Guide for the role shop", "example": "/rolesguide"},
            "rolesetup": {"desc": "Configure a purchasable role (admin)", "example": "/rolesetup"},
            "roleremove": {"desc": "Remove a role from the shop (admin)", "example": "/roleremove role"},
        }
    },
    "moderation": {
        "name": "Moderation & Security",
        "description": "Server moderation tools and protections",
        "icon": "fa-shield-halved",
        "commands": {
            "purge": {"desc": "Delete a number of messages (mod)", "example": "/purge 20"},
            "kick": {"desc": "Kick a member from the server (mod)", "example": "/kick @user"},
            "ban": {"desc": "Ban a member from the server (mod)", "example": "/ban @user"},
            "unban": {"desc": "Unban a user from the server (mod)", "example": "/unban user"},
            "mute": {"desc": "Mute a member in the server (mod)", "example": "/mute @user"},
            "unmute": {"desc": "Unmute a member in the server (mod)", "example": "/unmute @user"},
            "warn": {"desc": "Warn a user for a specific reason (mod)", "example": "/warn @user reason"},
            "warnings": {"desc": "Show warnings for a specific user", "example": "/warnings @user"},
            "serverinfo": {"desc": "Show detailed server statistics and analytics", "example": "/serverinfo"},
        }
    },
    "system": {
        "name": "Help & System",
        "description": "Help, utility and bot administration",
        "icon": "fa-gear",
        "commands": {
            "help": {"desc": "Interactive help menu for DTEMPEST", "example": "/help"},
            "help_search": {"desc": "Search for commands", "example": "/help_search mine"},
            "help_tutorial": {"desc": "Interactive tutorial for new users", "example": "/help_tutorial"},
            "card": {"desc": "Generate your DTEMPEST ID card", "example": "/card"},
            "earns": {"desc": "View servers where you can earn tokens", "example": "/earns"},
            "servers": {"desc": "View the DTEMPEST global server network", "example": "/servers"},
            "ratelimit_status": {"desc": "View your rate limit and strike status", "example": "/ratelimit_status"},
            "prefix set": {"desc": "Set a custom prefix for this server", "example": "/prefix set !"},
            "prefix show": {"desc": "Show the current prefix for this server", "example": "/prefix show"},
            "prefix reset": {"desc": "Reset the prefix to the default", "example": "/prefix reset"},
            "token add": {"desc": "Add a new token to the database (admin)", "example": "/token add"},
            "token remove": {"desc": "Remove a token from the database (admin)", "example": "/token remove"},
            "token sync": {"desc": "Manually sync token cache with MongoDB (admin)", "example": "/token sync"},
            "verify setup": {"desc": "Configure the verification role (admin)", "example": "/verify setup"},
            "verify post": {"desc": "Post the verification embed (admin)", "example": "/verify post"},
        }
    },
    "dev": {
        "name": "Developer Tools",
        "description": "Git, registries, networking and utility commands for developers",
        "icon": "fa-code",
        "commands": {
            "github user": {"desc": "View a GitHub user profile", "example": "/github user Kilo-Org"},
            "github repo": {"desc": "View GitHub repository info", "example": "/github repo Kilo-Org/kilocode"},
            "github trending": {"desc": "Trending GitHub repositories this week", "example": "/github trending python"},
            "registry npm": {"desc": "Search an npm package", "example": "/registry npm express"},
            "registry pypi": {"desc": "Search a Python package on PyPI", "example": "/registry pypi requests"},
            "registry docker": {"desc": "Search Docker Hub images", "example": "/registry docker nginx"},
            "net http": {"desc": "Make an HTTP request to an endpoint", "example": "/net http GET https://example.com"},
            "net headers": {"desc": "Inspect HTTP response headers of a URL", "example": "/net headers https://example.com"},
            "net dns": {"desc": "DNS lookup (A, AAAA, MX, NS, TXT, CNAME)", "example": "/net dns example.com"},
            "net whois": {"desc": "WHOIS / ownership info for a domain", "example": "/net whois example.com"},
            "net ssl": {"desc": "Inspect the SSL/TLS certificate of a domain", "example": "/net ssl example.com"},
            "net domain": {"desc": "General domain info (WHOIS + DNS + IP)", "example": "/net domain example.com"},
            "net ip": {"desc": "Public IP / location info", "example": "/net ip 8.8.8.8"},
            "net statuscode": {"desc": "Explain an HTTP status code", "example": "/net statuscode 404"},
            "code base64": {"desc": "Encode or decode Base64", "example": "/code base64 encode hello"},
            "code hash": {"desc": "Compute a hash of text", "example": "/code hash sha256 hello"},
            "code uuid": {"desc": "Generate a random UUID", "example": "/code uuid"},
            "code timestamp": {"desc": "Convert Unix timestamp to date / Discord format", "example": "/code timestamp 1700000000"},
            "code cron": {"desc": "Explain a cron expression and show next runs", "example": "/code cron */10 * * * *"},
            "code json_format": {"desc": "Format / validate a JSON string", "example": "/code json_format {\"a\":1}"},
            "convert url_encode": {"desc": "URL-encode a string", "example": "/convert url_encode hello world"},
            "convert url_decode": {"desc": "URL-decode a string", "example": "/convert url_decode hello%20world"},
            "convert html_escape": {"desc": "Escape a string for HTML", "example": "/convert html_escape <b>hi</b>"},
            "convert jwt_decode": {"desc": "Decode a JWT (not validated)", "example": "/convert jwt_decode header.payload"},
            "convert json_yaml": {"desc": "Convert JSON to YAML", "example": "/convert json_yaml {\"a\":1}"},
            "convert yaml_json": {"desc": "Convert YAML to JSON", "example": "/convert yaml_json a: 1"},
            "convert xml_json": {"desc": "Convert XML to JSON", "example": "/convert xml_json <a>x</a>"},
            "convert csv_json": {"desc": "Convert CSV to JSON", "example": "/convert csv_json a,b\\n1,2"},
            "convert color_convert": {"desc": "Convert HEX/RGB/HSL color", "example": "/convert color_convert #ff5733"},
            "convert px_rem": {"desc": "Convert px/rem (base 16)", "example": "/convert px_rem 16"},
            "format minify": {"desc": "Minify JSON or CSS", "example": "/format minify {\"a\": 1}"},
            "format beautify": {"desc": "Format JSON code", "example": "/format beautify {\"a\":1}"},
            "format diff": {"desc": "Differences between two texts", "example": "/format diff abc abc"},
            "format regex_test": {"desc": "Test a regex against text", "example": "/format regex_test \\\\d+ abc123"},
            "format sql_format": {"desc": "Format an SQL query", "example": "/format sql_format select * from t"},
            "format markdown_preview": {"desc": "Live Markdown preview", "example": "/format markdown_preview **bold**"},
            "format dockerfile_check": {"desc": "Review a Dockerfile for issues", "example": "/format dockerfile_check FROM python:3.12"},
            "format env_check": {"desc": "Validate a .env format (no secrets shown)", "example": "/format env_check A=1"},
            "sys chmod": {"desc": "Convert & explain Linux permissions", "example": "/sys chmod 755"},
            "sys subnet": {"desc": "Calculate subnet info", "example": "/sys subnet 192.168.1.0/24"},
            "sys ports": {"desc": "Look up common ports/services", "example": "/sys ports 3306"},
            "sys mime": {"desc": "Look up a file MIME type", "example": "/sys mime pdf"},
            "sys useragent": {"desc": "Analyze a User-Agent string", "example": "/sys useragent Mozilla/5.0..."},
            "site": {"desc": "Website info (online, response, HTTPS, SSL)", "example": "/site github.com"},
            "monitor add": {"desc": "Start monitoring a website", "example": "/monitor add https://example.com"},
            "monitor remove": {"desc": "Stop monitoring a website", "example": "/monitor remove example.com"},
            "monitor list": {"desc": "List monitored websites", "example": "/monitor list"},
            "monitor stats": {"desc": "Uptime stats for a monitored site", "example": "/monitor stats example.com"},
            "monitor status": {"desc": "Current status of all monitored sites", "example": "/monitor status"},
            "weather": {"desc": "Current weather for a city", "example": "/weather Madrid"},
            "search": {"desc": "Search the web with AI summary", "example": "/search bitcoin"},
            "license": {"desc": "Explain a software license", "example": "/license MIT"},
            "protect": {"desc": "Show anti-scam protections status", "example": "/protect"},
            "protect toggle": {"desc": "Enable/disable a protection (admin)", "example": "/protect toggle phishing true"},
            "protect all": {"desc": "Enable/disable all protections (admin)", "example": "/protect all true"},
            "protect_stats": {"desc": "Threats blocked in the last 30 days", "example": "/protect_stats"},
        }
    },
    "nft": {
        "name": "NFTs",
        "description": "Deposit, trade and manage WAX NFTs — any collection welcome",
        "icon": "fa-palette",
        "commands": {
            "nft deposit": {"desc": "Get your WAX NFT deposit memo (any collection)", "example": "/nft deposit"},
            "nft balance": {"desc": "View your NFT collection", "example": "/nft balance"},
            "nft info": {"desc": "Look up a specific NFT", "example": "/nft info 1099511627776"},
            "nft claim": {"desc": "Claim an unassigned NFT deposit", "example": "/nft claim 1099511627776"},
            "nft pending": {"desc": "See unclaimed NFT deposits", "example": "/nft pending"},
            "nft withdraw": {"desc": "Send an NFT to an external WAX wallet", "example": "/nft withdraw 1099511627776 wax.address"},
            "nft collections": {"desc": "See which collections are blocked, if any", "example": "/nft collections"},
            "nft sell": {"desc": "List one of your NFTs for sale on the marketplace", "example": "/nft sell 1099511627776 50 DTEM"},
            "nft unlist": {"desc": "Cancel your marketplace listing", "example": "/nft unlist 1099511627776"},
            "nft market": {"desc": "Browse NFTs currently for sale", "example": "/nft market"},
            "nft buy": {"desc": "Buy an NFT listed on the marketplace", "example": "/nft buy 1099511627776"},
            "nft airdrop": {"desc": "Raffle off one of your NFTs to whoever joins", "example": "/nft airdrop 1099511627776 5m"},
            "nft role set": {"desc": "Auto-give a role to owners of a collection (admin)", "example": "/nft role set mycollection @Holder"},
            "nft role remove": {"desc": "Stop auto-granting a collection role (admin)", "example": "/nft role remove mycollection"},
            "nft role list": {"desc": "View this server's NFT auto-role config", "example": "/nft role list"},
        }
    },
    "leveling": {
        "name": "Leveling",
        "description": "One level for everything — chatting and mining both count",
        "icon": "fa-chart-line",
        "commands": {
            "rank": {"desc": "View your (or someone else's) level card", "example": "/rank"},
            "leaderboard": {"desc": "Top 10 most active members by level/XP", "example": "/leaderboard"},
            "levelrole set": {"desc": "Auto-give a role at a level (server admin)", "example": "/levelrole set 5 @Pioneer"},
            "levelrole remove": {"desc": "Stop auto-granting a role at a level (admin)", "example": "/levelrole remove 5"},
            "levelrole list": {"desc": "View this server's level auto-role config", "example": "/levelrole list"},
        }
    },
    "reputation": {
        "name": "Reputation",
        "description": "Vouch for users you trust before a trade",
        "icon": "fa-handshake",
        "commands": {
            "vouch": {"desc": "Vouch for someone you trust", "example": "/vouch @user Great trade"},
            "unvouch": {"desc": "Remove a vouch you previously gave", "example": "/unvouch @user"},
            "reputation": {"desc": "View someone's vouch reputation", "example": "/reputation @user"},
            "report_scam": {"desc": "Report a scammer — reviewed by an admin before appearing on the public site", "example": "/report_scam @user Took payment, never delivered"},
        }
    },
    "tickets": {
        "name": "Tickets & Support",
        "description": "Per-server private support channels",
        "icon": "fa-ticket",
        "commands": {
            "ticket create": {"desc": "Open a new support ticket", "example": "/ticket create"},
            "ticket close": {"desc": "Close the current ticket", "example": "/ticket close"},
            "ticket add": {"desc": "Add a user to this ticket", "example": "/ticket add @user"},
            "ticket remove": {"desc": "Remove a user from this ticket", "example": "/ticket remove @user"},
            "ticket tickets": {"desc": "View your open tickets in this server", "example": "/ticket tickets"},
            "ticket search": {"desc": "Search closed ticket transcripts (staff)", "example": "/ticket search payment issue"},
            "ticket satisfaction": {"desc": "View CSAT ratings for this server (staff)", "example": "/ticket satisfaction"},
            "ticket setup": {"desc": "Configure the ticket system for this server (admin)", "example": "/ticket setup"},
            "ticket panel": {"desc": "Post the ticket-opening button panel (admin)", "example": "/ticket panel"},
            "ticket sla": {"desc": "Set the unanswered-ticket alert threshold (admin)", "example": "/ticket sla 60"},
        }
    },
    "trading": {
        "name": "Swaps",
        "description": "Trade WAX tokens directly from your balance via Alcor",
        "icon": "fa-right-left",
        "commands": {
            "swap": {"desc": "Swap one WAX token for another via Alcor", "example": "/swap WAX TLM 10"},
            "swap_quote": {"desc": "Preview a swap without executing it", "example": "/swap_quote WAX TLM 10"},
        }
    },
    "drops": {
        "name": "Airdrops & Trivia",
        "description": "Give away tokens to whoever joins in time, or to whoever answers first",
        "icon": "fa-gift",
        "commands": {
            "airdrop": {"desc": "Drop tokens split between everyone who joins in time", "example": "/airdrop 100 DTEM 5m"},
            "triviadrop": {"desc": "Multiple-choice trivia — correct answers split the pool", "example": "/triviadrop 100 DTEM 45s"},
        }
    },
    "stats": {
        "name": "Live Server Stats",
        "description": "Auto-updating voice channel counters for this server",
        "icon": "fa-chart-bar",
        "commands": {
            "serverstats add": {"desc": "Add a live stat counter channel (admin)", "example": "/serverstats add members"},
            "serverstats remove": {"desc": "Remove a stat counter channel (admin)", "example": "/serverstats remove"},
            "serverstats list": {"desc": "View this server's configured stat counters", "example": "/serverstats list"},
        }
    },
    "community": {
        "name": "Community",
        "description": "Welcome messages and birthdays for this server",
        "icon": "fa-cake-candles",
        "commands": {
            "welcome setup": {"desc": "Configure welcome messages for new members (admin)", "example": "/welcome setup #general"},
            "welcome toggle": {"desc": "Enable/disable welcome messages (admin)", "example": "/welcome toggle"},
            "welcome test": {"desc": "Preview the current welcome message", "example": "/welcome test"},
            "birthday set": {"desc": "Set your birthday (month and day only)", "example": "/birthday set 9 15"},
            "birthday remove": {"desc": "Clear your saved birthday", "example": "/birthday remove"},
            "birthday view": {"desc": "Check a user's birthday", "example": "/birthday view @user"},
            "birthday upcoming": {"desc": "See the next upcoming birthdays in this server", "example": "/birthday upcoming"},
            "birthday setup": {"desc": "Configure birthday announcements for this server (admin)", "example": "/birthday setup #general"},
            "rolemenu create": {"desc": "Create a self-assignable role menu — buttons or dropdown (admin)", "example": "/rolemenu create Pick your games dropdown"},
            "rolemenu addrole": {"desc": "Add a role option to a menu (admin)", "example": "/rolemenu addrole 1 @Gamer"},
            "rolemenu removerole": {"desc": "Remove a role option from a menu (admin)", "example": "/rolemenu removerole 1 @Gamer"},
            "rolemenu post": {"desc": "Post a role menu to a channel (admin)", "example": "/rolemenu post 1 #roles"},
            "rolemenu list": {"desc": "List this server's role menus (admin)", "example": "/rolemenu list"},
            "rolemenu delete": {"desc": "Delete a role menu (admin)", "example": "/rolemenu delete 1"},
        }
    },
}


@app.route('/')
@app.route('/commands')
@app.route('/docs')
@app.route('/changelog')
@app.route('/scammers')
@app.route('/mining')
@app.route('/leaderboards')
@app.route('/support')
@app.route('/dashboard')
@app.route('/login')
@app.route('/embed-builder')
@app.route('/explore')
@app.route('/explore/tx/<path:subpath>')
@app.route('/explore/block/<path:subpath>')
@app.route('/verify')
@app.route('/verify/<path:subpath>')
def spa_index(subpath=None):
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/api/stats')
def api_stats():
    wallets_col = db['wallets']
    transactions_col = db['transactions']
    mining_col = db['mining']
    bot_stats_col = db['bot_stats']

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    recent_tx = list(transactions_col.find(
        {"user_id": {"$ne": "bot"}},
        {"_id": 0, "user_id": 1, "type": 1, "amount": 1, "token": 1, "timestamp": 1}
    ).sort("timestamp", -1).limit(8))

    bot_wallet = wallets_col.find_one({'user_id': 'bot'})
    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0, 'symbol': 1, 'emoji': 1, 'blockchain': 1, 'precision': 1}))
    bot_vault = []
    if bot_wallet:
        balances_obj = bot_wallet.get('balances', {})
        for t in token_list:
            sym = t['symbol']
            b_key = f"{sym}_{t['blockchain']}"
            amt = bot_wallet.get(sym, balances_obj.get(sym, balances_obj.get(b_key, 0.0)))
            amt = float(amt) if amt else 0.0
            if amt > 0:
                bot_vault.append({
                    'symbol': sym,
                    'emoji': t.get('emoji', ''),
                    'amount': amt,
                    'precision': t.get('precision', 6),
                    'blockchain': t['blockchain'],
                })
        bot_vault.sort(key=lambda x: x['amount'], reverse=True)

    airdrops_col = db['airdrops']
    active_airdrops = list(airdrops_col.find({}, {'_id': 0}))
    airdrop_count = len(active_airdrops)
    airdrop_total_value = sum(a.get('amount', 0) for a in active_airdrops)
    airdrop_total_participants = sum(len(a.get('participants', [])) for a in active_airdrops)

    dtem_price = None
    dtem_change = None
    all_prices = get_all_prices()
    for p in all_prices:
        if p['symbol'] == 'DTEM':
            dtem_price = p['price']
            dtem_change = p['change_24h']
            break

    bot_info = bot_stats_col.find_one({"_id": "stats"})

    tx_types = {}
    for t in ["deposit", "withdraw", "tip", "mine", "airdrop"]:
        tx_types[t] = transactions_col.count_documents({"type": t})

    return jsonify({
        "total_users": wallets_col.count_documents({"user_id": {"$ne": "bot"}}),
        "total_transactions": transactions_col.count_documents({}),
        "total_blocks": (mining_col.find_one({"_id": "global_stats"}) or {}).get("total_blocks", 0),
        "active_miners": mining_col.count_documents({"last_mine_date": today}),
        "bot_info": clean_mongo(bot_info) if bot_info else None,
        "nft_verified": wallets_col.count_documents({"nft_verified": True}),
        "recent_tx": recent_tx,
        "bot_vault": bot_vault,
        "airdrop_count": airdrop_count,
        "airdrop_total_value": airdrop_total_value,
        "airdrop_total_participants": airdrop_total_participants,
        "tx_types": tx_types,
        "dtem_price": dtem_price,
        "dtem_change": dtem_change,
        "timestamp": datetime.now(timezone.utc).isoformat()
    })


@app.route('/api/prices')
def api_prices():
    return jsonify(get_all_prices())


LEVEL_RANKS = [
    {"name": "Novice", "min_level": 1},
    {"name": "Miner", "min_level": 5},
    {"name": "Veteran", "min_level": 10},
    {"name": "Elite", "min_level": 20},
    {"name": "Legend", "min_level": 30},
]


def get_rank_name(level):
    rank = "Novice"
    for r in LEVEL_RANKS:
        if level >= r['min_level']:
            rank = r['name']
    return rank


UPGRADE_DEFS = {
    "efficiency": {"name": "Mining Efficiency", "emoji": "⚡", "max_level": 10, "description": "+10% yield per level"},
    "speed": {"name": "Mining Speed", "emoji": "🚀", "max_level": 5, "description": "-5 min cooldown per level (35 min minimum)"},
    "luck": {"name": "Lucky Miner", "emoji": "🍀", "max_level": 5, "description": "+5% rare drop chance per level"},
    "xp_boost": {"name": "XP Boost", "emoji": "📈", "max_level": 5, "description": "+100% XP per level (2x at Lv1, 6x at Lv5)"},
}



@app.route('/api/mining')
def api_mining():
    mining_col = db['mining']
    command_usage_col = db['command_usage']

    global_stats = mining_col.find_one({"_id": "global_stats"})
    total_blocks = global_stats.get("total_blocks", 0) if global_stats else 0

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    active_miners = mining_col.count_documents({"last_mine_date": today})

    miners_match = {"user_id": {"$exists": True, "$ne": "global_stats"}}
    total_miners = mining_col.count_documents(miners_match)

    # Rank distribution via single aggregation (no N+1 wallet lookups)
    level_rows = mining_col.aggregate([
        {"$match": miners_match},
        {"$lookup": {"from": "wallets", "localField": "user_id", "foreignField": "user_id", "as": "wallet"}},
        {"$addFields": {"mlevel": {"$ifNull": [{"$arrayElemAt": ["$wallet.level", 0]}, 1]}}},
        {"$group": {"_id": "$mlevel", "count": {"$sum": 1}}},
    ])
    rank_counts = defaultdict(int)
    for row in level_rows:
        rank_counts[get_rank_name(int(row["_id"]))] += row["count"]

    # Upgrade distribution: one aggregation per upgrade key
    upgrade_counts = defaultdict(lambda: defaultdict(int))
    for ukey in UPGRADE_DEFS:
        rows = mining_col.aggregate([
            {"$match": miners_match},
            {"$group": {"_id": {"$ifNull": [f"$upgrades.{ukey}", 0]}, "count": {"$sum": 1}}},
        ])
        for r in rows:
            upgrade_counts[ukey][int(r["_id"])] = r["count"]

    # Streak stats
    streak_rows = list(mining_col.aggregate([
        {"$match": {"streak": {"$gt": 0}, "user_id": {"$exists": True, "$ne": "global_stats"}}},
        {"$group": {"_id": None, "sum": {"$sum": "$streak"}, "cnt": {"$sum": 1}, "mx": {"$max": "$streak"}}},
    ]))
    if streak_rows:
        s = streak_rows[0]
        avg_streak = round(s["sum"] / s["cnt"], 1) if s["cnt"] else 0
        max_streak = s.get("mx", 0) or 0
    else:
        avg_streak = 0
        max_streak = 0

    thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    miners_daily = list(mining_col.aggregate([
        {"$match": {"last_mine_date": {"$gte": thirty_days_ago}}},
        {"$group": {"_id": "$last_mine_date", "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}}
    ]))

    mine_daily_usage = list(command_usage_col.aggregate([
        {"$match": {"command": "mine", "date": {"$gte": thirty_days_ago}}},
        {"$group": {"_id": "$date", "count": {"$sum": "$count"}}},
        {"$sort": {"_id": 1}}
    ]))

    # Top miners: lookup wallets only for the top 25
    top_miners = list(mining_col.aggregate([
        {"$match": {"user_id": {"$exists": True}}},
        {"$sort": {"total_blocks": -1}},
        {"$limit": 25},
        {"$lookup": {"from": "wallets", "localField": "user_id", "foreignField": "user_id", "as": "wallet"}},
        {"$addFields": {"mlevel": {"$ifNull": [{"$arrayElemAt": ["$wallet.level", 0]}, 1]}}},
        {"$project": {"user_id": 1, "total_blocks": 1, "streak": 1, "max_streak": 1, "total_earned": 1, "last_mine_date": 1, "mlevel": 1}},
    ]))
    for m in top_miners:
        m['rank_name'] = get_rank_name(int(m.get('mlevel', 1)))
        m.pop('mlevel', None)

    configs = list(db['config_mine'].find({}, {'_id': 0}))

    return jsonify({
        "total_blocks": total_blocks,
        "active_miners": active_miners,
        "total_miners": total_miners,
        "rank_counts": dict(rank_counts),
        "upgrade_counts": {k: dict(v) for k, v in upgrade_counts.items()},
        "avg_streak": avg_streak,
        "max_streak": max_streak,
        "miners_daily": [{"date": d["_id"], "count": d["count"]} for d in miners_daily],
        "mine_usage_daily": [{"date": d["_id"], "count": d["count"]} for d in mine_daily_usage],
        "top_miners": strip_nested(clean_mongo(top_miners)),
        "configs": configs,
        "level_ranks": LEVEL_RANKS,
        "upgrade_defs": UPGRADE_DEFS,
    })


@app.route('/api/commands')
def api_commands():
    command_usage_col = db['command_usage']
    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")

    def _usage_map(match=None):
        pipeline = []
        if match:
            pipeline.append({"$match": match})
        pipeline.append({"$group": {"_id": "$command", "total": {"$sum": "$count"}}})
        return {d["_id"]: d["total"] for d in command_usage_col.aggregate(pipeline)}

    usage_map = _usage_map()
    week_usage_map = _usage_map({"date": {"$gte": seven_days_ago}})

    def _lookup(name):
        total = usage_map.get(name, 0) or usage_map.get(name.split(" ")[0], 0)
        week = week_usage_map.get(name, 0) or week_usage_map.get(name.split(" ")[0], 0)
        return total, week

    sections_out = {}
    for key, cat in COMMAND_SECTIONS.items():
        cmds = {}
        total_cat = 0
        for cname, info in cat.get("commands", {}).items():
            total, week = _lookup(cname)
            entry = dict(info)
            entry["usage"] = total
            entry["week_usage"] = week
            cmds[cname] = entry
            total_cat += total
        ordered = dict(sorted(cmds.items(), key=lambda kv: kv[1]["usage"], reverse=True))
        sections_out[key] = {
            "name": cat.get("name", key),
            "description": cat.get("description", ""),
            "icon": cat.get("icon", "fa-terminal"),
            "total_usage": total_cat,
            "commands": ordered,
        }

    sections_ordered = dict(sorted(sections_out.items(), key=lambda kv: kv[1]["total_usage"], reverse=True))

    known = set()
    for cat in COMMAND_SECTIONS.values():
        for cname in cat.get("commands", {}):
            known.add(cname.split(" ")[0].lower())

    popular_missing = [
        {"command": c, "total": u}
        for c, u in sorted(usage_map.items(), key=lambda kv: kv[1], reverse=True)
        if c.lower() not in known
    ][:10]

    top_commands = [
        {"command": c, "total": u}
        for c, u in sorted(usage_map.items(), key=lambda kv: kv[1], reverse=True)
    ][:20]

    tx_daily = list(command_usage_col.aggregate([
        {"$match": {"date": {"$gte": seven_days_ago}}},
        {"$group": {"_id": "$date", "total": {"$sum": "$count"}}},
        {"$sort": {"_id": 1}}
    ]))

    return jsonify({
        "sections": sections_ordered,
        "top_commands": top_commands,
        "popular_missing": popular_missing,
        "total_usage_all": sum(usage_map.values()),
        "usage_daily": [{"date": d["_id"], "total": d["total"]} for d in tx_daily],
    })


@app.route('/api/activity/heatmap')
def api_activity_heatmap():
    """Heatmap de actividad: comandos por dia + transacciones por hora/dia."""
    try:
        days = max(1, min(30, int(request.args.get('days', 7))))
    except (TypeError, ValueError):
        days = 7
    now = int(time.time())
    since = now - days * 86400

    # Comandos por dia (ultimos N dias)
    dates = []
    for i in range(days - 1, -1, -1):
        d = (datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d")
        dates.append({"date": d, "total": 0})
    date_map = {d["date"]: d for d in dates}
    for row in db['command_usage'].aggregate([
        {"$group": {"_id": "$date", "total": {"$sum": "$count"}}}
    ]):
        if row["_id"] in date_map:
            date_map[row["_id"]]["total"] = row["total"]

    def _grid(match):
        # grid[dow][hour] con dow 0=Mon..6=Sun
        grid = [[0] * 24 for _ in range(7)]
        try:
            pipeline = [
                {"$match": match},
                {"$project": {
                    "hour": {"$hour": {"$toDate": {"$multiply": ["$timestamp_epoch", 1000]}}},
                    "day": {"$dayOfWeek": {"$toDate": {"$multiply": ["$timestamp_epoch", 1000]}}},
                }},
                {"$group": {"_id": {"d": "$day", "h": "$hour"}, "count": {"$sum": 1}}}
            ]
            for row in db['transactions'].aggregate(pipeline):
                # Mongo dayOfWeek: 1=Sun..7=Sat -> mapear a 0=Mon
                dow = (int(row["_id"]["d"]) + 5) % 7
                hour = int(row["_id"]["h"])
                if 0 <= dow < 7 and 0 <= hour < 24:
                    grid[dow][hour] += int(row["count"])
        except Exception as e:
            app.logger.warning(f"Heatmap grid error: {e}")
        return grid

    all_grid = _grid({"timestamp_epoch": {"$gte": since}})
    mine_grid = _grid({"timestamp_epoch": {"$gte": since}, "type": "mine"})

    hour_totals = [sum(all_grid[d][h] for d in range(7)) for h in range(24)]
    day_totals = [sum(all_grid[d]) for d in range(7)]
    top_hours = sorted(range(24), key=lambda h: hour_totals[h], reverse=True)[:5]
    top_days = sorted(range(7), key=lambda d: day_totals[d], reverse=True)[:5]

    return jsonify({
        "days": days,
        "commands_daily": dates,
        "tx_grid": all_grid,
        "mine_grid": mine_grid,
        "top_hours": [{"hour": h, "total": hour_totals[h]} for h in top_hours],
        "top_days": [{"weekday": d, "total": day_totals[d]} for d in top_days],
        "total_txs": sum(map(sum, all_grid)),
    })


_USER_NAME_CACHE = {}
_USER_NAME_CACHE_AT = {}
_USER_NAME_TTL = 1800


def _discord_bot_get(path):
    token = os.getenv("DISCORD_BOT_TOKEN", "")
    if not token:
        return None
    try:
        r = requests.get(
            f"https://discord.com/api/v10{path}",
            headers={
                "Authorization": f"Bot {token}",
                "User-Agent": "DTEMPEST-Dashboard/2.0",
            },
            timeout=8,
        )
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def _resolve_user_names(ids):
    ids = {str(i) for i in ids if i}
    now = time.time()
    result = {}
    pending = []
    for uid in ids:
        if uid in _USER_NAME_CACHE and now - _USER_NAME_CACHE_AT.get(uid, 0) < _USER_NAME_TTL:
            result[uid] = _USER_NAME_CACHE[uid]
        else:
            pending.append(uid)
    for uid in pending:
        data = _discord_bot_get(f"/users/{uid}")
        if data:
            name = data.get("global_name") or data.get("username") or uid
            avatar = data.get("avatar")
            entry = {"id": uid, "name": name, "avatar": f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=64" if avatar else None}
        else:
            entry = {"id": uid, "name": uid, "avatar": None}
        _USER_NAME_CACHE[uid] = entry
        _USER_NAME_CACHE_AT[uid] = now
        result[uid] = entry
    return result


# Mirrors cogs/vouch.py's TIERS — kept as a small duplicated constant rather
# than importing across the bot/dashboard process boundary.
_REPUTATION_TIERS = [
    (30, "Legend"),
    (15, "Reputable"),
    (5, "Trusted"),
    (1, "New"),
    (0, "Unranked"),
]


def _reputation_tier(count):
    for threshold, label in _REPUTATION_TIERS:
        if count >= threshold:
            return label
    return _REPUTATION_TIERS[-1][1]


@app.route('/api/leaderboards')
def api_leaderboards():
    wallets_col = db['wallets']
    mining_col = db['mining']
    transactions_col = db['transactions']
    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0}))

    try:
        page = max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    per_page = 25
    skip = (page - 1) * per_page
    tab = request.args.get('tab', 'miners')

    entries = []
    total = 0
    miners_query = {"user_id": {"$exists": True, "$ne": "global_stats"}}

    if tab == 'miners':
        total = mining_col.count_documents(miners_query)
        entries = list(mining_col.find(miners_query, {
            'user_id': 1, 'total_blocks': 1, 'streak': 1, 'max_streak': 1, 'last_mine_date': 1, 'total_earned': 1
        }).sort("total_blocks", -1).skip(skip).limit(per_page))
        for e in entries:
            e['rank_name'] = get_rank_name(
                (wallets_col.find_one({'user_id': e.get('user_id', '')}, {'level': 1}) or {}).get('level', 1)
            )
    elif tab == 'level':
        total = wallets_col.count_documents({"user_id": {"$ne": "bot"}})
        entries = list(wallets_col.find({"user_id": {"$ne": "bot"}}, {
            'user_id': 1, 'level': 1, 'xp': 1, 'nft_verified': 1
        }).sort("level", -1).skip(skip).limit(per_page))
        for e in entries:
            e['rank_name'] = get_rank_name(e.get('level', 1))
    elif tab == 'streaks':
        streaks_q = {"streak": {"$gt": 0}, "user_id": {"$exists": True, "$ne": "global_stats"}}
        total = mining_col.count_documents(streaks_q)
        entries = list(mining_col.find(streaks_q, {
            'user_id': 1, 'streak': 1, 'total_blocks': 1, 'max_streak': 1
        }).sort("streak", -1).skip(skip).limit(per_page))
    elif tab == 'tippers':
        tipper_count = list(transactions_col.aggregate([
            {"$match": {"type": "tip"}},
            {"$group": {"_id": "$user_id"}},
            {"$count": "total"}
        ]))
        total = tipper_count[0]['total'] if tipper_count else 0
        entries = list(transactions_col.aggregate([
            {"$match": {"type": "tip"}},
            {"$group": {"_id": "$user_id", "total_tipped": {"$sum": "$amount"}, "tip_count": {"$sum": 1}}},
            {"$sort": {"total_tipped": -1}},
            {"$skip": skip},
            {"$limit": per_page}
        ]))
    elif tab == 'reputation':
        vouches_col = db['vouches']
        agg_total = list(vouches_col.aggregate([
            {"$group": {"_id": "$receiver_id"}},
            {"$count": "total"}
        ]))
        total = agg_total[0]['total'] if agg_total else 0
        entries = list(vouches_col.aggregate([
            {"$group": {"_id": "$receiver_id", "vouch_count": {"$sum": 1}}},
            {"$sort": {"vouch_count": -1}},
            {"$skip": skip},
            {"$limit": per_page}
        ]))
        for e in entries:
            e['user_id'] = e['_id']
            e['tier'] = _reputation_tier(e['vouch_count'])
    elif tab == 'wealth':
        all_wallets = list(wallets_col.find({"user_id": {"$ne": "bot"}}, {'_id': 0}))
        all_prices = get_all_prices()
        price_map = {p['symbol']: p['price'] for p in all_prices if p.get('price')}
        for w in all_wallets:
            usd = 0
            balances_obj = w.get('balances', {})
            for t in token_list:
                sym = t['symbol']
                b_key = f"{sym}_{t['blockchain']}"
                amt = w.get(sym, balances_obj.get(sym, balances_obj.get(b_key, 0.0)))
                amt = float(amt) if amt else 0.0
                usd += amt * price_map.get(sym, 0)
            w['total_usd'] = round(usd, 4)
        all_wallets.sort(key=lambda x: x.get('total_usd', 0), reverse=True)
        total = len(all_wallets)
        entries = all_wallets[skip:skip + per_page]

    total_pages = max(1, (total + per_page - 1) // per_page)

    # Resolve user IDs -> Discord names/avatars
    if tab == 'tippers':
        for e in entries:
            e['user_id'] = str(e.get('_id') or e.get('user_id') or '')
    names = _resolve_user_names([e.get('user_id') or e.get('_id') for e in entries])
    for e in entries:
        uid = str(e.get('user_id') or e.get('_id') or '')
        info = names.get(uid)
        if info:
            e['name'] = info['name']
            e['avatar'] = info['avatar']
        else:
            e['name'] = uid
            e['avatar'] = None

    return jsonify({
        "tab": tab,
        "entries": strip_nested(clean_mongo(entries)),
        "page": page,
        "total_pages": total_pages,
        "per_page": per_page,
    })


@app.route('/api/tokens')
def api_tokens():
    tokens_col = db['tokens']
    tokens = list(tokens_col.find({}, {'_id': 0}))

    chains = defaultdict(int)
    for t in tokens:
        chains[t.get('blockchain', 'unknown')] += 1

    return jsonify({
        "tokens": strip_nested(clean_mongo(tokens)),
        "chains": dict(chains),
    })


FINAL_CONFIRMATIONS = 10


def _network_height():
    doc = db['mining'].find_one({"_id": "last_block"}, {"block_number": 1})
    bn = (doc or {}).get("block_number")
    return int(bn) if isinstance(bn, (int, float)) else 0


def _confirmations_for(tx, height):
    bn = tx.get("block_number")
    if bn is None:
        return 0
    try:
        return max(1, int(height) - int(bn) + 1)
    except (TypeError, ValueError):
        return 0


def _attach_confirmations(tx, height):
    tx = dict(tx)
    confs = _confirmations_for(tx, height)
    tx["confirmations"] = confs
    tx["final_confirmations"] = FINAL_CONFIRMATIONS
    if confs >= FINAL_CONFIRMATIONS:
        tx["confirmations_status"] = "final"
    elif confs > 0:
        tx["confirmations_status"] = "confirmed"
    else:
        tx["confirmations_status"] = "pending"
    return tx


@app.route('/api/explore')
def api_explore():
    mining_col = db['mining']
    transactions_col = db['transactions']
    try:
        page = max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    per_page = 25
    skip = (page - 1) * per_page

    global_stats = mining_col.find_one({"_id": "global_stats"}) or {}
    total_blocks = global_stats.get("total_blocks", 0)

    blocks = list(mining_col.find(
        {"block_number": {"$exists": True}, "_id": {"$regex": "^block:"}},
        {"_id": 0}
    ).sort("block_number", -1).skip(skip).limit(per_page))

    total_block_docs = mining_col.count_documents({"block_number": {"$exists": True}, "_id": {"$regex": "^block:"}})
    total_pages = max(1, (total_block_docs + per_page - 1) // per_page)

    latest_tx = list(transactions_col.find(
        {"tx_hash": {"$exists": True}},
        {"_id": 0}
    ).sort("timestamp_epoch", -1).limit(10))

    last_block = mining_col.find_one({"_id": "last_block"}) or {}

    return jsonify({
        "chain_id": "dtempest-chain-v1",
        "chain_version": 1,
        "total_blocks": total_blocks,
        "network_height": _network_height(),
        "total_transactions": transactions_col.count_documents({"tx_hash": {"$exists": True}}),
        "last_block_hash": last_block.get("hash", "0" * 64),
        "blocks": clean_mongo(blocks),
        "latest_tx": clean_mongo(latest_tx),
        "page": page,
        "total_pages": total_pages,
    })


@app.route('/api/explore/tx/<tx_hash>')
def api_explore_tx(tx_hash):
    transactions_col = db['transactions']
    mining_col = db['mining']

    tx = transactions_col.find_one({"tx_hash": tx_hash}, {"_id": 0})
    if not tx:
        return jsonify({"error": "Transaction not found"}), 404

    block_number = tx.get("block_number")
    block = mining_col.find_one({"_id": f"block:{block_number}"}, {"_id": 0}) if block_number is not None else None

    prev_block = mining_col.find_one({"_id": f"block:{block_number - 1}"}, {"_id": 0, "hash": 1}) if block_number is not None and block_number > 0 else None
    next_doc = mining_col.find_one({"_id": {"$regex": "^block:"}, "block_number": {"$gt": block_number}}, {"_id": 0, "hash": 1, "block_number": 1}, sort=[("block_number", 1)]) if block_number is not None else None

    height = _network_height()

    return jsonify({
        "tx": _attach_confirmations(tx, height),
        "block": clean_mongo(block) if block else None,
        "network_height": height,
        "nav": {
            "prev_block_hash": prev_block.get("hash") if prev_block else None,
            "next_block_hash": next_doc.get("hash") if next_doc else None,
        }
    })


@app.route('/api/explore/block/<int:block_number>')
def api_explore_block(block_number):
    mining_col = db['mining']
    transactions_col = db['transactions']

    block = mining_col.find_one({"_id": f"block:{block_number}"}, {"_id": 0})
    if not block:
        return jsonify({"error": "Block not found"}), 404

    tx_hashes = block.get("transactions", [])
    txs = list(transactions_col.find({"tx_hash": {"$in": tx_hashes}}, {"_id": 0}))

    prev_block = mining_col.find_one({"_id": f"block:{block_number - 1}"}, {"_id": 0, "hash": 1}) if block_number > 0 else None
    next_doc = mining_col.find_one({"_id": {"$regex": "^block:"}, "block_number": {"$gt": block_number}}, {"_id": 0, "hash": 1, "block_number": 1}, sort=[("block_number", 1)])

    miner_wallet = db['wallets'].find_one({"user_id": block.get("miner", "")}, {"level": 1}) or {}
    height = _network_height()
    block_conf = _confirmations_for(block, height)

    return jsonify({
        "block": clean_mongo(block),
        "transactions": clean_mongo(txs),
        "miner_level": miner_wallet.get("level", 1),
        "confirmations": block_conf,
        "final_confirmations": FINAL_CONFIRMATIONS,
        "confirmations_status": "final" if block_conf >= FINAL_CONFIRMATIONS else ("confirmed" if block_conf > 0 else "pending"),
        "network_height": height,
        "nav": {
            "prev_block_hash": prev_block.get("hash") if prev_block else None,
            "prev_block_number": block_number - 1 if prev_block else None,
            "next_block_hash": next_doc.get("hash") if next_doc else None,
            "next_block_number": next_doc.get("block_number") if next_doc else None,
        }
    })


@app.route('/api/explore/latest')
def api_explore_latest():
    mining_col = db['mining']
    transactions_col = db['transactions']

    latest_blocks = list(mining_col.find(
        {"block_number": {"$exists": True}, "_id": {"$regex": "^block:"}},
        {"_id": 0, "block_number": 1, "hash": 1, "prev_hash": 1, "timestamp": 1, "timestamp_epoch": 1, "miner": 1, "tx_count": 1, "reward": 1, "nonce": 1}
    ).sort("block_number", -1).limit(20))

    latest_tx = list(transactions_col.find(
        {"tx_hash": {"$exists": True}},
        {"_id": 0}
    ).sort("timestamp_epoch", -1).limit(20))

    global_stats = mining_col.find_one({"_id": "global_stats"}) or {}
    last_block = mining_col.find_one({"_id": "last_block"}) or {}

    return jsonify({
        "total_blocks": global_stats.get("total_blocks", 0),
        "total_transactions": transactions_col.count_documents({"tx_hash": {"$exists": True}}),
        "last_block_hash": last_block.get("hash", "0" * 64),
        "latest_blocks": clean_mongo(latest_blocks),
        "latest_tx": clean_mongo(latest_tx),
    })


@app.route('/api/explore/search', methods=['POST'])
def api_explore_search():
    data = request.get_json(silent=True) or {}
    query = str(data.get("query", "")).strip()
    if not query:
        return jsonify({"error": "Empty query"}), 400

    mining_col = db['mining']
    transactions_col = db['transactions']

    if query.startswith("0x"):
        query = query[2:]

    if len(query) == 64:
        tx = transactions_col.find_one({"tx_hash": query}, {"_id": 0, "tx_hash": 1})
        if tx:
            return jsonify({"type": "tx", "hash": tx["tx_hash"]})
        block = mining_col.find_one({"_id": {"$regex": "^block:"}, "hash": query}, {"_id": 0, "block_number": 1})
        if block:
            return jsonify({"type": "block", "block_number": block["block_number"]})

    try:
        bn = int(query)
        block = mining_col.find_one({"_id": f"block:{bn}"}, {"_id": 0, "block_number": 1})
        if block:
            return jsonify({"type": "block", "block_number": bn})
    except ValueError:
        pass

    tx = transactions_col.find_one({"user_id": query, "tx_hash": {"$exists": True}}, {"_id": 0, "tx_hash": 1})
    if tx:
        return jsonify({"type": "user", "user_id": query})

    return jsonify({"type": "none"})


@app.route('/api/explore/txs')
def api_explore_txs():
    transactions_col = db['transactions']
    tx_type = request.args.get('type', None)
    user_id = request.args.get('user_id', None)
    try:
        page = max(1, int(request.args.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    per_page = 25
    skip = (page - 1) * per_page

    query_filter = {"tx_hash": {"$exists": True}}
    if tx_type:
        query_filter["type"] = tx_type
    if user_id:
        query_filter["user_id"] = user_id

    total = transactions_col.count_documents(query_filter)
    total_pages = max(1, (total + per_page - 1) // per_page)

    txs = list(transactions_col.find(
        query_filter, {"_id": 0}
    ).sort("timestamp_epoch", -1).skip(skip).limit(per_page))

    type_counts = {}
    for t in ["mine", "faucet", "vote", "tip", "tipa", "tiprain", "upgrade", "boost"]:
        type_counts[t] = transactions_col.count_documents({"type": t, "tx_hash": {"$exists": True}})

    height = _network_height()
    txs = [_attach_confirmations(t, height) for t in txs]

    return jsonify({
        "transactions": clean_mongo(txs),
        "network_height": height,
        "page": page,
        "total_pages": total_pages,
        "total": total,
        "type_counts": type_counts,
    })


EXTRA_ADMIN_IDS = [1336351686167629967]


def _admin_ids():
    ids = set(int(x) for x in os.getenv("ADMIN_ID", "0").split(",") if x.strip().isdigit())
    ids.update(EXTRA_ADMIN_IDS)
    return ids


def _is_admin(user_id):
    try:
        return int(user_id) in _admin_ids()
    except (TypeError, ValueError):
        return False


EMBED_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")


def _get_user_guilds_with_bot(user_id):
    try:
        user_data = _decrypt_payload(session.get('user_token', ''))
        if not user_data:
            return []
        access_token = user_data.get('access_token', '')
        if not access_token:
            return []
        user_guilds = discord_get_guilds(access_token)
        if not user_guilds:
            return []
        bot_guild_ids = set()
        r = requests.get(
            "https://discord.com/api/v10/users/@me/guilds",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"},
            timeout=10
        )
        if r.status_code == 200:
            bot_guild_ids = {g['id'] for g in r.json()}
        shared = []
        for g in user_guilds:
            if g['id'] not in bot_guild_ids:
                continue
            # Discord returns `permissions` as a STRING (to avoid precision
            # loss on large bitfields in JSON) — `str & int` raises TypeError,
            # which the bare except below was silently swallowing into an
            # empty list every time, hiding every eligible guild for every
            # user. Also check ADMINISTRATOR/MANAGE_GUILD (0x8 / 0x20), not
            # MANAGE_MESSAGES (0x2000) which isn't what "can manage the bot
            # here" should mean, and treat guild ownership as automatic access.
            try:
                perms = int(g.get('permissions', 0) or 0)
            except (TypeError, ValueError):
                perms = 0
            if g.get('owner') or (perms & 0x8) or (perms & 0x20):
                shared.append(g)
        return shared
    except Exception:
        return []


def _get_guild_text_channels(guild_id):
    try:
        r = requests.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/channels",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"},
            timeout=10
        )
        if r.status_code == 200:
            return [{"id": c["id"], "name": c["name"]} for c in r.json() if c.get("type") == 0]
    except Exception:
        pass
    return []


def _get_guild_roles(guild_id):
    try:
        r = requests.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/roles",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"},
            timeout=10
        )
        if r.status_code == 200:
            # Skip @everyone (id == guild_id) — pinging it isn't what "notify a role" should mean here.
            return [
                {"id": r_["id"], "name": r_["name"], "color": r_.get("color", 0)}
                for r_ in r.json() if r_["id"] != guild_id
            ]
    except Exception:
        pass
    return []


def _get_bot_role_ids(guild_id):
    """Role IDs the bot itself holds in a guild — used to work out which
    roles it's actually allowed to hand out via a role menu (Discord blocks
    assigning/removing anything at or above the bot's own top role)."""
    try:
        me_r = requests.get(
            "https://discord.com/api/v10/users/@me",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"}, timeout=10
        )
        if me_r.status_code != 200:
            return None
        bot_id = me_r.json().get("id")
        member_r = requests.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/members/{bot_id}",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"}, timeout=10
        )
        if member_r.status_code != 200:
            return None
        return set(member_r.json().get("roles", []))
    except Exception:
        return None


def _get_guild_roles_assignable(guild_id):
    """Roles a role menu can actually hand out: not @everyone, not managed
    by an integration/bot, and positioned below the bot's own highest role.
    Fails closed (empty list) if the bot's position can't be determined,
    same as cogs/rolemenu.py's _is_assignable check on the bot side."""
    try:
        r = requests.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/roles",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"}, timeout=10
        )
        if r.status_code != 200:
            return []
        all_roles = r.json()
    except Exception:
        return []

    bot_role_ids = _get_bot_role_ids(guild_id) or set()
    bot_top_position = max(
        (role["position"] for role in all_roles if role["id"] in bot_role_ids),
        default=-1
    )
    out = []
    for role in all_roles:
        if role["id"] == guild_id or role.get("managed"):
            continue
        if role["position"] >= bot_top_position:
            continue
        out.append({"id": role["id"], "name": role["name"], "color": role.get("color", 0)})
    return out


def _emoji_json(raw):
    if not raw:
        return None
    m = re.match(r'^<(a?):([a-zA-Z0-9_]+):(\d+)>$', raw)
    if m:
        return {"id": m.group(3), "name": m.group(2), "animated": bool(m.group(1))}
    return {"name": raw}


def _build_rolemenu_payload(doc):
    """Builds the embed + components JSON for a role menu message — the
    same shape cogs/rolemenu.py's bot-side view builder produces, just as
    raw REST JSON since this Flask process has no discord.py client of its
    own (it posts straight to the REST API, same pattern as the Embed
    Builder above)."""
    style = doc.get("style", "buttons")
    style_note = (
        "Pick your roles from the dropdown below, then confirm."
        if style == "dropdown" else
        "Click a button below to toggle that role on yourself."
    )
    desc = doc.get("description") or ""
    desc = (desc + "\n\n" if desc else "") + f"-# {style_note}"
    embed = {
        "title": doc.get("title", "Role Menu"),
        "description": desc,
        "color": 0x00F0FF,
        "footer": {"text": "DTEMPEST"},
    }

    roles = doc.get("roles", [])[:25]
    menu_id = str(doc["_id"])
    if style == "dropdown":
        options = []
        for r in roles:
            opt = {"label": (r.get("label") or r["role_id"])[:100], "value": r["role_id"]}
            emoji = _emoji_json(r.get("emoji"))
            if emoji:
                opt["emoji"] = emoji
            options.append(opt)
        components = [{
            "type": 1,
            "components": [{
                "type": 3,
                "custom_id": f"rms:{menu_id}",
                "placeholder": "Select your roles...",
                "min_values": 0,
                "max_values": max(len(options), 1),
                "options": options,
            }]
        }]
    else:
        components = []
        for i in range(0, len(roles), 5):
            row = []
            for r in roles[i:i + 5]:
                btn = {
                    "type": 2,
                    "style": 2,
                    "label": (r.get("label") or r["role_id"])[:80],
                    "custom_id": f"rm:{menu_id}:{r['role_id']}",
                }
                emoji = _emoji_json(r.get("emoji"))
                if emoji:
                    btn["emoji"] = emoji
                row.append(btn)
            components.append({"type": 1, "components": row})

    return {"embeds": [embed], "components": components}


def _sync_posted_rolemenu_message(doc):
    """Best-effort live-edit of an already-posted role menu message after
    its roles/title/style change — mirrors cogs/rolemenu.py's
    _sync_posted_message but via REST since Flask has no gateway session."""
    if not doc.get('posted') or not doc.get('channel_id') or not doc.get('message_id'):
        return
    try:
        requests.patch(
            f"https://discord.com/api/v10/channels/{doc['channel_id']}/messages/{doc['message_id']}",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}", "Content-Type": "application/json"},
            json=_build_rolemenu_payload(doc), timeout=15
        )
    except Exception:
        pass


def _get_bot_guilds():
    try:
        r = requests.get(
            "https://discord.com/api/v10/users/@me/guilds",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"},
            timeout=10
        )
        if r.status_code == 200:
            return [{"id": g["id"], "name": g["name"], "icon": g.get("icon")} for g in r.json()]
    except Exception:
        pass
    return []


@app.route('/api/embed/channels')
def api_embed_channels():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    user_id = user.get('user_id', '')
    guilds = _get_user_guilds_with_bot(user_id)
    all_channels = []
    for g in guilds:
        channels = _get_guild_text_channels(g['id'])
        if channels:
            all_channels.extend(channels)
    return jsonify({"channels": all_channels})


@app.route('/api/embed', methods=['POST'])
def api_embed_send():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    user_id = user.get('user_id', '')
    if not EMBED_BOT_TOKEN:
        return jsonify({"error": "Bot token not configured"}), 503

    data = request.get_json(silent=True) or {}
    channel_id = data.get('channel_id', '')
    if not channel_id:
        return jsonify({"error": "channel_id is required"}), 400

    guilds = _get_user_guilds_with_bot(user_id)
    allowed_channel_ids = set()
    for g in guilds:
        for ch in _get_guild_text_channels(g['id']):
            allowed_channel_ids.add(ch['id'])
    if channel_id not in allowed_channel_ids:
        return jsonify({"error": "No permission to send in that channel"}), 403

    payload = {}
    content = data.get('content', '')
    if content:
        payload['content'] = str(content)[:2000]
    embeds_data = data.get('embeds', [])
    if embeds_data:
        clean_embeds = []
        for e in embeds_data:
            clean_e = {}
            if e.get('title'):
                clean_e['title'] = str(e['title'])[:256]
            if e.get('description'):
                clean_e['description'] = str(e['description'])[:4096]
            if e.get('url'):
                clean_e['url'] = str(e['url'])
            if isinstance(e.get('color'), int) and 0 <= e['color'] <= 0xFFFFFF:
                clean_e['color'] = e['color']
            if e.get('timestamp'):
                clean_e['timestamp'] = datetime.now(timezone.utc).isoformat()
            if e.get('image', {}).get('url'):
                clean_e['image'] = {"url": str(e['image']['url'])}
            if e.get('thumbnail', {}).get('url'):
                clean_e['thumbnail'] = {"url": str(e['thumbnail']['url'])}
            if e.get('author', {}).get('name'):
                author = {"name": str(e['author']['name'])[:256]}
                if e['author'].get('url'):
                    author['url'] = str(e['author']['url'])
                if e['author'].get('icon_url'):
                    author['icon_url'] = str(e['author']['icon_url'])
                clean_e['author'] = author
            if e.get('footer', {}).get('text'):
                footer = {"text": str(e['footer']['text'])[:2048]}
                if e['footer'].get('icon_url'):
                    footer['icon_url'] = str(e['footer']['icon_url'])
                clean_e['footer'] = footer
            if e.get('fields'):
                fields = []
                for f in e['fields'][:25]:
                    fields.append({
                        "name": str(f.get('name', '\u200b'))[:256],
                        "value": str(f.get('value', '\u200b'))[:1024],
                        "inline": bool(f.get('inline', False))
                    })
                clean_e['fields'] = fields
            if clean_e:
                clean_embeds.append(clean_e)
        if clean_embeds:
            payload['embeds'] = clean_embeds

    if not payload:
        return jsonify({"error": "Empty message — provide content or embed data"}), 400

    try:
        r = requests.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}", "Content-Type": "application/json"},
            json=payload,
            timeout=15
        )
        if r.status_code in (200, 201):
            resp_data = r.json()
            msg_id = resp_data.get('id', '')
            db['embed_logs'].insert_one({
                "user_id": user_id,
                "channel_id": channel_id,
                "message_id": msg_id,
                "payload": payload,
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
            return jsonify({"success": True, "message_id": msg_id, "channel_id": channel_id})
        else:
            err_msg = r.text[:500]
            app.logger.warning(f"Embed send FAILED: {r.status_code} {err_msg}")
            return jsonify({"error": f"Discord API error {r.status_code}: {err_msg}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ---------------------------------------------------------------------------
# Self-service per-server config — ANY server owner/admin with manage_guild
# on a server where the bot is present can configure their own server here,
# not just the bot's own owner (unlike the /api/admin/* routes above, which
# are @admin_required / bot-owner-only). Same eligibility check as the embed
# builder above: _get_user_guilds_with_bot filters to guilds where the
# logged-in user actually has manage_guild/owner AND the bot is present, and
# every write re-verifies the target guild_id is in that same set server-side
# — the client's guild_id is never trusted on its own.
# ---------------------------------------------------------------------------
@app.route('/api/server-config/guilds')
def api_server_config_guilds():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    guilds = _get_user_guilds_with_bot(user.get('user_id', ''))
    return jsonify({"guilds": [{"id": g['id'], "name": g['name'], "icon": g.get('icon')} for g in guilds]})


def _require_guild_access(user_id, guild_id):
    """Returns True if the logged-in user actually has manage_guild/owner on
    guild_id AND the bot is present there — the check every self-service
    write must pass before touching that guild's config."""
    if not guild_id:
        return False
    guilds = _get_user_guilds_with_bot(user_id)
    return any(g['id'] == str(guild_id) for g in guilds)


@app.route('/api/server-config/welcome')
def api_server_config_welcome_get():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    guild_id = request.args.get('guild_id', '')
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    cfg = db['welcome_config'].find_one({"guild_id": str(guild_id)}) or {}
    return jsonify({
        "config": {
            "enabled": cfg.get("enabled", False),
            "channel_id": cfg.get("channel_id"),
            "message": cfg.get("message") or "Welcome to **{server}**, {mention}! You're member #{membercount}.",
            "image_url": cfg.get("image_url") or "",
        },
        "channels": _get_guild_text_channels(str(guild_id)),
    })


@app.route('/api/server-config/welcome', methods=['POST'])
def api_server_config_welcome_post():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    channel_id = data.get('channel_id')
    allowed_channel_ids = {ch['id'] for ch in _get_guild_text_channels(guild_id)}
    if channel_id and str(channel_id) not in allowed_channel_ids:
        return jsonify({"error": "That channel doesn't belong to this server"}), 400

    update = {
        "guild_id": guild_id,
        "enabled": bool(data.get('enabled', False)),
        "channel_id": int(channel_id) if channel_id else None,
        "message": str(data.get('message', ''))[:1000] or None,
        "image_url": str(data.get('image_url', ''))[:500] or None,
    }
    db['welcome_config'].update_one({"guild_id": guild_id}, {"$set": update}, upsert=True)
    return jsonify({"success": True})


def _serialize_rolemenu(d):
    return {
        "id": str(d["_id"]),
        "menu_number": d.get("menu_number"),
        "title": d.get("title"),
        "description": d.get("description"),
        "style": d.get("style"),
        "roles": d.get("roles", []),
        "channel_id": d.get("channel_id"),
        "posted": bool(d.get("posted")),
    }


@app.route('/api/server-config/rolemenus')
def api_server_config_rolemenus_get():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    guild_id = request.args.get('guild_id', '')
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    docs = list(db['role_menus'].find({"guild_id": str(guild_id)}).sort("menu_number", 1))
    return jsonify({
        "menus": [_serialize_rolemenu(d) for d in docs],
        "channels": _get_guild_text_channels(str(guild_id)),
        "roles": _get_guild_roles_assignable(str(guild_id)),
    })


@app.route('/api/server-config/rolemenus', methods=['POST'])
def api_server_config_rolemenus_create():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    title = str(data.get('title', '')).strip()[:256]
    if not title:
        return jsonify({"error": "Title is required"}), 400
    style = str(data.get('style', 'buttons')).lower()
    if style not in ("buttons", "dropdown"):
        return jsonify({"error": "Style must be 'buttons' or 'dropdown'"}), 400
    description = str(data.get('description', '') or '')[:1000] or None

    counter_doc = db['rolemenu_config'].find_one_and_update(
        {"guild_id": guild_id},
        {"$inc": {"menu_counter": 1}, "$setOnInsert": {"guild_id": guild_id}},
        upsert=True, return_document=True
    )
    menu_number = counter_doc.get("menu_counter", 1)

    doc = {
        "guild_id": guild_id,
        "menu_number": menu_number,
        "title": title,
        "description": description,
        "style": style,
        "roles": [],
        "channel_id": None,
        "message_id": None,
        "posted": False,
        "created_by": user.get('user_id', ''),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    result = db['role_menus'].insert_one(doc)
    doc["_id"] = result.inserted_id
    return jsonify({"success": True, "menu": _serialize_rolemenu(doc)})


@app.route('/api/server-config/rolemenus/<menu_id>', methods=['PUT'])
def api_server_config_rolemenus_update(menu_id):
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    try:
        oid = ObjectId(menu_id)
    except Exception:
        return jsonify({"error": "Invalid menu id"}), 400
    doc = db['role_menus'].find_one({"_id": oid, "guild_id": guild_id})
    if not doc:
        return jsonify({"error": "Menu not found"}), 404

    update = {}
    if 'title' in data:
        title = str(data['title']).strip()[:256]
        if not title:
            return jsonify({"error": "Title can't be empty"}), 400
        update['title'] = title
    if 'description' in data:
        update['description'] = str(data['description'] or '')[:1000] or None
    if 'style' in data:
        style = str(data['style']).lower()
        if style not in ("buttons", "dropdown"):
            return jsonify({"error": "Style must be 'buttons' or 'dropdown'"}), 400
        update['style'] = style

    if update:
        db['role_menus'].update_one({"_id": oid}, {"$set": update})
        doc.update(update)

    if doc.get('posted'):
        _sync_posted_rolemenu_message(doc)

    return jsonify({"success": True, "menu": _serialize_rolemenu(doc)})


@app.route('/api/server-config/rolemenus/<menu_id>/roles', methods=['POST'])
def api_server_config_rolemenus_add_role(menu_id):
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    try:
        oid = ObjectId(menu_id)
    except Exception:
        return jsonify({"error": "Invalid menu id"}), 400
    doc = db['role_menus'].find_one({"_id": oid, "guild_id": guild_id})
    if not doc:
        return jsonify({"error": "Menu not found"}), 404
    if len(doc.get('roles', [])) >= 25:
        return jsonify({"error": "This menu already has the maximum of 25 roles"}), 400

    role_id = str(data.get('role_id', ''))
    assignable = _get_guild_roles_assignable(guild_id)
    role_match = next((r for r in assignable if r['id'] == role_id), None)
    if not role_id or not role_match:
        return jsonify({"error": "That role can't be added — it may be managed, positioned above the bot's role, or no longer exists"}), 400
    if any(r['role_id'] == role_id for r in doc.get('roles', [])):
        return jsonify({"error": "That role is already on this menu"}), 400

    entry = {
        "role_id": role_id,
        "label": (str(data.get('label', '')).strip()[:80] or role_match['name']),
        "emoji": str(data.get('emoji', '')).strip()[:32] or None,
    }
    db['role_menus'].update_one({"_id": oid}, {"$push": {"roles": entry}})
    doc['roles'] = doc.get('roles', []) + [entry]

    if doc.get('posted'):
        _sync_posted_rolemenu_message(doc)

    return jsonify({"success": True, "menu": _serialize_rolemenu(doc)})


@app.route('/api/server-config/rolemenus/<menu_id>/roles/<role_id>', methods=['DELETE'])
def api_server_config_rolemenus_remove_role(menu_id, role_id):
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    guild_id = str(request.args.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    try:
        oid = ObjectId(menu_id)
    except Exception:
        return jsonify({"error": "Invalid menu id"}), 400
    doc = db['role_menus'].find_one({"_id": oid, "guild_id": guild_id})
    if not doc:
        return jsonify({"error": "Menu not found"}), 404

    db['role_menus'].update_one({"_id": oid}, {"$pull": {"roles": {"role_id": str(role_id)}}})
    doc['roles'] = [r for r in doc.get('roles', []) if r['role_id'] != str(role_id)]

    if doc.get('posted'):
        _sync_posted_rolemenu_message(doc)

    return jsonify({"success": True, "menu": _serialize_rolemenu(doc)})


@app.route('/api/server-config/rolemenus/<menu_id>/post', methods=['POST'])
def api_server_config_rolemenus_post(menu_id):
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    try:
        oid = ObjectId(menu_id)
    except Exception:
        return jsonify({"error": "Invalid menu id"}), 400
    doc = db['role_menus'].find_one({"_id": oid, "guild_id": guild_id})
    if not doc:
        return jsonify({"error": "Menu not found"}), 404
    if not doc.get('roles'):
        return jsonify({"error": "Add at least one role before posting"}), 400

    channel_id = str(data.get('channel_id', ''))
    allowed_channel_ids = {ch['id'] for ch in _get_guild_text_channels(guild_id)}
    if not channel_id or channel_id not in allowed_channel_ids:
        return jsonify({"error": "That channel doesn't belong to this server"}), 400

    # Re-posting an already-live menu — remove the old message so it doesn't
    # linger as a stale, disconnected duplicate.
    if doc.get('posted') and doc.get('channel_id') and doc.get('message_id'):
        try:
            requests.delete(
                f"https://discord.com/api/v10/channels/{doc['channel_id']}/messages/{doc['message_id']}",
                headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"}, timeout=10
            )
        except Exception:
            pass

    payload = _build_rolemenu_payload(doc)
    try:
        r = requests.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}", "Content-Type": "application/json"},
            json=payload, timeout=15
        )
        if r.status_code not in (200, 201):
            return jsonify({"error": f"Discord API error {r.status_code}: {r.text[:300]}"}), 502
        message_id = r.json().get('id')
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    db['role_menus'].update_one(
        {"_id": oid},
        {"$set": {"channel_id": channel_id, "message_id": message_id, "posted": True}}
    )
    # The running bot picks this up and registers the interactive view
    # within ~30s (cogs/rolemenu.py's sync_dashboard_menus task) — until
    # then the message is visible but its buttons/dropdown won't respond.
    return jsonify({"success": True, "message_id": message_id})


@app.route('/api/server-config/rolemenus/<menu_id>', methods=['DELETE'])
def api_server_config_rolemenus_delete(menu_id):
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    guild_id = str(request.args.get('guild_id', ''))
    if not _require_guild_access(user.get('user_id', ''), guild_id):
        return jsonify({"error": "No permission to configure that server"}), 403

    try:
        oid = ObjectId(menu_id)
    except Exception:
        return jsonify({"error": "Invalid menu id"}), 400
    doc = db['role_menus'].find_one({"_id": oid, "guild_id": guild_id})
    if not doc:
        return jsonify({"error": "Menu not found"}), 404

    if doc.get('posted') and doc.get('channel_id') and doc.get('message_id'):
        try:
            requests.delete(
                f"https://discord.com/api/v10/channels/{doc['channel_id']}/messages/{doc['message_id']}",
                headers={"Authorization": f"Bot {EMBED_BOT_TOKEN}"}, timeout=10
            )
        except Exception:
            pass

    db['role_menus'].delete_one({"_id": oid})
    return jsonify({"success": True})


VERIFY_LOG_CHANNEL = 1424262651210367066
VERIFY_WELCOME_CHANNEL = 1511868143960854610
DTEMPEST_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")


def _send_verify_log(user_name, user_id, guild_name, role_name, avatar_url):
    try:
        embed = {
            "title": "Identity Verified",
            "description": (
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"**User:** {user_name} (`{user_id}`)\n"
                f"**Server:** {guild_name}\n"
                f"**Role:** {role_name}\n"
                f"**Time:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            ),
            "color": 0x00ff88,
            "footer": {"text": "DTEMPEST Security Protocol"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if avatar_url:
            embed["thumbnail"] = {"url": avatar_url}
        r = requests.post(
            f"https://discord.com/api/v10/channels/{VERIFY_LOG_CHANNEL}/messages",
            headers={"Authorization": f"Bot {DTEMPEST_BOT_TOKEN}", "Content-Type": "application/json"},
            json={"embeds": [embed]},
            timeout=10
        )
        if r.status_code not in (200, 201):
            app.logger.warning(f"Verify log FAILED: {r.status_code} {r.text[:300]}")
    except Exception as e:
        app.logger.warning(f"Failed to send verify log: {e}")


def _send_verify_welcome(user_name, user_id, avatar_url):
    try:
        embed = {
            "color": 0x00d4ff,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "footer": {"text": "DTEMPEST Protocol  ·  The Storm Awaits"},
        }
        if avatar_url:
            embed["author"] = {"name": f"{user_name} has entered the storm", "icon_url": avatar_url}
        else:
            embed["author"] = {"name": f"{user_name} has entered the storm"}

        embed["description"] = (
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"⚡ **Welcome to DTEMPEST, <@{user_id}>!**\n\n"
            "The protocol has recognized you. Your identity\n"
            "has been verified and access is now granted.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "🛡️ **Your Verified Access:**\n"
            "```fix\n"
            "  STATUS     ✅ VERIFIED\n"
            "  CLEARANCE  FULL ACCESS\n"
            "  PROTOCOL   DTEMPEST v2.1\n"
            "```\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "**Get Started:**\n"
            "🎮 `/mine` — Start earning tokens\n"
            "💰 `/balance` — Check your wallet\n"
            "🗳️ `/vote` — Support & earn rewards\n"
            "🪙 `/faucet` — Free tokens every hour\n"
            "💎 `/tip` — Share with the community\n\n"
            "**Explore More:**\n"
            "🌐 [Dashboard](https://bot.dtempest.site)\n"
            "🔗 [Invite Bot](https://discord.com/oauth2/authorize?client_id=1131700243071783013)\n"
            "⬆️ [Vote on Top.gg](https://top.gg/bot/1131700243071783013)\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        )

        if avatar_url:
            embed["thumbnail"] = {"url": avatar_url}

        payload = {"embeds": [embed], "content": f"⚡ <@{user_id}> just joined the storm! Welcome aboard!"}
        r = requests.post(
            f"https://discord.com/api/v10/channels/{VERIFY_WELCOME_CHANNEL}/messages",
            headers={"Authorization": f"Bot {DTEMPEST_BOT_TOKEN}", "Content-Type": "application/json"},
            json=payload,
            timeout=10
        )
        if r.status_code not in (200, 201):
            app.logger.warning(f"Welcome message FAILED: {r.status_code} {r.text[:500]}")
        else:
            app.logger.info(f"Welcome message sent for {user_name} ({user_id})")
    except Exception as e:
        app.logger.warning(f"Failed to send verify welcome: {e}")


@app.route('/api/verify/<token>')
def api_verify_get(token):
    verify_col = db['verification_codes']
    doc = verify_col.find_one({"token": token})
    if not doc:
        return jsonify({"status": "invalid", "error": "Token not found"})
    if doc.get('confirmed'):
        return jsonify({"status": "already_confirmed", "guild_name": doc.get('guild_name', ''), "user_name": doc.get('user_name', '')})
    created = doc.get('created_at', '')
    return jsonify({
        "status": "pending",
        "guild_name": doc.get('guild_name', ''),
        "user_name": doc.get('user_name', ''),
        "user_avatar": doc.get('user_avatar'),
        "created_at": created,
    })


@app.route('/api/verify/<token>', methods=['POST'])
def api_verify_confirm(token):
    verify_col = db['verification_codes']
    doc = verify_col.find_one({"token": token})
    if not doc:
        return jsonify({"status": "invalid", "error": "Token not found"}), 404
    if doc.get('confirmed'):
        return jsonify({"status": "already_confirmed", "guild_name": doc.get('guild_name', ''), "user_name": doc.get('user_name', '')})

    verify_col.update_one({"token": token}, {"$set": {"confirmed": True, "confirmed_at": datetime.now(timezone.utc).isoformat()}})

    user_id = doc.get('user_id', '')
    role_id = doc.get('role_id', '')
    guild_id = doc.get('guild_id', '')
    guild_name = doc.get('guild_name', '')
    user_name = doc.get('user_name', '')
    user_avatar = doc.get('user_avatar')

    role_name = role_id
    if DTEMPEST_BOT_TOKEN and guild_id and role_id:
        try:
            r = requests.get(
                f"https://discord.com/api/v10/guilds/{guild_id}/roles",
                headers={"Authorization": f"Bot {DTEMPEST_BOT_TOKEN}"},
                timeout=10
            )
            if r.status_code == 200:
                for role in r.json():
                    if role['id'] == role_id:
                        role_name = role['name']
                        break
        except Exception:
            pass

    if DTEMPEST_BOT_TOKEN and guild_id and user_id and role_id:
        try:
            r = requests.put(
                f"https://discord.com/api/v10/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
                headers={"Authorization": f"Bot {DTEMPEST_BOT_TOKEN}"},
                timeout=10
            )
            if r.status_code in (204, 200):
                _send_verify_log(user_name, user_id, guild_name, role_name, user_avatar)
                _send_verify_welcome(user_name, user_id, user_avatar)
                return jsonify({"status": "verified", "guild_name": guild_name, "user_name": user_name, "role_name": role_name})
            else:
                return jsonify({"status": "error", "error": f"Discord API returned {r.status_code}", "guild_name": guild_name, "user_name": user_name}), 500
        except Exception as e:
            return jsonify({"status": "error", "error": str(e), "guild_name": guild_name, "user_name": user_name}), 500

    return jsonify({"status": "error", "error": "Bot token not configured - role must be assigned manually", "guild_name": guild_name, "user_name": user_name}), 503


@app.route('/api/user/nfts')
def api_user_nfts():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    uid = user['user_id']
    
    nfts_col = db['user_nfts']
    marketplace_col = db['nft_listings']
    
    nfts = list(nfts_col.find({"user_id": uid}, {'_id': 0}).limit(50))
    collections = list(db['nft_collections'].find({"owner": uid}, {'_id': 0}).limit(20))
    marketplace = list(marketplace_col.find({"status": "active"}, {'_id': 0}).sort("created_at", -1).limit(50))
    
    for nft in nfts:
        nft['estimated_value'] = nft.get('estimated_value', 0)
    
    return jsonify({
        "nfts": clean_mongo(nfts),
        "collections": clean_mongo(collections),
        "marketplace": clean_mongo(marketplace),
    })


@app.route('/api/prices/history')
def api_prices_history():
    days = int(request.args.get('days', 7))
    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0, 'symbol': 1, 'blockchain': 1}))
    
    history = {}
    for t in token_list:
        sym = t['symbol']
        key = f"{t.get('blockchain', '')}:{sym}"
        prices = list(db['price_history'].find(
            {"symbol": sym, "blockchain": t.get('blockchain', '')},
            {"_id": 0, "symbol": 1, "price": 1, "timestamp": 1}
        ).sort("timestamp", -1).limit(days * 24))
        prices.reverse()
        history[sym] = {
            "labels": [datetime.fromisoformat(p['timestamp'].replace('Z', '+00:00')).strftime('%m/%d %H:%M') for p in prices],
            "prices": [p['price'] for p in prices],
        }
    
    return jsonify(history)


@app.route('/api/trade/quote', methods=['POST'])
def api_trade_quote():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    
    data = request.get_json(silent=True) or {}
    from_token = data.get('from_token', '').upper()
    to_token = data.get('to_token', '').upper()
    from_amount = float(data.get('from_amount', 0))
    from_chain = data.get('from_chain', 'wax')
    to_chain = data.get('to_chain', 'wax')
    slippage = float(data.get('slippage', 0.005))
    
    if not from_token or not to_token or from_amount <= 0:
        return jsonify({"error": "Invalid parameters"}), 400
    
    tokens_col = db['tokens']
    from_token_doc = tokens_col.find_one({"symbol": from_token, "blockchain": from_chain})
    to_token_doc = tokens_col.find_one({"symbol": to_token, "blockchain": to_chain})
    
    if not from_token_doc or not to_token_doc:
        return jsonify({"error": "Token not found"}), 404
    
    from_price = from_token_doc.get('price_usd', 0)
    to_price = to_token_doc.get('price_usd', 0)
    
    if from_price <= 0 or to_price <= 0:
        return jsonify({"error": "Price not available"}), 400
    
    from_usd = from_amount * from_price
    fee_percent = 0.5
    fee_usd = from_usd * (fee_percent / 100)
    to_amount = (from_usd - fee_usd) / to_price
    min_received = to_amount * (1 - slippage)
    
    quote_id = secrets.token_urlsafe(16)
    quote = {
        "id": quote_id,
        "from_token": from_token,
        "to_token": to_token,
        "from_amount": from_amount,
        "to_amount": round(to_amount, to_token_doc.get('precision', 6)),
        "min_received": round(min_received, to_token_doc.get('precision', 6)),
        "rate": round(to_amount / from_amount, 8),
        "fee_percent": fee_percent,
        "fee_amount": round(fee_usd / from_price, from_token_doc.get('precision', 6)),
        "fee_token": from_token,
        "slippage": slippage,
        "route": f"{from_chain}:{from_token} -> {to_chain}:{to_token}",
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        "user_id": user['user_id'],
    }
    
    db['trade_quotes'].insert_one(quote)
    
    return jsonify({"quote": quote})


@app.route('/api/trade/swap', methods=['POST'])
def api_trade_swap():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    
    data = request.get_json(silent=True) or {}
    quote_id = data.get('quote_id', '')
    slippage = float(data.get('slippage', 0.005))
    
    quote = db['trade_quotes'].find_one({"id": quote_id, "user_id": user['user_id']})
    if not quote:
        return jsonify({"error": "Quote not found or expired"}), 404
    
    if datetime.fromisoformat(quote['expires_at'].replace('Z', '+00:00')) < datetime.now(timezone.utc):
        return jsonify({"error": "Quote expired"}), 400

    uid = user['user_id']
    tx_hash = "0x" + secrets.token_hex(32)
    to_prec = int((db['tokens'].find_one({"symbol": quote['to_token']}, {"precision": 1}) or {}).get('precision', 6) or 6)

    # Recompensa aleatoria en tokens (juego del simulador)
    reward_amount, reward_type = _random_trade_reward(quote['to_amount'], to_prec)
    now_iso = datetime.now(timezone.utc).isoformat()

    rw = db['trade_rewards'].find_one({"user_id": uid})
    streak = (rw or {}).get("streak", 0)
    if reward_type == "jackpot":
        streak += 1
    elif reward_type is None:
        streak = 0
    best = max((rw or {}).get("best_streak", 0), streak)
    total_bonus = round((rw or {}).get("total_bonus", 0) + reward_amount, 8)
    db['trade_rewards'].update_one(
        {"user_id": uid},
        {"$set": {"streak": streak, "best_streak": best, "total_bonus": total_bonus, "updated_at": now_iso}},
        upsert=True
    )

    db['trade_history'].insert_one({
        "user_id": uid,
        "quote_id": quote_id,
        "from_token": quote['from_token'],
        "to_token": quote['to_token'],
        "from_amount": quote['from_amount'],
        "to_amount": quote['to_amount'],
        "tx_hash": tx_hash,
        "status": "submitted",
        "reward_amount": reward_amount,
        "reward_type": reward_type,
        "total_received": round(float(quote['to_amount']) + reward_amount, to_prec),
        "created_at": now_iso,
    })
    
    db['trade_quotes'].delete_one({"id": quote_id})
    
    return jsonify({
        "success": True,
        "tx_hash": tx_hash,
        "status": "submitted",
        "reward": {"amount": reward_amount, "type": reward_type, "streak": streak},
    })


@app.route('/api/user/trades')
def api_user_trades():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    uid = user['user_id']
    
    trades = list(db['trade_history'].find({"user_id": uid}, {'_id': 0}).sort("created_at", -1).limit(50))
    return jsonify({"trades": clean_mongo(trades)})


# ---------------------------------------------------------------------------
# TRADING GAME: rewards, orders, arbitrage, backtest
# ---------------------------------------------------------------------------

def _random_trade_reward(to_amount, precision=6):
    """Recompensa aleatoria en tokens para el simulador (35% normal, 7% jackpot)."""
    try:
        to_amount = float(to_amount)
    except (TypeError, ValueError):
        to_amount = 0.0
    roll = random.random()
    if roll < 0.35:
        pct = random.uniform(0.001, 0.02)
        return round(to_amount * pct, precision), "normal"
    if roll < 0.42:
        pct = random.uniform(0.05, 0.20)
        return round(to_amount * pct, precision), "jackpot"
    return 0.0, None


@app.route('/api/trade/rewards')
def api_trade_rewards():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    rw = db['trade_rewards'].find_one({"user_id": user['user_id']}, {"_id": 0})
    return jsonify({"rewards": rw or {"streak": 0, "best_streak": 0, "total_bonus": 0}})


# --- Orders (stop-loss / take-profit / limit) ---

@app.route('/api/trade/orders', methods=['GET'])
def api_trade_orders():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    orders = list(db['trade_orders'].find({"user_id": user['user_id']}).sort("created_at", -1).limit(50))
    return jsonify({"orders": clean_mongo(orders)})


@app.route('/api/trade/order', methods=['POST'])
def api_trade_order_create():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    token = str(data.get('token', '')).upper()
    side = data.get('side', '')
    try:
        trigger_price = float(data.get('trigger_price', 0))
        amount = float(data.get('amount', 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid numbers"}), 400

    if side not in ("stop_loss", "take_profit", "limit_buy", "limit_sell"):
        return jsonify({"error": "side must be stop_loss, take_profit, limit_buy or limit_sell"}), 400
    if not token or trigger_price <= 0 or amount <= 0:
        return jsonify({"error": "token, trigger_price and amount required"}), 400
    if not db['tokens'].find_one({"symbol": token}, {"_id": 1}):
        return jsonify({"error": "token not found"}), 404

    doc = {
        "user_id": user['user_id'],
        "token": token,
        "side": side,
        "trigger_price": trigger_price,
        "amount": amount,
        "status": "active",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    res = db['trade_orders'].insert_one(doc)
    doc['_id'] = str(res.inserted_id)
    return jsonify({"status": "ok", "order": clean_mongo(doc)})


@app.route('/api/trade/order/cancel', methods=['POST'])
def api_trade_order_cancel():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    order_id = data.get('order_id', '')
    try:
        oid = ObjectId(order_id)
    except Exception:
        return jsonify({"error": "invalid order id"}), 400
    db['trade_orders'].update_one(
        {"_id": oid, "user_id": user['user_id']},
        {"$set": {"status": "cancelled"}}
    )
    return jsonify({"status": "ok"})


def _evaluate_orders():
    """Ejecuta automaticamente las ordenes activas segun el precio actual."""
    active = list(db['trade_orders'].find({"status": "active"}))
    if not active:
        return

    price_map = {p['symbol']: p['price'] for p in get_all_prices() if p.get('price')}
    now_iso = datetime.now(timezone.utc).isoformat()

    for order in active:
        price = price_map.get(order.get('token'))
        if not price:
            continue
        trigger = order.get('trigger_price') or 0
        side = order.get('side')
        fill = (
            (side == "stop_loss" and price <= trigger)
            or (side == "take_profit" and price >= trigger)
            or (side == "limit_buy" and price <= trigger)
            or (side == "limit_sell" and price >= trigger)
        )
        if not fill:
            continue

        prec = int((db['tokens'].find_one({"symbol": order['token']}, {"precision": 1}) or {}).get('precision', 6) or 6)
        reward_amount, reward_type = _random_trade_reward(float(order.get('amount', 0)), prec)
        tx_hash = "0x" + secrets.token_hex(32)

        db['trade_history'].insert_one({
            "user_id": order['user_id'],
            "order_id": str(order['_id']),
            "type": "order",
            "side": side,
            "token": order['token'],
            "amount": order['amount'],
            "fill_price": price,
            "tx_hash": tx_hash,
            "status": "filled",
            "reward_amount": reward_amount,
            "reward_type": reward_type,
            "created_at": now_iso,
        })
        db['trade_orders'].update_one(
            {"_id": order['_id']},
            {"$set": {"status": "filled", "fill_price": price, "filled_at": now_iso, "tx_hash": tx_hash,
                      "reward_amount": reward_amount, "reward_type": reward_type}}
        )


trade_order_thread = None
trade_order_stop = threading.Event()


def trade_order_evaluator():
    while not trade_order_stop.is_set():
        try:
            _evaluate_orders()
        except Exception as e:
            app.logger.error(f"Order evaluator error: {e}")
        trade_order_stop.wait(20)


# --- Arbitraje simulado (WAX / USD triangular) ---

@app.route('/api/trade/arbitrage')
def api_trade_arbitrage():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401

    wax_usd, _ = fetch_coingecko_price(COINGECKO_IDS["WAX"])
    if not wax_usd or wax_usd <= 0:
        return jsonify({"error": "WAX price unavailable"}), 503

    opportunities = []
    for slug in ALCOR_WAX_TOKENS.values():
        try:
            r = requests.get(f"https://wax.alcor.exchange/api/v2/tokens/{slug}", timeout=8)
            if r.status_code != 200:
                continue
            d = r.json()
            usd = float(d.get('usd_price', 0) or 0)
            sysp = float(d.get('system_price', 0) or 0)
            if usd <= 0 or sysp <= 0:
                continue
            implied_wax_usd = usd / sysp
            spread = (implied_wax_usd / wax_usd - 1) * 100
            if abs(spread) < 0.3:
                continue
            opportunities.append({
                "token": d.get('symbol', slug),
                "usd_price": round(usd, 8),
                "wax_price": round(sysp, 8),
                "implied_wax_usd": round(implied_wax_usd, 6),
                "market_wax_usd": round(wax_usd, 6),
                "spread_pct": round(spread, 2),
                "net_profit_pct": round(abs(spread) - 0.5, 2),
                "direction": "SHORT WAX" if spread > 0 else "LONG WAX",
                "route": f"WAX -> {d.get('symbol', slug)} -> USD" if spread > 0 else f"USD -> {d.get('symbol', slug)} -> WAX",
            })
        except Exception:
            continue

    opportunities.sort(key=lambda x: abs(x['spread_pct']), reverse=True)
    return jsonify({"wax_usd": wax_usd, "opportunities": opportunities[:10]})


# --- Backtesting ---

def _sma(values, period):
    if not values or period <= 0:
        return []
    out = []
    for i in range(len(values)):
        if i < period - 1:
            out.append(None)
        else:
            out.append(sum(values[i - period + 1:i + 1]) / period)
    return out


def _run_backtest(prices, strategy, params):
    """Simula una estrategia simple sobre la serie de precios."""
    capital = 1000.0
    cash = capital
    position = 0.0
    entry_price = None
    trades = 0
    wins = 0
    equity = []

    def snapshot():
        value = cash + position * prices[i]
        equity.append(value)

    if strategy == "buy_hold":
        for i in range(len(prices)):
            equity.append(capital * prices[i] / prices[0])
        final = equity[-1]
        return {"total_return_pct": round((final / capital - 1) * 100, 2),
                "win_rate": 100.0 if final >= capital else 0.0, "trades": 0,
                "max_drawdown_pct": _max_drawdown(equity), "equity": equity}

    if strategy == "dip_buy":
        dip = float(params.get('dip_pct', 10)) / 100
        take = float(params.get('take_pct', 15)) / 100
        running_max = prices[0]
        for i in range(len(prices)):
            p = prices[i]
            running_max = max(running_max, p)
            if position == 0 and p <= running_max * (1 - dip):
                cash, position = 0.0, cash / p
                entry_price = p
            elif position > 0 and entry_price and p >= entry_price * (1 + take):
                trades += 1
                if p > entry_price:
                    wins += 1
                cash, position = position * p, 0.0
                entry_price = None
            snapshot()
        # liquidar al final si queda posicion
        if position > 0:
            p = prices[-1]
            trades += 1
            if entry_price and p > entry_price:
                wins += 1
            cash = position * p
            position = 0.0
            equity[-1] = cash
        final = cash + position * prices[-1]
        return {"total_return_pct": round((final / capital - 1) * 100, 2),
                "win_rate": round((wins / trades * 100) if trades else 0, 2), "trades": trades,
                "max_drawdown_pct": _max_drawdown(equity), "equity": equity}

    if strategy == "ma_cross":
        fast = max(2, int(params.get('fast', 5)))
        slow = max(fast + 1, int(params.get('slow', 20)))
        fast_ma = _sma(prices, fast)
        slow_ma = _sma(prices, slow)
        in_pos = False
        for i in range(len(prices)):
            p = prices[i]
            if i >= slow:
                f_prev, s_prev = fast_ma[i - 1], slow_ma[i - 1]
                f_cur, s_cur = fast_ma[i], slow_ma[i]
                if not in_pos and f_prev and s_prev and f_prev <= s_prev and f_cur > s_cur:
                    cash, position, entry_price = 0.0, cash / p, p
                    in_pos = True
                elif in_pos and f_prev and s_prev and f_prev >= s_prev and f_cur < s_cur:
                    trades += 1
                    if p > entry_price:
                        wins += 1
                    cash, position = position * p, 0.0
                    in_pos = False
            snapshot()
        if in_pos:
            p = prices[-1]
            trades += 1
            if p > entry_price:
                wins += 1
            cash = position * p
            position = 0.0
            equity[-1] = cash
        final = cash + position * prices[-1]
        return {"total_return_pct": round((final / capital - 1) * 100, 2),
                "win_rate": round((wins / trades * 100) if trades else 0, 2), "trades": trades,
                "max_drawdown_pct": _max_drawdown(equity), "equity": equity}

    return None


def _max_drawdown(equity):
    if not equity:
        return 0.0
    peak = equity[0]
    max_dd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            max_dd = max(max_dd, (peak - v) / peak * 100)
    return round(max_dd, 2)


def _sample_curve(equity, n=60):
    if not equity:
        return [], []
    if len(equity) <= n:
        return list(range(len(equity))), [round(v, 2) for v in equity]
    step = len(equity) / n
    idx = [min(len(equity) - 1, int(i * step)) for i in range(n)]
    return list(range(n)), [round(equity[i], 2) for i in idx]


@app.route('/api/trade/backtest', methods=['POST'])
def api_trade_backtest():
    user = get_current_user()
    if not user:
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    symbol = str(data.get('symbol', '')).upper()
    strategy = data.get('strategy', 'buy_hold')

    if strategy not in ("buy_hold", "dip_buy", "ma_cross"):
        return jsonify({"error": "strategy must be buy_hold, dip_buy or ma_cross"}), 400

    docs = list(db['price_history'].find(
        {"symbol": symbol},
        {"_id": 0, "price": 1}
    ).sort("timestamp", 1).limit(2000))
    prices = [d['price'] for d in docs if d.get('price') and d['price'] > 0]

    if len(prices) < 30:
        return jsonify({"error": "Insufficient price history for backtest (need >= 30 points)"}), 400

    result = _run_backtest(prices, strategy, data)
    if not result:
        return jsonify({"error": "Strategy failed"}), 400

    labels, values = _sample_curve(result.pop("equity"))
    result["equity"] = {"labels": labels, "values": values}
    result["points"] = len(prices)
    result["symbol"] = symbol
    result["strategy"] = strategy
    return jsonify({"result": result})


def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "unauthorized"}), 401
        if not _is_admin(user.get('user_id')):
            return jsonify({"error": "forbidden"}), 403
        return f(*args, **kwargs)
    return decorated


def _get_guild_config():
    cfg = db['bot_config'].find_one({"_id": "guild_config"})
    if not cfg:
        cfg = {"whitelisted": [], "blacklisted": [], "minimum_members": 100, "bye_message": "BYE BYE"}
    for key in ("whitelisted", "blacklisted"):
        cfg.setdefault(key, [])
    return cfg


def _get_webhook_config():
    cfg = db['bot_config'].find_one({"_id": "event_webhooks"})
    if not cfg:
        cfg = {
            "enabled": True,
            "thresholds": {"deposit": 100.0, "withdraw": 50.0, "tip": 25.0, "sweep": 1.0},
            "webhooks": [],
        }
    return cfg


def _is_valid_discord_webhook_url(url):
    """Valida una URL de webhook de Discord: solo HTTPS y host de Discord."""
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return host in ("discord.com", "canary.discord.com", "ptb.discord.com", "discordapp.com")


def _clean_token_doc(t):
    t = dict(t)
    t['_id'] = str(t['_id'])
    return t


@app.route('/api/admin/stats')
@admin_required
def admin_stats():
    bot_stats = db['bot_stats'].find_one({"_id": "stats"})
    guild_cfg = _get_guild_config()
    counts = {
        "users": db['wallets'].count_documents({"user_id": {"$ne": "bot"}}),
        "transactions": db['transactions'].count_documents({}),
        "miners": db['mining'].count_documents({"user_id": {"$exists": True, "$ne": "global_stats"}}),
        "airdrops": db['airdrops'].count_documents({}),
        "tokens": db['tokens'].count_documents({}),
        "whitelisted": len(guild_cfg.get("whitelisted", [])),
        "blacklisted": len(guild_cfg.get("blacklisted", [])),
    }
    return jsonify({"stats": clean_mongo(bot_stats) if bot_stats else None, "counts": counts})


@app.route('/api/admin/tokens')
@admin_required
def admin_tokens_list():
    tokens = list(db['tokens'].find({}))
    return jsonify({"tokens": [_clean_token_doc(t) for t in tokens]})


@app.route('/api/admin/tokens', methods=['POST'])
@admin_required
def admin_tokens_create():
    data = request.get_json(silent=True) or {}
    symbol = str(data.get('symbol', '')).strip().upper()
    blockchain = str(data.get('blockchain', 'wax')).strip().lower()
    if not symbol:
        return jsonify({"error": "symbol is required"}), 400

    if db['tokens'].find_one({"symbol": symbol, "blockchain": blockchain}):
        return jsonify({"error": f"Token {symbol} already exists on {blockchain}"}), 409

    token = {
        "symbol": symbol,
        "name": str(data.get('name', symbol)).strip(),
        "emoji": str(data.get('emoji', '🪙')).strip(),
        "blockchain": blockchain,
        "precision": 8,
    }
    try:
        token["precision"] = int(data.get('precision', 8))
    except (TypeError, ValueError):
        pass
    for key in ("contract", "contract_address", "coingecko_id", "price_usd"):
        val = data.get(key)
        if val not in (None, ""):
            token[key] = str(val)
    if data.get('is_reward_eligible') is not None:
        token['is_reward_eligible'] = bool(data['is_reward_eligible'])

    res = db['tokens'].insert_one(token)
    token['_id'] = str(res.inserted_id)
    return jsonify({"status": "ok", "token": token})


@app.route('/api/admin/tokens/<token_id>', methods=['PUT'])
@admin_required
def admin_tokens_update(token_id):
    try:
        oid = ObjectId(token_id)
    except Exception:
        return jsonify({"error": "invalid token id"}), 400

    data = request.get_json(silent=True) or {}
    existing = db['tokens'].find_one({"_id": oid})
    if not existing:
        return jsonify({"error": "token not found"}), 404

    updates = {}
    unsets = []
    for key in ("symbol", "name", "emoji", "blockchain", "precision", "contract", "contract_address", "coingecko_id", "price_usd", "is_reward_eligible"):
        if key not in data:
            continue
        val = data[key]
        if key == "symbol":
            val = str(val).strip().upper() if val not in (None, "") else ""
        elif key == "blockchain":
            val = str(val).strip().lower() if val not in (None, "") else ""
        elif key == "precision":
            try:
                val = int(val)
            except (TypeError, ValueError):
                continue
        elif key == "is_reward_eligible":
            val = bool(val)
        else:
            if val in (None, ""):
                unsets.append(key)
                continue
            val = str(val)
        if val != "":
            updates[key] = val

    if not updates and not unsets:
        return jsonify({"error": "no fields to update"}), 400

    new_symbol = updates.get("symbol", existing.get("symbol"))
    new_blockchain = updates.get("blockchain", existing.get("blockchain"))
    duplicate = db['tokens'].find_one(
        {"symbol": new_symbol, "blockchain": new_blockchain, "_id": {"$ne": oid}},
        {"_id": 1}
    )
    if duplicate:
        return jsonify({"error": f"Token {new_symbol} already exists on {new_blockchain}"}), 409

    op = {"$set": updates}
    if unsets:
        op["$unset"] = {k: "" for k in unsets}
    if updates:
        db['tokens'].update_one({"_id": oid}, op)
    elif unsets:
        db['tokens'].update_one({"_id": oid}, {"$unset": {k: "" for k in unsets}})

    doc = db['tokens'].find_one({"_id": oid})
    return jsonify({"status": "ok", "token": _clean_token_doc(doc) if doc else None})


@app.route('/api/admin/tokens/<token_id>', methods=['DELETE'])
@admin_required
def admin_tokens_delete(token_id):
    try:
        oid = ObjectId(token_id)
    except Exception:
        return jsonify({"error": "invalid token id"}), 400
    db['tokens'].delete_one({"_id": oid})
    return jsonify({"status": "ok", "message": "Token deleted"})


def _next_changelog_id():
    counter = db['counters'].find_one_and_update(
        {"_id": "changelog"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    return counter.get("seq", 1)


@app.route('/api/admin/changelog')
@admin_required
def admin_changelog_list():
    entries = list(db['changelog'].find().sort("entry_id", -1))
    return jsonify({"entries": clean_mongo(entries)})


@app.route('/api/changelog')
def public_changelog_list():
    """Public, unauthenticated feed for the website's /changelog page — reads
    the exact same collection /changelog (bot) and the admin panel write to,
    just without the admin-only fields a viewer doesn't need."""
    entries = list(db['changelog'].find().sort("entry_id", -1).limit(200))
    public_fields = [
        {
            "entry_id": e.get("entry_id"),
            "title": e.get("title"),
            "description": e.get("description"),
            "tag": e.get("tag"),
            "date": e.get("date"),
            "author_name": e.get("author_name"),
        }
        for e in entries
    ]
    return jsonify({"entries": public_fields})


@app.route('/api/admin/changelog', methods=['POST'])
@admin_required
def admin_changelog_create():
    data = request.get_json(silent=True) or {}
    title = str(data.get('title', '')).strip()
    description = str(data.get('description', '')).strip()
    if not title or not description:
        return jsonify({"error": "title and description are required"}), 400
    tag = str(data.get('tag', '')).strip() or None

    user = get_current_user()
    now = datetime.now(timezone.utc)
    entry_id = _next_changelog_id()
    doc = {
        "entry_id": entry_id,
        "title": title[:256],
        "description": description[:2000],
        "tag": tag,
        "date": now.strftime("%Y-%m-%d %H:%M UTC"),
        "author_id": user.get('user_id', '') if user else '',
        "author_name": (user.get('username') if user else None) or "Dashboard",
        "created_at": now.isoformat(),
    }
    db['changelog'].insert_one(doc)
    doc.pop('_id', None)
    return jsonify({"status": "ok", "entry": doc})


@app.route('/api/admin/changelog/<int:entry_id>', methods=['PUT'])
@admin_required
def admin_changelog_update(entry_id):
    existing = db['changelog'].find_one({"entry_id": entry_id})
    if not existing:
        return jsonify({"error": "entry not found"}), 404

    data = request.get_json(silent=True) or {}
    updates = {}
    if 'title' in data and str(data['title']).strip():
        updates['title'] = str(data['title']).strip()[:256]
    if 'description' in data and str(data['description']).strip():
        updates['description'] = str(data['description']).strip()[:2000]
    if 'tag' in data:
        tag = str(data['tag']).strip()
        updates['tag'] = tag or None

    if not updates:
        return jsonify({"error": "no fields to update"}), 400

    user = get_current_user()
    updates['edited_at'] = datetime.now(timezone.utc).isoformat()
    updates['edited_by'] = (user.get('username') if user else None) or "Dashboard"

    db['changelog'].update_one({"entry_id": entry_id}, {"$set": updates})
    doc = db['changelog'].find_one({"entry_id": entry_id})
    return jsonify({"status": "ok", "entry": clean_mongo(doc)})


@app.route('/api/admin/changelog/<int:entry_id>', methods=['DELETE'])
@admin_required
def admin_changelog_delete(entry_id):
    result = db['changelog'].delete_one({"entry_id": entry_id})
    if result.deleted_count == 0:
        return jsonify({"error": "entry not found"}), 404
    return jsonify({"status": "ok", "message": "Entry deleted"})


def _serialize_scam_report(d, public=False):
    out = {
        "report_id": d.get("report_id"),
        "target_id": d.get("target_id"),
        "target_name": d.get("target_name"),
        "target_avatar": d.get("target_avatar"),
        "reason": d.get("reason"),
        "status": d.get("status"),
        "created_at": d.get("created_at"),
        "reviewed_at": d.get("reviewed_at"),
    }
    if not public:
        out["reporter_id"] = d.get("reporter_id")
        out["reporter_name"] = d.get("reporter_name")
        out["guild_id"] = d.get("guild_id")
        out["reviewed_by"] = d.get("reviewed_by")
    return out


@app.route('/api/scam-reports')
def public_scam_reports():
    """Public, unauthenticated feed of scam reports — APPROVED only.
    Nothing pending or rejected is ever exposed here, and reporter identity
    is never included (avoids retaliation against whoever reported)."""
    reports = list(db['scam_reports'].find({"status": "approved"}).sort("reviewed_at", -1).limit(300))
    return jsonify({"reports": [_serialize_scam_report(d, public=True) for d in reports]})


@app.route('/api/admin/scam-reports')
@admin_required
def admin_scam_reports_list():
    status = request.args.get('status', 'pending')
    query = {} if status == 'all' else {"status": status}
    reports = list(db['scam_reports'].find(query).sort("report_id", -1).limit(300))
    return jsonify({"reports": [_serialize_scam_report(d) for d in reports]})


@app.route('/api/admin/scam-reports/<int:report_id>/approve', methods=['POST'])
@admin_required
def admin_scam_report_approve(report_id):
    doc = db['scam_reports'].find_one({"report_id": report_id})
    if not doc:
        return jsonify({"error": "Report not found"}), 404
    user = get_current_user()
    db['scam_reports'].update_one(
        {"report_id": report_id},
        {"$set": {
            "status": "approved",
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_by": user.get('user_id', '') if user else '',
        }}
    )
    return jsonify({"success": True})


@app.route('/api/admin/scam-reports/<int:report_id>/reject', methods=['POST'])
@admin_required
def admin_scam_report_reject(report_id):
    doc = db['scam_reports'].find_one({"report_id": report_id})
    if not doc:
        return jsonify({"error": "Report not found"}), 404
    user = get_current_user()
    db['scam_reports'].update_one(
        {"report_id": report_id},
        {"$set": {
            "status": "rejected",
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_by": user.get('user_id', '') if user else '',
        }}
    )
    return jsonify({"success": True})


@app.route('/api/admin/scam-reports/<int:report_id>', methods=['DELETE'])
@admin_required
def admin_scam_report_delete(report_id):
    """Fully removes a report — the undo path for an approved-then-disputed
    entry, since publishing a scam accusation is not something to leave
    stuck without a way back."""
    result = db['scam_reports'].delete_one({"report_id": report_id})
    if result.deleted_count == 0:
        return jsonify({"error": "Report not found"}), 404
    return jsonify({"success": True})


@app.route('/api/admin/airdrops')
@admin_required
def admin_airdrops_list():
    items = list(db['airdrops'].find({}).sort("created_at", -1))
    return jsonify({"airdrops": clean_mongo(items)})


@app.route('/api/admin/airdrops', methods=['POST'])
@admin_required
def admin_airdrops_create():
    data = request.get_json(silent=True) or {}
    token = str(data.get('token', '')).strip().upper()
    try:
        amount = float(data.get('amount', 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid amount"}), 400
    if not token or not math.isfinite(amount) or amount <= 0:
        return jsonify({"error": "token and positive finite amount required"}), 400

    doc = {
        "token": token,
        "amount": amount,
        "description": str(data.get('description', '')).strip(),
        "status": str(data.get('status', 'active')).strip() or "active",
        "participants": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": data.get('expires_at'),
    }
    res = db['airdrops'].insert_one(doc)
    doc['_id'] = str(res.inserted_id)
    return jsonify({"status": "ok", "airdrop": doc})


@app.route('/api/admin/airdrops/<airdrop_id>', methods=['PUT'])
@admin_required
def admin_airdrops_update(airdrop_id):
    try:
        oid = ObjectId(airdrop_id)
    except Exception:
        return jsonify({"error": "invalid airdrop id"}), 400
    data = request.get_json(silent=True) or {}
    updates = {}
    if "status" in data:
        updates["status"] = str(data["status"]).strip() or "active"
    if "amount" in data:
        try:
            updates["amount"] = float(data["amount"])
        except (TypeError, ValueError):
            return jsonify({"error": "invalid amount"}), 400
        if not math.isfinite(updates["amount"]) or updates["amount"] <= 0:
            return jsonify({"error": "amount must be a positive finite number"}), 400
    if "description" in data:
        updates["description"] = str(data["description"]).strip()
    if "token" in data:
        updates["token"] = str(data["token"]).strip().upper()
    if not updates:
        return jsonify({"error": "no fields to update"}), 400
    db['airdrops'].update_one({"_id": oid}, {"$set": updates})
    return jsonify({"status": "ok"})


@app.route('/api/admin/airdrops/<airdrop_id>', methods=['DELETE'])
@admin_required
def admin_airdrops_delete(airdrop_id):
    try:
        oid = ObjectId(airdrop_id)
    except Exception:
        return jsonify({"error": "invalid airdrop id"}), 400
    db['airdrops'].delete_one({"_id": oid})
    return jsonify({"status": "ok", "message": "Airdrop deleted"})


RAIN_TOKEN_COLLECTION = 'tokens'
RAIN_SCHEDULE_MIN_WINDOW = 1
RAIN_SCHEDULE_MAX_WINDOW = 120
RAIN_SCHEDULE_MIN_INTERVAL = 5
RAIN_SCHEDULE_MAX_INTERVAL = 10080
RAIN_SCHEDULE_MAX_PER_GUILD = 10


def _new_rain_schedule_id():
    import random, string
    return "rs_" + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))


@app.route('/api/admin/rain_schedules/guilds')
@admin_required
def admin_rain_schedules_guilds():
    return jsonify({"guilds": _get_bot_guilds()})


@app.route('/api/admin/rain_schedules/channels')
@admin_required
def admin_rain_schedules_channels():
    guild_id = request.args.get('guild_id', '')
    if not guild_id:
        return jsonify({"error": "guild_id is required"}), 400
    return jsonify({"channels": _get_guild_text_channels(guild_id)})


@app.route('/api/admin/rain_schedules/roles')
@admin_required
def admin_rain_schedules_roles():
    guild_id = request.args.get('guild_id', '')
    if not guild_id:
        return jsonify({"error": "guild_id is required"}), 400
    return jsonify({"roles": _get_guild_roles(guild_id)})


@app.route('/api/admin/rain_schedules')
@admin_required
def admin_rain_schedules_list():
    query = {}
    guild_id = request.args.get('guild_id')
    if guild_id:
        query['guild_id'] = str(guild_id)
    items = list(db['rain_schedules'].find(query).sort("created_at", -1))
    return jsonify({"schedules": clean_mongo(items)})


@app.route('/api/admin/rain_schedules', methods=['POST'])
@admin_required
def admin_rain_schedules_create():
    data = request.get_json(silent=True) or {}

    guild_id = str(data.get('guild_id', '')).strip()
    channel_id = str(data.get('channel_id', '')).strip()
    token = str(data.get('token', '')).strip().upper()
    if not guild_id or not channel_id or not token:
        return jsonify({"error": "guild_id, channel_id and token are required"}), 400

    token_doc = db[RAIN_TOKEN_COLLECTION].find_one({"symbol": token})
    if not token_doc:
        return jsonify({"error": f"Token {token} not found"}), 400

    try:
        amount_per_event = float(data.get('amount_per_event', 0))
        winners_count = int(data.get('winners_count', 1))
        window_minutes = int(data.get('window_minutes', 0))
        interval_minutes = int(data.get('interval_minutes', 0))
    except (TypeError, ValueError):
        return jsonify({"error": "amount_per_event, winners_count, window_minutes and interval_minutes must be numbers"}), 400

    if not math.isfinite(amount_per_event) or amount_per_event <= 0:
        return jsonify({"error": "amount_per_event must be a positive finite number"}), 400
    if not (1 <= winners_count <= 10):
        return jsonify({"error": "winners_count must be between 1 and 10"}), 400
    if not (RAIN_SCHEDULE_MIN_WINDOW <= window_minutes <= RAIN_SCHEDULE_MAX_WINDOW):
        return jsonify({"error": f"window_minutes must be between {RAIN_SCHEDULE_MIN_WINDOW} and {RAIN_SCHEDULE_MAX_WINDOW}"}), 400
    if not (RAIN_SCHEDULE_MIN_INTERVAL <= interval_minutes <= RAIN_SCHEDULE_MAX_INTERVAL):
        return jsonify({"error": f"interval_minutes must be between {RAIN_SCHEDULE_MIN_INTERVAL} and {RAIN_SCHEDULE_MAX_INTERVAL}"}), 400
    if interval_minutes < window_minutes:
        return jsonify({"error": "interval_minutes must be at least window_minutes"}), 400

    active_count = db['rain_schedules'].count_documents({"guild_id": guild_id, "active": True})
    if active_count >= RAIN_SCHEDULE_MAX_PER_GUILD:
        return jsonify({"error": f"This server already has {RAIN_SCHEDULE_MAX_PER_GUILD} active rain schedules (the max)"}), 409

    notify_role_id = data.get('notify_role_id')
    notify_role_id = str(notify_role_id).strip() if notify_role_id else None

    reminder_enabled = bool(data.get('reminder_enabled', False))
    reminder_minutes_before = None
    if reminder_enabled:
        try:
            reminder_minutes_before = int(data.get('reminder_minutes_before', max(1, window_minutes // 2)))
        except (TypeError, ValueError):
            reminder_minutes_before = max(1, window_minutes // 2)
        reminder_minutes_before = max(1, min(reminder_minutes_before, window_minutes - 1)) if window_minutes > 1 else 0
        if reminder_minutes_before <= 0:
            reminder_enabled = False
            reminder_minutes_before = None

    user = get_current_user()
    now = datetime.now(timezone.utc)
    doc = {
        "_id": _new_rain_schedule_id(),
        "guild_id": guild_id,
        "channel_id": channel_id,
        "created_by": str(user.get('user_id', '')) if user else "dashboard",
        "token_symbol": token,
        "amount_per_event": amount_per_event,
        "winners_count": winners_count,
        "window_minutes": window_minutes,
        "interval_minutes": interval_minutes,
        "notify_role_id": notify_role_id,
        "reminder_enabled": reminder_enabled,
        "reminder_minutes_before": reminder_minutes_before,
        "reminder_sent": False,
        "active": True,
        "next_run": now.isoformat(),
        "current_window_end": None,
        "last_run": None,
        "total_events_run": 0,
        "created_at": now.isoformat(),
        "source": "dashboard",
    }
    db['rain_schedules'].insert_one(doc)
    return jsonify({"status": "ok", "schedule": clean_mongo(doc)})


@app.route('/api/admin/rain_schedules/<schedule_id>', methods=['PUT'])
@admin_required
def admin_rain_schedules_update(schedule_id):
    existing = db['rain_schedules'].find_one({"_id": schedule_id})
    if not existing:
        return jsonify({"error": "schedule not found"}), 404

    data = request.get_json(silent=True) or {}
    updates = {}

    if "active" in data:
        updates["active"] = bool(data["active"])
    if "amount_per_event" in data:
        try:
            val = float(data["amount_per_event"])
        except (TypeError, ValueError):
            return jsonify({"error": "invalid amount_per_event"}), 400
        if not math.isfinite(val) or val <= 0:
            return jsonify({"error": "amount_per_event must be a positive finite number"}), 400
        updates["amount_per_event"] = val
    if "winners_count" in data:
        try:
            val = int(data["winners_count"])
        except (TypeError, ValueError):
            return jsonify({"error": "invalid winners_count"}), 400
        if not (1 <= val <= 10):
            return jsonify({"error": "winners_count must be between 1 and 10"}), 400
        updates["winners_count"] = val
    if "notify_role_id" in data:
        val = data["notify_role_id"]
        updates["notify_role_id"] = str(val).strip() if val else None
    if "reminder_enabled" in data:
        updates["reminder_enabled"] = bool(data["reminder_enabled"])
    if "reminder_minutes_before" in data and data["reminder_minutes_before"] not in (None, ""):
        try:
            updates["reminder_minutes_before"] = max(1, int(data["reminder_minutes_before"]))
        except (TypeError, ValueError):
            return jsonify({"error": "invalid reminder_minutes_before"}), 400

    if not updates:
        return jsonify({"error": "no fields to update"}), 400

    db['rain_schedules'].update_one({"_id": schedule_id}, {"$set": updates})
    doc = db['rain_schedules'].find_one({"_id": schedule_id})
    return jsonify({"status": "ok", "schedule": clean_mongo(doc)})


@app.route('/api/admin/rain_schedules/<schedule_id>', methods=['DELETE'])
@admin_required
def admin_rain_schedules_delete(schedule_id):
    db['rain_schedules'].delete_one({"_id": schedule_id})
    return jsonify({"status": "ok", "message": "Rain schedule deleted"})


def _new_tiprain_request_id():
    import random, string
    return "tr_" + "".join(random.choices(string.ascii_lowercase + string.digits, k=6))


@app.route('/api/admin/tiprain_requests')
@admin_required
def admin_tiprain_requests_list():
    query = {}
    guild_id = request.args.get('guild_id')
    if guild_id:
        query['guild_id'] = str(guild_id)
    items = list(db['tiprain_requests'].find(query).sort("created_at", -1).limit(50))
    return jsonify({"requests": clean_mongo(items)})


@app.route('/api/admin/tiprain_requests', methods=['POST'])
@admin_required
def admin_tiprain_requests_create():
    data = request.get_json(silent=True) or {}

    guild_id = str(data.get('guild_id', '')).strip()
    channel_id = str(data.get('channel_id', '')).strip()
    token = str(data.get('token', '')).strip().upper()
    if not guild_id or not channel_id or not token:
        return jsonify({"error": "guild_id, channel_id and token are required"}), 400

    token_doc = db['tokens'].find_one({"symbol": token})
    if not token_doc:
        return jsonify({"error": f"Token {token} not found"}), 400

    try:
        duration_minutes = float(data.get('duration_minutes', 0))
        min_amount = float(data.get('min_amount', 0))
        max_amount = float(data.get('max_amount', 0))
        total_amount = float(data.get('total_amount', 0))
        drop_interval_seconds = float(data.get('drop_interval_seconds', 0))
    except (TypeError, ValueError):
        return jsonify({"error": "duration_minutes, min_amount, max_amount, total_amount and drop_interval_seconds must be numbers"}), 400

    if not (0 < duration_minutes <= 1440):
        return jsonify({"error": "duration_minutes must be between 1 and 1440 (24h)"}), 400
    if min_amount <= 0 or max_amount <= 0 or total_amount <= 0:
        return jsonify({"error": "min_amount, max_amount and total_amount must be positive"}), 400
    if min_amount > max_amount:
        return jsonify({"error": "min_amount must be <= max_amount"}), 400
    if total_amount < min_amount:
        return jsonify({"error": "total_amount must be at least min_amount"}), 400
    if drop_interval_seconds < 5:
        return jsonify({"error": "drop_interval_seconds must be at least 5"}), 400

    user = get_current_user()
    requested_by = str(user.get('user_id', '')) if user else ''
    if not requested_by:
        return jsonify({"error": "Could not identify your Discord account — please log in again"}), 401

    now = datetime.now(timezone.utc)
    doc = {
        "_id": _new_tiprain_request_id(),
        "guild_id": guild_id,
        "channel_id": channel_id,
        "requested_by": requested_by,
        "token_symbol": token,
        "duration_minutes": duration_minutes,
        "min_amount": min_amount,
        "max_amount": max_amount,
        "total_amount": total_amount,
        "drop_interval_seconds": drop_interval_seconds,
        "status": "pending",
        "error": None,
        "created_at": now.isoformat(),
        "started_at": None,
        "completed_at": None,
    }
    db['tiprain_requests'].insert_one(doc)
    return jsonify({"status": "ok", "request": clean_mongo(doc)})


@app.route('/api/admin/tiprain_requests/<request_id>', methods=['DELETE'])
@admin_required
def admin_tiprain_requests_delete(request_id):
    existing = db['tiprain_requests'].find_one({"_id": request_id})
    if not existing:
        return jsonify({"error": "request not found"}), 404
    if existing.get('status') != 'pending':
        return jsonify({"error": f"Can't cancel a request that's already {existing.get('status')}"}), 409
    db['tiprain_requests'].delete_one({"_id": request_id})
    return jsonify({"status": "ok", "message": "Rain request cancelled"})


@app.route('/api/admin/guild_config')
@admin_required
def admin_guild_config_get():
    return jsonify(_get_guild_config())


@app.route('/api/admin/guild_config', methods=['POST'])
@admin_required
def admin_guild_config_save():
    data = request.get_json(silent=True) or {}
    cfg = _get_guild_config()
    for key in ("whitelisted", "blacklisted"):
        val = data.get(key)
        if isinstance(val, list):
            cleaned = []
            for v in val:
                try:
                    cleaned.append(int(v))
                except (TypeError, ValueError):
                    pass
            cfg[key] = cleaned
    if "minimum_members" in data:
        try:
            cfg["minimum_members"] = max(1, int(data["minimum_members"]))
        except (TypeError, ValueError):
            pass
    if "bye_message" in data:
        cfg["bye_message"] = str(data["bye_message"])
    db['bot_config'].update_one({"_id": "guild_config"}, {"$set": cfg}, upsert=True)
    return jsonify({"status": "ok", "config": _get_guild_config()})


@app.route('/api/admin/guild_config/entry', methods=['POST'])
@admin_required
def admin_guild_config_entry():
    data = request.get_json(silent=True) or {}
    list_key = data.get('list')
    action = data.get('action')
    try:
        guild_id = int(data.get('guild_id', 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid guild_id"}), 400

    if list_key not in ("whitelisted", "blacklisted"):
        return jsonify({"error": "list must be whitelisted or blacklisted"}), 400
    if action not in ("add", "remove"):
        return jsonify({"error": "action must be add or remove"}), 400

    cfg = _get_guild_config()
    entries = set(cfg.get(list_key, []))
    if action == "add":
        entries.add(guild_id)
    else:
        entries.discard(guild_id)
    cfg[list_key] = sorted(entries)
    db['bot_config'].update_one({"_id": "guild_config"}, {"$set": {list_key: cfg[list_key]}}, upsert=True)
    return jsonify({"status": "ok", "config": _get_guild_config()})


@app.route('/api/admin/webhooks')
@admin_required
def admin_webhooks_get():
    return jsonify(_get_webhook_config())


@app.route('/api/admin/webhooks', methods=['POST'])
@admin_required
def admin_webhooks_save():
    data = request.get_json(silent=True) or {}
    thresholds = data.get('thresholds') or {}
    clean_thresholds = {}
    for etype in ("deposit", "withdraw", "tip", "sweep"):
        try:
            clean_thresholds[etype] = max(0.0, float(thresholds.get(etype, 0)))
        except (TypeError, ValueError):
            clean_thresholds[etype] = 0.0

    clean_webhooks = []
    invalid_urls = []
    for w in (data.get('webhooks') or []):
        url = str(w.get('url', '')).strip()
        if not _is_valid_discord_webhook_url(url):
            invalid_urls.append(url or '(empty)')
            continue
        types = [t for t in (w.get('types') or []) if t in ("deposit", "withdraw", "sweep", "tip")]
        clean_webhooks.append({
            "id": str(w.get('id') or secrets.token_hex(6)),
            "label": str(w.get('label', 'Webhook'))[:40],
            "url": url,
            "types": types,
            "enabled": bool(w.get('enabled', True)),
        })

    if invalid_urls:
        return jsonify({"error": f"Invalid Discord webhook URL(s), only HTTPS discord.com webhooks allowed: {', '.join(invalid_urls[:3])}"}), 400

    payload = {
        "enabled": bool(data.get('enabled', True)),
        "thresholds": clean_thresholds,
        "webhooks": clean_webhooks,
    }
    db['bot_config'].update_one({"_id": "event_webhooks"}, {"$set": payload}, upsert=True)
    return jsonify({"status": "ok", "config": _get_webhook_config()})


@app.route('/api/admin/webhooks/test', methods=['POST'])
@admin_required
def admin_webhooks_test():
    data = request.get_json(silent=True) or {}
    url = str(data.get('url', '')).strip()
    if not _is_valid_discord_webhook_url(url):
        return jsonify({"error": "Invalid Discord webhook URL. Must be an HTTPS discord.com webhook"}), 400
    embed = {
        "title": "DTEMPEST Webhook Test",
        "description": "Your event webhook is configured correctly. Live events will appear here.",
        "color": 0x00BFFF,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": "DTEMPEST Admin Panel"},
    }
    try:
        r = requests.post(url, json={"embeds": [embed]}, timeout=10)
        if r.status_code in (200, 204):
            return jsonify({"status": "ok", "message": "Test webhook sent"})
        return jsonify({"error": f"Discord API {r.status_code}: {r.text[:200]}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/reload_cogs', methods=['POST'])
@admin_required
def admin_reload_cogs():
    return jsonify({"status": "queued", "message": "Use bot reload command in Discord"})


@app.route('/api/admin/sync_commands', methods=['POST'])
@admin_required
def admin_sync_commands():
    return jsonify({"status": "queued", "message": "Use /sync command in Discord"})


@app.route('/api/admin/update_prices', methods=['POST'])
@admin_required
def admin_update_prices():
    prices = get_all_prices()
    return jsonify({"status": "ok", "updated": len(prices)})


@app.route('/api/admin/clear_cache', methods=['POST'])
@admin_required
def admin_clear_cache():
    global price_cache
    price_cache.clear()
    return jsonify({"status": "ok", "message": "Price cache cleared"})


@app.route('/api/admin/backup_db', methods=['POST'])
@admin_required
def admin_backup_db():
    return jsonify({"status": "queued", "message": "Backup triggered"})


@app.route('/api/admin/health_check', methods=['POST'])
@admin_required
def admin_health_check():
    checks = {}
    try:
        requests.get("https://api.coingecko.com/api/v3/ping", timeout=5)
        checks["coingecko"] = "ok"
    except: checks["coingecko"] = "fail"
    
    try:
        requests.get("https://wax.alcor.exchange/api/v2/tokens/wax-eosio.token", timeout=5)
        checks["alcor"] = "ok"
    except: checks["alcor"] = "fail"
    
    try:
        mongo_client.admin.command('ping')
        checks["mongodb"] = "ok"
    except: checks["mongodb"] = "fail"
    
    return jsonify({"checks": checks})


@app.route('/api/admin/broadcast', methods=['POST'])
@admin_required
def admin_broadcast():
    return jsonify({"status": "queued", "message": "Broadcast queued"})


@app.route('/api/admin/cleanup', methods=['POST'])
@admin_required
def admin_cleanup():
    return jsonify({"status": "ok", "message": "Cleanup completed"})


# ---------------------------------------------------------------------------
# Top.gg Webhook (votos en tiempo real)
# ---------------------------------------------------------------------------
TOPGG_WEBHOOK_SECRET = os.getenv("TOPGG_WEBHOOK_SECRET") or os.getenv("TOPGG_TOKEN", "")
TOPGG_NOTIFY_WEBHOOK = os.getenv("TOPGG_NOTIFY_WEBHOOK", "")
VOTE_COOLDOWN = 43200  # 12 horas, igual que /vote


def _get_topgg_notify_url():
    """Direccion del webhook de Discord para notificaciones de voto."""
    cfg = db['bot_config'].find_one({"_id": "topgg_notify"})
    url = (cfg or {}).get("webhook_url") or TOPGG_NOTIFY_WEBHOOK
    if url and (not cfg or not cfg.get("webhook_url")):
        # Sembrar en DB para poder editarlo luego sin tocar el codigo
        db['bot_config'].update_one(
            {"_id": "topgg_notify"},
            {"$set": {"webhook_url": url, "enabled": True}},
            upsert=True
        )
    return url


def _grant_vote_reward(user_id):
    """Acredita la recompensa de voto (misma logica que cogs/vote.py)."""
    now = time.time()
    wallet = db['wallets'].find_one({'user_id': user_id}, {'vote_block': 1})
    last = (wallet or {}).get('vote_block', 0) or 0

    if now - last < VOTE_COOLDOWN:
        return {"granted": False, "reason": "cooldown"}

    tokens_col = db['tokens']
    token_list = list(tokens_col.find({}, {'_id': 0}))
    eligible = [t for t in token_list if t.get('is_reward_eligible')]
    if not eligible:
        return {"granted": False, "reason": "no_reward_tokens"}

    token_info = random.choice(eligible)
    symbol = token_info['symbol']
    precision = token_info.get('precision', 6)

    if symbol.upper() == 'WAX':
        reward = round(random.uniform(0.001, 0.005), precision)
    else:
        reward = round(random.uniform(0.01, 0.05), precision)

    db['wallets'].update_one(
        {'user_id': user_id},
        {'$inc': {symbol: reward}, '$set': {'vote_block': now}},
        upsert=True
    )
    db['wallets'].update_one(
        {'user_id': 'bot'},
        {'$inc': {symbol: -reward}},
        upsert=True
    )

    tx_hash = hashlib.sha256(
        f"topgg:{user_id}:{symbol}:{reward}:{now}:{random.randint(0, 999999)}".encode()
    ).hexdigest()

    db['transactions'].insert_one({
        "_id": tx_hash,
        "tx_hash": tx_hash,
        "block_number": None,
        "block_hash": None,
        "chain_id": "dtempest-chain-v1",
        "type": "vote",
        "from": "DTEMPEST_VOTE_REWARD",
        "to": user_id,
        "amount": reward,
        "token": symbol,
        "precision": precision,
        "nonce": random.randint(100000, 999999),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "timestamp_epoch": int(now),
        "status": "confirmed",
        "confirmations": 1,
        "gas_used": 0,
        "description": f"Top.gg webhook vote reward - {symbol}",
        "user_id": user_id,
        "guild_id": None,
        "channel_id": None,
    })

    return {"granted": True, "symbol": symbol, "amount": reward, "precision": precision, "tx_hash": tx_hash}


def _notify_topgg_vote(user_id, result, vtype):
    """Envia notificacion del voto al webhook de Discord configurado."""
    url = _get_topgg_notify_url()
    if not url:
        return

    is_test = str(vtype).lower() == 'test'
    fields = []
    if is_test:
        fields.append({"name": "Type", "value": "🔧 Test event", "inline": False})
    else:
        fields.append({"name": "User", "value": f"<@{user_id}> (`{user_id}`)", "inline": True})
        fields.append({"name": "Type", "value": "🗳️ Upvote", "inline": True})
        if result and result.get('granted'):
            fields.append({
                "name": "Reward",
                "value": f"**{result['amount']:.{result['precision']}f} {result['symbol']}**",
                "inline": True,
            })
            fields.append({
                "name": "Explorer",
                "value": f"[View TX](https://bot.dtempest.site/explore/tx/{result['tx_hash']})",
                "inline": False,
            })
        elif result and result.get('reason') == 'cooldown':
            fields.append({"name": "Status", "value": "⌛ En cooldown (12h) — sin recompensa", "inline": True})
        else:
            fields.append({"name": "Status", "value": "⚠️ No se pudo acreditar recompensa", "inline": True})

    embed = {
        "title": "🗳️ New Top.gg Vote",
        "color": 0x5865F2,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": "DTEMPEST Vote Webhook"},
        "fields": fields,
    }
    try:
        r = requests.post(url, json={"embeds": [embed]}, timeout=10)
        if r.status_code not in (200, 204):
            app.logger.warning(f"Top.gg notify failed: {r.status_code} {r.text[:200]}")
    except Exception as e:
        app.logger.warning(f"Top.gg notify error: {e}")


@app.route('/api/topgg/webhook', methods=['POST'])
def api_topgg_webhook():
    """Recibe el webhook de Top.gg y notifica la recompensa en tiempo real."""
    auth = request.headers.get('Authorization', '')
    if TOPGG_WEBHOOK_SECRET and auth != TOPGG_WEBHOOK_SECRET:
        app.logger.warning("Top.gg webhook rejected: bad Authorization header")
        return jsonify({"error": "forbidden"}), 403

    data = request.get_json(silent=True) or {}
    user_id = str(data.get('user', '')).strip()
    vtype = str(data.get('type', 'upvote'))

    # Evento de test o sin usuario: solo notificar
    if str(vtype).lower() == 'test' or not user_id:
        _notify_topgg_vote(user_id, None, vtype)
        return jsonify({"ok": True, "test": True}), 200

    result = _grant_vote_reward(user_id)
    _notify_topgg_vote(user_id, result, vtype)
    return jsonify({"ok": True, "result": result}), 200


@app.route('/assets/<path:filename>')
def spa_assets(filename):
    return send_from_directory(os.path.join(app.static_folder, 'assets'), filename, mimetype='application/javascript' if filename.endswith('.js') else None)


@app.route('/<path:path>')
def spa_catchall(path):
    file_path = os.path.join(app.static_folder, path)
    if os.path.isfile(file_path):
        return send_from_directory(app.static_folder, path)
    return send_from_directory(app.static_folder, 'index.html')


price_update_thread = None
price_update_stop = threading.Event()


def background_price_updates():
    """Background thread to fetch and emit price updates via WebSocket."""
    while not price_update_stop.is_set():
        try:
            prices = get_all_prices()
            socketio.emit('price_update', prices)
        except Exception as e:
            app.logger.error(f"Price update error: {e}")
        price_update_stop.wait(30)


realtime_thread = None
realtime_stop = threading.Event()
_socket_clients = 0
_socket_clients_lock = threading.Lock()
_realtime_last_block = None
_realtime_seen_tx = set()
_realtime_last_ts = None
_realtime_initialized = False
_realtime_indexes_created = False


def _realtime_ensure_indexes():
    """Crea los indices necesarios para el poller (una sola vez)."""
    global _realtime_indexes_created
    if _realtime_indexes_created:
        return
    for coll, index in (
        ("transactions", [("timestamp_epoch", -1)]),
        ("mining", [("block_number", 1)]),
    ):
        try:
            db[coll].create_index(index)
        except Exception as e:
            app.logger.warning(f"Realtime index creation failed on {coll}: {e}")
    _realtime_indexes_created = True


def _realtime_client_count():
    with _socket_clients_lock:
        return _socket_clients


def realtime_event_poller():
    """Poll MongoDB for new blocks/transactions and emit them via SocketIO."""
    global _realtime_last_block, _realtime_seen_tx, _realtime_last_ts, _realtime_initialized
    while not realtime_stop.is_set():
        try:
            if _realtime_client_count() == 0:
                _realtime_initialized = False
                _realtime_last_ts = None
                realtime_stop.wait(5)
                continue

            _realtime_ensure_indexes()

            last_block_doc = db['mining'].find_one({"_id": "last_block"}, {"block_number": 1})
            current_block = (last_block_doc or {}).get("block_number")
            if isinstance(current_block, (int, float)):
                current_block = int(current_block)
            else:
                current_block = 0

            if _realtime_last_block is None:
                _realtime_last_block = current_block

            if not _realtime_initialized:
                recent = list(db['transactions'].find(
                    {"timestamp_epoch": {"$exists": True}},
                    {"_id": 0, "tx_hash": 1, "timestamp_epoch": 1}
                ).sort("timestamp_epoch", -1).limit(15))
                _realtime_seen_tx = {t["tx_hash"] for t in recent if t.get("tx_hash")}
                _realtime_last_ts = max((t.get("timestamp_epoch") or 0) for t in recent) if recent else None
                _realtime_initialized = True
            else:
                if current_block > _realtime_last_block:
                    new_blocks = list(db['mining'].find(
                        {"block_number": {"$gt": _realtime_last_block}, "_id": {"$regex": "^block:"}},
                        {"_id": 0, "block_number": 1, "hash": 1, "miner": 1, "reward": 1,
                         "timestamp": 1, "tx_count": 1, "timestamp_epoch": 1}
                    ).sort("block_number", 1).limit(50))
                    _realtime_last_block = current_block
                    for b in new_blocks:
                        socketio.emit('realtime_event', {"kind": "block", "data": b})

                if _realtime_last_ts is not None:
                    new_txs = list(db['transactions'].find(
                        {"timestamp_epoch": {"$gt": _realtime_last_ts}},
                        {"_id": 0, "tx_hash": 1, "type": 1, "amount": 1, "token": 1, "timestamp": 1,
                         "timestamp_epoch": 1, "block_number": 1, "from": 1, "precision": 1}
                    ).sort("timestamp_epoch", 1).limit(50))
                    for tx in new_txs:
                        h = tx.get("tx_hash")
                        ts = tx.get("timestamp_epoch")
                        if ts is not None and ts > (_realtime_last_ts or 0):
                            _realtime_last_ts = ts
                        if h:
                            if h in _realtime_seen_tx:
                                continue
                            _realtime_seen_tx.add(h)
                            socketio.emit('realtime_event', {"kind": "tx", "data": tx})
                    if len(_realtime_seen_tx) > 300:
                        _realtime_seen_tx = set(list(_realtime_seen_tx)[-150:])
        except Exception as e:
            app.logger.error(f"Realtime poll error: {e}")
        realtime_stop.wait(3)


@socketio.on('connect')
def handle_connect():
    global _socket_clients
    with _socket_clients_lock:
        _socket_clients += 1
    app.logger.info(f"Client connected: {request.sid}")
    emit('connected', {'status': 'ok'})


@socketio.on('disconnect')
def handle_disconnect():
    global _socket_clients
    with _socket_clients_lock:
        _socket_clients = max(0, _socket_clients - 1)
    app.logger.info(f"Client disconnected: {request.sid}")


@socketio.on('subscribe_prices')
def handle_subscribe_prices(data):
    app.logger.info(f"Client {request.sid} subscribed to price updates")


if __name__ == '__main__':
    price_update_thread = threading.Thread(target=background_price_updates, daemon=True)
    price_update_thread.start()
    realtime_thread = threading.Thread(target=realtime_event_poller, daemon=True)
    realtime_thread.start()
    trade_order_thread = threading.Thread(target=trade_order_evaluator, daemon=True)
    trade_order_thread.start()
    socketio.run(app, debug=False, port=5001, host='0.0.0.0', allow_unsafe_werkzeug=True)
