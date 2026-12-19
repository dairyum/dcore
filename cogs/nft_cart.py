"""Text-only NFT cart checkout and read-only profile preview."""
import asyncio
from decimal import Decimal
from io import BytesIO
import logging
import time
from types import SimpleNamespace

import discord
from discord.ext import commands
from pymongo.errors import PyMongoError

from tools.creator_profile import creator_profile
from tools.help_branding import DASHBOARD_URL
from tools.nft_actions import NFTActionError, transaction
from tools.nft_cart import CartChanged, buy_cart, change_cart, inspect_cart, parse_assets
from tools.nft_gallery import GALLERY_COLOR, GalleryMedia
from tools.nft_marketplace import showcase
from tools.nft_preview import draw_visibility
from tools.nft_listing_rules import ListingRuleError
from tools.nft_web_market import MarketError

log = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()
CHECKOUT_SECONDS = 120


async def send_card(send, embed, artwork=None, *, filename, alt, view=None):
    if artwork is None:
        return await send(embed=embed, view=view, allowed_mentions=NO_MENTIONS)
    stream = BytesIO(artwork) if isinstance(artwork, bytes) else artwork
    file = discord.File(stream, filename=filename, description=alt[:1024])
    embed.set_image(url=f"attachment://{filename}")
    try:
        return await send(embed=embed, view=view, file=file, allowed_mentions=NO_MENTIONS)
    except discord.HTTPException as exc:
        if exc.status not in (400, 403, 413):
            raise
        embed.set_image(url=None)
        return await send(embed=embed, view=view, allowed_mentions=NO_MENTIONS)
    finally:
        file.close()
        stream.close()


