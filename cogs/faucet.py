import discord
from discord.ext import commands
import time
import random
import asyncio
from datetime import datetime, timezone
import json
from tools.ratelimit import rate_limiter
from cogs.mine import create_onchain_tx

BOT_ID = "bot"

cooldowns = {}

class Faucet(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def format_quantity(self, amount, token):
        """Format token amounts based on precision, using emoji and name."""
        precision = token['precision']
        emoji = token.get('emoji', '')
        symbol = token['symbol']
        if amount == 0:
            return f"0.0 {symbol}"
        return f"{amount:.{precision}f} {symbol} {emoji}"

    @commands.hybrid_command(
        name="faucet",
        description="Claim a random token reward from the Tempest Faucet!"
    )
    async def faucet(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        current_time = time.time()

        # Rate limit check
        is_banned, ban_remaining = rate_limiter.is_banned(user_id, "faucet")
        if is_banned:
            mins, secs = divmod(ban_remaining, 60)
            await ctx.send(
                embed=discord.Embed(
                    title="🛡️ Faucet Ban",
                    description=f"You are temporarily banned from using the faucet for {int(mins)}m {int(secs)}s due to spam.",
                    color=discord.Color.red()
                ), ephemeral=True
            )
            return

        last_claim_time = cooldowns.get(user_id, 0)

        # Check if 1 hour has passed (3600 seconds)
        if current_time - last_claim_time < 3600:
            remaining_time = 3600 - (current_time - last_claim_time)
            minutes, seconds = divmod(remaining_time, 60)
            await ctx.send(
                embed=discord.Embed(
                    title="⏳ Faucet on Cooldown",
                    description=f"You can claim again in **{int(minutes)}m {int(seconds)}s**.",
                    color=discord.Color.red()
                ), ephemeral=True
            )
            return

        # Get bot's balances (from .balbot / BOT_ID)
        bot_wallet = self.bot.wallets_collection.find_one({'user_id': BOT_ID})
        if not bot_wallet:
            await ctx.send("🚫 The bot has no funds in its wallet. Use .deposit to fund it!", ephemeral=True)
            return
            
        # Nueva lógica: Obtener balances priorizando raíz
        def get_val(doc, key, blockchain):
            if not doc: return 0.0
            # Probar raíz del documento, luego sub-objeto balances (símbolo solo), luego compuesto
            b_key = f"{key}_{blockchain}"
            return doc.get(key, doc.get('balances', {}).get(key, doc.get('balances', {}).get(b_key, 0.0)))

        # Filter tokens that the bot actually HAS (balance > 0)
        available_tokens = []
        for t in self.tokens:
            balance = get_val(bot_wallet, t['symbol'], t['blockchain'])
            
            # Skip if bot has no balance
            if balance <= 0:
                continue
                
            # Exclude Base blockchain as requested
            if t['blockchain'].lower() == "base":
                continue
                
            available_tokens.append(t)

        if not available_tokens:
            await ctx.send("🚫 The faucet is currently empty or has no eligible tokens!", ephemeral=True)
            return

        # Select random token from bot's available balance
        reward_token = random.choice(available_tokens)
        reward_symbol = reward_token['symbol']
        
        # Calculate amount
        if reward_token['blockchain'].lower() == "wax":
            # WAX range: 0.001 to 0.01 max
            tokens_awarded = round(random.uniform(0.001, 0.01), reward_token['precision'])
        else:
            tokens_awarded = round(random.uniform(0.001, 0.05), reward_token['precision'])

        # Ensure bot has enough for the awarded amount
        bot_current_bal = get_val(bot_wallet, reward_symbol, reward_token['blockchain'])
        if bot_current_bal < tokens_awarded:
            tokens_awarded = bot_current_bal # Give what's left if less than random

        # Update the last claim time ONLY if successful
        cooldowns[user_id] = current_time
        rate_limiter.record_use(user_id, "faucet")

        # Deduct from bot's balance atomically (prevent negative balance)
        deduct_result = self.bot.wallets_collection.update_one(
            {'user_id': BOT_ID, reward_symbol: {'$gte': tokens_awarded}},
            {'$inc': {reward_symbol: -tokens_awarded}}
        )
        if deduct_result.modified_count == 0:
            await ctx.send("🚫 The bot doesn't have enough funds for this claim.", ephemeral=True)
            cooldowns.pop(user_id, None)
            return

        # Update user's wallet (Directamente en raíz)
        self.bot.wallets_collection.update_one(
            {'user_id': user_id},
            {'$inc': {reward_symbol: tokens_awarded}},
            upsert=True
        )

        # Create on-chain transaction record
        loop = asyncio.get_event_loop()
        tx_hash = await create_onchain_tx(
            loop, self.bot.transactions_collection,
            tx_type="faucet", from_addr="DTEMPEST_FAUCET", to_addr=user_id,
            token_symbol=reward_symbol, amount=tokens_awarded,
            precision=reward_token.get('precision', 6),
            description=f"Faucet claim - {reward_symbol}",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id
        )

        # Simple, clean embed as requested
        embed = discord.Embed(
            title="🎁 Faucet Reward Claimed!",
            description=f"The Tempest Faucet has granted you a reward from the bot's treasury.",
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        
        embed.add_field(
            name="💰 Reward",
            value=f"{self.format_quantity(tokens_awarded, reward_token)}",
            inline=False
        )
        
        embed.add_field(name="🌐 Network", value=reward_token['blockchain'].upper(), inline=True)
        embed.add_field(name="⏰ Next Claim", value="In 1 hour", inline=True)
        embed.add_field(name="🔗 Explorer", value=f"[View Transaction](https://bot.dtempest.site/explore/tx/{tx_hash})", inline=False)
        
        embed.set_footer(text=f"Sent to {ctx.author.display_name}", icon_url=ctx.author.display_avatar.url)
        
        await ctx.send(embed=embed)

# Setup the cog
async def setup(bot):
    await bot.add_cog(Faucet(bot))