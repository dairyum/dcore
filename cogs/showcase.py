"""Opt-in exhibitions for NFTs held in a member's DCORE inventory."""
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from itertools import islice
import json
import re
from uuid import uuid4

import discord
from discord import app_commands
from discord.ext import commands
from pymongo.errors import DuplicateKeyError

from tools.creator_profile import public_listing
from tools.novopangea import OWNED_STATUSES
from tools.ratelimit import owner_cooldown


REFERENCE = re.compile(r"[a-f0-9]{32}")
ASSET_ID = re.compile(r"[1-9][0-9]{0,19}")
MAX_INT64 = (1 << 63) - 1
NO_MENTIONS = discord.AllowedMentions.none()
VAULT_PROJECTION = {
    "asset_id": 1, "user_id": 1, "owner": 1, "status": 1, "deposited_at": 1, "claimed_at": 1,
    "nft_history": {"$slice": -1}, "name": 1, "image": 1, "collection": 1, "collection_display": 1,
    "mint": 1, "data.img": 1, "data.image": 1, "data.data.img": 1, "data.data.image": 1,
    "data.template_mint": 1,
}


def now():
    return datetime.now(timezone.utc)


def asset_values(references):
    values = set(references)
    values.update(int(ref) for ref in references if int(ref) <= MAX_INT64)
    return list(values)


def ownership_version(asset, user_id):
    # Canonical internal ownership takes precedence over the old owner field.
    owner = asset.get("user_id")
    if owner in (None, ""):
        owner = asset.get("owner")
    if asset.get("status") not in OWNED_STATUSES or str(owner) != user_id:
        return None
    history = asset.get("nft_history")
    last_event = history[-1] if isinstance(history, list) and history else None
    snapshot = (asset.get("_id"), asset.get("deposited_at"), asset.get("claimed_at"), last_event)
    return sha256(json.dumps(snapshot, default=str, sort_keys=True).encode()).hexdigest()


def can_view(guild, member, row):
    if guild is None or str(guild.id) != row.get("guild_id"):
        return False
    channel = guild.get_channel_or_thread(int(row["channel_id"]))
    if channel is None:
        return False
    permissions = channel.permissions_for(member)
    if isinstance(channel, discord.Thread) and channel.is_private():
        return permissions.view_channel and (permissions.manage_threads or channel.get_member(member.id) is not None)
    return permissions.view_channel


class ExhibitionButton(discord.ui.DynamicItem[discord.ui.Button],
                       template=r"dcore-showcase:(?P<reference>[a-f0-9]{32})"):
    def __init__(self, reference):
        self.reference = reference
        super().__init__(discord.ui.Button(label="Open exhibition", style=discord.ButtonStyle.primary,
                                           custom_id=f"dcore-showcase:{reference}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["reference"])

    async def callback(self, interaction):
        if cog := interaction.client.get_cog("NFTShowcase"):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await cog.open_viewer(partial(interaction.followup.send, wait=True),
                                  interaction.guild, interaction.user, self.reference)


class GalleryView(discord.ui.View):
    def __init__(self, cog, reference, owner_id):
        super().__init__(timeout=300)
        self.cog, self.reference, self.owner_id = cog, reference, owner_id
        self.current = None
        self.message = None
        self.lock = asyncio.Lock()

    async def interaction_check(self, interaction):
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Open your own exhibition viewer first.", ephemeral=True)
        return False

    async def render(self, guild, member, direction=0):
        row = await self.cog.lookup(guild, member, self.reference)
        if not row:
            self.stop()
            return discord.Embed(title="Exhibition unavailable", description="The exhibition is closed or you no longer have access.")
        item, before, after = await asyncio.to_thread(self.cog.gallery, row, self.current, direction)
        self.current = item[0]["_id"] if item else None
        self.previous.disabled, self.next.disabled = not before, not after
        if not item:
            return discord.Embed(title=row["title"], description="There are no NFTs on display yet.", color=0x5865F2)
        entry, asset = item
        metadata = public_listing(asset)
        card = discord.Embed(title=f"{metadata['name']} · {row['title']}", color=0x5865F2)
        if metadata["image"]:
            card.set_image(url=metadata["image"])
        card.add_field(name="Collection", value=metadata["collection_name"], inline=True)
        card.add_field(name="Exhibitor", value=f"<@{entry['owner_id']}>", inline=True)
        card.add_field(name="Asset ID", value=f"`{entry['asset_id']}`", inline=False)
        return card

    async def move(self, interaction, direction):
        await interaction.response.defer()
        async with self.lock:
            card = await self.render(interaction.guild, interaction.user, direction)
            self.message = await interaction.edit_original_response(
                embed=card, view=None if self.is_finished() else self, allowed_mentions=NO_MENTIONS)

    async def on_timeout(self):
        async with self.lock:
            if self.message:
                try:
                    await self.message.edit(embed=discord.Embed(title="Exhibition viewer expired",
                        description="Reopen the exhibition to see the pieces currently on display."), view=None)
                except discord.HTTPException:
                    pass

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction, button):
        await self.move(interaction, -1)

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction, button):
        await self.move(interaction, 0)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary)
    async def next(self, interaction, button):
        await self.move(interaction, 1)


