"""Private next steps for the member who opened /help."""
import asyncio

import discord

from tools.onboarding import show_onboarding
from tools.operation_receipts import ReceiptButton


async def show_resume(interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    bot, owner = interaction.client, str(interaction.user.id)
    guild = interaction.guild
    checklist = bot.get_cog("CommunityChecklist") if guild else None

    def read():
        operation = bot.db["wallet_operation_receipts"].find_one({
            "user_id": owner, "kind": {"$in": ["withdrawal", "withdraw"]}, "status": {"$in": ["processing", "pending", "review"]},
        }, sort=[("created", -1)])
        ticket_query = {"user_id": owner, "status": "open"}
        if guild:
            ticket_query["guild_id"] = str(guild.id)
        ticket = bot.db["tickets"].find_one(ticket_query, {"guild_id": 1, "channel_id": 1})
        wallet = bot.wallets_collection.find_one({"user_id": owner}, {"_id": 0, "address": 1, "deposit_ready": 1,
            "wax_account": 1, "evm_address": 1, "solana_address": 1, "nano_address": 1,
            "banano_account": 1, "tron_address": 1, "xrp_address": 1, "stellar_address": 1,
            "ltc_address": 1, "ton_address": 1, "doge_address": 1})
        community_checklist = checklist and bot.db["community_checklists"].find_one(
            {"_id": str(guild.id), "enabled": True}, {"_id": 1})
        return operation, ticket, wallet, community_checklist

    operation, ticket, wallet, community_checklist = await asyncio.to_thread(read)
    view = discord.ui.View(timeout=300)
    steps = []
    if operation:
        steps.append("**Withdrawal pending** · Check its receipt for the latest status.")
        view.add_item(ReceiptButton(operation["_id"]))
    if ticket:
        steps.append("**Support ticket open** · Continue the conversation with the staff.")
        view.add_item(discord.ui.Button(label="Open ticket",
            url=f"https://discord.com/channels/{ticket['guild_id']}/{ticket['channel_id']}"))
    if community_checklist:
        steps.append("**Server checklist** · Review the welcome steps and your progress privately.")
        welcome = discord.ui.Button(label="Open server checklist")

        async def open_checklist(click):
            if click.user.id != interaction.user.id or click.guild_id != guild.id:
                await click.response.send_message("Open your own /help menu in this server.", ephemeral=True)
                return
            await checklist.show_for_interaction(click)

        welcome.callback = open_checklist
        view.add_item(welcome)
    if not wallet or not any(wallet.values()):
        steps.append("**Wallet setup** · Choose a network and prepare your deposit details.")
        setup = discord.ui.Button(label="Continue wallet setup", style=discord.ButtonStyle.primary)

        async def begin(click):
            if click.user.id == interaction.user.id:
                await show_onboarding(click)
            else:
                await click.response.send_message("Open your own /help menu.", ephemeral=True)

        setup.callback = begin
        view.add_item(setup)
    embed = discord.Embed(title="Continue with DCORE", description="\n\n".join(steps)
                          or "You’re caught up. Use /balance to open your wallet.", color=0x263C50)
    await interaction.followup.send(embed=embed, view=view if view.children else None, ephemeral=True)
