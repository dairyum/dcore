import discord
from discord.ext import commands
import asyncio
from datetime import datetime, timezone
import logging
from pymongo import UpdateOne

logger = logging.getLogger("list")


class ListServers(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.guilds_collection

    async def _find_one(self, query):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.db.find_one(query))

    async def _update_one(self, query, update, upsert=False):
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: self.db.update_one(query, update, upsert=upsert))

    async def _create_invite(self, guild: discord.Guild):
        """Actually mints a permanent invite. Only ever called once per guild -
        callers must gate this behind the invite_attempted flag so restarts
        don't keep generating new invite links in every server's audit log."""
        for channel in list(guild.text_channels) + list(guild.voice_channels):
            try:
                if channel.permissions_for(guild.me).create_instant_invite:
                    invite = await channel.create_invite(
                        max_age=0,
                        max_uses=0,
                        reason="DTEMPEST server listing"
                    )
                    return invite.url
            except (discord.Forbidden, discord.HTTPException):
                continue
        return None

    async def ensure_invite(self, guild: discord.Guild):
        """Returns this guild's stored invite, creating one only the very first
        time we ever look. Whether that first attempt succeeds or not, we mark
        it as attempted and never try again automatically - avoids spamming
        server owners with a fresh invite link on every bot restart."""
        doc = await self._find_one({"id": guild.id})
        if doc and doc.get("invite_attempted"):
            return doc.get("invite")

        invite = await self._create_invite(guild)
        await self._update_one(
            {"id": guild.id},
            {"$set": {"invite": invite, "invite_attempted": True}},
            upsert=True
        )
        return invite

    @commands.Cog.listener()
    async def on_ready(self):
        """Sync guild metadata when the bot starts."""
        await self.sync_guilds()

    async def sync_guilds(self):
        """Sync current bot guilds with MongoDB - purges stale entries and
        refreshes name/member_count. Deliberately does NOT touch invites:
        that used to run on every restart and re-probe every channel's
        permissions, which is what kept minting new invite links and
        annoying server owners. Invites are now create-once (on_guild_join)
        or lazy (ensure_invite, called only for guilds actually shown in
        /servers)."""
        await self.bot.wait_until_ready()
        await asyncio.sleep(10)  # Wait for guild cache to populate

        if not self.bot.guilds:
            logger.warning("[Core] No guilds cached yet. Skipping sync.")
            return

        loop = asyncio.get_event_loop()
        current_ids = {g.id for g in self.bot.guilds}
        logger.info(f"[Core] Found {len(current_ids)} guilds. Syncing to MongoDB...")

        # Remove entries for guilds the bot is no longer in
        result = await loop.run_in_executor(
            None, lambda: self.db.delete_many({"id": {"$nin": list(current_ids)}})
        )
        if result.deleted_count > 0:
            logger.info(f"[Core] Purged {result.deleted_count} stale guild entries.")

        # Bulk upsert metadata only - one round trip instead of one
        # update_one + sleep(0.5) per guild.
        ops = [
            UpdateOne(
                {"id": guild.id},
                {"$set": {
                    "name": guild.name,
                    "id": guild.id,
                    "member_count": guild.member_count,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            for guild in self.bot.guilds
        ]
        if ops:
            await loop.run_in_executor(None, lambda: self.db.bulk_write(ops))

        logger.info(f"[Core] Synced {len(ops)} guilds to MongoDB.")

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        """New guild: record it and create its invite exactly once, right now."""
        invite = await self._create_invite(guild)
        await self._update_one(
            {"id": guild.id},
            {"$set": {
                "name": guild.name,
                "id": guild.id,
                "member_count": guild.member_count,
                "invite": invite,
                "invite_attempted": True,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        logger.info(f"[Core] Joined {guild.name} ({guild.id}). Network updated.")

    @commands.Cog.listener()
    async def on_guild_remove(self, guild):
        """Remove guild when bot leaves."""
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, lambda: self.db.delete_one({"id": guild.id}))
        logger.info(f"[Core] Left {guild.name} ({guild.id}). Network updated.")

    @commands.hybrid_command(
        name="servers",
        description="🌐 View the DTEMPEST global server network."
    )
    async def servers(self, ctx: commands.Context):
        """Interactive server list with pagination."""
        await ctx.defer()

        loop = asyncio.get_event_loop()
        guilds_data = await loop.run_in_executor(
            None, lambda: list(self.db.find().sort("member_count", -1))
        )
        total_members = sum(g.get('member_count', 0) for g in guilds_data)

        if not guilds_data:
            await ctx.send("📡 No connected nodes found in the protocol.")
            return

        cog = self

        class Paginator(discord.ui.View):
            def __init__(self, data, author, total_m):
                super().__init__(timeout=120)
                self.data = data
                self.author = author
                self.total_m = total_m
                self.page = 0
                self.per_page = 6
                self.max_page = max(0, (len(data) - 1) // self.per_page)

            async def ensure_page_invites(self):
                """Only fetch/create invites for the guilds actually being
                shown on this page - not the whole network on every restart."""
                start = self.page * self.per_page
                chunk = self.data[start:start + self.per_page]
                for g in chunk:
                    if g.get("invite_attempted"):
                        continue
                    live_guild = cog.bot.get_guild(g["id"])
                    if live_guild is None:
                        continue
                    invite = await cog.ensure_invite(live_guild)
                    g["invite"] = invite
                    g["invite_attempted"] = True

            def make_embed(self):
                start = self.page * self.per_page
                end = start + self.per_page
                chunk = self.data[start:end]

                embed = discord.Embed(
                    title="⚡ DTEMPEST NETWORK NODES",
                    description=(
                        f"╔══════════════════════════════════════╗\n"
                        f"║    **OPERATIONAL SERVER REGISTRY**   ║\n"
                        f"╚══════════════════════════════════════╝\n\n"
                        f"🌐 **Nodes:** `{len(self.data)}`\n"
                        f"👥 **Total Users:** `{self.total_m:,}`"
                    ),
                    color=0x00BFFF,
                    timestamp=datetime.now(timezone.utc)
                )

                for i, g in enumerate(chunk, start=start+1):
                    emoji = "🏰" if g['member_count'] > 1000 else "🏢" if g['member_count'] > 100 else "📡"
                    invite_link = g.get('invite')
                    if invite_link and "discord.gg" in invite_link:
                        invite_text = f"[🔗 Join Node]({invite_link})"
                    else:
                        invite_text = "*🔒 Private Node*"

                    embed.add_field(
                        name=f"{emoji} **#{i} {g['name'][:25]}**",
                        value=(
                            f"```yaml\n"
                            f"Members: {g['member_count']:,}\n"
                            f"ID: {g['id']}\n"
                            f"```\n{invite_text}"
                        ),
                        inline=True
                    )

                embed.set_footer(text=f"DTEMPEST Protocol v2.1 • Page {self.page+1}/{self.max_page+1}")
                embed.set_thumbnail(url="https://i.ibb.co/dYL5x5k/logo.png")
                return embed

            @discord.ui.button(label="⬅️", style=discord.ButtonStyle.secondary, custom_id="prev_page")
            async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
                if interaction.user != self.author:
                    await interaction.response.send_message("❌ Not your session.", ephemeral=True)
                    return
                self.page = max(0, self.page - 1)
                await interaction.response.defer()
                await self.ensure_page_invites()
                await interaction.edit_original_response(embed=self.make_embed(), view=self)

            @discord.ui.button(label="➡️", style=discord.ButtonStyle.secondary, custom_id="next_page")
            async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
                if interaction.user != self.author:
                    await interaction.response.send_message("❌ Not your session.", ephemeral=True)
                    return
                self.page = min(self.max_page, self.page + 1)
                await interaction.response.defer()
                await self.ensure_page_invites()
                await interaction.edit_original_response(embed=self.make_embed(), view=self)

            async def on_timeout(self):
                for item in self.children:
                    item.disabled = True

        view = Paginator(guilds_data, ctx.author, total_members)
        await view.ensure_page_invites()
        await ctx.send(embed=view.make_embed(), view=view)


async def setup(bot):
    await bot.add_cog(ListServers(bot))