class NFTShowcase(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.exhibitions = bot.db["nft_showcases"]
        self.entries = bot.db["nft_showcase_entries"]
        self.inventory = bot.db["user_nfts"]

    async def cog_load(self):
        await asyncio.to_thread(self.exhibitions.create_index, [("guild_id", 1), ("state", 1), ("created", -1)])
        await asyncio.to_thread(self.entries.create_index, [("exhibition_id", 1), ("_id", 1)])
        await asyncio.to_thread(self.entries.create_index, [("owner_id", 1), ("guild_id", 1), ("added", -1)])
        self.bot.add_dynamic_items(ExhibitionButton)

    def cog_unload(self):
        self.bot.remove_dynamic_items(ExhibitionButton)

    async def lookup(self, guild, member, reference):
        if guild is None or not REFERENCE.fullmatch(reference):
            return None
        row = await asyncio.to_thread(self.exhibitions.find_one,
                                      {"_id": reference, "guild_id": str(guild.id), "state": "open"})
        return row if row and can_view(guild, member, row) else None

    def read_assets(self, references):
        assets = defaultdict(list)
        for asset in self.inventory.find({"asset_id": {"$in": asset_values(references)}}, VAULT_PROJECTION):
            assets[str(asset["asset_id"])].append(asset)
        # A duplicated inventory record is ambiguous and cannot establish ownership.
        return {ref: matches[0] for ref, matches in assets.items() if len(matches) == 1}

    def visible(self, entries):
        assets = self.read_assets({entry["asset_id"] for entry in entries})
        return [(entry, asset) for entry in entries
                if (asset := assets.get(entry["asset_id"]))
                and ownership_version(asset, entry["owner_id"]) == entry["ownership"]]

    def seek(self, key, anchor=None, direction=1):
        query = dict(key)
        if anchor:
            query["_id"] = {"$gt" if direction == 1 else "$lt": anchor}
        with self.entries.find(query).sort("_id", direction) as cursor:
            while batch := list(islice(cursor, 32)):
                if visible := self.visible(batch):
                    return visible[0]
        return None

    def gallery(self, row, current=None, direction=0):
        key = {"exhibition_id": row["_id"], "guild_id": row["guild_id"]}
        if direction:
            item = self.seek(key, current, direction)
        else:
            item = None
        if not item and current:
            entry = self.entries.find_one({**key, "_id": current})
            candidates = self.visible([entry]) if entry else []
            item = candidates[0] if candidates else None
        if not item:
            item = self.seek(key)
        if not item:
            return None, False, False
        anchor = item[0]["_id"]
        return item, self.seek(key, anchor, -1) is not None, self.seek(key, anchor) is not None

    @staticmethod
    def entry_id(exhibition_id, asset_id, owner_id):
        return f"{exhibition_id}:{asset_id}:{owner_id}"

    def submit(self, row, asset_id, owner_id):
        asset = self.read_assets({asset_id}).get(asset_id)
        version = ownership_version(asset, owner_id) if asset else None
        if not version:
            return "Choose a deposited NFT you currently own in DCORE."
        scope = {"_id": row["_id"], "guild_id": row["guild_id"], "state": "open"}
        if not self.exhibitions.find_one(scope, {"_id": 1}):
            return "This exhibition is closed."
        reference = self.entry_id(row["_id"], asset_id, owner_id)
        nonce = uuid4().hex
        update = {"$set": {
            "exhibition_id": row["_id"], "guild_id": row["guild_id"], "asset_id": asset_id,
            "owner_id": owner_id, "ownership": version, "nonce": nonce, "added": now(),
        }}
        try:
            self.entries.update_one({"_id": reference}, update, upsert=True)
        except DuplicateKeyError:
            if not self.entries.update_one({"_id": reference}, update).matched_count:
                return "Your submission changed. Try again."
        # An exhibit can close while a piece is being entered. Remove only
        # the entry from this invocation if the submission lost that race.
        if not self.exhibitions.find_one(scope, {"_id": 1}):
            self.entries.delete_one({"_id": reference, "nonce": nonce})
            return "This exhibition closed while you were submitting."
        asset = self.read_assets({asset_id}).get(asset_id)
        if not asset or ownership_version(asset, owner_id) != version:
            self.entries.delete_one({"_id": reference, "nonce": nonce})
            return "The NFT's ownership changed while you were submitting."
        return f"NFT `{asset_id}` is on display. You can remove it at any time with /showcase remove."

    async def open_viewer(self, send, guild, member, reference):
        view = GalleryView(self, reference, member.id)
        card = await view.render(guild, member)
        view.message = await send(embed=card, view=None if view.is_finished() else view,
                                  ephemeral=True, allowed_mentions=NO_MENTIONS)

    @commands.hybrid_group(name="showcase", fallback="browse", description="Browse or contribute to NFT exhibitions",
                           invoke_without_command=True)
    async def showcase(self, ctx, exhibition_id: str = None):
        if not ctx.guild:
            await ctx.send("Open /showcase browse inside the exhibition's server.", ephemeral=True)
            return
        if not ctx.interaction:
            await ctx.send("Use /showcase browse to open the live exhibition viewer.")
            return
        await ctx.defer(ephemeral=True)
        if exhibition_id:
            await self.open_viewer(ctx.send, ctx.guild, ctx.author, exhibition_id.strip().lower())
            return
        rows = await self.open_exhibitions(ctx.guild, ctx.author)
        card = discord.Embed(title="Community NFT exhibitions", color=0x5865F2,
                             description="Use /showcase browse with an exhibition ID to see the NFTs on display.")
        for row in rows:
            card.add_field(name=row["title"], value=f"`{row['_id']}`{self.announcement(row)}", inline=False)
        if not rows:
            card.description = "There are no open exhibitions you can access."
        await ctx.send(embed=card, ephemeral=True, allowed_mentions=NO_MENTIONS)

    @staticmethod
    def announcement(row):
        if row.get("message_id"):
            return f" · [Announcement](https://discord.com/channels/{row['guild_id']}/{row['channel_id']}/{row['message_id']})"
        return ""

    async def open_exhibitions(self, guild, member, current=""):
        channels = [str(channel.id) for channel in [*guild.channels, *guild.threads]
                    if can_view(guild, member, {"guild_id": str(guild.id), "channel_id": str(channel.id)})]
        query = {"guild_id": str(guild.id), "state": "open", "channel_id": {"$in": channels}}
        if current:
            pattern = {"$regex": re.escape(current[:64]), "$options": "i"}
            query["$or"] = [{"_id": pattern}, {"title": pattern}]
        return await asyncio.to_thread(lambda: list(self.exhibitions.find(query).sort("created", -1).limit(25)))

    @showcase.command(name="create", description="Open an NFT exhibition in this channel")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def create(self, ctx, title: str, *, description: str = ""):
        title, description = title.strip(), description.strip()
        if not 1 <= len(title) <= 90 or len(description) > 700:
            await ctx.send("Enter a title of 1–90 characters and a description of up to 700 characters.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        reference = uuid4().hex
        row = {"_id": reference, "guild_id": str(ctx.guild.id), "channel_id": str(ctx.channel.id),
               "owner_id": str(ctx.author.id), "title": title, "description": description,
               "state": "open", "created": now()}
        await asyncio.to_thread(self.exhibitions.insert_one, row)
        card = discord.Embed(title=title, description=description or None, color=0x5865F2)
        card.add_field(name="Contribute an NFT", value=f"`/showcase add exhibition_id:{reference}`", inline=False)
        card.set_footer(text="Members choose which of their DCORE NFTs to display.")
        view = discord.ui.View(timeout=None)
        view.add_item(ExhibitionButton(reference))
        try:
            message = await ctx.channel.send(embed=card, view=view, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            await ctx.send(f"Exhibition created. ID: `{reference}`. I could not post its card here. Use /showcase browse to open it.",
                           ephemeral=True)
            return
        await asyncio.to_thread(self.exhibitions.update_one, {"_id": reference}, {"$set": {"message_id": str(message.id)}})
        await ctx.send(f"Exhibition published. ID: `{reference}`.", ephemeral=True)

    @showcase.command(name="add", description="Show one of your DCORE NFTs in an exhibition")
    @commands.guild_only()
    @owner_cooldown(8, 45, commands.BucketType.user)
    async def add(self, ctx, exhibition_id: str, asset_id: str):
        asset_id = asset_id.strip()
        if not ASSET_ID.fullmatch(asset_id):
            await ctx.send("Choose a valid NFT asset ID from your inventory.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        row = await self.lookup(ctx.guild, ctx.author, exhibition_id.strip().lower())
        message = await asyncio.to_thread(self.submit, row, asset_id, str(ctx.author.id)) if row else "Exhibition unavailable here."
        await ctx.send(message, ephemeral=True, allowed_mentions=NO_MENTIONS)

    @showcase.command(name="remove", description="Take your NFT off display, including in a closed exhibition")
    async def remove(self, ctx, exhibition_id: str, asset_id: str):
        exhibition_id, asset_id = exhibition_id.strip().lower(), asset_id.strip()
        if not REFERENCE.fullmatch(exhibition_id) or not ASSET_ID.fullmatch(asset_id):
            await ctx.send("Enter the exhibition ID and asset ID shown in /showcase mine.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        user_id = str(ctx.author.id)
        query = {"_id": self.entry_id(exhibition_id, asset_id, user_id), "owner_id": user_id}
        if ctx.guild:
            query["guild_id"] = str(ctx.guild.id)
        result = await asyncio.to_thread(self.entries.delete_one, query)
        await ctx.send("Your NFT was removed from the exhibition." if result.deleted_count
                       else "You do not have that submission here.", ephemeral=True)

    @showcase.command(name="mine", description="Privately list the pieces you chose to exhibit")
    async def mine(self, ctx, exhibition_id: str = None):
        if not ctx.interaction:
            await ctx.send("Use /showcase mine to open your submissions privately.")
            return
        await ctx.defer(ephemeral=True)
        query = {"owner_id": str(ctx.author.id)}
        if ctx.guild:
            query["guild_id"] = str(ctx.guild.id)
        if exhibition_id:
            query["exhibition_id"] = exhibition_id.strip().lower()
        entries = await asyncio.to_thread(lambda: list(self.entries.find(query).sort("added", -1).limit(20)))
        card = discord.Embed(title="My showcase submissions", color=0x5865F2)
        if entries:
            card.description = "\n".join(f"NFT `{entry['asset_id']}` · Exhibition `{entry['exhibition_id']}`"
                                         for entry in entries)
            card.set_footer(text="Use /showcase remove to take a piece off display.")
        else:
            card.description = "You do not have any matching submissions."
        await ctx.send(embed=card, ephemeral=True, allowed_mentions=NO_MENTIONS)

    @showcase.command(name="close", description="Close an exhibition and hide all its NFTs")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def close(self, ctx, exhibition_id: str):
        await ctx.defer(ephemeral=True)
        row = await self.lookup(ctx.guild, ctx.author, exhibition_id.strip().lower())
        if not row:
            await ctx.send("Exhibition unavailable here.", ephemeral=True)
            return
        result = await asyncio.to_thread(self.exhibitions.update_one,
            {"_id": row["_id"], "guild_id": str(ctx.guild.id), "state": "open"},
            {"$set": {"state": "closed", "closed": now()}})
        if result.modified_count and row.get("message_id"):
            channel = ctx.guild.get_channel_or_thread(int(row["channel_id"]))
            if channel is not None:
                try:
                    card = discord.Embed(title=row["title"], description="This exhibition is closed.", color=0x5865F2)
                    await channel.get_partial_message(int(row["message_id"])).edit(embed=card, view=None)
                except discord.HTTPException:
                    pass
        await ctx.send("Exhibition closed." if result.modified_count else "This exhibition is already closed.", ephemeral=True)

    @showcase.autocomplete("exhibition_id")
    @add.autocomplete("exhibition_id")
    @close.autocomplete("exhibition_id")
    async def exhibition_options(self, interaction, current: str):
        if not interaction.guild:
            return []
        rows = await self.open_exhibitions(interaction.guild, interaction.user, current)
        return [app_commands.Choice(name=row["title"], value=row["_id"]) for row in rows]

    @add.autocomplete("asset_id")
    async def asset_options(self, interaction, current: str):
        user_id = str(interaction.user.id)
        owners = {"$or": [{"user_id": {"$in": [user_id, interaction.user.id]}},
                          {"user_id": {"$in": [None, ""]}, "owner": {"$in": [user_id, interaction.user.id]}}]}
        query = {"status": {"$in": OWNED_STATUSES}, **owners}
        if current := current.strip()[:60]:
            pattern = {"$regex": re.escape(current), "$options": "i"}
            search = [{"asset_id": pattern}, {"name": pattern}]
            if ASSET_ID.fullmatch(current) and int(current) <= MAX_INT64:
                search.append({"asset_id": int(current)})
            query = {"$and": [query, {"$or": search}]}
        assets = await asyncio.to_thread(lambda: list(self.inventory.find(query, VAULT_PROJECTION).limit(25)))
        return [app_commands.Choice(name=f"{str(asset.get('name') or 'Unnamed NFT')[:76]} · {asset['asset_id']}",
                                    value=str(asset["asset_id"])) for asset in assets
                if ASSET_ID.fullmatch(str(asset.get("asset_id", ""))) and ownership_version(asset, user_id)]


async def setup(bot):
    await bot.add_cog(NFTShowcase(bot))
