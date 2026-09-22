import discord
from discord.ext import commands
import logging
import os
from datetime import datetime, timezone
import json
from tools.embeds import ECONOMY_COLOR
from tools.balance_helper import get_cached_price_async

# Bot's "user ID" for MongoDB storage
BOT_ID = "bot"
AUTHORIZED_WITHDRAWAL_ID = os.getenv("AUTHORIZED_WITHDRAWAL_ID", "1005571216679112775")  # Only this user can withdraw

class BotBalanceCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def format_quantity(self, amount, token):
        """Format token amounts based on token precision."""
        precision = token['precision']
        if amount == 0:
            return f"0 {token['symbol']}"
        return f"{amount:.{precision}f} {token['symbol']}"

    @commands.hybrid_command(
        name="balancebot",
        aliases=["balbot"],
        description="Check the bot's current token balances."
    )
    async def balancebot(self, ctx: commands.Context):
        """Display the bot's token balances from all networks."""
        await ctx.defer()
        bot_wallet = self.bot.wallets_collection.find_one({'user_id': BOT_ID})

        def get_val(doc, key, blockchain):
            if not doc: return 0.0
            b_key = f"{key}_{blockchain}"
            return doc.get(key, doc.get('balances', {}).get(key, doc.get('balances', {}).get(b_key, 0.0)))

        rows = []
        total_usd = 0.0
        for token in self.tokens:
            amount = get_val(bot_wallet, token['symbol'], token['blockchain'])
            if amount <= 0:
                continue
            price = await get_cached_price_async(token) or 0.0
            usd_value = amount * price
            total_usd += usd_value
            rows.append((usd_value, token, amount))

        rows.sort(key=lambda r: r[0], reverse=True)

        embed = discord.Embed(
            title="🏦 DTEMPEST Vault",
            description="Operational liquidity across all supported networks.",
            color=ECONOMY_COLOR,
            timestamp=datetime.now(timezone.utc)
        )

        # Vertical: a single full-width summary field up top...
        embed.add_field(name="💰 Total Treasury Value", value=f"**${total_usd:,.2f}** USD", inline=False)

        # ...then a horizontal grid of per-token cards below (3 per row).
        if rows:
            for usd_value, token, amount in rows:
                emoji = token.get('emoji', '🪙')
                precision = token['precision']
                qty = f"{amount:.{precision}f}".rstrip('0').rstrip('.') if amount else "0"
                chain = token['blockchain'].upper()
                value_line = f"≈${usd_value:,.2f}" if usd_value else "​"
                embed.add_field(
                    name=f"{emoji} {token['symbol']}",
                    value=f"**{qty}**\n*{chain}* · {value_line}",
                    inline=True
                )
        else:
            embed.add_field(name="Holdings", value="_Vault is empty._", inline=False)

        embed.set_footer(text=f"{len(rows)} active holding(s)")
        await ctx.send(embed=embed)

    @commands.command(
        name="addbot",
        description="Add tokens from your balance to the bot’s balance (Admin only)."
    )
    @commands.has_permissions(administrator=True)
    async def addbot(self, ctx: commands.Context, amount: float, token: str):
        """Add tokens to the bot’s balance from the user’s balance.
        Usage: .addbot 100 DTEM
        """
        user_id = str(ctx.author.id)
        token_sym = token.upper()
        
        # Validar que el token existe en el sistema
        token_info = next((t for t in self.tokens if t['symbol'] == token_sym), None)
        if not token_info:
            await ctx.send(f"❌ Token '{token_sym}' not found in the system.")
            return
            
        if amount <= 0:
            await ctx.send("❌ Amount must be positive!")
            return

        # Check user’s balance
        user_wallet = self.bot.wallets_collection.find_one({'user_id': user_id})
        
        def get_val(doc, key, blockchain):
            if not doc: return 0.0
            b_key = f"{key}_{blockchain}"
            return doc.get(key, doc.get('balances', {}).get(key, doc.get('balances', {}).get(b_key, 0.0)))

        user_balance = get_val(user_wallet, token_sym, token_info['blockchain'])
        
        if user_balance < amount:
            await ctx.send(f"❌ Insufficient {token_sym}. You have {user_balance}.")
            return

        # 1. Descontar del usuario atómicamente (prevenir saldo negativo)
        deduct_result = self.bot.wallets_collection.update_one(
            {'user_id': user_id, token_sym: {'$gte': amount}},
            {'$inc': {token_sym: -amount}}
        )
        if deduct_result.modified_count == 0:
            await ctx.send(f"❌ Failed to deduct {token_sym}. Balance may have changed.", ephemeral=True)
            return
        
        # 2. Sumar al bot (Directamente en raíz)
        self.bot.wallets_collection.update_one(
            {'user_id': BOT_ID}, 
            {'$inc': {token_sym: amount}}, 
            upsert=True
        )

        await ctx.send(f"✅ Successful! Added **{amount} {token_sym}** to the bot vault.\n📉 Your new balance: **{user_balance - amount} {token_sym}**")

    @commands.command(
        name="retirebot",
        description="Withdraw tokens from the bot’s balance (Authorized user only)."
    )
    async def retirebot(self, ctx: commands.Context, token: str, blockchain: str, amount: float):
        """Withdraw tokens from the bot’s balance to the authorized user’s balance."""
        user_id = str(ctx.author.id)
        token_sym = token.upper()
        blockchain = blockchain.lower()

        if user_id != AUTHORIZED_WITHDRAWAL_ID:
            await ctx.send("🚫 Not authorized.")
            return

        bot_wallet = self.bot.wallets_collection.find_one({'user_id': BOT_ID})
        
        def get_val(doc, key, blockchain):
            if not doc: return 0.0
            b_key = f"{key}_{blockchain}"
            return doc.get(key, doc.get('balances', {}).get(key, doc.get('balances', {}).get(b_key, 0.0)))

        bot_balance = get_val(bot_wallet, token_sym, blockchain)
        
        if bot_balance < amount:
            await ctx.send(f"❌ Bot lacks funds. Balance: {bot_balance}")
            return

        # Update bot atomically (prevent negative balance)
        deduct_result = self.bot.wallets_collection.update_one(
            {'user_id': BOT_ID, token_sym: {'$gte': amount}},
            {'$inc': {token_sym: -amount}}
        )
        if deduct_result.modified_count == 0:
            await ctx.send(f"❌ Bot has insufficient {token_sym} balance.", ephemeral=True)
            return
        # Update user
        self.bot.wallets_collection.update_one({'user_id': user_id}, {'$inc': {token_sym: amount}}, upsert=True)

        await ctx.send(f"✅ Withdrawn {amount} {token_sym} ({blockchain}) from bot vault!")

    async def update_user_balance(self, user_id, token, amount):
        """Update balance in MongoDB with rollback safety."""
        try:
            # Actualizar directamente en la raíz
            result = self.bot.wallets_collection.update_one(
                {'user_id': user_id},
                {'$inc': {token: amount}},
                upsert=True
            )
            return result.modified_count > 0 or result.upserted_id is not None
        except Exception as e:
            logging.error(f"Error updating balance for user {user_id}: {e}")
            return False

# Setup the cog
async def setup(bot):
    await bot.add_cog(BotBalanceCommands(bot))