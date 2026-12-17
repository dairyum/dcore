import asyncio
import logging

import discord
from pymongo.errors import PyMongoError

from tools.nft_actions import interaction_context


class OnboardingView(discord.ui.View):
    def __init__(self, bot, user_id, deposit):
        super().__init__(timeout=300)
        self.user_id = user_id
        self.deposit = deposit
        self.tokens = {}
        for token in bot.tokens:
            network = token.get("blockchain", "").lower()
            if network in deposit.handlers and token.get("symbol"):
                self.tokens.setdefault(network, {})[token["symbol"]] = token
        if self.tokens:
            selector = discord.ui.Select(placeholder="Choose a deposit network", options=[
                discord.SelectOption(label=network.upper(), value=network)
                for network in sorted(self.tokens)[:25]
            ])
            selector.callback = self.choose_network
            self.add_item(selector)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open your own /help menu to start.", ephemeral=True)
        return False

    async def choose_network(self, interaction):
        network = interaction.data["values"][0]
        tokens = self.tokens[network]
        options = discord.ui.Select(placeholder=f"Choose a token on {network.upper()}", options=[
            discord.SelectOption(label=symbol[:100], value=symbol)
            for symbol in sorted(tokens)[:25]
        ])

        async def choose_token(click):
            if click.user.id != self.user_id:
                await click.response.send_message("Open your own /help menu to start.", ephemeral=True)
                return
            symbol = options.values[0]
            await click.response.defer(ephemeral=True, thinking=True)
            ctx = interaction_context(click)
            token = tokens[symbol]
            # Use the selected network's handler directly for symbols shared by several chains.
            from cogs.deposit import DepositButtonsView
            from tools.deposit_ui import send_deposit_card
            try:
                address, extra = await self.deposit.handlers[network].generate_address(str(self.user_id))
            except ValueError as exc:
                await ctx.send(str(exc), ephemeral=True)
                return
            if not address:
                await ctx.send("Could not prepare your deposit details. Try again later.", ephemeral=True)
                return
            embed = self.deposit._build_deposit_embed(network, symbol, address, extra, token)
            embed.add_field(name="Try next", value="`/balance` to see your wallet · `/faucet` to claim a reward · `/nft balance` to see your NFTs.", inline=False)
            view = DepositButtonsView(click.user, network, symbol, address, extra, bot=click.client)
            await send_deposit_card(ctx, embed, view)
            try:
                await asyncio.to_thread(click.client.wallets_collection.update_one, {"user_id": str(self.user_id)},
                                        {"$set": {"deposit_ready": True}})
            except PyMongoError:
                logging.getLogger(__name__).warning("Could not record wallet onboarding progress", exc_info=True)

        options.callback = choose_token
        view = discord.ui.View(timeout=300)
        view.add_item(options)
        await interaction.response.edit_message(embed=discord.Embed(
            title="Choose your token",
            description=f"Your deposit details will be prepared on **{network.upper()}**. If a token isn't listed, open `/deposit`.",
        ), view=view)


async def show_onboarding(interaction):
    deposit = interaction.client.get_cog("Deposit")
    if not deposit:
        await interaction.response.send_message("Wallet setup is unavailable right now.", ephemeral=True)
        return
    view = OnboardingView(interaction.client, interaction.user.id, deposit)
    embed = discord.Embed(title="Start with DCORE", description=
        "**1. Choose a network** below. Match the network you plan to send from.\n"
        "**2. Choose a token** to create or retrieve your deposit address and any required memo.\n"
        "**3. Try your wallet** with `/balance`, claim a reward with `/faucet` or browse `/nft balance`.\n\n"
        "If you already have an external WAX account, use `/register` to link it.")
    await interaction.response.send_message(embed=embed, view=view if view.children else None, ephemeral=True)
