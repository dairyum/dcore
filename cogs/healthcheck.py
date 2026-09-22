# cogs/healthcheck.py - One command that validates the whole custodial
# stack live: seeds/keys actually derive real keys, RPCs actually respond,
# hot wallets actually have enough to pay a withdrawal, and the AI key
# actually works. A "pre-flight check" before telling users maintenance
# is over.
import discord
from discord.ext import commands
import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from tools.embeds import EMBED_COLOR, SUCCESS_COLOR, ERROR_COLOR, WARNING_COLOR, FOOTER_TEXT

logger = logging.getLogger("healthcheck")

WAX_ACCOUNT = "tempestgame1"

# (chain, min_balance) — deliberately modest "not embarrassingly empty"
# thresholds, not a recommendation for how much to actually keep funded.
MIN_BALANCES = {
    "WAX": 5.0,
    "NANO": 0.01,
    "BANANO": 0.01,
    "BASE (ETH)": 0.005,
    "POLYGON (MATIC)": 5.0,
    "SOLANA (SOL)": 0.05,
    "LTC": 0.01,
    "XRP": 10.0,   # ledger's own reserve minimum — below this the account isn't even activated
    "STELLAR (XLM)": 1.0,  # same idea, Stellar's base reserve
}

OK, WARN, FAIL = "ok", "warn", "fail"
ICONS = {OK: "✅", WARN: "⚠️", FAIL: "❌"}


async def _run_check(coro):
    """Runs one check, converting any exception into a FAIL result instead
    of letting one bad endpoint take down the whole report."""
    try:
        return await asyncio.wait_for(coro, timeout=12)
    except asyncio.TimeoutError:
        return (WARN, "Timed out")
    except Exception as e:
        return (FAIL, str(e)[:150])


