from tools.deposit_credit import apply_observation, credit_transfer
from tools.operation_receipts import receipt_view, record_operation
# cogs/deposit/base.py - Clase base para depositos
import asyncio
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from tools.wallet_channel_log import send_wallet_log

log = logging.getLogger("deposit")


class BaseDeposit(ABC):
    """Clase base abstracta para depositos de diferentes blockchains"""

    def __init__(self, bot, wallets_collection, sync_col):
        self.bot = bot
        self.wallets = wallets_collection
        self.sync_col = sync_col

    @abstractmethod
    async def check_deposits(self):
        """Loop principal para detectar depositos"""
        pass

    @abstractmethod
    async def generate_address(self, user_id: str) -> tuple:
        """Genera direccion de deposito. Retorna (address, extra_info)"""
        pass

    async def get_user_wallet(self, user_id: str) -> dict:
        """Obtiene el documento de wallet del usuario"""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: self.wallets.find_one({"user_id": user_id})
        )

    async def credit_transfer(self, network, uid, symbol, amount, tx_id, **options):
        return await asyncio.to_thread(credit_transfer, self.wallets, network, uid, symbol,
                                       amount, tx_id, **options)

    async def update_balance(self, key, previous, current, uid, symbol, threshold, initial_limit=None):
        old = (previous or {}).get("bal", 0.0)
        if old <= current <= old + threshold:
            return None
        credit = current > old and (previous is not None or initial_limit is None or current < initial_limit)
        applied = await asyncio.to_thread(apply_observation, self.wallets, self.sync_col,
                                          key, previous, current, uid, symbol, credit=credit)
        return current - old if applied else None

    async def notify_user(self, user_id: str, symbol: str, amount: float, token_info: dict, extra: str = "", tx_id=None, *, reference=None):
        """Notifica al usuario del deposito"""
        network = getattr(self, "blockchain", None) or token_info.get("blockchain") or self.__class__.__module__.rsplit(".", 1)[-1]
        if network == "basechain":
            network = "base"
        if not reference and getattr(self.bot, "db", None) is not None:
            try:
                reference = await record_operation(self.bot, user_id, "deposit", network, symbol,
                                                   amount, "credited", tx_id)
            except Exception:
                log.exception("Could not store deposit receipt for %s", user_id)
        try:
            user = await self.bot.fetch_user(int(user_id))
            import discord
            embed = discord.Embed(
                title="Deposit Confirmed!",
                color=0x00ff00,
                timestamp=datetime.now(timezone.utc)
            )
            precision = token_info.get('precision', 8)
            embed.description = f"### +{amount:.{precision}f} {symbol}"
            if extra:
                embed.add_field(name="Details", value=extra, inline=False)
            view = receipt_view(reference) if reference else None
            await user.send(embed=embed, **({"view": view} if view else {}))
        except Exception as e:
            log.warning(f"Could not notify user {user_id}: {e}")

    async def log_deposit(self, user_id: str, symbol: str, amount: float, tx_id: str = "", address: str = ""):
        """Registra el deposito en logs y tracking"""
        await send_wallet_log(self.bot, "deposit", user_id, symbol, amount,
                              network=getattr(self, "blockchain", "wax"), tx_id=tx_id, address=address)
        if hasattr(self.bot, 'track_token_flow'):
            await self.bot.track_token_flow(symbol, amount, "in")

        try:
            from tools.event_webhooks import dispatch_event
            await dispatch_event(self.bot, "deposit", {
                "user_id": user_id,
                "amount": amount,
                "symbol": symbol,
                "tx_id": tx_id or "",
                "address": address or "",
                "blockchain": getattr(self, "blockchain", "wax"),
            })
        except Exception as e:
            log.warning(f"Webhook dispatch error (deposit): {e}")

        if hasattr(self.bot, 'log_transaction_event'):
            await self.bot.log_transaction_event(user_id, "deposit", symbol, amount, tx_hash=tx_id, address=address)

        log.info(f"{symbol} DEPOSIT: +{amount:.8f} {symbol} -> {user_id}")
