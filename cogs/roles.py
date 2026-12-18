import discord
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View, Button
import logging
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

REFUND_RATE = 0.5
SUBSCRIPTION_DISCOUNT = 0.1
MINIMUM_DURATION_HOURS = 24


class RoleShopView(View):
    def __init__(self, cog, guild_id, page=0):
        super().__init__(timeout=120)
        self.cog = cog
        self.guild_id = guild_id
        self.page = page
        self.roles = []
        self._load_roles()

    def _load_roles(self):
        self.roles = list(self.cog.shop_collection.find({"guild_id": str(self.guild_id)}))
        self.max_page = max(0, (len(self.roles) - 1) // 5)

    def _build_embed(self):
        start = self.page * 5
        items = self.roles[start:start + 5]
        embed = discord.Embed(title="\U0001f6cd\ufe0f Role Shop", color=discord.Color.blue())
        if not items:
            embed.description = "No roles configured. Ask an admin to use `/rolesetup`."
            return embed

        for r in items:
            role_id = int(r["role_id"])
            role_name = r.get("role_name", f"<@&{role_id}>")
            price = r["price"]
            token = r["token_symbol"]
            duration = r.get("duration_hours", 0)
            supply = r.get("max_supply", 0)
            sold = r.get("current_supply", 0)

            dur_str = f"for {duration}h" if duration > 0 else "permanent"
            supply_str = f" ({sold}/{supply} sold)" if supply > 0 else ""

            embed.add_field(
                name=f"{role_name} \u2014 **{price} {token}** {dur_str}{supply_str}",
                value=r.get("description", "No description") or "\u200b",
                inline=False
            )
        embed.set_footer(text=f"Page {self.page + 1}/{self.max_page + 1} \u2022 {len(self.roles)} roles")
        return embed

    @discord.ui.button(label="\u25c0 Prev", style=discord.ButtonStyle.secondary)
    async def prev_page(self, interaction, button):
        if self.page > 0:
            self.page -= 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self._build_embed(), view=self)

    @discord.ui.button(label="Next \u25b6", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction, button):
        if self.page < self.max_page:
            self.page += 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self._build_embed(), view=self)

    def _update_buttons(self):
        for child in self.children:
            if isinstance(child, Button):
                if child.label == "\u25c0 Prev":
                    child.disabled = self.page <= 0
                elif child.label == "Next \u25b6":
                    child.disabled = self.page >= self.max_page


class RolesCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.shop_collection = bot.db["role_shop"]
        self.user_roles_collection = bot.db["user_roles"]
        self.subscriptions_collection = bot.db["role_subscriptions"]
        self.wallets = bot.wallets_collection
        self._check_expired.start()
        self._process_billing.start()

    def cog_unload(self):
        self._check_expired.cancel()
        self._process_billing.cancel()

    def _get_user_balance(self, user_id, token_symbol):
        doc = self.wallets.find_one({"user_id": str(user_id)})
        if not doc:
            return 0.0
        return doc.get(token_symbol, doc.get("balances", {}).get(token_symbol, 0.0))

    def _deduct(self, user_id, token_symbol, amount):
        result = self.wallets.update_one(
            {"user_id": str(user_id), token_symbol: {"$gte": amount}},
            {"$inc": {token_symbol: -amount}}
        )
        return result.modified_count > 0

    def _credit(self, user_id, token_symbol, amount):
        self.wallets.update_one(
            {"user_id": str(user_id)},
            {"$inc": {token_symbol: amount}},
            upsert=True
        )

    @staticmethod
    def _hex_to_color(hex_str):
        hex_str = hex_str.lstrip("#")
        try:
            return discord.Color(int(hex_str, 16))
        except ValueError:
            return None

    def _has_role(self, member, role_id):
        return any(r.id == role_id for r in member.roles)

    def _get_tier_discount(self, guild, buyer_id, role_tier):
        base_price = None
        for r in self.shop_collection.find({"guild_id": str(guild.id)}):
            rid = int(r["role_id"])
            member = guild.get_member(int(buyer_id))
            if member and self._has_role(member, rid) and r.get("tier"):
                t = r.get("tier", "").lower()
                if role_tier and t < role_tier:
                    tiers = {"bronze": 1, "silver": 2, "gold": 3, "platinum": 4, "diamond": 5}
                    if tiers.get(t, 0) >= tiers.get(role_tier, 0) - 1:
                        if base_price is None or base_price > r["price"]:
                            base_price = r["price"]
        if base_price:
            return max(0.1, base_price * 0.2)
        return 0.0

    def _format_remaining(self, expires_at):
        if not expires_at:
            return "Permanent"
        remaining = expires_at - datetime.now(timezone.utc)
        if remaining <= timedelta(0):
            return "Expired"
        days = remaining.days
        hours = remaining.seconds // 3600
        if days > 0:
            return f"{days}d {hours}h"
        return f"{hours}h"

    # ─── ADMIN SETUP ───────────────────────────────────────────────

    @commands.command(name="rolesetup", description="Configure a purchasable role in the shop")
    @app_commands.describe(
        role="The role to sell",
        price="Price in tokens",
        token="Token symbol (e.g. NOVO, WAX)",
        duration_hours="Duration in hours (0 = permanent)",
        max_supply="Max purchases (0 = unlimited)",
        tier="Tier for discount system (bronze/silver/gold/platinum/diamond)",
        description="Description shown in the shop"
    )
    @commands.has_permissions(administrator=True)
    async def rolesetup(
        self, ctx,
        role: discord.Role,
        price: float,
        token: str,
        duration_hours: int = 0,
        max_supply: int = 0,
        tier: str = None,
        description: str = None,
    ):
        if price <= 0:
            await ctx.send("Price must be greater than 0.", ephemeral=True)
            return
        if duration_hours > 0 and duration_hours < MINIMUM_DURATION_HOURS:
            await ctx.send(f"Minimum duration is {MINIMUM_DURATION_HOURS}h.", ephemeral=True)
            return

        token = token.upper()
        existing = self.shop_collection.find_one({
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })

        data = {
            "guild_id": str(ctx.guild.id),
            "guild_name": ctx.guild.name,
            "role_id": str(role.id),
            "role_name": role.name,
            "price": price,
            "token_symbol": token,
            "duration_hours": duration_hours,
            "max_supply": max_supply,
            "current_supply": existing.get("current_supply", 0) if existing else 0,
            "tier": tier.lower() if tier else None,
            "description": description or "",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        if existing:
            self.shop_collection.update_one({"_id": existing["_id"]}, {"$set": data})
        else:
            data["created_at"] = datetime.now(timezone.utc).isoformat()
            self.shop_collection.insert_one(data)

        embed = discord.Embed(
            title="\u2705 Role Configured",
            description=f"**{role.mention}** is now purchasable in the shop.",
            color=discord.Color.green(),
        )
        embed.add_field(name="Price", value=f"{price} {token}", inline=True)
        embed.add_field(name="Duration", value=f"{duration_hours}h" if duration_hours else "Permanent", inline=True)
        embed.add_field(name="Supply", value=f"{max_supply}" if max_supply else "Unlimited", inline=True)
        if tier:
            embed.add_field(name="Tier", value=tier.capitalize(), inline=True)
        if description:
            embed.add_field(name="Description", value=description, inline=False)
        await ctx.send(embed=embed)

    @commands.command(name="roleremove", description="Remove a role from the shop")
    @app_commands.describe(role="The role to remove from the shop")
    @commands.has_permissions(administrator=True)
    async def roleremove(self, ctx, role: discord.Role):
        result = self.shop_collection.delete_one({
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if result.deleted_count:
            await ctx.send(f"\u274c **{role.name}** removed from the shop.", ephemeral=True)
        else:
            await ctx.send("That role is not in the shop.", ephemeral=True)

    # ─── SHOP ─────────────────────────────────────────────────────

    @commands.hybrid_command(name="roleshop", description="Browse purchasable roles")
    async def roleshop(self, ctx):
        view = RoleShopView(self, ctx.guild.id)
        view._load_roles()
        await ctx.send(embed=view._build_embed(), view=view)

    # ─── BUY ROLE ─────────────────────────────────────────────────

    @commands.hybrid_command(name="buyrole", description="Purchase a role from the shop")
    @app_commands.describe(role="The role to purchase", duration_hours="Override duration (optional)")
    async def buyrole(self, ctx, role: discord.Role, duration_hours: Optional[int] = None):
        config = self.shop_collection.find_one({
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if not config:
            await ctx.send("That role is not available in the shop.", ephemeral=True)
            return

        user_id = str(ctx.author.id)

        if self._has_role(ctx.author, role.id):
            await ctx.send("You already have this role.", ephemeral=True)
            return

        max_supply = config.get("max_supply", 0)
        if max_supply > 0 and config.get("current_supply", 0) >= max_supply:
            await ctx.send("This role has reached its maximum supply.", ephemeral=True)
            return

        price = config["price"]
        token = config["token_symbol"]

        discount = self._get_tier_discount(ctx.guild, ctx.author.id, config.get("tier"))
        final_price = max(0.01, price - discount)

        bal = self._get_user_balance(user_id, token)
        if bal < final_price:
            await ctx.send(f"Insufficient balance. You need {final_price:.4f} {token}, you have {bal:.4f}.", ephemeral=True)
            return

        duration = duration_hours if duration_hours else config.get("duration_hours", 0)
        expires_at = None
        if duration > 0:
            expires_at = datetime.now(timezone.utc) + timedelta(hours=duration)

        if not self._deduct(user_id, token, final_price):
            await ctx.send("Transaction failed. Insufficient balance.", ephemeral=True)
            return

        await ctx.author.add_roles(role, reason=f"Purchased role for {final_price} {token}")

        record = {
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id),
            "role_name": role.name,
            "purchased_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": expires_at.isoformat() if expires_at else None,
            "cost": final_price,
            "token_symbol": token,
            "is_subscription": False,
        }
        self.user_roles_collection.insert_one(record)

        if max_supply > 0:
            self.shop_collection.update_one(
                {"_id": config["_id"]},
                {"$inc": {"current_supply": 1}}
            )

        embed = discord.Embed(
            title="\u2705 Role Purchased!",
            description=f"You now have **{role.mention}**",
            color=role.color if role.color.value else discord.Color.green(),
        )
        embed.add_field(name="Price", value=f"{final_price:.4f} {token}", inline=True)
        if discount > 0:
            embed.add_field(name="Tier Discount", value=f"-{discount:.4f} {token}", inline=True)
        if expires_at:
            embed.add_field(name="Expires", value=f"<t:{int(expires_at.timestamp())}:R>", inline=True)
        else:
            embed.add_field(name="Duration", value="Permanent", inline=True)

        await ctx.send(embed=embed)

    # ─── SUBSCRIPTION ─────────────────────────────────────────────

    @commands.hybrid_command(name="subscribe", description="Subscribe to a role with auto-renewal")
    @app_commands.describe(role="The role to subscribe to")
    async def subscribe(self, ctx, role: discord.Role):
        config = self.shop_collection.find_one({
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if not config:
            await ctx.send("That role is not available in the shop.", ephemeral=True)
            return

        duration = config.get("duration_hours", 0)
        if duration <= 0:
            await ctx.send("Permanent roles cannot be subscribed to. Use `/buyrole` instead.", ephemeral=True)
            return

        user_id = str(ctx.author.id)

        existing_sub = self.subscriptions_collection.find_one({
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if existing_sub:
            await ctx.send("You already have an active subscription for this role.", ephemeral=True)
            return

        price = config["price"]
        token = config["token_symbol"]
        discounted = price * (1 - SUBSCRIPTION_DISCOUNT)

        if not self._deduct(user_id, token, discounted):
            await ctx.send(f"Insufficient balance. First payment: {discounted:.4f} {token}.", ephemeral=True)
            return

        await ctx.author.add_roles(role, reason=f"Subscribed for {discounted} {token} (auto-renew)")

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=duration)

        record = {
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id),
            "role_name": role.name,
            "purchased_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "cost": discounted,
            "token_symbol": token,
            "is_subscription": True,
        }
        self.user_roles_collection.insert_one(record)

        sub_record = {
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id),
            "next_billing": expires_at.isoformat(),
            "billing_interval_hours": duration,
            "token_symbol": token,
            "price": price,
        }
        self.subscriptions_collection.insert_one(sub_record)

        embed = discord.Embed(
            title="\U0001f4cb Subscription Active!",
            description=f"You are now subscribed to **{role.mention}** ({discounted:.4f} {token}/{duration}h)",
            color=discord.Color.blue(),
        )
        embed.add_field(name="Next Billing", value=f"<t:{int(expires_at.timestamp())}:R>", inline=True)
        embed.add_field(name="Discount Applied", value=f"-{SUBSCRIPTION_DISCOUNT*100:.0f}%", inline=True)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="unsubscribe", description="Cancel a role subscription")
    @app_commands.describe(role="The role to unsubscribe from")
    async def unsubscribe(self, ctx, role: discord.Role):
        user_id = str(ctx.author.id)
        result = self.subscriptions_collection.delete_one({
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if result.deleted_count:
            await ctx.send(f"\u274c Subscription for **{role.name}** cancelled. You keep the role until it expires.", ephemeral=True)
        else:
            await ctx.send("You don't have an active subscription for that role.", ephemeral=True)

    # ─── GIFT ROLE ────────────────────────────────────────────────

    @commands.hybrid_command(name="giftrole", description="Gift a role to another user")
    @app_commands.describe(user="The user to gift the role to", role="The role to gift")
    async def giftrole(self, ctx, user: discord.Member, role: discord.Role):
        config = self.shop_collection.find_one({
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if not config:
            await ctx.send("That role is not in the shop.", ephemeral=True)
            return

        if user.bot:
            await ctx.send("Cannot gift roles to bots.", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        price = config["price"]
        token = config["token_symbol"]

        if not self._deduct(user_id, token, price):
            await ctx.send(f"Insufficient balance. You need {price:.4f} {token}.", ephemeral=True)
            return

        await user.add_roles(role, reason=f"Gifted by {ctx.author}")

        record = {
            "user_id": str(user.id),
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id),
            "role_name": role.name,
            "purchased_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": None,
            "cost": price,
            "token_symbol": token,
            "gifted_by": str(ctx.author.id),
            "is_subscription": False,
        }
        self.user_roles_collection.insert_one(record)

        embed = discord.Embed(
            title="\U0001f381 Role Gifted!",
            description=f"{ctx.author.mention} gifted **{role.mention}** to {user.mention}",
            color=discord.Color.gold(),
        )
        embed.add_field(name="Cost", value=f"{price:.4f} {token}", inline=True)
        await ctx.send(embed=embed)

    # ─── BUY COLOR ────────────────────────────────────────────────

    @commands.hybrid_command(name="buycolor", description="Purchase a custom-colored role")
    @app_commands.describe(hex_color="Hex color code (e.g. #FF5733)", price="Price in tokens", token="Token symbol")
    async def buycolor(self, ctx, hex_color: str, price: float = 5.0, token: str = "NOVO"):
        color = self._hex_to_color(hex_color)
        if not color:
            await ctx.send("Invalid hex color. Use format like `#FF5733`.", ephemeral=True)
            return

        user_id = str(ctx.author.id)
        token = token.upper()

        if not self._deduct(user_id, token, price):
            await ctx.send(f"Insufficient balance. You need {price:.4f} {token}.", ephemeral=True)
            return

        role_name = f"Color-{ctx.author.name}"
        existing = discord.utils.get(ctx.guild.roles, name=role_name)
        if existing:
            await existing.edit(color=color, reason=f"Color change by {ctx.author}")
            role = existing
        else:
            role = await ctx.guild.create_role(
                name=role_name,
                color=color,
                reason=f"Custom color for {ctx.author}",
                hoist=False,
                mentionable=False,
            )
            await ctx.author.add_roles(role)

        embed = discord.Embed(
            title="\U0001f3a8 Custom Color Purchased!",
            description=f"You got **{role.mention}**",
            color=color,
        )
        embed.add_field(name="Cost", value=f"{price:.4f} {token}", inline=True)
        embed.add_field(name="Color", value=hex_color, inline=True)
        await ctx.send(embed=embed)

    # ─── SELL ROLE ────────────────────────────────────────────────

    @commands.hybrid_command(name="sellrole", description="Sell back a purchased role for a partial refund")
    @app_commands.describe(role="The role to sell back")
    async def sellrole(self, ctx, role: discord.Role):
        user_id = str(ctx.author.id)
        record = self.user_roles_collection.find_one({
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id),
        })
        if not record:
            await ctx.send("You don't own this role or it wasn't purchased through the shop.", ephemeral=True)
            return

        if not self._has_role(ctx.author, role.id):
            await ctx.send("You don't have this role.", ephemeral=True)
            return

        purchase_time = datetime.fromisoformat(record["purchased_at"])
        if datetime.now(timezone.utc) - purchase_time < timedelta(hours=24):
            await ctx.send("You can only sell back roles after 24 hours from purchase.", ephemeral=True)
            return

        refund = record["cost"] * REFUND_RATE
        token = record["token_symbol"]

        await ctx.author.remove_roles(role, reason=f"Sold back for {refund:.4f} {token}")
        self._credit(user_id, token, refund)

        self.user_roles_collection.delete_one({"_id": record["_id"]})

        sub = self.subscriptions_collection.find_one({
            "user_id": user_id,
            "guild_id": str(ctx.guild.id),
            "role_id": str(role.id)
        })
        if sub:
            self.subscriptions_collection.delete_one({"_id": sub["_id"]})

        embed = discord.Embed(
            title="\U0001f4b0 Role Sold Back",
            description=f"**{role.mention}** removed. You received **{refund:.4f} {token}** ({REFUND_RATE*100:.0f}% refund).",
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)

    # ─── MY ROLES ─────────────────────────────────────────────────

    @commands.hybrid_command(name="myroles", description="View your purchased roles")
    async def myroles(self, ctx):
        user_id = str(ctx.author.id)
        records = list(self.user_roles_collection.find({
            "user_id": user_id,
            "guild_id": str(ctx.guild.id)
        }))

        if not records:
            await ctx.send("You haven't purchased any roles yet. Use `/roleshop` to browse.", ephemeral=True)
            return

        embed = discord.Embed(
            title="\U0001f4cb Your Roles",
            color=discord.Color.blue(),
        )
        for r in records:
            role_id = int(r["role_id"])
            role = ctx.guild.get_role(role_id)
            name = role.mention if role else r.get("role_name", "Unknown")
            expires = r.get("expires_at")
            status = self._format_remaining(datetime.fromisoformat(expires)) if expires else "Permanent"
            gifted = r.get("gifted_by")
            extra = f" (gifted by <@{gifted}>)" if gifted else ""
            embed.add_field(name=name, value=f"{status}{extra}", inline=False)

        await ctx.send(embed=embed)

    # ─── ROLES GUIDE ──────────────────────────────────────────────

    @commands.command(name="rolesguide", description="Guide for setting up and managing the role shop")
    async def rolesguide(self, ctx):
        embed = discord.Embed(
            title="\U0001f4d6 Role Shop Guide",
            description="Complete guide for server admins to configure and manage the role shop.",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="\U0001f6e0\ufe0f Setup",
            value=(
                "**1.** Create a role in Server Settings.\n"
                "**2.** Use `/rolesetup` to add it to the shop:\n"
                "   `role`: The role to sell\n"
                "   `price`: Cost in tokens\n"
                "   `token`: Token symbol (NOVO, WAX, etc.)\n"
                "   `duration_hours`: 0 for permanent, or hours until expiry\n"
                "   `max_supply`: 0 for unlimited, or max purchases\n"
                "   `tier`: bronze/silver/gold/platinum/diamond (for discounts)\n"
                "   `description`: Text shown in `/roleshop`"
            ),
            inline=False,
        )
        embed.add_field(
            name="\U0001f6cd\ufe0f Shop Commands",
            value=(
                "**`/roleshop`** \u2014 Browse available roles\n"
                "**`/buyrole <role>`** \u2014 Purchase a role\n"
                "**`/subscribe <role>`** \u2014 Auto-renew subscription (10% discount)\n"
                "**`/unsubscribe <role>`** \u2014 Cancel subscription\n"
                "**`/giftrole <user> <role>`** \u2014 Gift a role to someone\n"
                "**`/buycolor <hex> [price] [token]`** \u2014 Custom color role\n"
                "**`/sellrole <role>`** \u2014 Sell back for 50% refund\n"
                "**`/myroles`** \u2014 View your roles"
            ),
            inline=False,
        )
        embed.add_field(
            name="\U0001f4a1 Features",
            value=(
                "\u2022 **Tier Discounts:** Holding a lower-tier role gives a discount on higher tiers\n"
                "\u2022 **Limited Supply:** Roles with `max_supply` show \"X/Y sold\" in the shop\n"
                "\u2022 **Subscriptions:** Auto-renewal with 10% discount on each billing cycle\n"
                "\u2022 **Refund:** Sell back any purchased role within 24h+ for 50% back\n"
                "\u2022 **Color Roles:** Users can create custom color roles with `/buycolor`"
            ),
            inline=False,
        )
        embed.set_footer(text="DTEMPEST Role Shop System")
        await ctx.send(embed=embed)

    # ─── BACKGROUND TASKS ─────────────────────────────────────────

    @tasks.loop(minutes=15)
    async def _check_expired(self):
        now = datetime.now(timezone.utc).isoformat()
        expired = list(self.user_roles_collection.find({
            "expires_at": {"$ne": None, "$lte": now}
        }))
        for record in expired:
            try:
                guild = self.bot.get_guild(int(record["guild_id"]))
                if not guild:
                    continue
                role = guild.get_role(int(record["role_id"]))
                member = guild.get_member(int(record["user_id"]))
                if member and role and role in member.roles:
                    await member.remove_roles(role, reason="Role expired")
                    logger.info(f"Removed expired role {role.name} from {member}")
            except Exception as e:
                logger.error(f"Error removing expired role: {e}")

            self.user_roles_collection.update_one(
                {"_id": record["_id"]},
                {"$set": {"expired": True}}
            )

    @tasks.loop(hours=1)
    async def _process_billing(self):
        now = datetime.now(timezone.utc)
        due = list(self.subscriptions_collection.find({
            "next_billing": {"$lte": now.isoformat()}
        }))
        for sub in due:
            try:
                user_id = sub["user_id"]
                price = sub["price"]
                token = sub["token_symbol"]
                guild_id = sub["guild_id"]
                role_id = sub["role_id"]

                if self._deduct(user_id, token, price):
                    new_expiry = now + timedelta(hours=sub["billing_interval_hours"])
                    self.subscriptions_collection.update_one(
                        {"_id": sub["_id"]},
                        {"$set": {"next_billing": new_expiry.isoformat()}}
                    )
                    self.user_roles_collection.update_one(
                        {
                            "user_id": user_id,
                            "guild_id": guild_id,
                            "role_id": role_id
                        },
                        {"$set": {"expires_at": new_expiry.isoformat()}}
                    )
                    logger.info(f"Role subscription renewed for user {user_id}, role {role_id}")
                else:
                    guild = self.bot.get_guild(int(guild_id))
                    if guild:
                        role = guild.get_role(int(role_id))
                        member = guild.get_member(int(user_id))
                        if member and role and role in member.roles:
                            await member.remove_roles(role, reason="Subscription payment failed")

                    self.subscriptions_collection.delete_one({"_id": sub["_id"]})
                    logger.info(f"Subscription cancelled for user {user_id}, role {role_id} (payment failed)")
            except Exception as e:
                logger.error(f"Billing error: {e}")


async def setup(bot):
    await bot.add_cog(RolesCog(bot))