class HealthCheck(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def is_admin(self, user_id):
        return str(user_id) == str(getattr(self.bot, "admin_id", "")) or str(user_id) == "1336351686167629967"

    # ---------------- Seeds / keys ----------------

    async def _check_evm_seed(self):
        from tools.evm_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        if not addr:
            return FAIL, "EVM_SEED not configured or invalid"
        return OK, addr

    async def _check_ltc_seed(self):
        from tools.ltc_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        if not addr:
            return FAIL, "LTC_SEED not configured or invalid"
        return OK, addr

    async def _check_solana_seed(self):
        from tools.solana_helper import get_main_wallet
        kp = get_main_wallet()
        addr = str(kp.pubkey())
        if not addr:
            return FAIL, "SOLANA_SEED not configured or invalid"
        return OK, addr

    async def _check_nano_seed(self):
        from tools.nano_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        return (OK, addr) if addr else (FAIL, "NANO_SEED not configured or invalid")

    async def _check_banano_seed(self):
        from tools.banano_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        return (OK, addr) if addr else (FAIL, "BANANO_SEED not configured or invalid")

    async def _check_xrp_secret(self):
        from xrpl.wallet import Wallet
        secret = os.getenv("XRP_SECRET", "")
        if not secret:
            return FAIL, "XRP_SECRET not set"
        w = Wallet.from_seed(secret)
        return OK, w.classic_address

    async def _check_stellar_secret(self):
        from stellar_sdk import Keypair
        secret = os.getenv("STELLAR_SECRET", "")
        if not secret:
            return FAIL, "STELLAR_SECRET not set"
        kp = Keypair.from_secret(secret)
        return OK, kp.public_key

    async def _check_wax_key(self):
        """Verifies WAX_PRIVATE_KEY's derived public key actually matches
        tempestgame1's real active permission on-chain — not just that a
        key is present, but that it's the RIGHT key."""
        import hashlib
        import base58
        from ecdsa import SigningKey, SECP256k1
        import aiohttp

        wif = os.getenv("WAX_PRIVATE_KEY", "")
        if not wif:
            return FAIL, "WAX_PRIVATE_KEY not set"

        raw = base58.b58decode(wif)
        payload, checksum = raw[:-4], raw[-4:]
        calc_checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
        if checksum != calc_checksum:
            return FAIL, "WAX_PRIVATE_KEY has an invalid checksum"
        priv_bytes = payload[1:33]
        sk = SigningKey.from_string(priv_bytes, curve=SECP256k1)
        vk = sk.get_verifying_key()
        px, py = vk.pubkey.point.x(), vk.pubkey.point.y()
        prefix = b'\x02' if py % 2 == 0 else b'\x03'
        pub_bytes = prefix + px.to_bytes(32, 'big')
        checksum2 = hashlib.new('ripemd160', pub_bytes).digest()[:4]
        derived_pub = "EOS" + base58.b58encode(pub_bytes + checksum2).decode()

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(
                "https://wax.greymass.com/v1/chain/get_account",
                json={"account_name": WAX_ACCOUNT}
            ) as resp:
                data = await resp.json()

        active_keys = []
        for perm in data.get("permissions", []):
            if perm.get("perm_name") == "active":
                active_keys = [k["key"] for k in perm.get("required_auth", {}).get("keys", [])]

        if derived_pub in active_keys:
            return OK, f"Matches {WAX_ACCOUNT}'s active key"
        return FAIL, f"Configured key does NOT match {WAX_ACCOUNT}'s on-chain active key — withdrawals will fail"

    async def _check_opencode_key(self):
        api_key = os.getenv("OPENCODE_API_KEY", "")
        if not api_key or api_key == "YOUR_OPENCODE_KEY_HERE":
            return FAIL, "OPENCODE_API_KEY not set"
        import aiohttp
        payload = {
            "model": os.getenv("CHAT_MODEL", "deepseek-v4-flash"),
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 5,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "x-opencode-session": "dtempest-healthcheck",  # required in practice, see cogs/chat.py
        }
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post("https://opencode.ai/zen/go/v1/chat/completions", json=payload, headers=headers) as resp:
                if resp.status == 200:
                    return OK, "Key valid, model responding"
                text = await resp.text()
                return FAIL, f"HTTP {resp.status}: {text[:100]}"

    # ---------------- RPCs ----------------

    async def _check_http_json(self, name, method, url, **kwargs):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.request(method, url, **kwargs) as resp:
                if resp.status == 200:
                    return OK, f"{resp.status}"
                return WARN, f"HTTP {resp.status}"

    async def _check_evm_rpc(self, name, url):
        return await self._check_http_json(
            name, "POST", url,
            json={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
        )

    # ---------------- Hot wallet balances ----------------

    async def _check_wax_balance(self):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(
                "https://wax.greymass.com/v1/chain/get_currency_balance",
                json={"code": "eosio.token", "account": WAX_ACCOUNT, "symbol": "WAX"}
            ) as resp:
                data = await resp.json()
        bal = float(data[0].split(" ")[0]) if data else 0.0
        return self._eval_balance("WAX", bal)

    async def _check_evm_hot_balance(self, chain_label, rpc_url):
        from web3 import Web3
        from tools.evm_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        if not addr:
            return FAIL, "No EVM address (seed missing)"
        w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 10}))
        loop = asyncio.get_event_loop()
        bal_wei = await loop.run_in_executor(None, lambda: w3.eth.get_balance(Web3.to_checksum_address(addr)))
        bal = float(Web3.from_wei(bal_wei, 'ether'))
        return self._eval_balance(chain_label, bal)

    async def _check_solana_balance(self):
        import aiohttp
        from tools.solana_helper import get_main_wallet
        addr = str(get_main_wallet().pubkey())
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(
                "https://api.mainnet-beta.solana.com",
                json={"jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [addr]}
            ) as resp:
                data = await resp.json()
        lamports = data.get("result", {}).get("value", 0)
        return self._eval_balance("SOLANA (SOL)", lamports / 1_000_000_000)

    async def _check_ltc_balance(self):
        import aiohttp
        from tools.ltc_helper import get_main_wallet_address
        addr = get_main_wallet_address()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(f"https://litecoinspace.org/api/address/{addr}") as resp:
                data = await resp.json()
        funded = data.get("chain_stats", {}).get("funded_txo_sum", 0)
        spent = data.get("chain_stats", {}).get("spent_txo_sum", 0)
        bal = (funded - spent) / 100_000_000
        return self._eval_balance("LTC", bal)

    async def _check_xrp_balance(self):
        import aiohttp
        from xrpl.wallet import Wallet
        addr = Wallet.from_seed(os.getenv("XRP_SECRET", "")).classic_address
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(
                "https://s1.ripple.com:51234/",
                json={"method": "account_info", "params": [{"account": addr}]}
            ) as resp:
                data = await resp.json()
        result = data.get("result", {})
        if result.get("error") == "actNotFound":
            return FAIL, "Account not activated on ledger (needs >=10 XRP reserve)"
        bal = float(result.get("account_data", {}).get("Balance", 0)) / 1_000_000
        return self._eval_balance("XRP", bal)

    async def _check_stellar_balance(self):
        import aiohttp
        from stellar_sdk import Keypair
        addr = Keypair.from_secret(os.getenv("STELLAR_SECRET", "")).public_key
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(f"https://horizon.stellar.org/accounts/{addr}") as resp:
                if resp.status == 404:
                    return FAIL, "Account not activated on ledger (needs >=1 XLM reserve)"
                data = await resp.json()
        bal = 0.0
        for b in data.get("balances", []):
            if b.get("asset_type") == "native":
                bal = float(b.get("balance", 0))
        return self._eval_balance("STELLAR (XLM)", bal)

    def _eval_balance(self, label, bal):
        minimum = MIN_BALANCES.get(label, 0)
        if bal <= 0:
            return FAIL, f"{bal:.6f} — empty"
        if bal < minimum:
            return WARN, f"{bal:.6f} — below the {minimum} suggested minimum"
        return OK, f"{bal:.6f}"

    # ---------------- Command ----------------

    @commands.command(name="healthcheck", description="Pre-flight check: seeds, RPCs, hot wallet balances, AI key (owner only)")
    async def healthcheck(self, ctx: commands.Context):
        if not await self.is_admin(ctx.author.id):
            return  # silent — don't reveal this command exists to non-owners
        await ctx.defer()
        start = time.time()

        seed_checks = {
            "EVM (Base/Polygon/Arb/OP/AVAX/Sonic)": self._check_evm_seed(),
            "LTC": self._check_ltc_seed(),
            "Solana": self._check_solana_seed(),
            "Nano": self._check_nano_seed(),
            "Banano": self._check_banano_seed(),
            "XRP": self._check_xrp_secret(),
            "Stellar": self._check_stellar_secret(),
            "WAX (on-chain match)": self._check_wax_key(),
            "OpenCode AI key": self._check_opencode_key(),
        }

        rpc_checks = {
            "WAX (greymass)": self._check_http_json("wax", "POST", "https://wax.greymass.com/v1/chain/get_info", json={}),
            "Base": self._check_evm_rpc("base", os.getenv("BASE_RPC_URL", "https://mainnet.base.org")),
            "Polygon": self._check_evm_rpc("polygon", os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")),
            "BSC": self._check_evm_rpc("bsc", os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org/")),
            "Arbitrum": self._check_evm_rpc("arbitrum", "https://arb1.arbitrum.io/rpc"),
            "Optimism": self._check_evm_rpc("optimism", "https://mainnet.optimism.io"),
            "Avalanche": self._check_evm_rpc("avalanche", "https://api.avax.network/ext/bc/C/rpc"),
            "Solana": self._check_http_json("sol", "POST", "https://api.mainnet-beta.solana.com", json={"jsonrpc": "2.0", "id": 1, "method": "getHealth"}),
            "XRP (ripple)": self._check_http_json("xrp", "POST", "https://s1.ripple.com:51234/", json={"method": "server_info", "params": [{}]}),
            "Stellar (horizon)": self._check_http_json("xlm", "GET", "https://horizon.stellar.org"),
            "LTC (litecoinspace)": self._check_http_json("ltc", "GET", "https://litecoinspace.org/api/v1/fees/recommended"),
            "Alcor (swap)": self._check_http_json("alcor", "GET", "https://wax.alcor.exchange/api/v2/swap/pools?limit=1"),
        }

        balance_checks = {
            "WAX": self._check_wax_balance(),
            "Base (ETH)": self._check_evm_hot_balance("BASE (ETH)", os.getenv("BASE_RPC_URL", "https://mainnet.base.org")),
            "Polygon (MATIC)": self._check_evm_hot_balance("POLYGON (MATIC)", os.getenv("POLYGON_RPC_URL", "https://polygon-rpc.com")),
            "Solana (SOL)": self._check_solana_balance(),
            "LTC": self._check_ltc_balance(),
            "XRP": self._check_xrp_balance(),
            "Stellar (XLM)": self._check_stellar_balance(),
        }

        async def run_group(checks: dict):
            names = list(checks.keys())
            results = await asyncio.gather(*(_run_check(c) for c in checks.values()))
            return dict(zip(names, results))

        seeds_result, rpc_result, balance_result = await asyncio.gather(
            run_group(seed_checks), run_group(rpc_checks), run_group(balance_checks)
        )

        all_results = list(seeds_result.values()) + list(rpc_result.values()) + list(balance_result.values())
        fail_count = sum(1 for s, _ in all_results if s == FAIL)
        warn_count = sum(1 for s, _ in all_results if s == WARN)
        ok_count = sum(1 for s, _ in all_results if s == OK)

        if fail_count:
            overall_color = ERROR_COLOR
            overall = "🔴 CRITICAL ISSUES FOUND"
        elif warn_count:
            overall_color = WARNING_COLOR
            overall = "🟡 PASSING WITH WARNINGS"
        else:
            overall_color = SUCCESS_COLOR
            overall = "🟢 ALL SYSTEMS GO"

        def format_group(results: dict) -> str:
            lines = []
            for name, (status, detail) in results.items():
                lines.append(f"{ICONS[status]} **{name}** — {detail}")
            return "\n".join(lines)

        elapsed = time.time() - start

        embed = discord.Embed(
            title=f"🩺 Pre-Flight Health Check — {overall}",
            description=f"`{ok_count} passed, {warn_count} warnings, {fail_count} failed` — {elapsed:.1f}s",
            color=overall_color,
            timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="🔑 Seeds & Keys", value=format_group(seeds_result) or "—", inline=False)
        embed.add_field(name="🌐 RPCs", value=format_group(rpc_result) or "—", inline=False)
        embed.add_field(name="💰 Hot Wallet Balances", value=format_group(balance_result) or "—", inline=False)
        embed.set_footer(text=FOOTER_TEXT)

        await ctx.send(embed=embed)
        logger.info(f"Healthcheck run by {ctx.author.id}: {ok_count} ok, {warn_count} warn, {fail_count} fail ({elapsed:.1f}s)")


async def setup(bot):
    await bot.add_cog(HealthCheck(bot))
