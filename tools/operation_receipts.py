import asyncio
from datetime import datetime, timezone
import re
from uuid import uuid4

import discord

from tools.help_branding import SUPPORT_URL

EXPLORERS = {
    "wax": "https://waxblock.io/transaction/", "bnb": "https://bscscan.com/tx/",
    "polygon": "https://polygonscan.com/tx/", "base": "https://basescan.org/tx/",
    "arbitrum": "https://arbiscan.io/tx/", "avalanche": "https://snowtrace.io/tx/",
    "optimism": "https://optimistic.etherscan.io/tx/", "solana": "https://solscan.io/tx/",
    "ltc": "https://litecoinspace.org/tx/", "litecoin": "https://litecoinspace.org/tx/",
    "nano": "https://blocklattice.io/block/", "banano": "https://creeper.banano.cc/explorer/block/",
    "xrp": "https://xrpscan.com/tx/", "stellar": "https://stellar.expert/explorer/public/tx/",
    "trx": "https://tronscan.org/#/transaction/", "tron": "https://tronscan.org/#/transaction/",
    "sonic": "https://sonicscan.org/tx/",
}
STATUS = {"pending": "Checking network outcome. Do not retry.", "refunded": "Unsent reservation returned",
          "processing": "Processing", "review": "Needs review", "credited": "Credited to your wallet",
          "submitted": "Sent to the network"}


async def record_operation(bot, user, kind, network, token, amount, status, tx_id=None):
    reference = uuid4().hex
    await asyncio.to_thread(bot.db["wallet_operation_receipts"].insert_one, {
        "_id": reference, "user_id": str(user), "kind": kind, "network": network,
        "token": token, "amount": str(amount), "status": status, "tx_id": tx_id,
        "created": datetime.now(timezone.utc),
    })
    return reference


async def find_operation(bot, reference, user):
    return await asyncio.to_thread(bot.db["wallet_operation_receipts"].find_one,
                                   {"_id": reference, "user_id": str(user)})


def review_required(row):
    if row["status"] == "review":
        return True
    created = row["created"].replace(tzinfo=timezone.utc)
    return row["status"] == "processing" and (datetime.now(timezone.utc) - created).total_seconds() >= 120


def operation_details(row):
    status = STATUS["review"] if review_required(row) else STATUS[row["status"]]
    if row.get("reversed_by"):
        status = "Duplicate credit reversed. The original deposit is unaffected."
    return (f"{row['kind'].title()} · {row['amount']} {row['token']} · {row['network'].upper()}\n"
            f"Receipt: {row['_id']}\nStatus: {status}\n"
            f"Transaction: {str(row.get('tx_id') or 'Not available')[:160]}")


def explorer_url(network, tx_id):
    if network in EXPLORERS and re.fullmatch(r"[a-zA-Z0-9_-]{10,160}", str(tx_id or "")):
        return EXPLORERS[network] + str(tx_id)
    return None


class ReceiptButton(discord.ui.DynamicItem[discord.ui.Button], template=r"wallet:receipt:(?P<ref>[a-f0-9]{32})"):
    def __init__(self, reference):
        super().__init__(discord.ui.Button(label="View status", custom_id=f"wallet:receipt:{reference}"))
        self.reference = reference

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["ref"])

    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await find_operation(interaction.client, self.reference, interaction.user.id)
        if not row:
            await interaction.followup.send("Receipt not found for your account.", ephemeral=True)
            return
        embed = discord.Embed(title="Wallet operation", description=operation_details(row),
                              color=discord.Color.orange() if review_required(row) else discord.Color.blurple())
        view = discord.ui.View(timeout=300)
        url = explorer_url(row["network"], row.get("tx_id"))
        if url:
            view.add_item(discord.ui.Button(label="Open explorer", url=url))
        if review_required(row):
            embed.add_field(name="Support", value=f"In a server with tickets enabled, run `/ticket operation {self.reference}`.")
            view.add_item(discord.ui.Button(label="NovoPangea support", url=SUPPORT_URL))
            if interaction.guild and interaction.client.get_cog("Tickets"):
                button = discord.ui.Button(label="Open ticket")
                async def open_ticket(click):
                    if click.user.id != interaction.user.id:
                        await click.response.send_message("This receipt belongs to another user.", ephemeral=True)
                        return
                    await click.client.get_cog("Tickets").create_ticket(
                        click, operation_details(row), category="withdraw" if row["kind"].startswith("withdraw") else row["kind"],
                        details={"operation": row["_id"]})
                button.callback = open_ticket
                view.add_item(button)
        await interaction.followup.send(embed=embed, view=view if view.children else None, ephemeral=True)


def receipt_view(reference):
    view = discord.ui.View(timeout=None)
    view.add_item(ReceiptButton(reference))
    return view
