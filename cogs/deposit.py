# cogs/deposit.py - Router principal de depositos
import discord
from discord.ext import commands, tasks
from discord.ui import Button, View, Modal, TextInput
import asyncio
import io
import logging
from datetime import datetime, timezone

from .deposit_handlers.wax import WaxDeposit
from .deposit_handlers.bnb import BnbDeposit
from .deposit_handlers.polygon import PolygonDeposit
from .deposit_handlers.banano import BananoDeposit, _banano_lock
from .deposit_handlers.nano import NanoDeposit, _nano_lock
from .deposit_handlers.xrp import XrpDeposit
from .deposit_handlers.stellar import StellarDeposit
from .deposit_handlers.solana import SolanaDeposit
from .deposit_handlers.arbitrum import ArbitrumDeposit
from .deposit_handlers.optimism import OptimismDeposit
from .deposit_handlers.avalanche import AvalancheDeposit
from .deposit_handlers.sonic import SonicDeposit
from .deposit_handlers.lightning import LightningDeposit
from .deposit_handlers.tron import TronDeposit
from .deposit_handlers.ton import TonDeposit
from .deposit_handlers.doge import DogeDeposit
from .deposit_handlers.ltc import LtcDeposit
from .deposit_handlers.basechain import BasechainDeposit
from tools.banano_helper import sweep_all_wallets as sweep_banano_wallets
from tools.nano_helper import sweep_all_wallets as sweep_nano_wallets
from tools.solana_helper import sweep_all_wallets as sweep_solana_wallets
from tools.sweeper import Sweeper

log = logging.getLogger("deposit")


