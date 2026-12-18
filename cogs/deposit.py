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
from .deposit_handlers.banano import BananoDeposit
from .deposit_handlers.nano import NanoDeposit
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
from tools.solana_helper import sweep_all_wallets as sweep_solana_wallets
from tools.sweeper import Sweeper
from tools.help_branding import COLOR, emoji
from tools.deposit_ui import (build_deposit_embed, build_guide_embed, build_safety_embed,
                              build_overview, deposit_files, memo_label, network_key,
                              send_deposit_card)

log = logging.getLogger("deposit")


class DepositButtonsView(View):
    """Vista con botones para mostrar informacion detallada de deposito"""

    def __init__(self, author, blockchain: str, token: str, address: str, extra: str, bot=None):
        super().__init__(timeout=300)
        self.author = author
        self.blockchain = blockchain
        self.token = token
        self.address = address
        self.extra = extra
        self.bot = bot
        self.message = None

        btn_how = Button(emoji=emoji(bot, 'mascot'), label="How to deposit", style=discord.ButtonStyle.secondary, row=1)
        btn_how.callback = self.show_how_to
        self.add_item(btn_how)

        btn_warn = Button(emoji=emoji(bot, 'reputation'), label="Before you send", style=discord.ButtonStyle.secondary, row=1)
        btn_warn.callback = self.show_warnings
        self.add_item(btn_warn)

        btn_links = Button(emoji=emoji(bot, 'dashboard'), label="Wallets & explorers", style=discord.ButtonStyle.secondary, row=1)
        btn_links.callback = self.show_links
        self.add_item(btn_links)

        copy_label = 'Copy details' if memo_label(blockchain) else 'Copy invoice' if network_key(blockchain) == 'lightning' else 'Copy address'
        btn_copy = Button(emoji=emoji(bot, 'economy'), label=copy_label, style=discord.ButtonStyle.primary, row=0)
        btn_copy.callback = self.copy_address
        self.add_item(btn_copy)

        btn_qr = Button(emoji=emoji(bot, 'search'), label="QR code", style=discord.ButtonStyle.secondary, row=0)
        btn_qr.callback = self.show_qr
        self.add_item(btn_qr)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message("Open /deposit to get your own deposit details.", ephemeral=True)
            return False
        return True

    async def show_how_to(self, interaction: discord.Interaction):
        embed = self._build_howto_embed()
        await self._send_detail(interaction, embed)

    async def show_warnings(self, interaction: discord.Interaction):
        embed = self._build_warnings_embed()
        await self._send_detail(interaction, embed)

    async def show_links(self, interaction: discord.Interaction):
        embed = self._build_links_embed()
        await self._send_detail(interaction, embed)

    async def _send_detail(self, interaction, embed):
        files = deposit_files()
        try:
            try:
                await interaction.response.send_message(embed=embed, files=files, ephemeral=True)
            except discord.Forbidden:
                embed.set_thumbnail(url=None)
                await interaction.response.send_message(embed=embed, ephemeral=True)
        finally:
            for file in files:
                file.close()

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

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
        if len(text) > 1850:
            file = discord.File(io.BytesIO(text.encode('utf-8')), filename='deposit-details.txt')
            try:
                await interaction.response.send_message('Your complete deposit details:', file=file, ephemeral=True)
            finally:
                file.close()
        else:
            await interaction.response.send_message(f"Copy the details exactly as shown:\n```\n{text}\n```", ephemeral=True)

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

        embed = build_deposit_embed(self.bot, self.blockchain, self.token, self.address, self.extra, artwork=False)
        embed.title = f'{self.token} · Deposit QR'
        embed.set_image(url="attachment://deposit_qr.png")
        embed.set_footer(text="DCORE · Scan, then verify the network and any required memo or tag")
        await interaction.followup.send(embed=embed, file=discord.File(buffer, filename="deposit_qr.png"), ephemeral=True)

    def _build_howto_embed(self) -> discord.Embed:
        return build_guide_embed(self.bot, self.blockchain, self.token, self.address, self.extra)

    def _build_warnings_embed(self) -> discord.Embed:
        return build_safety_embed(self.bot, self.blockchain, self.token, self.extra)

    def _build_links_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"🔗 Useful Links — {self.blockchain.upper()}",
            color=COLOR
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

        embed.title = 'Wallets & explorers'
        embed.set_author(name='DCORE · Deposits')
        embed.set_thumbnail(url='attachment://dcore-mascot.png')
        embed.set_footer(text='DCORE · Resources for your selected network')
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
        self.check_all_deposits.start()
        self.sweep_loop.start()

        self._metadata_task = bot.loop.create_task(self.load_all_metadata())

    def cog_unload(self):
        self.check_all_deposits.cancel()
        self.sweep_loop.cancel()
        self._metadata_task.cancel()

    async def load_all_metadata(self):
        """Carga metadata de todos los handlers"""
        await self.bot.wait_until_ready()
        for name, handler in self.handlers.items():
            try:
                await handler.load_metadata()
                log.info(f"Metadata loaded for {name}")
            except Exception as e:
                log.error(f"Error loading metadata for {name}: {e}")

    # Cadena -> (clave del handler, nombres de token que la activan).
    # Si no hay ningun token configurado con esos nombres, la cadena se salta.
    DEPOSIT_CHAINS = [
        ("wax", "wax", {"wax"}),
        ("bnb", "bnb", {"bnb"}),
        ("polygon", "polygon", {"polygon"}),
        ("banano", "banano", {"banano"}),
        ("nano", "nano", {"nano"}),
        ("xrp", "xrp", {"xrp"}),
        ("stellar", "stellar", {"stellar"}),
        ("solana", "solana", {"solana"}),
        ("arbitrum", "arbitrum", {"arbitrum", "arbitrum_one"}),
        ("optimism", "optimism", {"optimism", "op"}),
        ("avalanche", "avalanche", {"avalanche", "avax"}),
        ("sonic", "sonic", {"sonic", "fantom"}),
        ("lightning", "lightning", {"lightning", "btc", "ln"}),
        ("tron", "tron", {"tron", "trx"}),
        ("ton", "ton", {"ton", "toncoin"}),
        ("doge", "doge", {"doge", "dogecoin"}),
        ("ltc", "ltc", {"ltc", "litecoin"}),
        ("base", "base", {"base"}),
    ]
    # Cadenas que comparten la misma direccion EVM (se les pasa la lista ya leida)
    EVM_CHAINS = {"bnb", "polygon", "arbitrum", "optimism", "avalanche", "sonic", "base"}

    @tasks.loop(seconds=60)
    async def check_all_deposits(self):
        """Una sola pasada para todas las cadenas de deposito.

        - Lee la lista de usuarios/address una sola vez (antes: una consulta
          por cada una de las 16 cadenas).
        - Comparte esa lista con los handlers EVM (misma direccion).
        - Salta las cadenas sin tokens configurados.
        """
        if not self.bot.is_ready():
            return

        active = {t.get("blockchain") for t in self.bot.tokens}
        loop = asyncio.get_event_loop()
        evm_users = None

        for chain, key, token_names in self.DEPOSIT_CHAINS:
            if not (token_names & active):
                continue  # sin tokens configurados para esta cadena
            try:
                if chain in self.EVM_CHAINS:
                    if evm_users is None:
                        evm_users = await loop.run_in_executor(
                            None,
                            lambda: list(self.wallets.find(
                                {"address": {"$exists": True, "$ne": ""}}
                            )),
                        )
                    await self.handlers[key].check_deposits(users=evm_users)
                else:
                    await self.handlers[key].check_deposits()

                if chain == "polygon":
                    await self.sweeper.sweep_all("polygon")
            except Exception as e:
                log.error(f"Deposit check failed for {chain}: {e}")
            await asyncio.sleep(0.5)

    @check_all_deposits.before_loop
    async def before_check_all_deposits(self):
        await self._metadata_task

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

        # These handlers own receive -> credit -> notify -> sweep under their
        # network locks. Never sweep independently or reset their watermarks here.
        for network in ("banano", "nano"):
            try:
                await self.handlers[network].check_deposits()
            except Exception as e:
                log.error(f"Deposit/sweep loop error ({network}): {e}")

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
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        if not token:
            prefix = ctx.clean_prefix if ctx.interaction is None else getattr(self.bot, '_prefix_cache', {}).get(str(ctx.guild.id) if ctx.guild else '', '.')
            embed = build_overview(self.bot, self.bot.tokens, prefix)
            await send_deposit_card(ctx, embed)
            return

        token = token.strip().upper()
        if token in ("POL", "MATIC"):
            token_info = next((t for t in self.bot.tokens
                               if t.get('blockchain', '').lower() == 'polygon'
                               and t.get('symbol', '').upper() in ("POL", "MATIC")
                               and not t.get('contract')), None)
            if token_info:
                # Use the configured symbol for buttons and balance lookups.
                token = token_info['symbol']
        else:
            token_info = None
        if not token_info:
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
        view = DepositButtonsView(ctx.author, blockchain, token, address, extra, bot=self.bot)
        await send_deposit_card(ctx, embed, view)

    def _build_deposit_embed(self, blockchain: str, token: str, address: str, extra: str, token_info: dict) -> discord.Embed:
        return build_deposit_embed(self.bot, blockchain, token, address, extra)


async def setup(bot):
    await bot.add_cog(Deposit(bot))
