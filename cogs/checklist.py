"""Server onboarding checklists with private, persistent member progress."""
import asyncio
from datetime import datetime, timezone
import unicodedata
from uuid import uuid4

import discord
from discord.ext import commands
from pymongo.errors import DuplicateKeyError

from tools.onboarding import show_onboarding


NO_MENTIONS = discord.AllowedMentions.none()
DEPOSIT_FIELDS = (
    "deposit_ready", "address", "evm_address", "wax_memo", "solana_address",
    "nano_address", "banano_address", "banano_account", "tron_address", "xrp_tag",
    "stellar_memo", "ltc_address", "doge_address",
)


def language_options(raw):
    if raw is None:
        return []
    options = [unicodedata.normalize("NFKC", item.strip()) for item in raw.split(",")]
    if not 1 <= len(options) <= 15 or any(
        not 1 <= len(item) <= 32 or any(unicodedata.category(char).startswith("C") for char in item)
        for item in options
    ):
        raise ValueError("Enter up to 15 comma-separated language names with 1–32 characters each.")
    if len({item.casefold() for item in options}) != len(options):
        raise ValueError("Each language name must be different.")
    return options


def saved_language(config, progress):
    name = progress.get("language")
    if isinstance(name, str):
        return next((option for option in config["languages"] if option.casefold() == name.casefold()), None)
    return None


def has_read_rules(config, progress):
    return bool(config.get("rules_version") and progress.get("rules_version") == config["rules_version"])


def visible_rules(guild, member, config):
    rules_id = config.get("rules_channel_id")
    channel = guild.get_channel(int(rules_id)) if rules_id else None
    if isinstance(channel, discord.TextChannel) and channel.permissions_for(member).view_channel:
        return channel
    return None


class ChecklistView(discord.ui.View):
    def __init__(self, cog, guild, member, config, progress, evidence, rules):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild.id
        self.owner_id = member.id
        self.revision = config["revision"]
        if rules:
            self.add_item(discord.ui.Button(
                label="Open rules", url=f"https://discord.com/channels/{guild.id}/{rules.id}", row=0))
            if not has_read_rules(config, progress):
                button = discord.ui.Button(label="Acknowledge rules", style=discord.ButtonStyle.primary, row=0)
                button.callback = self.acknowledge
                self.add_item(button)
        if config["languages"]:
            selected = saved_language(config, progress)
            picker = discord.ui.Select(
                placeholder="Choose your language", row=1,
                options=[discord.SelectOption(label=label, value=label, default=label == selected)
                         for label in config["languages"]],
            )

            async def choose(interaction):
                await self.cog.apply_step(interaction, self.revision, language=picker.values[0])

            picker.callback = choose
            self.add_item(picker)
        if config["require_deposit"] and not evidence["deposit"]:
            button = discord.ui.Button(label="Open deposit setup", row=2)
            button.callback = show_onboarding
            self.add_item(button)
        refresh = discord.ui.Button(label="Refresh progress", row=2)
        refresh.callback = self.refresh
        self.add_item(refresh)

    async def interaction_check(self, interaction):
        if (interaction.guild is not None and interaction.guild.id == self.guild_id
                and interaction.user.id == self.owner_id):
            return True
        await interaction.response.send_message("Open your own /checklist view.", ephemeral=True)
        return False

    async def acknowledge(self, interaction):
        await self.cog.apply_step(interaction, self.revision)

    async def refresh(self, interaction):
        await self.cog.show_for_interaction(interaction, replace=True)


