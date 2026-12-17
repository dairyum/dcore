"""Eligibility roles for vault/on-chain NFT holders and WAX Alcor LP owners."""
import asyncio
from collections import OrderedDict, defaultdict, deque
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import logging
import time
from weakref import WeakValueDictionary

import aiohttp
import discord

from tools.nft_actions import NFTActionError
from tools.novopangea import OWNED_STATUSES, template_id
from tools.runtime_metrics import runtime_metrics
from tools.provider_access import FairWork, interactive_reads, provider_request

log = logging.getLogger(__name__)
ALCOR_API = "https://wax.alcor.exchange/api/v2/swap"
HOLDER_SWEEP_INTERVAL_SECONDS = 60 * 60
HOLDER_SWEEP_BATCH_SIZE = 25


def number(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise NFTActionError("Alcor returned an invalid position amount.") from None
    if not result.is_finite() or result < 0:
        raise NFTActionError("Alcor returned an invalid position amount.")
    return result


def lp_capital(positions, account, pool_id, in_range_only=False, need_value=True):
    """Sum current principal only, excluding pending fees and closed positions."""
    total, positive, seen = Decimal(0), False, set()
    for row in positions:
        if not isinstance(row, dict) or str(row.get("pool")) != str(pool_id) or not row.get("owner"):
            raise NFTActionError("Alcor returned an incomplete position list.")
        if row["owner"] != account:
            continue
        identifier = row.get("id")
        if identifier is None or str(identifier) in seen or not isinstance(row.get("closed"), bool):
            raise NFTActionError("Alcor returned incomplete or repeated position data.")
        seen.add(str(identifier))
        if row["closed"]:
            continue
        if number(row.get("liquidity")) == 0:
            continue
        if in_range_only:
            if not isinstance(row.get("inRange"), bool):
                raise NFTActionError("Alcor did not report whether the position is in range.")
            if not row["inRange"]:
                continue
        positive = True
        if need_value:
            value, fees = number(row.get("totalValue")), number(row.get("totalFeesUSD"))
            if fees > value:
                raise NFTActionError("Alcor returned inconsistent position valuation.")
            total += value - fees
    return positive, total


def manageable(guild, role):
    return bool(guild.me and guild.me.guild_permissions.manage_roles and role
                and not role.is_default() and not role.managed and not role.permissions.administrator
                and role < guild.me.top_role)


def validate_role(ctx, role):
    if not manageable(ctx.guild, role):
        raise NFTActionError("Choose an unmanaged role without Administrator, below the bot's highest role. The bot needs Manage Roles.")
    if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
        raise NFTActionError("Choose a role below your highest role.")


def signature(rules):
    return sorted((row["kind"], str(row["_id"]), str(row.get("revision", row.get("configured_at", ""))),
                   str(row["role_id"]), row.get("source", "vault"), row.get("collection", ""),
                   str(row.get("template_id") or ""), str(row.get("min_count", 1)),
                   str(row.get("pool_id", "")), str(row.get("min_usd", 0)),
                   bool(row.get("in_range_only"))) for row in rules)


MEMBER_REASONS = {
    "nft_requirement_met": "NFT requirement met",
    "insufficient_nfts": "Not enough matching NFTs",
    "wallet_not_verified": "Link and verify a WAX wallet with /nft passport link",
    "liquidity_requirement_met": "Liquidity requirement met",
    "no_open_liquidity": "No open liquidity position",
    "out_of_range": "Liquidity position is outside the allowed range",
    "insufficient_capital": "Insufficient liquidity principal",
    "api_unavailable": "Verification pending. The provider did not respond.",
    "configuration_changed": "The rule changed during verification. Waiting for another check.",
    "wallet_changed": "Your verified wallet changed during verification. Waiting for another check.",
    "role_permissions": "DCORE needs permission to manage the role",
    "discord_rejected": "Discord rejected the role update",
}


class HolderRoles:
    def __init__(self, bot, nft_api):
        self.bot, self.db, self.nft_api = bot, bot.db, nft_api
        self.position_cache = {}
        self.queue = deque()
        self.check_times = {}
        self.queue_guard = asyncio.Lock()
        self.active_guilds = set()
        self.next_sweep = 0
        self.user_locks = WeakValueDictionary()
        self.work = FairWork(3, name="holder.member_checks")
        self.api_lock = asyncio.Lock()
        self.session = None
        self.evaluation = ContextVar("holder_evaluation", default=None)
        self.verification_wallet = ContextVar("holder_verification_wallet", default=None)
        self.in_sweep = ContextVar("holder_in_sweep", default=False)
        self.nft_pages = OrderedDict()

    async def close(self):
        if self.session:
            await self.session.close()

    async def alcor(self, path):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        try:
            async with provider_request(self.session, "get", ALCOR_API + path) as response:
                if response.status != 200:
                    raise NFTActionError("Alcor is unavailable. Existing roles will be kept until verification succeeds.")
                return await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            raise NFTActionError("Alcor is unavailable. Existing roles will be kept until verification succeeds.") from exc

    async def pool(self, pool_id):
        row = await self.alcor(f"/pools/{pool_id}")
        if not isinstance(row, dict) or str(row.get("id")) != str(pool_id):
            raise NFTActionError("That WAX Alcor pool was not found.")
        tokens = [row.get("tokenA"), row.get("tokenB")]
        if any(not isinstance(token, dict) or not token.get("symbol") or not token.get("contract") for token in tokens):
            raise NFTActionError("Alcor returned incomplete pool metadata.")
        return row

    async def positions(self, pool_id):
        async with self.api_lock:
            cached = self.position_cache.get(str(pool_id))
            if cached and cached[0] > time.monotonic():
                return cached[1]
            rows = await self.alcor(f"/pools/{pool_id}/positions")
            if not isinstance(rows, list):
                raise NFTActionError("Alcor returned an incomplete position list.")
            # Validate the response belongs to the requested pool before caching.
            for row in rows:
                if not isinstance(row, dict) or str(row.get("pool")) != str(pool_id) or not row.get("owner"):
                    raise NFTActionError("Alcor returned an incomplete position list.")
            self.position_cache[str(pool_id)] = (time.monotonic() + 120, rows)
            return rows

    async def rules(self, guild_id=None):
        query = {"guild_id": str(guild_id)} if guild_id is not None else {}
        nft = await asyncio.to_thread(lambda: list(self.db["nft_guild_roles"].find(query)))
        lp = await asyncio.to_thread(lambda: list(self.db["alcor_guild_roles"].find(query)))
        return [{**row, "kind": "nft"} for row in nft] + [{**row, "kind": "lp"} for row in lp]

    async def nft_eligible(self, rule, user_id, account):
        source, required = rule.get("source", "vault"), int(rule.get("min_count", 1))
        target = str(rule.get("template_id") or "")
        owned = set()
        if source in ("vault", "both"):
            rows = await asyncio.to_thread(lambda: list(self.db["user_nfts"].find(
                {"user_id": user_id, "collection": rule["collection"], "status": {"$in": OWNED_STATUSES}},
                {"asset_id": 1, "template_id": 1, "template": 1, "data.template": 1})))
            owned.update(str(row["asset_id"]) for row in rows if row.get("asset_id")
                         and (not target or template_id(row) == target))
        if len(owned) >= required:
            return self.decision(True, "nft_requirement_met", count=len(owned), required=required)
        if source == "vault" or not account:
            return self.decision(False, "wallet_not_verified" if source != "vault" and not account else "insufficient_nfts",
                                 count=len(owned), required=required)
        params = {"owner": account, "collection_name": rule["collection"], "limit": 100,
                  "order": "asc", "sort": "asset_id"}
        if target:
            params["template_id"] = target
        for page in range(1, 101):
            rows = await self.ownership_page({**params, "page": page})
            if not isinstance(rows, list):
                raise NFTActionError("WAX returned incomplete ownership data.")
            for row in rows:
                if not isinstance(row, dict) or not row.get("asset_id") or row.get("owner") != account:
                    raise NFTActionError("WAX returned incomplete ownership data.")
                collection = row.get("collection") or {}
                if collection.get("collection_name") != rule["collection"]:
                    raise NFTActionError("WAX returned a different collection.")
                if not target or template_id(row) == target:
                    owned.add(str(row["asset_id"]))
            if len(owned) >= required:
                return self.decision(True, "nft_requirement_met", count=len(owned), required=required)
            if len(rows) < 100:
                return self.decision(False, "insufficient_nfts", count=len(owned), required=required)
        raise NFTActionError("The complete account could not be checked. Existing roles are kept.")

    async def ownership_page(self, params):
        if not self.in_sweep.get():
            return await self.nft_api.api("/assets", params)
        key = tuple(sorted(params.items()))
        cached = self.nft_pages.get(key)
        if cached and cached[0] > time.monotonic():
            self.nft_pages.move_to_end(key)
            return cached[1]
        rows = await self.nft_api.api("/assets", params)
        if isinstance(rows, list):
            self.nft_pages[key] = (time.monotonic() + 120, rows)
            self.nft_pages.move_to_end(key)
            if len(self.nft_pages) > 256:
                self.nft_pages.popitem(last=False)
        return rows

    def decision(self, eligible, reason, **details):
        self.evaluation.set({"eligible": eligible, "reason": reason, **details})
        return eligible

    async def eligible(self, rule, user_id, account):
        if rule["kind"] == "nft":
            return await self.nft_eligible(rule, user_id, account)
        if not account:
            return self.decision(False, "wallet_not_verified")
        minimum = number(rule.get("min_usd", 0))
        positions = await self.positions(rule["pool_id"])
        positive, capital = lp_capital(positions, account,
                                      rule["pool_id"], rule.get("in_range_only", False), minimum > 0)
        reason = "liquidity_requirement_met"
        if not positive:
            reason = "no_open_liquidity"
            if rule.get("in_range_only") and lp_capital(positions, account, rule["pool_id"], False, False)[0]:
                reason = "out_of_range"
        elif capital < minimum:
            reason = "insufficient_capital"
        return self.decision(positive and (minimum == 0 or capital >= minimum), reason,
                             principal_usd=str(capital) if minimum else None, minimum_usd=str(minimum))

    async def record_verification(self, server_id, user_id, role_id, state, reason, policies=()):
        now = datetime.now(timezone.utc).isoformat()
        key = f"{server_id}:{user_id}:{role_id}"
        row = {"guild_id": str(server_id), "user_id": str(user_id), "role_id": str(role_id),
               "state": state, "reason": reason, "policies": list(policies), "checked_at": now,
               "wax_account": self.verification_wallet.get()
               if any(item["kind"] == "lp" or item.get("source") in ("wallet", "both") for item in policies) else None}
        guild = self.bot.get_guild(int(server_id))
        member = guild.get_member(int(user_id)) if guild else None
        row["member_name"] = str(getattr(member, "display_name", user_id))[:100]
        def save():
            collection = self.db["holder_verifications"]
            previous = collection.find_one({"_id": key})
            collection.update_one({"_id": key}, {"$set": row}, upsert=True)
            if not previous or (previous.get("state"), previous.get("reason")) != (state, reason) or state in ("granted", "removed"):
                self.db["holder_verification_events"].insert_one({key: value for key, value in row.items() if key != "wax_account"})
        try:
            await asyncio.to_thread(save)
        except Exception:
            log.exception("Could not save holder verification status for %s", key)

    async def member_status(self, guild, user_id, role_id=None):
        rules = await self.rules(guild.id)
        grouped = defaultdict(list)
        for rule in rules:
            key = str(rule["role_id"])
            if role_id is None or key == str(role_id):
                grouped[key].append(rule)
        embed = discord.Embed(title="My holder and liquidity roles", colour=0x263C50)
        if not grouped:
            embed.description = "No matching holder or liquidity rules are configured in this server."
            return embed
        keys = [f"{guild.id}:{user_id}:{key}" for key in list(grouped)[:8]]
        records = await asyncio.to_thread(lambda: {row["role_id"]: row for row in
            self.db["holder_verifications"].find({"_id": {"$in": keys}})})
        for key, policies in list(grouped.items())[:8]:
            row = records.get(key)
            role = guild.get_role(int(key))
            name = role.name if role else f"Role {key}"
            rules_text = []
            for rule in policies:
                if rule["kind"] == "lp":
                    line = f"Alcor pool {rule['pool_id']} · minimum ${rule.get('min_usd', 0)}"
                    if rule.get("in_range_only"):
                        line += " · in-range position"
                else:
                    line = f"`{rule['collection']}` · {rule.get('min_count', 1)} NFT(s) · {rule.get('source', 'vault')}"
                    if rule.get("template_id"):
                        line += f" · template {rule['template_id']}"
                rules_text.append(line)
            details = []
            if row:
                checked = datetime.fromisoformat(row["checked_at"])
                details.extend([f"Last attempt <t:{int(checked.timestamp())}:R>",
                                f"Wallet used: `{row['wax_account']}`" if row.get("wax_account") else "No external wallet recorded.",
                                MEMBER_REASONS.get(row["reason"], row["reason"].replace("_", " ").capitalize())])
                for policy in row.get("policies", ()):
                    reason = MEMBER_REASONS.get(policy.get("reason"), "")
                    qty = f" ({policy['count']}/{policy['required']})" if "count" in policy else ""
                    if policy.get("principal_usd") is not None:
                        qty = f" (${policy['principal_usd']} / ${policy['minimum_usd']})"
                    if reason:
                        label = policy.get("collection") or f"Pool {policy.get('pool_id')}"
                        details.append(f"{label} · {reason}{qty}")
            else:
                details.append("Pending first verification. Use /nft role check or /lp_role check to refresh.")
            embed.add_field(name=name[:100], value="\n".join(details + rules_text)[:585], inline=False)
        if len(grouped) > 8:
            embed.set_footer(text="Showing 8 roles. Select a specific role in the command to inspect it.")
        return embed

    async def sync_user(self, user_id, guild_id=None):
        user_id = str(user_id)
        # Different commands can request reconciliation for the same member.
        key = user_id
        lock = self.user_locks.setdefault(key, asyncio.Lock())
        async with self.work.slot(), lock:
            wallet = self.verification_wallet.set(None)
            try:
                return await self._sync_user(user_id, guild_id)
            finally:
                self.verification_wallet.reset(wallet)

    async def interactive_check(self, user_id, guild_id):
        with interactive_reads():
            return await self.sync_user(user_id, guild_id)

    async def _sync_user(self, user_id, guild_id):
        rules = await self.rules(guild_id)
        profile = await asyncio.to_thread(self.db["novo_passports"].find_one, {"_id": user_id},
                                         {"wax_account": 1, "verified": 1}) or {}
        account = profile.get("wax_account") if profile.get("verified") else None
        self.verification_wallet.set(account)
        groups = defaultdict(list)
        for rule in rules:
            groups[(str(rule["guild_id"]), str(rule["role_id"]))].append(rule)
        results = []
        for (server_id, role_id), policies in groups.items():
            guild = self.bot.get_guild(int(server_id))
            if not guild:
                continue
            member = guild.get_member(int(user_id))
            if not member:
                if getattr(guild, "chunked", False):
                    continue
                try:
                    member = await guild.fetch_member(int(user_id))
                except discord.NotFound:
                    continue
                except discord.HTTPException:
                    results.append(f"Role {role_id}: member could not be checked.")
                    continue
            if member.bot:
                continue
            role = guild.get_role(int(role_id))
            if not manageable(guild, role):
                results.append(f"Role {role_id}: check role hierarchy and Manage Roles permissions.")
                await self.record_verification(server_id, user_id, role_id, "blocked", "role_permissions")
                continue
            outcomes, explanations = [], []
            for rule in policies:
                self.evaluation.set(None)
                try:
                    outcomes.append(await self.eligible(rule, user_id, account))
                    details = self.evaluation.get() or {"eligible": outcomes[-1], "reason": "requirement_met" if outcomes[-1] else "requirement_not_met"}
                except NFTActionError as exc:
                    outcomes.append(None)
                    details = {"eligible": None, "reason": "api_unavailable"}
                    log.warning("Eligibility unknown for %s / %s: %s", user_id, rule["_id"], exc)
                explanations.append({"kind": rule["kind"], "collection": rule.get("collection"),
                                     "pool_id": rule.get("pool_id"), "source": rule.get("source"), **details})
            should_have = True if True in outcomes else (None if None in outcomes else False)
            if should_have is None:
                results.append(f"{role.name}: verification unavailable; role kept.")
                await self.record_verification(server_id, user_id, role_id, "unknown", "api_unavailable", explanations)
                continue
            current = [row for row in await self.rules(server_id) if str(row["role_id"]) == role_id]
            if signature(current) != signature(policies):
                results.append(f"{role.name}: configuration changed; another check is needed.")
                await self.record_verification(server_id, user_id, role_id, "deferred", "configuration_changed", explanations)
                continue
            fresh_profile = await asyncio.to_thread(self.db["novo_passports"].find_one, {"_id": user_id},
                                                    {"wax_account": 1, "verified": 1}) or {}
            if (fresh_profile.get("wax_account"), fresh_profile.get("verified")) != (
                    profile.get("wax_account"), profile.get("verified")):
                results.append(f"{role.name}: verified WAX account changed; another check is needed.")
                await self.record_verification(server_id, user_id, role_id, "deferred", "wallet_changed", explanations)
                continue
            role = guild.get_role(int(role_id))
            if not manageable(guild, role):
                results.append(f"Role {role_id}: permissions changed; another check is needed.")
                await self.record_verification(server_id, user_id, role_id, "blocked", "role_permissions", explanations)
                continue
            try:
                state = "eligible" if should_have else "ineligible"
                if should_have and role not in member.roles:
                    await member.add_roles(role, reason="DCORE verified holder / liquidity eligibility")
                    state = "granted"
                elif not should_have and role in member.roles:
                    await member.remove_roles(role, reason="DCORE holder / liquidity requirements no longer met")
                    state = "removed"
                if should_have:
                    await asyncio.to_thread(self.db["holder_role_members"].update_one,
                        {"_id": f"{server_id}:{user_id}:{role_id}"},
                        {"$set": {"guild_id": server_id, "user_id": user_id, "role_id": role_id}}, upsert=True)
                else:
                    await asyncio.to_thread(self.db["holder_role_members"].delete_one,
                        {"_id": f"{server_id}:{user_id}:{role_id}"})
                results.append(f"{role.name}: {'eligible' if should_have else 'not eligible'}"
                               + (" · verify WAX with /nft passport link for external holdings." if not account else ""))
                reason = next((item["reason"] for item in explanations if item["eligible"] is should_have), "requirement_not_met")
                await self.record_verification(server_id, user_id, role_id, state, reason, explanations)
            except discord.HTTPException:
                results.append(f"{role.name}: Discord rejected the role update.")
                await self.record_verification(server_id, user_id, role_id, "blocked", "discord_rejected", explanations)
        return results

    async def candidates(self, guild_id=None):
        rules = await self.rules(guild_id)
        if not rules:
            return []
        profiles = await asyncio.to_thread(lambda: list(self.db["novo_passports"].find(
            {"verified": {"$exists": True}, "wax_account": {"$exists": True}}, {"_id": 1})))
        collections = list({row["collection"] for row in rules if row["kind"] == "nft"})
        vault_users = await asyncio.to_thread(self.db["user_nfts"].distinct, "user_id",
            {"collection": {"$in": collections}, "status": {"$in": OWNED_STATUSES}})
        tracked = await asyncio.to_thread(lambda: list(self.db["holder_role_members"].find({})))
        users = {str(row["_id"]) for row in profiles} | {str(user) for user in vault_users if user}
        grouped = defaultdict(set)
        current_holders = set()
        for rule in rules:
            guild = self.bot.get_guild(int(rule["guild_id"]))
            if not guild:
                continue
            grouped[guild.id].update(users)
            role = guild.get_role(int(rule["role_id"]))
            if role:
                holders = {str(member.id) for member in role.members}
                grouped[guild.id].update(holders)
                current_holders.update((guild.id, user_id) for user_id in holders)
        for row in tracked:
            if int(row["guild_id"]) in grouped:
                pair = (int(row["guild_id"]), str(row["user_id"]))
                grouped[pair[0]].add(pair[1])
                current_holders.add(pair)
        # Previously granted roles must be checked even after a wallet was
        # unlinked or its last NFT left. Check holders before new candidates.
        candidates = ((guild_id, user_id) for guild_id, members in grouped.items() for user_id in members
                      if user_id.isdigit())
        return sorted(candidates, key=lambda pair: (pair not in current_holders, pair))

    async def start_runs(self, pairs, source):
        totals = defaultdict(int)
        for guild_id, _ in pairs:
            totals[guild_id] += 1
        now = datetime.now(timezone.utc)
        for guild_id, total in totals.items():
            await asyncio.to_thread(self.db['holder_verification_runs'].update_one, {'_id': str(guild_id)},
                {'$set': {'status': 'queued', 'started_at': now.isoformat(), 'completed_at': None,
                          'next_at': (now + timedelta(seconds=HOLDER_SWEEP_INTERVAL_SECONDS)).isoformat(),
                          'total': total, 'processed': 0, 'errors': 0, 'source': source}}, upsert=True)

    async def request_guild_check(self, guild_id):
        async with self.queue_guard:
            return await self._request_guild_check(guild_id)

    async def _request_guild_check(self, guild_id):
        pending = sum(1 for server, _ in self.queue if server == guild_id) + int(guild_id in self.active_guilds)
        if pending:
            return pending
        pairs = await self.candidates(guild_id)
        async with self.api_lock:
            self.position_cache.clear()
        self.queue.extendleft(reversed(pairs))
        runtime_metrics.depth("holder.check", len(self.queue))
        await self.start_runs(pairs, 'dashboard')
        if not pairs:
            now = datetime.now(timezone.utc)
            await asyncio.to_thread(self.db['holder_verification_runs'].update_one, {'_id': str(guild_id)},
                {'$set': {'status': 'completed', 'started_at': now.isoformat(), 'completed_at': now.isoformat(),
                          'next_at': (now + timedelta(seconds=HOLDER_SWEEP_INTERVAL_SECONDS)).isoformat(),
                          'total': 0, 'processed': 0, 'errors': 0, 'source': 'dashboard'}}, upsert=True)
        return len(pairs)

    async def prepare_sweep(self):
        if not self.queue:
            if time.monotonic() < self.next_sweep:
                return
            pairs = await self.candidates()
            self.queue.extend(pairs)
            await self.start_runs(pairs, 'scheduled')
            now = time.monotonic()
            self.next_sweep = now + HOLDER_SWEEP_INTERVAL_SECONDS
            batches = (len(pairs) + HOLDER_SWEEP_BATCH_SIZE - 1) // HOLDER_SWEEP_BATCH_SIZE
            # Small servers finish in successive ticks. Large sweeps spread
            # Discord and WAX requests over most of the hourly window.
            spacing = max(30, 3000 / batches) if batches >= 4 else 0
            self.check_times.update((pair, (now, now + (index // HOLDER_SWEEP_BATCH_SIZE) * spacing))
                                    for index, pair in enumerate(pairs))
            self.nft_pages.clear()
            runtime_metrics.depth("holder.check", len(self.queue))
            async with self.api_lock:
                self.position_cache.clear()
            log.info('Starting hourly holder / liquidity verification: %s member checks queued', len(self.queue))

    async def sweep(self):
        # Manual requests and scheduled passes share one queue without duplicate runs.
        async with self.queue_guard:
            await self.prepare_sweep()
        progress = defaultdict(lambda: [0, 0])
        for _ in range(min(HOLDER_SWEEP_BATCH_SIZE, len(self.queue))):
            async with self.queue_guard:
                if not self.queue:
                    break
                now = time.monotonic()
                queued, due = self.check_times.get(self.queue[0], (now, now))
                if now < due:
                    break
                guild_id, user_id = self.queue.popleft()
                scheduled = self.check_times.pop((guild_id, user_id), None) is not None
                self.active_guilds.add(guild_id)
                runtime_metrics.depth("holder.check", len(self.queue))
            scope = self.in_sweep.set(scheduled)
            runtime_metrics.observe("holder.queue_wait", now - queued)
            failed = False
            try:
                results = await self.sync_user(user_id, guild_id)
                failed = any("verification unavailable" in detail for detail in (results or ()))
            except Exception:
                failed = True
                log.exception('Could not reconcile holder roles for %s', user_id)
            finally:
                self.in_sweep.reset(scope)
                runtime_metrics.observe("holder.check", time.monotonic() - now, failed)
            progress[guild_id][1] += int(failed)
            progress[guild_id][0] += 1
        async with self.queue_guard:
            remaining = {guild_id for guild_id, _ in self.queue}
            try:
                for guild_id, (processed, errors) in progress.items():
                    fields = {'status': 'running' if guild_id in remaining else 'completed'}
                    if guild_id not in remaining:
                        fields['completed_at'] = datetime.now(timezone.utc).isoformat()
                    await asyncio.to_thread(self.db['holder_verification_runs'].update_one, {'_id': str(guild_id)},
                        {'$set': fields, '$inc': {'processed': processed, 'errors': errors}})
            finally:
                self.active_guilds.difference_update(progress)
