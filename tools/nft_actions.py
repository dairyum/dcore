"""Shared Discord controls and transactional NFT operations."""
import asyncio
from types import SimpleNamespace

import discord
from pymongo.errors import OperationFailure

from tools.nft_gallery import listing_price


class NFTActionError(Exception):
    pass


async def transaction(db, operation):
    def run():
        with db.client.start_session() as session:
            return session.with_transaction(operation)
    try:
        return await asyncio.to_thread(run)
    except OperationFailure as exc:
        if exc.code in (20, 263, 303):
            raise NFTActionError("This action requires a MongoDB replica set with transactions.") from exc
        raise


def asset_ids(raw):
    ids = [value.strip() for value in raw.split(",")]
    if not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids) or any(
        not value.isascii() or not value.isdigit() or len(value) > 20 for value in ids
    ):
        raise NFTActionError("Enter 1–20 distinct NFT IDs separated by commas.")
    return ids


class ActionConfirm(discord.ui.View):
    def __init__(self, user_id):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.accepted = False

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("This confirmation belongs to another user.", ephemeral=True)
        return False

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        await interaction.response.edit_message(content="Confirmed.", embed=None, view=None)
        self.accepted = True
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        await interaction.response.edit_message(content="Cancelled.", embed=None, view=None)
        self.stop()


async def confirm(ctx, embed):
    view = ActionConfirm(ctx.author.id)
    msg = await ctx.send(embed=embed, view=view, ephemeral=True)
    if await view.wait():
        try:
            await msg.edit(content="Confirmation expired.", embed=None, view=None)
        except discord.HTTPException:
            pass
    return view.accepted


def interaction_context(interaction):
    async def send(*args, **kwargs):
        return await interaction.followup.send(*args, wait=True, **kwargs)
    return SimpleNamespace(author=interaction.user, guild=interaction.guild,
                           channel=interaction.channel, send=send)


class StorePanel(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="View Store", custom_id="nft:store:open", style=discord.ButtonStyle.primary)
    async def open_store(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog._show_nft_store(interaction_context(interaction))


class StoreBuy(discord.ui.Select):
    def __init__(self, cog, listings):
        self.cog = cog
        self.snapshots = {str(nft["asset_id"]): nft for nft in listings}
        super().__init__(placeholder="View NFT & price", options=[
            discord.SelectOption(label=f"{i}. {nft.get('name') or 'NFT'}"[:100], value=asset_id,
                description=f"{listing_price(nft)} · Mint #{nft.get('mint') or '—'} · ID {asset_id}"[:100])
            for i, (asset_id, nft) in enumerate(self.snapshots.items(), 1)
        ], row=0)

    async def callback(self, interaction):
        asset_id = self.values[0]
        listing = self.snapshots[asset_id]
        await interaction.response.defer(ephemeral=True, thinking=True)
        embed, file = await self.cog._store_payload([listing])
        view = discord.ui.View(timeout=120)
        buy = discord.ui.Button(label="Buy", style=discord.ButtonStyle.success)

        async def checkout(button_interaction):
            if button_interaction.user.id != interaction.user.id:
                await button_interaction.response.send_message("Open your own listing preview.", ephemeral=True)
                return
            await button_interaction.response.defer(ephemeral=True, thinking=True)
            view.stop()
            await self.cog._buy_nft(interaction_context(button_interaction), asset_id, listing)

        buy.callback = checkout
        view.add_item(buy)
        await self.cog._send_store(interaction_context(interaction), embed, file, view)


class GiftRecipient(discord.ui.UserSelect):
    def __init__(self, cog, asset_id):
        super().__init__(placeholder="Choose the recipient…")
        self.cog = cog
        self.asset_id = asset_id

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog._gift_nft(interaction_context(interaction), self.asset_id, self.values[0])


class RaffleJoin(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Enter NFT Raffle", custom_id="nft:multi:join", style=discord.ButtonStyle.success)
    async def join(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog._join_multi_raffle(interaction)
