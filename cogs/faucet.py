import discord
from discord.ext import commands, tasks
import time
import random
import asyncio
import logging
from decimal import Decimal, ROUND_DOWN
from tools.faucet_claims import claim_faucet, receipt_claim
from tools.nft_actions import NFTActionError
from pymongo.errors import AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError
from tools.ratelimit import rate_limiter, is_cooldown_exempt
from tools.faucet_ui import reward_embed, waiting_embed, send_faucet_card, FaucetRewardView
from tools.help_branding import prepare_emojis
from cogs.mine import create_onchain_tx

BOT_ID = "bot"

log = logging.getLogger(__name__)

class Faucet(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._emoji_task = None

    async def cog_load(self):
        await asyncio.to_thread(self.bot.db['faucet_claims'].create_index, [('state', 1), ('receipted', 1)])
        self.recover_receipts.add_exception_type(AutoReconnect, NetworkTimeout, ServerSelectionTimeoutError)
        self.recover_receipts.start()
        if self.bot.is_ready():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._emoji_task is None or self._emoji_task.done():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    async def cog_unload(self):
        self.recover_receipts.cancel()
        if self._emoji_task is not None and not self._emoji_task.done():
            self._emoji_task.cancel()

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
        if ctx.interaction:
            await ctx.defer()
        user_id = str(ctx.author.id)
        current_time = time.time()
        exempt = is_cooldown_exempt(user_id)

        # Rate limit check
        is_banned, ban_remaining = rate_limiter.is_banned(user_id, "faucet")
        if is_banned and not exempt:
            await send_faucet_card(ctx, waiting_embed(self.bot, current_time + ban_remaining, banned=True), ephemeral=True)
            return

        cooldown = await asyncio.to_thread(self.bot.db['faucet_cooldowns'].find_one, {'_id': user_id}) or {}
        if not exempt and cooldown.get('next_at', 0) > current_time:
            await send_faucet_card(ctx, waiting_embed(self.bot, cooldown['next_at']), ephemeral=True)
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
            if balance <= 0 or 10 ** (-int(t.get('precision', 8))) > (0.01 if t['blockchain'].lower() == 'wax' else 0.05):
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

        tokens_awarded = max(10 ** (-int(reward_token.get('precision', 8))), tokens_awarded)
        # Ensure bot has enough for the awarded amount
        bot_current_bal = get_val(bot_wallet, reward_symbol, reward_token['blockchain'])
        if bot_current_bal < tokens_awarded:
            tokens_awarded = bot_current_bal # Give what's left if less than random

        unit = Decimal(1).scaleb(-int(reward_token.get('precision', 8)))
        tokens_awarded = float(Decimal(str(tokens_awarded)).quantize(unit, rounding=ROUND_DOWN))
        reference = str(ctx.interaction.id if ctx.interaction else ctx.message.id)
        try:
            claim = await claim_faucet(self.bot, user_id, reward_token, tokens_awarded,
                                       exempt=exempt, reference=user_id + ':' + reference, now=current_time,
                                       guild_id=ctx.guild.id if ctx.guild else None, channel_id=ctx.channel.id)
        except NFTActionError as exc:
            await ctx.send(str(exc), ephemeral=True)
            return
        if claim['state'] == 'waiting':
            await send_faucet_card(ctx, waiting_embed(self.bot, claim['next_at']), ephemeral=True)
            return
        if not exempt:
            rate_limiter.record_use(user_id, 'faucet')
        try:
            await receipt_claim(self.bot, claim)
        except Exception:
            log.exception('Faucet receipt pending: %s', claim['_id'])
        current_time = claim['claimed_at']
        tokens_awarded = claim['amount']
        reward_token = next((item for item in self.tokens if item['symbol'] == claim['token']),
                            {**reward_token, 'symbol': claim['token'], 'precision': claim['precision']})

        embed = reward_embed(self.bot, ctx.author, tokens_awarded, reward_token, current_time, exempt)
        view = FaucetRewardView(self.bot, ctx.author, exempt, reward_data={'amount': tokens_awarded, 'token': reward_token})
        await send_faucet_card(ctx, embed, view)

    @tasks.loop(seconds=30)
    async def recover_receipts(self):
        if not self.bot.is_ready():
            return
        rows = await asyncio.to_thread(lambda: list(self.bot.db['faucet_claims'].find(
            {'state': 'claimed', 'receipted': False}).limit(30)))
        for row in rows:
            try:
                await receipt_claim(self.bot, row)
            except Exception:
                log.exception('Could not recover faucet receipt %s', row['_id'])

    @recover_receipts.before_loop
    async def before_recover_receipts(self):
        await self.bot.wait_until_ready()

# Setup the cog
async def setup(bot):
    await bot.add_cog(Faucet(bot))
