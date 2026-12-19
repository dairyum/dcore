"""Text-only public blockchain tools for DCORE."""
import asyncio
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from io import BytesIO
import re

import aiohttp
import discord
from discord.ext import commands, tasks
from pymongo.errors import PyMongoError
from tools import wax_explorer as wax
from tools.provider_access import interactive_reads
from tools.wax_swap import get_swap_quote, SwapQuoteError, token_precision, wax_contract
from tools.nft_gallery import GALLERY_COLOR
from tools.ratelimit import owner_cooldown


def number(value):
    return format(value, ".8g") if isinstance(value, Decimal) else str(value)


class WAXExplorer(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.record_ram.start()

    def cog_unload(self):
        self.record_ram.cancel()

    async def cog_command_error(self, ctx, error):
        cause = getattr(error, "original", error)
        if isinstance(cause, (wax.ExplorerError, SwapQuoteError, aiohttp.ClientError, asyncio.TimeoutError,
                              PyMongoError, ArithmeticError, KeyError, IndexError, TypeError)):
            ctx.nft_sales_error_handled = True
            message = str(cause) if isinstance(cause, (wax.ExplorerError, SwapQuoteError)) else "Provider data is temporarily unavailable."
            await ctx.send(message, allowed_mentions=discord.AllowedMentions.none())

    async def panel(self, ctx, title, lines, source="WAX public chain / Hyperion / AtomicAssets", *, file=None):
        embed = discord.Embed(title=f"DCORE · {title}", description="\n".join(lines)[:3900], color=GALLERY_COLOR)
        embed.set_footer(text=f"{source} · {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
        kwargs = {"embed": embed, "allowed_mentions": discord.AllowedMentions.none()}
        if file:
            kwargs["file"] = file
            if file.filename.endswith(".png"):
                embed.set_image(url=f"attachment://{file.filename}")
        await ctx.send(**kwargs)

    @commands.command(name="wax")
    @owner_cooldown(2, 15, commands.BucketType.user)
    async def wax_account(self, ctx, account: str):
        """Public WAX account overview."""
        account = wax.account_name(account)
        async with aiohttp.ClientSession() as session:
            row = await wax.chain(session, "get_account", {"account_name": account})
            results = await asyncio.gather(
                wax.history(session, "state/get_tokens", account=account),
                wax.history(session, "history/get_actions", account=account, limit=5, sort="desc"),
                wax.read(session, wax.ATOMIC, "/assets/_count", params={"owner": account}),
                return_exceptions=True)
        tokens, activity, nfts = results
        lines = [wax.resource_lines(row), "**Tokens**"]
        lines.extend([f"{t.get('amount')} {t.get('symbol')} · {t.get('contract')}" for t in tokens.get("tokens", [])[:12]]
                     if isinstance(tokens, dict) else ["Unavailable"])
        lines.append("**NFT count** · " + str(nfts.get("data", "Unavailable") if isinstance(nfts, dict) and nfts.get("success") else "Unavailable"))
        lines.append("**Recent actions**")
        lines.extend([f"{a.get('@timestamp', '')} · {a.get('act', {}).get('account')}::{a.get('act', {}).get('name')}"
                      for a in activity.get("actions", [])[:5]] if isinstance(activity, dict) else ["Unavailable"])
        await self.panel(ctx, account, lines)

    @commands.command(name="resources")
    async def resources(self, ctx, account: str):
        async with aiohttp.ClientSession() as session:
            row = await wax.chain(session, "get_account", {"account_name": wax.account_name(account)})
        await self.panel(ctx, f"Resources · {account}", [wax.resource_lines(row)], "WAX RPC")

    async def ram_sample(self):
        async with aiohttp.ClientSession() as session:
            base, quote = await wax.ram_reserves(session)
        stamp = datetime.now(timezone.utc)
        day = stamp.date().isoformat()
        await asyncio.to_thread(self.bot.db["wax_ram_prices"].update_one, {"_id": day},
                                {"$set": {"price": float(quote / base * 1024), "observed": stamp}}, upsert=True)
        return base, quote

    @tasks.loop(hours=6)
    async def record_ram(self):
        try:
            await self.ram_sample()
        except (wax.ExplorerError, aiohttp.ClientError, asyncio.TimeoutError, PyMongoError, KeyError, IndexError, ArithmeticError):
            pass

    @record_ram.before_loop
    async def ram_ready(self):
        await self.bot.wait_until_ready()

    @commands.command(name="ram")
    async def ram(self, ctx, kib: int = 1):
        base, quote = await self.ram_sample()
        estimate, spot = wax.ram_estimate(base, quote, kib)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).date().isoformat()
        rows = await asyncio.to_thread(lambda: list(self.bot.db["wax_ram_prices"].find(
            {"_id": {"$gte": cutoff}}).sort("_id", 1).limit(31)))
        lines = [f"Current price · **{number(spot)} WAX/KiB**",
                 f"{kib} KiB estimated market cost · **{number(estimate)} WAX** before fees",
                 f"Observed history · {len(rows)} daily samples (starts when DCORE collects data)."]
        file = None
        if len(rows) >= 2:
            def plot():
                from matplotlib.figure import Figure
                fig = Figure(figsize=(7, 3), facecolor="#161719")
                ax = fig.subplots()
                ax.set_facecolor("#1e2022")
                ax.plot([datetime.fromisoformat(r["_id"]) for r in rows], [r["price"] for r in rows], color="#ff9c54", marker=".")
                ax.tick_params(colors="white")
                ax.set_ylabel("WAX / KiB", color="white")
                fig.autofmt_xdate()
                fig.tight_layout()
                stream = BytesIO()
                fig.savefig(stream, format="png", dpi=130)
                stream.seek(0)
                return discord.File(stream, filename="wax-ram.png")
            file = await asyncio.to_thread(plot)
        await self.panel(ctx, "RAM market", lines, "WAX eosio RAM market", file=file)

    @commands.command(name="tx")
    async def tx(self, ctx, txid: str):
        if not wax.TX.fullmatch(txid):
            raise wax.ExplorerError("Enter a 64-character WAX transaction ID.")
        async with aiohttp.ClientSession() as session:
            row, info = await asyncio.gather(wax.history(session, "history/get_transaction", id=txid.lower()),
                                             wax.chain(session, "get_info"))
        actions = row.get("actions", [])
        if not actions or str(row.get("trx_id", txid)).lower() != txid.lower():
            raise wax.ExplorerError("No indexed actions found for this transaction.")
        block = actions[0].get("block_num", row.get("block_num"))
        irreversible = isinstance(block, int) and block <= info["last_irreversible_block_num"]
        lines = [f"`{txid}`", f"Block · {block} · {'Irreversible' if irreversible else 'Indexed; finality not verified'}",
                 f"Provider execution result · {row.get('executed', 'Unknown')}",
                 f"Indexed actions · {len(actions)}"]
        for action in actions[:12]:
            act = action.get("act") or {}
            data = act.get("data") or {}
            lines.append(f"**{act.get('account')}::{act.get('name')}** · {str(data)[:180]}")
        await self.panel(ctx, "Transaction", lines)

    @commands.command(name="contract")
    async def contract(self, ctx, account: str):
        account = wax.account_name(account)
        async with aiohttp.ClientSession() as session:
            data = await wax.chain(session, "get_abi", {"account_name": account})
        abi = data.get("abi") or {}
        await self.panel(ctx, f"Contract · {account}", [
            f"ABI version · {abi.get('version', 'Unavailable')}",
            "**Actions** · " + ", ".join(a["name"] for a in abi.get("actions", []))[:1800],
            "**Tables** · " + ", ".join(t["name"] for t in abi.get("tables", []))[:1500]], "WAX RPC")

    @commands.command(name="holders")
    async def holders(self, ctx, contract: str, symbol: str):
        async with aiohttp.ClientSession() as session:
            rows, supply, provider = await wax.holder_rows(session, "token", contract, symbol.upper())
        total = Decimal(supply.split()[0])
        amount = sum((Decimal(r["amount"]) for r in rows), Decimal(0))
        lines = [f"Reported supply · {supply}", f"Observed top {len(rows)} · {number(amount)} ({number(amount / total * 100) if total else 'N/A'}%)"]
        lines.extend(f"**{i}.** {r['account']} · {r['amount']}" for i, r in enumerate(rows[:15], 1))
        await self.panel(ctx, f"{symbol.upper()} holders", lines, f"{provider} indexed holder sample")

    @commands.command(name="tokencheck")
    async def tokencheck(self, ctx, contract: str, symbol: str):
        async with aiohttp.ClientSession() as session:
            row = await wax.token_info(session, contract, symbol.upper())
        await self.panel(ctx, f"Token · {symbol.upper()}", [f"Contract · {contract}",
            f"Supply · {row.get('supply')}", f"Maximum · {row.get('max_supply')}", f"Issuer · {row.get('issuer')}",
            "These are observed contract fields, not a safety rating."], "WAX RPC")

    @commands.command(name="pools")
    async def pools(self, ctx, token: str = "NOVO"):
        token = token.lower()
        if "-" not in token:
            info = next((t for t in self.bot.tokens if t.get("blockchain") == "wax" and t.get("symbol", "").lower() == token), None)
            if not info:
                raise wax.ExplorerError("Supply a supported symbol or symbol-contract.")
            token = f"{token}-{wax_contract(info)}"
        if not re.fullmatch(r"[a-z]{1,7}-[a-z1-5.]{1,12}", token):
            raise wax.ExplorerError("Use SYMBOL or symbol-contract.")
        async with aiohttp.ClientSession() as session:
            rows = await wax.pool_rows(session, token)
        rows.sort(key=lambda r: float(r.get("tvl_usd") or 0), reverse=True)
        lines = [f"**{r.get('token_a_id')} / {r.get('token_b_id')}** · Pool {r.get('pool_id')}\n"
                 f"Reserves {r.get('reserve_a')} / {r.get('reserve_b')} · TVL USD {r.get('tvl_usd')}\n"
                 f"Volume 24h USD {r.get('volume_usd_24h')} · Fee {Decimal(r['fee_tier']) / 10000}%"
                 for r in rows[:10]]
        await self.panel(ctx, "Liquidity pools", lines or ["No matching pools returned."], "Alcor AMM pairs")

    @commands.command(name="slippage")
    @owner_cooldown(2, 20, commands.BucketType.user)
    async def slippage(self, ctx, source: str, target: str, *, amounts: str):
        from cogs.swap import WAX_ACCOUNT
        swap = self.bot.get_cog("Swap")
        if not swap:
            raise wax.ExplorerError("The quote service is unavailable.")
        a, b = swap._get_wax_token(source), swap._get_wax_token(target)
        if not a or not b or a == b:
            raise wax.ExplorerError("Choose two supported, different WAX tokens.")
        raw_amounts = amounts.split()
        if not 2 <= len(raw_amounts) <= 4 or any(not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,18})?", raw) for raw in raw_amounts):
            raise wax.ExplorerError("Enter 2–4 valid positive decimal amounts.")
        values = sorted(set(Decimal(raw) for raw in raw_amounts))
        if not 2 <= len(values) <= 4 or any(not v.is_finite() or not 0 < v <= 1_000_000 or
                v != v.quantize(Decimal(1).scaleb(-token_precision(a))) for v in values):
            raise wax.ExplorerError("Enter 2–4 different valid amounts, separated by spaces.")
        with interactive_reads():
            quotes = [await get_swap_quote(a, b, v, WAX_ACCOUNT) for v in values]
        reference = quotes[0].expected / values[0]
        lines = [f"Baseline · smallest requested quote · {number(reference)} {b['symbol']}/{a['symbol']}"]
        lines.extend(f"**{v} → {q.expected} {b['symbol']}** · Rate change {number((q.expected / v / reference - 1) * 100)}% · Minimum {q.minimum}"
                     for v, q in zip(values, quotes))
        await self.panel(ctx, "Swap price impact", lines, "Alcor live quotes; relative to smallest quote")

    @commands.command(name="permissions")
    async def permissions(self, ctx, account: str):
        async with aiohttp.ClientSession() as session:
            row = await wax.chain(session, "get_account", {"account_name": wax.account_name(account)})
        lines = []
        for record in row.get("permissions", [])[:10]:
            auth = record.get("required_auth", {})
            lines.append(f"**{record['perm_name']}** · Parent {record.get('parent') or 'root'} · Threshold {auth.get('threshold')}")
            for kind in ("keys", "accounts", "waits"):
                lines.extend(f"{kind} · {item}" for item in auth.get(kind, [])[:5])
        await self.panel(ctx, f"Authorities · {account}", lines, "WAX RPC")


async def setup(bot):
    await bot.add_cog(WAXExplorer(bot))