class CheckoutView(discord.ui.View):
    def __init__(self, cog, uid, checkout):
        super().__init__(timeout=CHECKOUT_SECONDS)
        self.cog, self.uid, self.checkout = cog, uid, checkout
        self.expires = time.monotonic() + CHECKOUT_SECONDS
        self.lock = asyncio.Lock()
        self.completed = False

    async def interaction_check(self, interaction):
        if str(interaction.user.id) == self.uid:
            return True
        await interaction.response.send_message("Open your own cart to purchase.", ephemeral=True)
        return False

    @discord.ui.button(label="Confirm purchase", style=discord.ButtonStyle.success)
    async def pay(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            if self.completed or time.monotonic() >= self.expires:
                return await interaction.followup.send("This confirmation is closed. Open .cart to continue.", ephemeral=True)
            try:
                receipt = await transaction(self.cog.bot.db, lambda session: buy_cart(self.cog.bot.db, self.checkout, session))
            except CartChanged as exc:
                self.completed = True
                await interaction.followup.send(str(exc), ephemeral=True)

                async def send(*args, **kwargs):
                    return await interaction.followup.send(*args, ephemeral=True, **kwargs)

                updated = SimpleNamespace(author=interaction.user, guild=None, send=send, clean_prefix=".")
                await self.cog.show_cart(updated, coupon=self.checkout.get("coupon"), fallback=True)
                return
            except MarketError as exc:
                self.completed = True
                await interaction.followup.send(str(exc), ephemeral=True)
                return
            except (NFTActionError, PyMongoError):
                log.warning("Cart transaction could not be confirmed", exc_info=True)
                await interaction.followup.send("Checkout could not be verified. Check .wallet_history, then retry this same confirmation.",
                                                ephemeral=True)
                return
            self.completed = True
            await interaction.followup.send(
                f"Purchased **{len(receipt['items'])} NFT(s)** for **{receipt['total']} {receipt['token']}**.\n"
                f"Cart receipt: `{receipt['_id']}`\n"
                + "\n".join(f"`{asset}` · `{sale}`" for asset, sale in zip(receipt["items"], receipt["sales"])),
                ephemeral=True, allowed_mentions=NO_MENTIONS,
            )


class NFTCart(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.gallery = GalleryMedia(None)

    def market_cog(self):
        return self.bot.get_cog("NFTWallet")

    @staticmethod
    def dm(ctx):
        return ctx.author.send if ctx.guild else ctx.send

    async def reply(self, ctx, text):
        try:
            await self.dm(ctx)(text, allowed_mentions=NO_MENTIONS)
        except discord.Forbidden:
            if ctx.guild:
                await ctx.send("I couldn't send a DM. Open a DM with me to use this command.")

    async def show_cart(self, ctx, *, coupon=None, fallback=False):
        uid = str(ctx.author.id)
        try:
            rows, unavailable, checkout, total = await asyncio.to_thread(inspect_cart, self.bot.db, uid, coupon=coupon)
        except ListingRuleError as exc:
            await self.reply(ctx, str(exc) + " Use .cart to review regular prices.")
            if fallback:
                await self.show_cart(ctx)
            return
        except PyMongoError:
            return await self.reply(ctx, "The NFT market is temporarily unavailable.")
        embed = discord.Embed(title="DCORE · NFT cart", color=GALLERY_COLOR)
        if not rows and not unavailable:
            embed.description = f"Your cart is empty. Add assets from the market with `{ctx.clean_prefix}cart add ASSET_ID`."
        elif checkout:
            token = rows[0]["list_token"]
            embed.description = f"**Total: {total:f} {token}** · {len(rows)} of 5 slots used"
            if coupon:
                regular = sum(Decimal(str(row["list_price"])) for row in rows)
                embed.description += f"\nCoupon `{coupon}` · Discount **{regular - total:f} {token}**"
            embed.set_footer(text="Quote valid for 2 minutes · Items stay available to other buyers until you pay")
        else:
            embed.description = "Remove unavailable items or items priced in a different token before checkout."
        cards, alt = [], []
        for row in rows:
            original = Decimal(str(row["list_price"]))
            current = Decimal(row.get("cart_price", str(original)))
            price = f"{current:f} {row['list_token']}"
            discount = f" (was {original:f})" if current != original else ""
            details = f"{price}{discount} · Seller ID `{row['user_id']}` · Asset `{row['asset_id']}`"
            name = str(row.get("name") or "NFT")[:90]
            embed.add_field(name=name, value=details, inline=False)
            alt.append(f"{name} · {details}")
            cards.append({"nft": row, "price": price})
        if unavailable:
            ids = " ".join(unavailable)
            embed.add_field(name="Unavailable", value=f"`{ctx.clean_prefix}cart remove {ids}`", inline=False)
        image = None
        if cards:
            nft = self.market_cog()
            try:
                gallery = nft.gallery if nft and nft.gallery is not None else self.gallery
                image = await gallery.render(cards, 0, 1, market=True, heading="NFT cart")
            except Exception:
                log.exception("NFT cart artwork could not be rendered")
        try:
            await send_card(self.dm(ctx), embed, image, filename="dcore-nft-cart.jpg", alt=" | ".join(alt),
                            view=CheckoutView(self, uid, checkout) if checkout else None)
        except discord.Forbidden:
            if ctx.guild:
                await ctx.send("I couldn't send a DM. Open a DM with me to view your cart.")

    @commands.group(name="cart", invoke_without_command=True)
    async def cart(self, ctx):
        """Show your private NFT cart and the latest total."""
        await self.show_cart(ctx)

    async def _change(self, ctx, action, text=""):
        try:
            assets = parse_assets(text) if action != "clear" else ()
            await asyncio.to_thread(change_cart, self.bot.db, str(ctx.author.id), action, assets)
        except MarketError as exc:
            return await self.reply(ctx, str(exc))
        except PyMongoError:
            return await self.reply(ctx, "The NFT cart is temporarily unavailable.")
        await self.show_cart(ctx)

    async def add_from_market(self, interaction, assets):
        try:
            ids = parse_assets(" ".join(assets))
            await asyncio.to_thread(change_cart, self.bot.db, str(interaction.user.id), "add", ids)
        except MarketError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)
        except PyMongoError:
            return await interaction.followup.send("The cart is temporarily unavailable.", ephemeral=True)
        await interaction.followup.send("Selection saved. Open .cart to review the total before buying.", ephemeral=True)

    @cart.command(name="add")
    async def add(self, ctx, *, assets: str):
        """Add NFT asset IDs, separated by spaces or commas."""
        await self._change(ctx, "add", assets)

    @cart.command(name="remove", aliases=["rm"])
    async def remove(self, ctx, *, assets: str):
        """Remove items by asset ID."""
        await self._change(ctx, "remove", assets)

    @cart.command(name="clear")
    async def clear(self, ctx):
        """Empty the cart without making any payments."""
        await self._change(ctx, "clear")

    @cart.command(name="receipt")
    async def receipt(self, ctx, reference: str):
        """Look up a completed cart purchase belonging to you."""
        row = await asyncio.to_thread(self.bot.db["nft_cart_receipts"].find_one,
                                      {"_id": reference[:64], "buyer": str(ctx.author.id)})
        if not row:
            return await self.reply(ctx, "No completed cart purchase with that reference was found for you.")
        await self.reply(ctx, f"Cart receipt `{row['_id']}` · **{row['total']} {row['token']}**\n" +
                         "\n".join(f"`{asset}` · `{sale}`" for asset, sale in zip(row["items"], row["sales"])))

    @commands.command(name="preview", aliases=["profile_preview"])
    async def preview(self, ctx, audience: str = "here"):
        """Preview your publicly visible NFT profile privately."""
        if audience not in {"here", "outside"}:
            return await self.reply(ctx, f"Use `{ctx.clean_prefix}preview` or `{ctx.clean_prefix}preview outside`.")
        uid = str(ctx.author.id)
        outside = audience == "outside" or ctx.guild is None
        name = (ctx.author.global_name or ctx.author.name) if outside else ctx.author.display_name
        title = "Outside this server" if outside else "In this server"
        db = self.bot.db
        embed = discord.Embed(title="DCORE · NFT profile preview", description=f"**{name}** · {title}", color=GALLERY_COLOR)
        visibility = await asyncio.to_thread(db["nft_showcases"].find_one, {"_id": uid}, {"public": 1})
        visible = bool((visibility or {}).get("public"))
        if visible:
            total, listed, counts, badges = await asyncio.to_thread(showcase, db, uid)
            info = f"{total} NFTs · {len(counts)} collections · {listed} listed"
            embed.add_field(name="Discord showcase",
                value=info + "\n**Badges** · " + (" · ".join(badges) or "None")
                + "\n**Top collections** · " + (" · ".join(f"{k} ({n})" for k, n in counts.most_common(5)) or "None"),
                inline=False)
        else:
            info = "Collection totals, badges and top collections are hidden"
            embed.add_field(name="Discord showcase", value="Private. Other members see no showcase details.", inline=False)
        panels = [("Discord showcase", visible, info)]

        creator = await asyncio.to_thread(creator_profile, db, uid, 1)
        view = discord.ui.View()
        if creator:
            count = len(creator["listings"])
            displayed = f"{count}+" if creator["has_more"] else str(count)
            info = f"{displayed} active listings · {len(creator['raffles'])} public raffles"
            listings = " · ".join(row["name"][:40] for row in creator["listings"][:4])
            embed.add_field(name="Web creator page", value=f"**{creator['creator']['name']}** · {info}"
                            + (f"\nListings include {listings}" if listings else ""), inline=False)
            view.add_item(discord.ui.Button(label="Open public page", url=f"{DASHBOARD_URL.rstrip('/')}/creators/{uid}"))
        else:
            info = "Your creator page and raffles are hidden here"
            embed.add_field(name="Web creator page", value="Private. The public page is unavailable.", inline=False)
        panels.append(("Web creator page", bool(creator), info))

        nft = self.market_cog()
        passport = await nft.passport_card(uid, name) if nft else None
        if passport:
            for field in passport.fields:
                embed.add_field(name=f"Passport · {field.name}", value=field.value, inline=False)
            if passport.description:
                embed.add_field(name="NovoPangea passport", value=passport.description, inline=False)
            info = f"{len(passport.fields)} visible fields"
        else:
            info = "Passport sections are hidden" if nft else "Passport preview unavailable"
            embed.add_field(name="NovoPangea passport", value=info, inline=False)
        panels.append(("NovoPangea passport", bool(passport), info))
        supported = self.bot.get_cog("SupportedCog")
        registered = await supported.registered_commands() if supported and hasattr(supported, "registered_commands") else {}
        settings = ("nft profile", "nft store profile", "nft passport privacy")
        links = [f"</{command}:{registered['nft']}>" if "nft" in registered else f"`/{command}`"
                 for command in settings]
        embed.add_field(name="Privacy settings", value=" · ".join(links), inline=False)
        embed.set_footer(text="Visibility settings are global. Others see the same sections outside this server.")
        image = await asyncio.to_thread(draw_visibility, name, title, panels)
        try:
            await send_card(self.dm(ctx), embed, image, filename="dcore-profile-preview.jpg",
                            alt=" | ".join(f"{label}: {summary}" for label, _, summary in panels),
                            view=view if view.children else None)
        except discord.Forbidden:
            if ctx.guild:
                await ctx.send("I couldn't send a DM. Open a DM with me to view your profile privately.")


async def setup(bot):
    await bot.add_cog(NFTCart(bot))