class DepositButtonsView(View):
    """Vista con botones para mostrar informacion detallada de deposito"""

    def __init__(self, author, blockchain: str, token: str, address: str, extra: str):
        super().__init__(timeout=180)
        self.author = author
        self.blockchain = blockchain
        self.token = token
        self.address = address
        self.extra = extra

        btn_how = Button(emoji="📝", label="How to Deposit", style=discord.ButtonStyle.primary)
        btn_how.callback = self.show_how_to
        self.add_item(btn_how)

        btn_warn = Button(emoji="⚠️", label="Warnings", style=discord.ButtonStyle.danger)
        btn_warn.callback = self.show_warnings
        self.add_item(btn_warn)

        btn_links = Button(emoji="🔗", label="Useful Links", style=discord.ButtonStyle.secondary)
        btn_links.callback = self.show_links
        self.add_item(btn_links)

        btn_copy = Button(emoji="📋", label="Copy Address", style=discord.ButtonStyle.success)
        btn_copy.callback = self.copy_address
        self.add_item(btn_copy)

        btn_qr = Button(emoji="📱", label="QR Code", style=discord.ButtonStyle.secondary)
        btn_qr.callback = self.show_qr
        self.add_item(btn_qr)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("❌ Este mensaje no es para ti.", ephemeral=True)
            return False
        return True

    async def show_how_to(self, interaction: discord.Interaction):
        embed = self._build_howto_embed()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def show_warnings(self, interaction: discord.Interaction):
        embed = self._build_warnings_embed()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def show_links(self, interaction: discord.Interaction):
        embed = self._build_links_embed()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def copy_address(self, interaction: discord.Interaction):
        if self.blockchain == 'wax':
            text = f"Account: {self.address}\nMemo: {self.extra}"
        elif self.blockchain == 'xrp':
            text = f"Address: {self.address}\nDestination Tag: {self.extra}"
        elif self.blockchain == 'stellar':
            text = f"Address: {self.address}\nMemo ID: {self.extra}"
        elif self.blockchain in ('lightning', 'btc', 'sats', 'ln'):
            text = f"Lightning Invoice (BOLT11):\n{self.address}"
        elif self.blockchain in ('ton', 'toncoin'):
            text = f"Address: {self.address}\nComment / Memo: {self.extra}"
        else:
            text = self.address
        await interaction.response.send_message(f"📋 Copy this information:\n```\n{text}\n```", ephemeral=True)

    def _qr_payload(self) -> str:
        """The exact string encoded into the QR — a chain-specific deep-link
        URI where one is standard/widely supported by wallet scan-to-send
        flows (EIP-681 for EVM, BIP-21-style for LTC/DOGE, Lightning's own
        `lightning:` scheme, XRP's `ripple:` scheme with the tag baked in),
        otherwise just the plain address/invoice text — that's what every
        wallet's QR scanner falls back to regardless of chain."""
        addr = self.address
        evm_chains = {'bnb', 'polygon', 'arbitrum', 'arbitrum_one', 'optimism', 'op',
                      'avalanche', 'avax', 'sonic', 'fantom', 'base'}
        if self.blockchain in evm_chains:
            return f"ethereum:{addr}"
        if self.blockchain in ('ltc', 'litecoin'):
            return f"litecoin:{addr}"
        if self.blockchain in ('doge', 'dogecoin'):
            return f"dogecoin:{addr}"
        if self.blockchain == 'xrp':
            return f"ripple:{addr}?dt={self.extra}" if self.extra else f"ripple:{addr}"
        if self.blockchain in ('lightning', 'btc', 'sats', 'ln'):
            return f"lightning:{addr}"
        return addr

    async def show_qr(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            import qrcode
            from qrcode.constants import ERROR_CORRECT_M
        except ImportError:
            await interaction.followup.send("❌ QR generation isn't available right now.", ephemeral=True)
            return

        try:
            qr = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=10, border=4)
            qr.add_data(self._qr_payload())
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            buffer = io.BytesIO()
            img.save(buffer, format="PNG")
            buffer.seek(0)
        except Exception as e:
            log.error(f"Deposit QR generation error: {e}")
            await interaction.followup.send(f"❌ Failed to generate QR code: {e}", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"📱 {self.token} Deposit QR",
            description=f"Scan with your wallet app to send **{self.token}** to this address.\n```fix\n{self.address}\n```",
            color=0x00BFFF,
        )
        memo_labels = {"wax": "Memo", "xrp": "Destination Tag", "stellar": "Memo ID",
                       "ton": "Comment / Memo", "toncoin": "Comment / Memo"}
        if self.extra and self.blockchain in memo_labels:
            embed.add_field(
                name=f"📝 {memo_labels[self.blockchain]} — still required!",
                value=f"```fix\n{self.extra}\n```",
                inline=False
            )
        embed.set_image(url="attachment://deposit_qr.png")
        embed.set_footer(text="DTEMPEST Wallet System")
        await interaction.followup.send(embed=embed, file=discord.File(buffer, filename="deposit_qr.png"), ephemeral=True)

    def _build_howto_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"📝 How to Deposit {self.token}",
            color=0x5865F2,
            timestamp=datetime.now(timezone.utc)
        )

        if self.blockchain == 'wax':
            embed.set_thumbnail(url="https://i.ibb.co/wN0ZLPf/wax-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open your WAX wallet:\n• MyCloudWallet\n• Wombat\n• Anchor\n• WaxCloud",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Go to Transfer",
                value="Find the **Transfer** or **Send** option",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Fill Details",
                value=f"**To:** `{self.address}`\n**Memo:** `{self.extra}` ⚠️ **REQUIRED**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 4 — Confirm",
                value="Verify the memo is correct and confirm the transaction",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Your deposit will be credited in **1-2 minutes** after sending.",
                inline=False
            )

        elif self.blockchain == 'bnb':
            embed.set_thumbnail(url="https://i.ibb.co/G7Q4n0M/bnb-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open MetaMask, Trust Wallet or any BSC-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **BNB Smart Chain**\nChain ID: **56**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="📍 Step 4 — Wait for Confirmations",
                value="The system waits for **12 confirmations** (~1 minute)",
                inline=False
            )

        elif self.blockchain == 'polygon':
            embed.set_thumbnail(url="https://i.ibb.co/QKqYQ7c/polygon-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open MetaMask, Trust Wallet or any Polygon-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **Polygon Mainnet**\nChain ID: **137**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="📍 Step 4 — Wait for Confirmations",
                value="The system waits for **128 confirmations** (~2-5 minutes)",
                inline=False
            )

        elif self.blockchain == 'nano':
            embed.set_thumbnail(url="https://i.ibb.co/0jJqXQr/nano-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open Natrium, Nault or any Nano-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Go to Send",
                value="Find the **Send** option in your wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Fill Details",
                value=f"**To:** `{self.address}`",
                inline=False
            )
            embed.add_field(
                name="📍 Step 4 — Confirm",
                value="Verify the address is correct and confirm the transaction",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Nano transactions are feeless and near-instant — credited within **~60s**.",
                inline=False
            )

        elif self.blockchain in ('arbitrum', 'arbitrum_one'):
            embed.set_thumbnail(url="https://i.ibb.co/L5hKvhL/arbitrum-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open MetaMask, Rabby, Rainbow or any Arbitrum-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **Arbitrum One**\nChain ID: **42161**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Arbitrum deposits confirm in **~1-2 minutes**.",
                inline=False
            )

        elif self.blockchain in ('optimism', 'op'):
            embed.set_thumbnail(url="https://i.ibb.co/gV2rY61/optimism-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open MetaMask, Coinbase Wallet, Rainbow or any OP-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **Optimism Mainnet**\nChain ID: **10**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Optimism deposits confirm in **~1-2 minutes**.",
                inline=False
            )

        elif self.blockchain in ('avalanche', 'avax'):
            embed.set_thumbnail(url="https://i.ibb.co/3sX8M8j/avalanche-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open Core Wallet, MetaMask, Trust Wallet or any Avalanche-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **Avalanche C-Chain**\nChain ID: **43114**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Avalanche deposits confirm in **~30-60 seconds**.",
                inline=False
            )

        elif self.blockchain in ('sonic', 'fantom'):
            embed.set_thumbnail(url="https://i.ibb.co/v4yJ704/sonic-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Wallet",
                value="Open MetaMask, Rabby, Trust Wallet or any Sonic-compatible wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Make sure you're on **Sonic Mainnet** (Chain ID: **146**)",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Sonic transactions are sub-second — credited in **~30s**.",
                inline=False
            )

        elif self.blockchain in ('lightning', 'btc', 'sats', 'ln'):
            embed.set_thumbnail(url="https://i.ibb.co/3s3pW17/lightning-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Lightning Wallet",
                value="Open Phoenix, Wallet of Satoshi, Strike, CashApp, Zeus, Alby or Muun",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Scan or Copy Invoice",
                value=f"Scan the QR code or copy the **BOLT11 invoice**:\n`{self.address[:32]}...`",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send Payment",
                value="Confirm the payment in your wallet. Settlement is **instant** (~1 second).",
                inline=False
            )

        elif self.blockchain in ('tron', 'trx'):
            embed.set_thumbnail(url="https://i.ibb.co/b3XvNkm/tron-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open TRON Wallet",
                value="Open TronLink, Trust Wallet, Binance or any TRON-compatible wallet/exchange",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Verify Network",
                value="Select **TRON (TRC-20 / TRX)** network",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}** to:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="TRON deposits confirm in **~1 minute**.",
                inline=False
            )

        elif self.blockchain in ('ton', 'toncoin'):
            embed.set_thumbnail(url="https://i.ibb.co/3s6Zg7c/ton-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open TON Wallet",
                value="Open Tonkeeper, MyTonWallet, Telegram @wallet or any TON wallet/exchange",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Fill Address & Memo",
                value=f"**To:** `{self.address}`\n**Comment / Memo:** `{self.extra}` ⚠️ **REQUIRED**",
                inline=False
            )
            embed.add_field(
                name="📍 Step 3 — Send",
                value=f"Send your **{self.token}**. Make sure the comment is included!",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="TON deposits confirm in **~1-2 minutes**.",
                inline=False
            )

        elif self.blockchain in ('doge', 'dogecoin'):
            embed.set_thumbnail(url="https://i.ibb.co/6P0L8pT/doge-logo.png")
            embed.add_field(
                name="📍 Step 1 — Open Dogecoin Wallet",
                value="Open MyDoge, Trust Wallet, Exodus, Binance or any Dogecoin wallet",
                inline=False
            )
            embed.add_field(
                name="📍 Step 2 — Send DOGE",
                value=f"Send **DOGE** to your personal address:\n`{self.address}`",
                inline=False
            )
            embed.add_field(
                name="⏱️ Processing Time",
                value="Dogecoin deposits confirm in **~1-3 minutes** (1-2 network blocks).",
                inline=False
            )

        else:
            embed.add_field(
                name="Instructions",
                value=f"Send {self.token} to `{self.address}` on {self.blockchain.upper()} network",
                inline=False
            )

        embed.set_footer(text="DTEMPEST Deposit Assistant")
        return embed

    def _build_warnings_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"⚠️ Warnings — {self.token} Deposit",
            color=0xFF0000,
            timestamp=datetime.now(timezone.utc)
        )

        if self.blockchain == 'wax':
            embed.set_thumbnail(url="https://i.ibb.co/wN0ZLPf/wax-logo.png")
            embed.add_field(
                name="🚨 CRITICAL — Memo Required",
                value=f"• **WITHOUT MEMO, YOU WILL LOSE YOUR FUNDS**\n• Your memo is: `{self.extra}`\n• Copy it EXACTLY as shown",
                inline=False
            )
            embed.add_field(
                name="🚫 DO NOT Send",
                value="• NFTs\n• Tokens from other blockchains\n• Tokens not on the supported list",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• Verify the destination account is correct\n• Do not use someone else's memo\n• Keep your memo in a safe place",
                inline=False
            )

        elif self.blockchain == 'bnb':
            embed.set_thumbnail(url="https://i.ibb.co/G7Q4n0M/bnb-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **BNB Smart Chain (BEP20)**\n• **NO** BNB Beacon Chain (BEP2)\n• **NO** Ethereum (ERC20)\n• **NO** other networks",
                inline=False
            )
            embed.add_field(
                name="🚫 DO NOT Send",
                value=f"• Tokens other than {self.token}\n• NFTs\n• Tokens from other networks",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• You need BNB for gas fees\n• Double-check the network before sending",
                inline=False
            )

        elif self.blockchain == 'polygon':
            embed.set_thumbnail(url="https://i.ibb.co/QKqYQ7c/polygon-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **Polygon Network**\n• **NO** Ethereum Mainnet\n• **NO** Arbitrum, Optimism or other L2s\n• **NO** other networks",
                inline=False
            )
            embed.add_field(
                name="🚫 DO NOT Send",
                value=f"• Tokens other than {self.token}\n• NFTs\n• Tokens from other networks",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• You need MATIC for gas fees\n• Double-check the network before sending",
                inline=False
            )

        elif self.blockchain == 'nano':
            embed.set_thumbnail(url="https://i.ibb.co/0jJqXQr/nano-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send genuine **Nano (XNO)**\n• **NO** Banano — different network, different address format\n• **NO** other networks",
                inline=False
            )
            embed.add_field(
                name="🚫 DO NOT Send",
                value="• Tokens other than NANO\n• Banano (BAN) — despite the similar address format, it is a different network",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• Double-check the full address before sending\n• Nano has no memo field — the address alone identifies you",
                inline=False
            )

        elif self.blockchain in ('arbitrum', 'arbitrum_one'):
            embed.set_thumbnail(url="https://i.ibb.co/L5hKvhL/arbitrum-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **Arbitrum One** network\n• **NO** Ethereum Mainnet\n• **NO** Arbitrum Nova or other L2s without verifying",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• You need ETH on Arbitrum for future gas fees\n• Double-check network selection before sending",
                inline=False
            )

        elif self.blockchain in ('optimism', 'op'):
            embed.set_thumbnail(url="https://i.ibb.co/gV2rY61/optimism-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **Optimism Mainnet (OP)**\n• **NO** Ethereum Mainnet\n• **NO** other Superchain networks without verifying",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• You need ETH on Optimism for gas fees\n• Ensure your exchange supports OP withdrawals",
                inline=False
            )

        elif self.blockchain in ('avalanche', 'avax'):
            embed.set_thumbnail(url="https://i.ibb.co/3sX8M8j/avalanche-logo.png")
            embed.add_field(
                name="🚨 WRONG CHAIN = FUNDS LOST",
                value="• Only send on **Avalanche C-Chain (Contract Chain)**\n• **NO** X-Chain (Exchange Chain)\n• **NO** P-Chain (Platform Chain)",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• Ensure destination is C-Chain format (`0x...`)\n• AVAX is required for gas fees",
                inline=False
            )

        elif self.blockchain in ('sonic', 'fantom'):
            embed.set_thumbnail(url="https://i.ibb.co/v4yJ704/sonic-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **Sonic Mainnet**\n• Verify Chain ID is **146**",
                inline=False
            )
            embed.add_field(
                name="⚠️ Important",
                value="• Sonic has ultra-low fees in native S tokens",
                inline=False
            )

        elif self.blockchain in ('lightning', 'btc', 'sats', 'ln'):
            embed.set_thumbnail(url="https://i.ibb.co/3s3pW17/lightning-logo.png")
            embed.add_field(
                name="🚨 ON-CHAIN BTC != LIGHTNING",
                value="• Do **NOT** send on-chain Bitcoin to this invoice!\n• Only pay using a **Lightning Network** enabled wallet.",
                inline=False
            )
            embed.add_field(
                name="⚠️ Invoice Expiry",
                value="• Lightning invoices typically expire after 1-24 hours.\n• If expired, generate a new invoice using `/deposit BTC`.",
                inline=False
            )

        elif self.blockchain in ('tron', 'trx'):
            embed.set_thumbnail(url="https://i.ibb.co/b3XvNkm/tron-logo.png")
            embed.add_field(
                name="🚨 WRONG NETWORK = FUNDS LOST",
                value="• Only send on **TRON (TRC-20)** network\n• **NO** Ethereum (ERC20)\n• **NO** BSC (BEP20)",
                inline=False
            )
            embed.add_field(
                name="⚠️ Energy & Bandwidth",
                value="• Ensure destination address starts with `T`",
                inline=False
            )

        elif self.blockchain in ('ton', 'toncoin'):
            embed.set_thumbnail(url="https://i.ibb.co/3s6Zg7c/ton-logo.png")
            embed.add_field(
                name="🚨 CRITICAL — Comment / Memo Required",
                value=f"• **WITHOUT MEMO, FUNDS CANNOT BE CREDITED AUTOMATICALLY**\n• Your memo is: `{self.extra}`\n• Include it in the transaction comment!",
                inline=False
            )

        elif self.blockchain in ('doge', 'dogecoin'):
            embed.set_thumbnail(url="https://i.ibb.co/6P0L8pT/doge-logo.png")
            embed.add_field(
                name="🚨 MAINNET DOGECOIN ONLY",
                value="• Only send native **Dogecoin**\n• Do **NOT** send BSC-pegged or wrapped DOGE tokens to this address!",
                inline=False
            )
            embed.add_field(
                name="⚠️ Address Check",
                value="• Ensure address starts with `D`",
                inline=False
            )

        else:
            embed.add_field(
                name="⚠️ Warning",
                value=f"Verify you're sending on the correct network: **{self.blockchain.upper()}**",
                inline=False
            )

        embed.set_footer(text="⚠️ Read this BEFORE depositing • DTEMPEST Security")
        return embed

    def _build_links_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"🔗 Useful Links — {self.blockchain.upper()}",
            color=0x2ECC71,
            timestamp=datetime.now(timezone.utc)
        )

        if self.blockchain == 'wax':
            embed.set_thumbnail(url="https://i.ibb.co/wN0ZLPf/wax-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value=(
                    "• [MyCloudWallet](https://www.mycloudwallet.com/)\n"
                    "• [Wombat Wallet](https://www.wombat.app/)\n"
                    "• [Anchor Wallet](https://greymass.com/en/anchor)\n"
                    "• [WAX Cloud Wallet](https://wallet.wax.io/)"
                ),
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=(
                    "• [WAX Block](https://waxblock.io/)\n"
                    "• [WAX Explorer](https://wax.eosphere.io/)"
                ),
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value=(
                    "• [WAX Docs](https://docs.wax.io/)\n"
                    "• [Create WAX Account](https://create.wax.io/)"
                ),
                inline=False
            )

        elif self.blockchain == 'bnb':
            embed.set_thumbnail(url="https://i.ibb.co/G7Q4n0M/bnb-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value=(
                    "• [MetaMask](https://metamask.io/)\n"
                    "• [Trust Wallet](https://trustwallet.com/)\n"
                    "• [Binance Wallet](https://www.binance.com/en/web3wallet)"
                ),
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=(
                    f"• [BscScan](https://bscscan.com/address/{self.address})\n"
                    "• [BscScan Tx](https://bscscan.com/)"
                ),
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value=(
                    "• [Add BSC to MetaMask](https://chainlist.org/)\n"
                    "• [BSC Docs](https://docs.bnbchain.org/)\n"
                    "• [Binance Bridge](https://www.binance.com/en/bridge)"
                ),
                inline=False
            )

        elif self.blockchain == 'polygon':
            embed.set_thumbnail(url="https://i.ibb.co/QKqYQ7c/polygon-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value=(
                    "• [MetaMask](https://metamask.io/)\n"
                    "• [Trust Wallet](https://trustwallet.com/)\n"
                    "• [Polygon Wallet](https://wallet.polygon.technology/)"
                ),
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=(
                    f"• [Polygonscan](https://polygonscan.com/address/{self.address})\n"
                    "• [Polygon Explorer](https://explorer.polygon.io/)"
                ),
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value=(
                    "• [Add Polygon to MetaMask](https://chainlist.org/)\n"
                    "• [Polygon Bridge](https://wallet.polygon.technology/)\n"
                    "• [Polygon Docs](https://docs.polygon.technology/)"
                ),
                inline=False
            )

        elif self.blockchain == 'nano':
            embed.set_thumbnail(url="https://i.ibb.co/0jJqXQr/nano-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value=(
                    "• [Natrium (mobile)](https://natrium.io/)\n"
                    "• [Nault (web/desktop)](https://nault.cc/)\n"
                    "• [Kinetic (mobile)](https://kinetic.cash/)"
                ),
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=(
                    f"• [Blocklattice](https://blocklattice.io/account/{self.address})\n"
                    "• [Nano Explorer](https://nanexplorer.com/nano)"
                ),
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value=(
                    "• [Nano.org](https://nano.org/)\n"
                    "• [Nano Docs](https://docs.nano.org/)"
                ),
                inline=False
            )

        elif self.blockchain in ('arbitrum', 'arbitrum_one'):
            embed.set_thumbnail(url="https://i.ibb.co/L5hKvhL/arbitrum-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [MetaMask](https://metamask.io/)\n• [Rabby Wallet](https://rabby.io/)\n• [Rainbow](https://rainbow.me/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [Arbiscan](https://arbiscan.io/address/{self.address})\n• [Arbitrum Explorer](https://explorer.arbitrum.io/)",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Arbitrum Bridge](https://bridge.arbitrum.io/)\n• [Arbitrum Portal](https://portal.arbitrum.io/)",
                inline=False
            )

        elif self.blockchain in ('optimism', 'op'):
            embed.set_thumbnail(url="https://i.ibb.co/gV2rY61/optimism-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [MetaMask](https://metamask.io/)\n• [Coinbase Wallet](https://www.coinbase.com/wallet)\n• [Rainbow](https://rainbow.me/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [Optimistic Etherscan](https://optimistic.etherscan.io/address/{self.address})",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Superchain Bridge](https://app.optimism.io/bridge)\n• [Optimism Docs](https://community.optimism.io/)",
                inline=False
            )

        elif self.blockchain in ('avalanche', 'avax'):
            embed.set_thumbnail(url="https://i.ibb.co/3sX8M8j/avalanche-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [Core Wallet](https://core.app/)\n• [MetaMask](https://metamask.io/)\n• [Trust Wallet](https://trustwallet.com/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [Snowtrace](https://snowtrace.io/address/{self.address})\n• [Avalanche Subnet Explorer](https://subnets.avax.network/c-chain)",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Avalanche Bridge](https://core.app/bridge/)\n• [Avax Docs](https://docs.avax.network/)",
                inline=False
            )

        elif self.blockchain in ('sonic', 'fantom'):
            embed.set_thumbnail(url="https://i.ibb.co/v4yJ704/sonic-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [MetaMask](https://metamask.io/)\n• [Rabby Wallet](https://rabby.io/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [Sonicscan](https://sonicscan.org/address/{self.address})\n• [FTMScan](https://ftmscan.com/address/{self.address})",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Sonic Labs](https://www.soniclabs.com/)\n• [Sonic Bridge](https://bridge.soniclabs.com/)",
                inline=False
            )

        elif self.blockchain in ('lightning', 'btc', 'sats', 'ln'):
            embed.set_thumbnail(url="https://i.ibb.co/3s3pW17/lightning-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [Phoenix Wallet](https://phoenix.acinq.co/)\n• [Wallet of Satoshi](https://www.walletofsatoshi.com/)\n• [Strike](https://strike.me/)\n• [Zeus LN](https://zeusln.com/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers & Stats",
                value="• [Mempool.space Lightning](https://mempool.space/lightning)\n• [1ML Lightning Network](https://1ml.com/)",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Lightning Network Overview](https://lightning.network/)\n• [Bitcoin Magazine LN Guide](https://bitcoinmagazine.com/guides/what-is-the-lightning-network)",
                inline=False
            )

        elif self.blockchain in ('tron', 'trx'):
            embed.set_thumbnail(url="https://i.ibb.co/b3XvNkm/tron-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [TronLink](https://www.tronlink.org/)\n• [Trust Wallet](https://trustwallet.com/)\n• [OKX Wallet](https://www.okx.com/web3)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [TronScan](https://tronscan.org/#/address/{self.address})",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [TRON DAO](https://trondao.org/)\n• [TRON Developer Hub](https://developers.tron.network/)",
                inline=False
            )

        elif self.blockchain in ('ton', 'toncoin'):
            embed.set_thumbnail(url="https://i.ibb.co/3s6Zg7c/ton-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [Tonkeeper](https://tonkeeper.com/)\n• [MyTonWallet](https://mytonwallet.io/)\n• [Telegram @wallet](https://t.me/wallet)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value="• [Tonviewer](https://tonviewer.com/)\n• [Tonscan](https://tonscan.org/)",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [TON Foundation](https://ton.org/)\n• [TON Docs](https://docs.ton.org/)",
                inline=False
            )

        elif self.blockchain in ('doge', 'dogecoin'):
            embed.set_thumbnail(url="https://i.ibb.co/6P0L8pT/doge-logo.png")
            embed.add_field(
                name="💼 Wallets",
                value="• [MyDoge Wallet](https://mydoge.com/)\n• [Trust Wallet](https://trustwallet.com/)\n• [Dogecoin Core](https://dogecoin.com/)",
                inline=False
            )
            embed.add_field(
                name="🔍 Explorers",
                value=f"• [DogeChain](https://dogechain.info/address/{self.address})\n• [Blockchair Doge](https://blockchair.com/dogecoin)",
                inline=False
            )
            embed.add_field(
                name="📚 Recursos",
                value="• [Dogecoin Official](https://dogecoin.com/)\n• [r/dogecoin](https://reddit.com/r/dogecoin)",
                inline=False
            )

        else:
            embed.add_field(
                name="Links",
                value="Consulta la documentacion oficial de la blockchain.",
                inline=False
            )

        embed.set_footer(text="DTEMPEST Resources Hub")
        return embed


class Deposit(commands.Cog):
    """Router principal para depositos - delega a handlers especificos"""

    def __init__(self, bot):
        self.bot = bot
        self.wallets = bot.wallets_collection
        self.sync_col = bot.db['evm_sync']

        # FIX: indentación correcta — sin espacios fantasma antes del bloque
        self.handlers = {
            'wax': WaxDeposit(bot, self.wallets, self.sync_col),
            'bnb': BnbDeposit(bot, self.wallets, self.sync_col),
            'polygon': PolygonDeposit(bot, self.wallets, self.sync_col),
            'banano': BananoDeposit(bot, self.wallets, self.sync_col),
            'nano': NanoDeposit(bot, self.wallets, self.sync_col),
            'xrp': XrpDeposit(bot, self.wallets, self.sync_col),
            'stellar': StellarDeposit(bot, self.wallets, self.sync_col),
            'solana': SolanaDeposit(bot, self.wallets, self.sync_col),
            'arbitrum': ArbitrumDeposit(bot, self.wallets, self.sync_col),
            'arbitrum_one': ArbitrumDeposit(bot, self.wallets, self.sync_col),
            'optimism': OptimismDeposit(bot, self.wallets, self.sync_col),
            'op': OptimismDeposit(bot, self.wallets, self.sync_col),
            'avalanche': AvalancheDeposit(bot, self.wallets, self.sync_col),
            'avax': AvalancheDeposit(bot, self.wallets, self.sync_col),
            'sonic': SonicDeposit(bot, self.wallets, self.sync_col),
            'fantom': SonicDeposit(bot, self.wallets, self.sync_col),
            'lightning': LightningDeposit(bot, self.wallets, self.sync_col),
            'btc': LightningDeposit(bot, self.wallets, self.sync_col),
            'sats': LightningDeposit(bot, self.wallets, self.sync_col),
            'ln': LightningDeposit(bot, self.wallets, self.sync_col),
            'tron': TronDeposit(bot, self.wallets, self.sync_col),
            'trx': TronDeposit(bot, self.wallets, self.sync_col),
            'ton': TonDeposit(bot, self.wallets, self.sync_col),
            'toncoin': TonDeposit(bot, self.wallets, self.sync_col),
            'doge': DogeDeposit(bot, self.wallets, self.sync_col),
            'dogecoin': DogeDeposit(bot, self.wallets, self.sync_col),
            'ltc': LtcDeposit(bot, self.wallets, self.sync_col),
            'litecoin': LtcDeposit(bot, self.wallets, self.sync_col),
            'base': BasechainDeposit(bot, self.wallets, self.sync_col),
        }

        self.sweeper = Sweeper(bot, self.wallets, self.sync_col)

        # FIX: indentación correcta — sin espacios fantasma antes del bloque
        self.check_wax_deposits.start()
        self.check_bnb_deposits.start()
        self.check_polygon_deposits.start()
        self.check_banano_deposits.start()
        self.check_nano_deposits.start()
        self.check_xrp_deposits.start()
        self.check_stellar_deposits.start()
        self.check_solana_deposits.start()
        self.check_arbitrum_deposits.start()
        self.check_optimism_deposits.start()
        self.check_avalanche_deposits.start()
        self.check_sonic_deposits.start()
        self.check_lightning_deposits.start()
        self.check_tron_deposits.start()
        self.check_ton_deposits.start()
        self.check_doge_deposits.start()
        self.check_ltc_deposits.start()
        self.check_base_deposits.start()
        self.sweep_loop.start()

        bot.loop.create_task(self.load_all_metadata())

    async def load_all_metadata(self):
        """Carga metadata de todos los handlers"""
        await self.bot.wait_until_ready()
        for name, handler in self.handlers.items():
            try:
                await handler.load_metadata()
                log.info(f"Metadata loaded for {name}")
            except Exception as e:
                log.error(f"Error loading metadata for {name}: {e}")

    @tasks.loop(seconds=60)
    async def check_wax_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['wax'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_bnb_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['bnb'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_polygon_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['polygon'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_banano_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['banano'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_nano_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['nano'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_xrp_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['xrp'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_stellar_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['stellar'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_solana_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['solana'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_arbitrum_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['arbitrum'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_optimism_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['optimism'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_avalanche_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['avalanche'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_sonic_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['sonic'].check_deposits()

    @tasks.loop(seconds=15)
    async def check_lightning_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['lightning'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_tron_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['tron'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_ton_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['ton'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_doge_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['doge'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_ltc_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['ltc'].check_deposits()

    @tasks.loop(seconds=60)
    async def check_base_deposits(self):
        if not self.bot.is_ready():
            return
        await self.handlers['base'].check_deposits()

    @tasks.loop(minutes=10)
    async def sweep_loop(self):
        if not self.bot.is_ready():
            return
        try:
            await self.sweeper.sweep_all("polygon")
            await self.sweeper.sweep_all("bnb")
            await self.sweeper.sweep_all("arbitrum")
            await self.sweeper.sweep_all("optimism")
            await self.sweeper.sweep_all("avalanche")
            await self.sweeper.sweep_all("sonic")
        except Exception as e:
            log.error(f"Sweep loop error (EVM): {e}")

        if not _banano_lock.locked():
            async with _banano_lock:
                try:
                    loop = asyncio.get_event_loop()
                    results = await loop.run_in_executor(
                        None,
                        lambda: sweep_banano_wallets(
                            self.wallets, sync_col=self.sync_col,
                            skip_deposit_detect=True,
                        ),
                    )
                    swept = sum(1 for r in results if r.get("success"))
                    if swept > 0:
                        total = sum(r["amount"] for r in results if r.get("success"))
                        log.info(f"Banano sweep: {swept} wallet(s) swept, {total:.4f} BAN consolidated")

                    for r in results:
                        uid = r.get("user_id")
                        address = r.get("address", "")
                        if r.get("success") and uid:
                            sync_id = f"banano_{address}"
                            await loop.run_in_executor(
                                None,
                                lambda sid=sync_id: self.sync_col.update_one(
                                    {"_id": sid},
                                    {"$set": {"bal": 0.0, "last_update": datetime.now(timezone.utc)}},
                                    upsert=True,
                                ),
                            )
                except Exception as e:
                    log.error(f"Sweep loop error (Banano): {e}")
        else:
            log.debug("Banano sweep: skipping — check_deposits in progress")

        if not _nano_lock.locked():
            async with _nano_lock:
                try:
                    loop = asyncio.get_event_loop()
                    results = await loop.run_in_executor(
                        None,
                        lambda: sweep_nano_wallets(
                            self.wallets, sync_col=self.sync_col,
                            skip_deposit_detect=True,
                        ),
                    )
                    swept = sum(1 for r in results if r.get("success"))
                    if swept > 0:
                        total = sum(r["amount"] for r in results if r.get("success"))
                        log.info(f"Nano sweep: {swept} wallet(s) swept, {total:.6f} NANO consolidated")

                    for r in results:
                        uid = r.get("user_id")
                        address = r.get("address", "")
                        if r.get("success") and uid:
                            sync_id = f"nano_{address}"
                            await loop.run_in_executor(
                                None,
                                lambda sid=sync_id: self.sync_col.update_one(
                                    {"_id": sid},
                                    {"$set": {"bal": 0.0, "last_update": datetime.now(timezone.utc)}},
                                    upsert=True,
                                ),
                            )
                except Exception as e:
                    log.error(f"Sweep loop error (Nano): {e}")
        else:
            log.debug("Nano sweep: skipping — check_deposits in progress")

        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(None, sweep_solana_wallets, self.wallets)
            swept = sum(1 for r in results if r.get("success"))
            if swept > 0:
                total = sum(r["amount"] for r in results if r.get("success"))
                log.info(f"Solana sweep: {swept} wallet(s) swept, {total:.9f} SOL consolidated")
        except Exception as e:
            log.error(f"Sweep loop error (Solana): {e}")

    @sweep_loop.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="deposit", description="Get your deposit address")
    async def deposit(self, ctx: commands.Context, token: str = None):
        """Main deposit command - shows usage if no token provided"""
        if not token:
            embed = discord.Embed(
                title="📥 Deposit Center",
                description="To get deposit instructions, use the command with a token symbol.",
                color=0x5865F2,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(
                name="📝 Usage",
                value="`/deposit <TOKEN>` or `,deposit <TOKEN>`",
                inline=False
            )
            embed.add_field(
                name="💡 Examples",
                value=(
                    "• `/deposit WAX` — WAX Network tokens\n"
                    "• `/deposit BNB` — BNB Smart Chain tokens\n"
                    "• `/deposit MATIC` — Polygon Network tokens"
                ),
                inline=False
            )

            supported_tokens = list(set(t['symbol'] for t in self.bot.tokens))
            if supported_tokens:
                supported_tokens.sort()
                tokens_display = " • ".join(supported_tokens[:20])
                if len(supported_tokens) > 20:
                    tokens_display += f" • ...and {len(supported_tokens) - 20} more"
                embed.add_field(
                    name="🪙 Supported Tokens",
                    value=tokens_display,
                    inline=False
                )

            embed.add_field(
                name="❓ Need Help?",
                value="Use `/help deposit` for detailed instructions.",
                inline=False
            )

            embed.set_author(
                name=f"{self.bot.user.display_name} Deposit Center",
                icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None
            )
            embed.set_footer(text="DTEMPEST Wallet System")
            await ctx.send(embed=embed, ephemeral=True)
            return

        token = token.upper()
        token_info = next((t for t in self.bot.tokens if t['symbol'] == token), None)

        if not token_info:
            await ctx.send(
                f"❌ Token **{token}** not found.\nUse `/deposit` without arguments to see supported tokens.",
                ephemeral=True
            )
            return

        blockchain = token_info.get('blockchain', '').lower()
        uid = str(ctx.author.id)

        handler = self.handlers.get(blockchain)

        if not handler:
            await ctx.send(f"❌ Blockchain **{blockchain}** is not supported for deposits.", ephemeral=True)
            return

        try:
            address, extra = await handler.generate_address(uid)
        except ValueError as e:
            await ctx.send(f"❌ {e}", ephemeral=True)
            return

        if not address:
            await ctx.send("❌ Error generating deposit address. Please try again.", ephemeral=True)
            return

        embed = self._build_deposit_embed(blockchain, token, address, extra, token_info)
        view = DepositButtonsView(ctx.author, blockchain, token, address, extra)
        await ctx.send(embed=embed, view=view, ephemeral=True)

    def _build_deposit_embed(self, blockchain: str, token: str, address: str, extra: str, token_info: dict) -> discord.Embed:
        """Construye embed principal de deposito"""

        if blockchain == 'wax':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — WAX Network",
                color=0xFFA500,
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/wN0ZLPf/wax-logo.png")
            embed.add_field(name="📍 Destination Account", value=f"```fix\n{address}\n```", inline=True)
            embed.add_field(name="📝 Memo (REQUIRED)", value=f"```fix\n{extra}\n```", inline=True)
            embed.add_field(name="🌐 Network", value="**WAX Mainnet**", inline=False)
            embed.set_footer(
                text="⏱️ Deposits credited within 1-2 minutes • Use buttons below for more info",
                icon_url="https://i.ibb.co/6Z7NvTB/756444771624445324-removebg-preview.png"
            )

        elif blockchain == 'bnb':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — BNB Smart Chain",
                color=0xF0B90B,
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/G7Q4n0M/bnb-logo.png")
            embed.add_field(name="📍 Your Deposit Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**BNB Smart Chain (BEP20)**", inline=True)
            embed.add_field(name="🔢 Chain ID", value="**56**", inline=True)
            embed.set_footer(
                text="⏱️ Deposits credited after 12 confirmations • Use buttons below for more info",
                icon_url="https://i.ibb.co/6Z7NvTB/756444771624445324-removebg-preview.png"
            )

        elif blockchain == 'polygon':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Polygon Network",
                color=0x8247E5,
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/QKqYQ7c/polygon-logo.png")
            embed.add_field(name="📍 Your Deposit Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**Polygon (MATIC/ERC20)**", inline=True)
            embed.add_field(name="🔢 Chain ID", value="**137**", inline=True)
            embed.set_footer(
                text="⏱️ Deposits credited after 128 confirmations • Use buttons below for more info",
                icon_url="https://i.ibb.co/6Z7NvTB/756444771624445324-removebg-preview.png"
            )

        elif blockchain == 'banano':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Banano Network",
                color=0xFBD832,
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/bJqnB9d/banano-logo.png")
            # FIX: backticks correctos — era "`ix\n...\n`" (roto), ahora es ```fix\n...\n```
            embed.add_field(name="📍 Your Banano Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**Banano (BAN)**", inline=True)
            embed.add_field(name="⚡ Fees", value="**Feeless**", inline=True)
            embed.set_footer(
                text="⏱️ Deposits auto-detected every 60s • Use buttons below for more info",
                icon_url="https://i.ibb.co/6Z7NvTB/756444771624445324-removebg-preview.png"
            )

        elif blockchain == 'nano':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Nano Network",
                color=0x209CE9,
                timestamp=datetime.now(timezone.utc)
            )
            embed.set_thumbnail(url="https://i.ibb.co/0jJqXQr/nano-logo.png")
            embed.add_field(name="📍 Your Nano Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**Nano (XNO)**", inline=True)
            embed.add_field(name="⚡ Fees", value="**Feeless**", inline=True)
            embed.set_footer(
                text="⏱️ Deposits auto-detected every 60s • Use buttons below for more info",
                icon_url="https://i.ibb.co/6Z7NvTB/756444771624445324-removebg-preview.png"
            )

        elif blockchain == 'xrp':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — XRP Ledger",
                color=0x000000,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="📍 Destination Address", value=f"```fix\n{address}\n```", inline=True)
            embed.add_field(name="📝 Destination Tag (REQUIRED)", value=f"```fix\n{extra}\n```", inline=True)
            embed.add_field(name="🌐 Network", value="**XRP Ledger**", inline=False)
            embed.add_field(
                name="🚨 CRITICAL",
                value="This address is shared by all users. **Without the destination tag your deposit cannot be credited to you.**",
                inline=False
            )
            embed.set_footer(text="⏱️ Deposits auto-detected every 60s")

        elif blockchain == 'stellar':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Stellar Network",
                color=0x08B5E5,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="📍 Destination Address", value=f"```fix\n{address}\n```", inline=True)
            embed.add_field(name="📝 Memo ID (REQUIRED)", value=f"```fix\n{extra}\n```", inline=True)
            embed.add_field(name="🌐 Network", value="**Stellar**", inline=False)
            embed.add_field(
                name="🚨 CRITICAL",
                value="This address is shared by all users. **Without the memo ID your deposit cannot be credited to you.**",
                inline=False
            )
            embed.set_footer(text="⏱️ Deposits auto-detected every 60s")

        elif blockchain == 'solana':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Solana Network",
                color=0x9945FF,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="📍 Your Solana Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**Solana**", inline=True)
            embed.set_footer(text="⏱️ Deposits auto-detected every 60s")

        elif blockchain == 'ltc':
            embed = discord.Embed(
                title=f"📥 Deposit {token} — Litecoin Network",
                color=0x345D9D,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="📍 Your Litecoin Address", value=f"```fix\n{address}\n```", inline=False)
            embed.add_field(name="🌐 Network", value="**Litecoin (LTC)**", inline=True)
            embed.add_field(name="⛏️ Fees", value="Network fee applies — paid by us on sweep", inline=True)
            embed.set_footer(text="⏱️ Deposits credited after 1 confirmation, checked every 60s")

        else:
            embed = discord.Embed(
                title=f"📥 Deposit {token}",
                description=f"**Network:** {blockchain.upper()}",
                color=0x00FF00,
                timestamp=datetime.now(timezone.utc)
            )
            embed.add_field(name="Address", value=f"```fix\n{address}\n```", inline=False)
            embed.set_footer(text="Use buttons below for more info")

        embed.set_author(
            name=f"{self.bot.user.display_name} Deposit Center",
            icon_url=self.bot.user.avatar.url if self.bot.user.avatar else None
        )

        return embed


async def setup(bot):
    await bot.add_cog(Deposit(bot))