class CommunityChecklist(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.configs = bot.db["community_checklists"]
        self.progress = bot.db["community_checklist_progress"]

    @commands.hybrid_group(name="checklist", fallback="view", description="Open your private server onboarding checklist")
    @commands.guild_only()
    async def checklist(self, ctx):
        if ctx.interaction is None:
            await ctx.send("Use /checklist view to open your progress privately.")
            return
        await self.show_for_interaction(ctx.interaction)

    @checklist.command(name="setup", description="Configure the rules, language and DCORE tasks for this server")
    @discord.app_commands.describe(
        rules_channel="Optional channel members must read",
        languages="Optional comma-separated language names",
        require_wallet="Ask members to create a DCORE wallet",
        require_deposit="Ask members to set up deposit details",
        require_wax="Ask members to verify their WAX passport",
        reset_rules="Require a fresh rules acknowledgement from existing members",
    )
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def setup_checklist(self, ctx, rules_channel: discord.TextChannel = None, languages: str = None,
                              require_wallet: bool = True, require_deposit: bool = False, require_wax: bool = False,
                              reset_rules: bool = False):
        if ctx.interaction is None:
            await ctx.send("Use /checklist setup to configure this server's checklist.")
            return
        await ctx.defer(ephemeral=True)
        try:
            options = language_options(languages)
            if not any((rules_channel, options, require_wallet, require_deposit, require_wax)):
                raise ValueError("Choose at least one step or use /checklist disable.")
            if reset_rules and not rules_channel:
                raise ValueError("Select a rules channel to reset acknowledgements.")
            if rules_channel and rules_channel.guild.id != ctx.guild.id:
                raise ValueError("Select a rules channel in this server.")
        except ValueError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return

        guild_id = str(ctx.guild.id)
        rules_id = str(rules_channel.id) if rules_channel else None
        previous = await asyncio.to_thread(self.configs.find_one, {"_id": guild_id})
        rules_version = None
        if rules_id:
            if previous and previous.get("rules_channel_id") == rules_id and not reset_rules:
                rules_version = previous.get("rules_version")
            rules_version = rules_version or uuid4().hex
        settings = {
            "enabled": True, "revision": uuid4().hex, "rules_channel_id": rules_id, "rules_version": rules_version,
            "languages": options, "require_wallet": require_wallet, "require_deposit": require_deposit,
            "require_wax": require_wax, "changed_at": datetime.now(timezone.utc), "changed_by": str(ctx.author.id),
        }
        guard = {"_id": guild_id, "revision": previous["revision"]} if previous else {"_id": guild_id}
        update = {"$set": settings} if previous else {"$setOnInsert": settings}
        try:
            saved = await asyncio.to_thread(self.configs.update_one, guard, update, upsert=previous is None)
        except DuplicateKeyError:
            saved = None
        if saved is None or not (saved.modified_count or saved.upserted_id):
            await ctx.send("Another change was saved first. Run /checklist setup again.", ephemeral=True)
            return

        await ctx.send("Server checklist saved. Members can open it with /checklist view. "
                       "Running setup again replaces the selected steps.", ephemeral=True)

    @checklist.command(name="disable", description="Hide this server's checklist while retaining member progress")
    @commands.guild_only()
    @commands.has_guild_permissions(manage_guild=True)
    async def disable(self, ctx):
        if ctx.interaction is None:
            await ctx.send("Use /checklist disable to change this server's checklist.")
            return
        await ctx.defer(ephemeral=True)
        result = await asyncio.to_thread(self.configs.update_one,
            {"_id": str(ctx.guild.id), "enabled": True},
            {"$set": {"enabled": False, "revision": uuid4().hex, "changed_at": datetime.now(timezone.utc),
                      "changed_by": str(ctx.author.id)}})
        await ctx.send(
            "Server checklist disabled. Saved member progress will be available when it is re-enabled."
            if result.modified_count else "This server has no enabled checklist.", ephemeral=True)

    def configuration(self, guild_id):
        return self.configs.find_one({"_id": str(guild_id), "enabled": True})

    def evidence(self, config, user_id):
        wallet = None
        if config["require_wallet"] or config["require_deposit"]:
            projection = {field: 1 for field in DEPOSIT_FIELDS} if config["require_deposit"] else {"_id": 1}
            wallet = self.bot.wallets_collection.find_one({"user_id": user_id}, projection)
        deposit_ready = bool(wallet and config["require_deposit"] and any(wallet.get(field) for field in DEPOSIT_FIELDS))
        if config["require_deposit"] and not deposit_ready:
            deposit_ready = bool(self.bot.db["lightning_invoices"].find_one(
                {"user_id": user_id, "payment_hash": {"$exists": True, "$ne": None}}, {"_id": 1}))
        passport = None
        if config["require_wax"]:
            passport = self.bot.db["novo_passports"].find_one({"_id": user_id}, {"verified": 1, "wax_account": 1})
        return {"wallet": wallet is not None, "deposit": deposit_ready,
                "wax": bool(passport and passport.get("verified") and passport.get("wax_account"))}

    async def show_for_interaction(self, interaction, *, replace=False):
        if interaction.guild is None:
            await interaction.response.send_message("Open /checklist view in a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=not replace)
        await self.render(interaction)

    async def render(self, interaction, *, notice=None):
        guild = interaction.guild
        member = interaction.user

        def read():
            config = self.configuration(guild.id)
            if config is None:
                return None, {}, {}
            user_id = str(member.id)
            progress = self.progress.find_one({"_id": f"{guild.id}:{user_id}"}) or {}
            return config, progress, self.evidence(config, user_id)

        config, progress, evidence = await asyncio.to_thread(read)
        if config is None:
            await interaction.edit_original_response(
                content="This server has no enabled onboarding checklist.", embed=None, view=None, allowed_mentions=NO_MENTIONS)
            return

        rules = visible_rules(guild, member, config)
        items = []
        if config.get("rules_channel_id"):
            text = "Open the rules channel, then choose **Acknowledge rules**." if rules else (
                "Ask server staff if you need access to the rules channel."
            )
            items.append(("Read the server rules", has_read_rules(config, progress), text))
        if config["languages"]:
            selected = saved_language(config, progress)
            text = f"Your preference is **{discord.utils.escape_markdown(selected)}**." if selected else (
                "Choose your preferred language below."
            )
            items.append(("Choose a language", selected is not None, text))
        if config["require_wallet"]:
            items.append(("Set up your DCORE wallet", evidence["wallet"], "Use `/balance` to set up your wallet."))
        if config["require_deposit"]:
            items.append(("Prepare deposit details", evidence["deposit"],
                          "Use `/deposit` or **Open deposit setup** to generate deposit details. A transfer is optional."))
        if config["require_wax"]:
            items.append(("Verify a WAX passport", evidence["wax"],
                          "Start with `/nft passport link`, then use `/nft passport confirm`."))
        number_complete = sum(complete for _, complete, _ in items)
        embed = discord.Embed(
            title=f"{guild.name} · Welcome checklist",
            description=f"**{number_complete}/{len(items)} steps complete**",
            color=0x263C50,
        )
        for label, complete, details in items:
            embed.add_field(name=f"{'Complete' if complete else 'Pending'} · {label}", value=details, inline=False)
        view = ChecklistView(self, guild, member, config, progress, evidence, rules)
        await interaction.edit_original_response(content=notice, embed=embed, view=view, allowed_mentions=NO_MENTIONS)

    async def apply_step(self, interaction, revision, *, language=None):
        await interaction.response.defer(ephemeral=True)
        guild, member = interaction.guild, interaction.user
        config = await asyncio.to_thread(self.configuration, guild.id)
        if config is None or config["revision"] != revision:
            await self.render(interaction, notice="The checklist changed. Review the current steps below.")
            return
        if language is not None:
            if language not in config["languages"]:
                await self.render(interaction, notice="This language is no longer available.")
                return
            values = {"language": language}
        else:
            if not visible_rules(guild, member, config):
                await self.render(interaction, notice="Ask server staff for access before acknowledging the rules.")
                return
            values = {"rules_version": config["rules_version"]}
        guild_id, user_id = str(guild.id), str(member.id)
        key = {"_id": f"{guild_id}:{user_id}"}
        update = {"$set": {**values, "updated_at": datetime.now(timezone.utc)},
                  "$setOnInsert": {"guild_id": guild_id, "user_id": user_id}}
        try:
            await asyncio.to_thread(self.progress.update_one, key, update, upsert=True)
        except DuplicateKeyError:
            await asyncio.to_thread(self.progress.update_one, key, update)
        await self.render(interaction)


async def setup(bot):
    await bot.add_cog(CommunityChecklist(bot))
