"""NovoPangea launch reminders, consent-based passports and template albums."""
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from urllib.parse import urlsplit

import aiohttp
import discord

from tools.alert_digest import enqueue_digest
from tools.nft_actions import NFTActionError, transaction
from tools.provider_access import ProviderUnavailable
from tools.quiet_hours import quiet_delivery
from tools.wax_reads import AtomicMirrors

COLLECTION = "novopangeaio"
COLLECTION_URL = "https://wax.atomichub.io/explorer/collection/wax-mainnet/novopangeaio"
OWNED_STATUSES = ["deposited", "claimed", "market_locked", "airdrop_locked", "bundle_locked",
                  "multi_raffle_locked", "shop_locked", "auction_locked"]
log = logging.getLogger(__name__)


def now_utc():
    return datetime.now(timezone.utc)


def launch_time(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise NFTActionError("Use an ISO date with timezone, for example 2026-12-01T18:00:00-05:00.") from None
    if parsed.tzinfo is None:
        raise NFTActionError("Include the UTC offset in the launch date, for example -05:00.")
    result = parsed.astimezone(timezone.utc)
    if not now_utc() + timedelta(minutes=2) <= result <= now_utc() + timedelta(days=365):
        raise NFTActionError("Choose a launch between 2 minutes and 365 days from now.")
    return result


def template_ids(raw):
    ids = list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    if not 1 <= len(ids) <= 20 or any(not re.fullmatch(r"[0-9]{1,20}", item) for item in ids):
        raise NFTActionError("Enter 1–20 template IDs separated by commas.")
    return ids


def template_id(asset):
    nested = asset.get("template") or {}
    raw = asset.get("data") if isinstance(asset.get("data"), dict) else {}
    return str(asset.get("template_id") or nested.get("template_id")
               or (raw.get("template") or {}).get("template_id") or "")


def template_name(template):
    data = template.get("immutable_data") or {}
    return str(data.get("name") or f"Template {template.get('template_id', '')}")[:80]


def safe_https(value):
    try:
        url = urlsplit(value)
        return (len(value) <= 400 and url.scheme == "https" and bool(url.hostname)
                and not url.username and not url.password and not any(c.isspace() for c in value))
    except ValueError:
        return False


def launch_embed(row):
    starts = datetime.fromisoformat(row["starts"]).timestamp()
    embed = discord.Embed(title=row["name"], color=discord.Color.blurple(),
        description=f"Starts <t:{int(starts)}:F> · <t:{int(starts)}:R>\n"
                    f"Announced price: **{row['price']}**\n"
                    f"Requirements: {row['requirements']}\n[Project link]({row['url']})")
    for template in row.get("templates", [])[:20]:
        embed.add_field(name=template["name"], value=f"Template `{template['id']}` · {COLLECTION}", inline=False)
    if row.get("required_role"):
        embed.add_field(name="Check-in role", value=f"<@&{row['required_role']}>", inline=False)
    embed.set_footer(text=f"DCORE · NOVODIGITAL · Launch {row['_id']}")
    return embed


class LaunchReminderButton(discord.ui.DynamicItem[discord.ui.Button],
                           template=r"novo:launch:(?P<id>[a-f0-9]{32})"):
    def __init__(self, launch_id):
        self.launch_id = launch_id
        super().__init__(discord.ui.Button(label="Remind me / Unsubscribe", style=discord.ButtonStyle.primary,
                                          custom_id=f"novo:launch:{launch_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["id"])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog("NFTWallet")
        await cog.novopangea.toggle_launch(interaction, self.launch_id)


def launch_view(launch_id):
    view = discord.ui.View(timeout=None)
    view.add_item(LaunchReminderButton(launch_id))
    return view


class MissingFollowButton(discord.ui.Button):
    def __init__(self, service, user_id, set_id):
        super().__init__(label="Follow missing pieces", style=discord.ButtonStyle.primary)
        self.service, self.user_id, self.set_id = service, user_id, set_id

    async def callback(self, interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("Open your own album first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.service.follow_album(self.user_id, self.set_id)
        await interaction.followup.send("Following missing pieces. New active listings will be checked periodically.", ephemeral=True)


class NovoPangea:
    def __init__(self, bot, api_hosts, vault):
        self.bot, self.db, self.api_hosts, self.vault = bot, bot.db, api_hosts, vault
        self.session = None
        self.mirrors = AtomicMirrors()
        self.api_slots = asyncio.Semaphore(2)

    async def close(self):
        if self.session:
            await self.session.close()

    async def api(self, path, params=None, market=False):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
        async with self.api_slots:
            roots = [host.split("/atomicassets/")[0] + "/atomicmarket/v2" if market else host
                     for host in self.api_hosts]
            try:
                result = await self.mirrors.read(self.session, roots, path, params)
            except ProviderUnavailable:
                result = None
            if result is not None:
                return result["data"]
        raise NFTActionError("WAX NFT data is temporarily unavailable. Try again later.")

    async def templates(self, ids):
        result = []
        for identifier in ids:
            data = await self.api(f"/templates/{COLLECTION}/{identifier}")
            if str(data.get("template_id")) != identifier:
                raise NFTActionError(f"Template {identifier} was not found in {COLLECTION}.")
            result.append({"id": identifier, "name": template_name(data)})
        return result

    async def start_link(self, user_id, account):
        if not re.fullmatch(r"[a-z1-5.]{1,12}", account) or account == self.vault:
            raise NFTActionError("Enter your own external WAX account name.")
        profile = await asyncio.to_thread(self.db["novo_passports"].find_one, {"_id": user_id})
        if profile and profile.get("wax_account"):
            raise NFTActionError("Unlink the current account before verifying another one.")
        # Check the deployment supports the atomic verification step before
        # asking the user to transfer an NFT into the vault.
        await transaction(self.db, lambda session: self.db["novo_passports"].find_one(
            {"_id": user_id}, {"_id": 1}, session=session))
        nonce = "novopass:" + uuid4().hex
        issued = now_utc()
        await asyncio.to_thread(self.db["novo_passport_challenges"].update_one, {"_id": user_id},
            {"$set": {"account": account, "memo": nonce, "issued": issued.isoformat(),
                      "expires": (issued + timedelta(minutes=30)).isoformat(), "used": False}}, upsert=True)
        return nonce

    async def confirm_link(self, user_id):
        challenges = self.db["novo_passport_challenges"]
        proof = await asyncio.to_thread(challenges.find_one, {"_id": user_id, "used": False,
                                      "expires": {"$gt": now_utc().isoformat()}})
        if not proof:
            raise NFTActionError("No active verification. Start /nft passport link first.")
        transfers = await self.api("/transfers", {"recipient": self.vault, "sender": proof["account"],
                                                   "memo": proof["memo"], "limit": 100, "order": "desc"})
        issued_ms = datetime.fromisoformat(proof["issued"]).timestamp() * 1000
        match = next((row for row in transfers if
                      (row.get("sender_name") or row.get("sender")) == proof["account"]
                      and (row.get("recipient_name") or row.get("recipient")) == self.vault
                      and row.get("memo") == proof["memo"]
                      and float(row.get("created_at_time") or 0) >= issued_ms), None)
        if not match or not match.get("assets"):
            raise NFTActionError("No matching NFT transfer has been indexed yet. Check the source account and memo.")
        # The normal deposit scanner first records these NFTs as pending_claim.
        assets = match["assets"]
        if len(assets) > 20:
            raise NFTActionError("Use a transfer of at most 20 NFTs for verification.")
        for asset in assets:
            current = await self.api(f"/assets/{asset['asset_id']}")
            if current.get("owner") != self.vault:
                raise NFTActionError("The verification NFT is no longer in the DCORE vault.")
        def link(session):
            current_proof = challenges.find_one({"_id": user_id, "memo": proof["memo"], "used": False,
                                                 "expires": {"$gt": now_utc().isoformat()}}, session=session)
            if not current_proof:
                raise NFTActionError("This verification expired or was already used.")
            profiles, links = self.db["novo_passports"], self.db["novo_wax_accounts"]
            existing = links.find_one({"_id": proof["account"]}, session=session)
            if existing and existing["user_id"] != user_id:
                raise NFTActionError("This WAX account is already linked to another passport.")
            existing_profile = profiles.find_one({"_id": user_id}, session=session)
            if existing_profile and existing_profile.get("wax_account") not in (None, proof["account"]):
                raise NFTActionError("Unlink your previous WAX account first.")
            for asset in assets:
                nft = self.db["user_nfts"].find_one({"asset_id": str(asset["asset_id"])}, session=session)
                if not nft or nft.get("status") != "pending_claim" or nft.get("user_id"):
                    raise NFTActionError("Wait for the deposit scanner to record the NFT as pending, then confirm again. A claimed or blocked NFT needs support review.")
                self.db["user_nfts"].update_one({"_id": nft["_id"]}, {
                    "$set": {"user_id": user_id, "status": "deposited", "owner": self.vault},
                    "$push": {"nft_history": {"kind": "deposit", "from": proof["account"], "to": user_id,
                                              "at": now_utc().isoformat()}},
                }, session=session)
            links.update_one({"_id": proof["account"]}, {"$set": {"user_id": user_id}}, upsert=True, session=session)
            profiles.update_one({"_id": user_id}, {"$set": {"wax_account": proof["account"], "verified": now_utc().isoformat()},
                "$setOnInsert": {"public": False, "show_collection": False, "show_events": False,
                                 "show_achievements": False}}, upsert=True, session=session)
            challenges.update_one({"_id": user_id, "memo": proof["memo"]}, {"$set": {"used": True}}, session=session)
        await transaction(self.db, link)
        cog = self.bot.get_cog("NFTWallet")
        await cog._sync_user_nft_roles(user_id)
        return proof["account"]

    async def unlink(self, user_id):
        def remove(session):
            profile = self.db["novo_passports"].find_one({"_id": user_id}, session=session)
            if profile and profile.get("wax_account"):
                self.db["novo_wax_accounts"].delete_one(
                    {"_id": profile["wax_account"], "user_id": user_id}, session=session)
            self.db["novo_passports"].update_one({"_id": user_id},
                {"$set": {"public": False}, "$unset": {"wax_account": "", "verified": ""}}, session=session)
            self.db["novo_passport_challenges"].delete_one({"_id": user_id}, session=session)
        await transaction(self.db, remove)

    async def holdings(self, user_id):
        profile = await asyncio.to_thread(self.db["novo_passports"].find_one, {"_id": user_id}) or {}
        internal = await asyncio.to_thread(lambda: list(self.db["user_nfts"].find(
            {"user_id": user_id, "collection": COLLECTION, "status": {"$in": OWNED_STATUSES}},
            {"asset_id": 1, "template_id": 1, "template": 1, "data.template": 1})))
        owned = {str(row["asset_id"]): template_id(row) for row in internal}
        if profile.get("wax_account"):
            for page in range(1, 101):
                rows = await self.api("/assets", {"owner": profile["wax_account"], "collection_name": COLLECTION,
                                                  "page": page, "limit": 100, "order": "asc", "sort": "asset_id"})
                for row in rows:
                    if row.get("owner") == profile["wax_account"]:
                        owned[str(row["asset_id"])] = template_id(row)
                if len(rows) < 100:
                    break
            else:
                raise NFTActionError("This account is too large to scan completely right now.")
        return profile, owned

    async def album(self, user_id, set_id):
        row = await asyncio.to_thread(self.db["novo_album_sets"].find_one, {"_id": set_id})
        if not row:
            raise NFTActionError("Album not found. Use /nft album sets.")
        _, owned = await self.holdings(user_id)
        held = set(owned.values())
        missing = [template for template in row["templates"] if template["id"] not in held]
        return row, missing, len(owned)

    async def follow_album(self, user_id, set_id):
        if not await asyncio.to_thread(self.db["novo_album_sets"].find_one, {"_id": set_id}, {"_id": 1}):
            raise NFTActionError("Album not found.")
        await asyncio.to_thread(self.db["novo_album_follows"].update_one, {"_id": f"{user_id}:{set_id}"},
            {"$setOnInsert": {"user_id": user_id, "set_id": set_id, "since": now_utc().timestamp() * 1000,
                             "seen": [], "next_check": 0, "generation": uuid4().hex}}, upsert=True)

    async def toggle_launch(self, interaction, launch_id):
        user_id = str(interaction.user.id)
        launches = self.db["novo_launches"]
        launch = await asyncio.to_thread(launches.find_one, {"_id": launch_id, "cancelled": False})
        if not launch or datetime.fromisoformat(launch["starts"]) <= now_utc():
            await interaction.followup.send("This launch is no longer open for reminders.", ephemeral=True)
            return
        key = f"{launch_id}:{user_id}"
        # One persistent subscription per member and launch.
        await asyncio.to_thread(self.db["novo_launch_reminders"].update_one, {"_id": key}, [{"$set": {
            "launch_id": launch_id, "user_id": user_id,
            "active": {"$not": [{"$ifNull": ["$active", False]}]},
            "generation": uuid4().hex,
            "status": "scheduled", "minutes": launch["advance"], "due": max(now_utc().timestamp(),
                datetime.fromisoformat(launch["starts"]).timestamp() - launch["advance"] * 60),
        }}], upsert=True)
        sub = await asyncio.to_thread(self.db["novo_launch_reminders"].find_one, {"_id": key})
        await interaction.followup.send("Reminder enabled. DCORE will DM you before the launch." if sub["active"]
                                        else "Reminder disabled.", ephemeral=True)

    async def launch_reminders(self):
        now = now_utc().timestamp()
        col = self.db["novo_launch_reminders"]
        rows = await asyncio.to_thread(lambda: list(col.find({
            "active": True, "status": {"$in": ["scheduled", "processing"]}, "due": {"$lte": now},
            "$or": [{"lease_until": {"$exists": False}}, {"lease_until": {"$lte": now}}],
        }).sort("due", 1).limit(30)))
        for sub in rows:
            lease = uuid4().hex
            claimed = await asyncio.to_thread(col.update_one, {
                "_id": sub["_id"], "active": True, "generation": sub.get("generation"),
                "status": {"$in": ["scheduled", "processing"]},
                "$or": [{"lease_until": {"$exists": False}}, {"lease_until": {"$lte": now}}],
            }, {"$set": {"status": "processing", "lease": lease, "lease_until": now + 300}})
            if not claimed.modified_count:
                continue
            launch = await asyncio.to_thread(self.db["novo_launches"].find_one,
                                             {"_id": sub["launch_id"], "cancelled": False})
            selector = {"_id": sub["_id"], "lease": lease, "generation": sub.get("generation")}
            if not launch or datetime.fromisoformat(launch["starts"]) <= now_utc():
                await asyncio.to_thread(col.update_one, selector, {"$set": {"status": "expired"}})
                continue
            try:
                if not await asyncio.to_thread(col.find_one, {**selector, "active": True}, {"_id": 1}):
                    continue
                user = self.bot.get_user(int(sub["user_id"])) or await self.bot.fetch_user(int(sub["user_id"]))
                await user.send(embed=launch_embed(launch), allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.NotFound):
                status = "undeliverable"
            except discord.HTTPException:
                continue
            else:
                status = "delivered"
            await asyncio.to_thread(col.update_one, selector, {"$set": {"status": status}})

    async def album_alerts(self):
        col = self.db["novo_album_follows"]
        now = now_utc().timestamp()
        subs = await asyncio.to_thread(lambda: list(col.find({"next_check": {"$lte": now}})
                                                    .sort("next_check", 1).limit(10)))
        for sub in subs:
            selector = {"_id": sub["_id"], "generation": sub.get("generation")}
            claimed = await asyncio.to_thread(col.update_one, {**selector, "next_check": sub["next_check"]},
                                    {"$set": {"next_check": now + 180}})
            if not claimed.modified_count:
                continue
            try:
                album, missing, _ = await self.album(sub["user_id"], sub["set_id"])
                wanted = {template["id"] for template in missing}
                if not wanted:
                    continue
                matched, observed = [], []
                latest = sub["since"]
                for page in range(1, 11):
                    sales = await self.api("/sales", {"collection_name": COLLECTION, "state": 1, "sort": "created",
                                                    "order": "desc", "limit": 100, "page": page}, market=True)
                    stop = False
                    for sale in sales:
                        created = float(sale.get("created_at_time") or 0)
                        if created < sub["since"]:
                            stop = True
                            continue
                        latest = max(latest, created)
                        sale_id = str(sale.get("sale_id", ""))
                        if not sale_id.isdigit():
                            continue
                        observed.append(sale_id)
                        if sale_id not in sub.get("seen", []) and any(template_id(asset) in wanted for asset in sale.get("assets", [])):
                            price = sale.get("price") or {}
                            quantity = int(price["amount"]) / 10 ** int(price["token_precision"])
                            matched.append((sale_id, f"Sale {sale_id} · {quantity:g} {price['token_symbol']}"))
                    if stop or len(sales) < 100:
                        break
                else:
                    raise NFTActionError("Too many listings to scan safely in one poll.")
                if matched:
                    if not await asyncio.to_thread(col.find_one, selector, {"_id": 1}):
                        continue
                    due = await quiet_delivery(self.db, sub["user_id"], "nft")
                    if due:
                        source = f"album:{sub['_id']}"
                        for sale_id, text in matched[:12]:
                            await enqueue_digest(self.db, sub["user_id"], source,
                                f"{source}:{sub.get('generation')}:{sale_id}", f"Album · {album['name'][:55]} · {text}",
                                subscription_id=sub["_id"], generation=sub.get("generation"), due=due)
                    else:
                        user = self.bot.get_user(int(sub["user_id"])) or await self.bot.fetch_user(int(sub["user_id"]))
                        text = "\n".join(text for _, text in matched[:12])
                        await user.send(f"Missing pieces from **{album['name']}** are listed on AtomicMarket:\n{text}\n"
                                        f"{COLLECTION_URL}\nUse /nft album unfollow to stop alerts.",
                                        allowed_mentions=discord.AllowedMentions.none())
                await asyncio.to_thread(col.update_one, selector,
                    {"$set": {"since": max(sub["since"], latest - 120000), "seen": observed}})
            except (NFTActionError, discord.HTTPException, KeyError, ValueError):
                log.warning("Could not check album alerts for %s", sub["_id"], exc_info=True)

