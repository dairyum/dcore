import discord
from discord.ext import commands
from discord import app_commands
import re
import logging
import aiohttp
import ssl
import certifi
from datetime import datetime, timezone

logger = logging.getLogger("register")

WAX_REGEX = re.compile(r'^[a-z1-5.]{1,12}$')

WAX_RPCS = [
    "https://wax.greymass.com",
    "https://api.waxsweden.org",
    "https://wax.eosrio.io",
]

ssl_context = ssl.create_default_context(cafile=certifi.where())


async def verify_wax_account(account_name: str) -> bool:
    """Verify that a WAX account exists on-chain via RPC."""
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ssl_context)) as session:
        for rpc in WAX_RPCS:
            try:
                payload = {"account_name": account_name}
                async with session.post(
                    f"{rpc}/v1/chain/get_account",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 200:
                        return True
                    elif resp.status == 400:
                        return False
            except Exception:
                continue
    return False


class RegisterCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(
        name="register",
        description="Register your WAX wallet to use bot features"
    )
    @app_commands.describe(wax_account="Your WAX blockchain account name (e.g. myaccount.wam)")
    async def register(self, ctx: commands.Context, wax_account: str):
        wax_account = wax_account.lower().strip()

        if not WAX_REGEX.match(wax_account):
            await ctx.send(
                embed=discord.Embed(
                    title="❌ Invalid WAX Account",
                    description=(
                        "WAX account names must be 1-12 characters long and contain only:\n"
                        "• Lowercase letters (`a-z`)\n"
                        "• Numbers (`1-5`)\n"
                        "• Dots (`.`)\n\n"
                        f"**Example:** `myaccount.wam`"
                    ),
                    color=discord.Color.red()
                ),
                ephemeral=True
            )
            return

        loading_embed = discord.Embed(
            title="🔍 Verifying WAX Account",
            description=f"Checking if **`{wax_account}`** exists on the WAX blockchain...",
            color=discord.Color.orange()
        )
        loading_msg = await ctx.send(embed=loading_embed, ephemeral=True)

        exists = await verify_wax_account(wax_account)
        if not exists:
            await loading_msg.edit(
                embed=discord.Embed(
                    title="❌ Account Not Found",
                    description=(
                        f"The WAX account **`{wax_account}`** does not exist on-chain.\n\n"
                        f"Make sure you typed it correctly. You can check at:\n"
                        f"https://waxblock.io/account/{wax_account}"
                    ),
                    color=discord.Color.red()
                )
            )
            return

        user_id = str(ctx.author.id)
        wallet = self.bot.wallets_collection.find_one({'user_id': user_id})

        if wallet and wallet.get('wax_address'):
            current = wallet['wax_address']
            await loading_msg.edit(
                embed=discord.Embed(
                    title="⚠️ Wallet Already Registered",
                    description=(
                        f"You already have a WAX wallet registered: **`{current}`**\n\n"
                        f"Contact an admin if you need to change it."
                    ),
                    color=discord.Color.orange()
                )
            )
            return

        existing = self.bot.wallets_collection.find_one({'wax_address': wax_account})
        if existing and existing.get('user_id') != user_id:
            await loading_msg.edit(
                embed=discord.Embed(
                    title="❌ Wallet Already in Use",
                    description=f"This WAX account is already registered by another user.",
                    color=discord.Color.red()
                )
            )
            return

        if wallet:
            self.bot.wallets_collection.update_one(
                {'user_id': user_id},
                {'$set': {
                    'wax_address': wax_account,
                    'wax_registered_at': datetime.now(timezone.utc).isoformat()
                }}
            )
        else:
            wallet_data = {
                'user_id': user_id,
                'name': ctx.author.name,
                'wax_address': wax_account,
                'wax_registered_at': datetime.now(timezone.utc).isoformat()
            }
            for t in getattr(self.bot, 'tokens', []):
                wallet_data[t['symbol']] = 0.0
            self.bot.wallets_collection.insert_one(wallet_data)

        await loading_msg.edit(
            embed=discord.Embed(
                title="✅ Wallet Registered!",
                description=(
                    f"Your WAX wallet has been linked to your Discord account.\n\n"
                    f"**WAX Account:** `{wax_account}` ✅ Verified on-chain\n"
                    f"**Discord:** {ctx.author.mention}\n\n"
                    f"You can now use `/deposit`, `/withdraw`, and other WAX features."
                ),
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
        )
        logger.info(f"User {ctx.author} ({user_id}) registered verified WAX wallet: {wax_account}")

    @commands.hybrid_command(
        name="mywallet",
        description="View your registered WAX wallet"
    )
    async def mywallet(self, ctx: commands.Context):
        user_id = str(ctx.author.id)
        wallet = self.bot.wallets_collection.find_one({'user_id': user_id})

        if not wallet or not wallet.get('wax_address'):
            await ctx.send(
                embed=discord.Embed(
                    title="❌ No Wallet Registered",
                    description="Use `/register <wax_account>` to link your WAX wallet.",
                    color=discord.Color.orange()
                ),
                ephemeral=True
            )
            return

        await ctx.send(
            embed=discord.Embed(
                title="💳 Your WAX Wallet",
                description=(
                    f"**WAX Account:** `{wallet['wax_address']}`\n"
                    f"**Explorer:** https://waxblock.io/account/{wallet['wax_address']}\n"
                    f"**Registered:** <t:{int(datetime.fromisoformat(wallet['wax_registered_at']).timestamp())}:R>"
                ),
                color=discord.Color.blue()
            ),
            ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(RegisterCog(bot))
