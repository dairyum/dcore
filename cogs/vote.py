import discord
from discord.ext import commands, tasks
from discord import app_commands
import time
import random
import os
import aiohttp
import ssl
import certifi
import asyncio
import logging
from datetime import datetime, timezone
from cogs.mine import create_onchain_tx

log = logging.getLogger(__name__)

ssl_context = ssl.create_default_context(cafile=certifi.where())

VOTE_IMAGE = "https://i.ibb.co/R40GSZZh/vote.png"
BOT_LOGO = "https://i.ibb.co/dYL5x5k/logo.png"
TOPGG_V1_BASE = "https://top.gg/api/v1"

VOTE_NOT_DETECTED = "not_detected"
VOTE_CONFIRMED = "confirmed"
VOTE_ERROR = "error"
VOTE_NO_ACCOUNT = "no_account"
MAX_VOTE_CHECKS = 5
VOTE_CHECK_INTERVAL = 60
VOTE_COOLDOWN_SECONDS = 43200  # 12h


class VoteCommand(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._active_votes = set()
        self._topgg_bot_id = None
        self.check_vote_time.start()

    def cog_unload(self):
        self.check_vote_time.cancel()

    @property
    def tokens(self):
        return getattr(self.bot, 'tokens', [])

    def _get_topgg_bot_id(self):
        # The Top.gg vote-check token's "id" field is not the Discord bot ID
        # (it's a stale/internal Top.gg identifier depending on token version),
        # so it can't be used to build the vote link or query /bots/:id/check.
        # The bot's own Discord user ID is always correct.
        if self._topgg_bot_id is None:
            self._topgg_bot_id = str(self.bot.user.id)
            log.info("Using bot user ID for Top.gg: %s", self._topgg_bot_id)
        return self._topgg_bot_id

    def format_quantity(self, amount, token):
        precision = token['precision']
        emoji = token.get('emoji', '')
        symbol = token['symbol']
        return f"{amount:.{precision}f} {symbol} {emoji}"

    async def _check_vote_v1(self, user_id, topgg_token):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"{TOPGG_V1_BASE}/projects/@me/votes/{user_id}?source=discord",
                    headers={"Authorization": f"Bearer {topgg_token}"},
                    ssl=ssl_context
                ) as resp:
                    log.info("Top.gg v1 vote check status=%s for user=%s", resp.status, user_id)
                    if resp.status == 200:
                        data = await resp.json()
                        log.info("Top.gg v1 vote data: %s", data)
                        expires_at_str = data.get('expires_at')
                        if expires_at_str:
                            expires_at = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00'))
                            if datetime.now(timezone.utc) < expires_at:
                                return VOTE_CONFIRMED, data
                        return VOTE_NOT_DETECTED, data
                    elif resp.status == 404:
                        log.info("Top.gg v1: user %s has not voted or vote expired", user_id)
                        return VOTE_NOT_DETECTED, None
                    elif resp.status == 401:
                        log.warning("Top.gg v1: token rejected (401) - may need v1-format token")
                        return None, "v1_token_invalid"
                    else:
                        text = await resp.text()
                        log.warning("Top.gg v1 unexpected status %s: %s", resp.status, text[:200])
                        return None, f"v1_http_{resp.status}"
        except aiohttp.ClientConnectorCertificateError as e:
            log.error("SSL error checking Top.gg v1 vote: %s", e)
            return None, str(e)
        except Exception as e:
            log.error("Error checking Top.gg v1 vote: %s", e)
            return None, str(e)
        return None, "v1_unknown"

    async def _check_vote_v0(self, bot_id, user_id, topgg_token):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"https://top.gg/api/bots/{bot_id}/check?userId={user_id}",
                    headers={"Authorization": topgg_token},
                    ssl=ssl_context
                ) as resp:
                    log.info("Top.gg v0 vote check status=%s for user=%s bot=%s", resp.status, user_id, bot_id)
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get('voted') == 1:
                            return VOTE_CONFIRMED, data
                        return VOTE_NOT_DETECTED, data
                    elif resp.status == 404:
                        try:
                            data = await resp.json()
                            msg = data.get('message', '')
                        except Exception:
                            msg = ''
                        if 'not found' in msg.lower() or 'user' in msg.lower():
                            log.info("Top.gg v0: user %s has no Top.gg account linked", user_id)
                            return VOTE_NO_ACCOUNT, None
                        return VOTE_NOT_DETECTED, None
                    else:
                        text = await resp.text()
                        log.warning("Top.gg v0 unexpected status %s: %s", resp.status, text[:200])
                        return None, f"v0_http_{resp.status}"
        except aiohttp.ClientConnectorCertificateError as e:
            log.error("SSL error checking Top.gg v0 vote: %s", e)
            return None, str(e)
        except Exception as e:
            log.error("Error checking Top.gg v0 vote: %s", e)
            return None, str(e)
        return None, "v0_unknown"

    async def _check_vote(self, user_id, topgg_token):
        result_v1, extra_v1 = await self._check_vote_v1(user_id, topgg_token)
        if result_v1 is not None:
            return result_v1, extra_v1
        log.info("Falling back to Top.gg v0 API for user=%s", user_id)
        bot_id = self._get_topgg_bot_id()
        return await self._check_vote_v0(bot_id, user_id, topgg_token)

    @commands.hybrid_command(
        name="vote",
        description="Vote for DTEMPEST on Top.gg and earn a random token reward!"
    )
    async def vote(self, ctx: commands.Context):
        author = ctx.author
        user_id = str(author.id)

        if user_id in self._active_votes:
            await ctx.send(embed=discord.Embed(
                title="⏳ Vote Already In Progress",
                description="You already have an active vote check running.\nPlease wait for it to finish.",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc)
            ).set_footer(text="DTEMPEST"), ephemeral=True)
            return

        self._active_votes.add(user_id)
        try:
            await self._do_vote(ctx, author, user_id)
        finally:
            self._active_votes.discard(user_id)

    async def _do_vote(self, ctx, author, user_id):
        curr_time = time.time()

        user_wallet = self.bot.wallets_collection.find_one({'user_id': user_id})
        if user_wallet is None:
            user_wallet = {
                "user_id": user_id,
                "name": author.name,
                "vote_block": 0
            }
            for t in self.tokens:
                user_wallet[t['symbol']] = 0.0
            self.bot.wallets_collection.insert_one(user_wallet)

        delta = curr_time - user_wallet.get("vote_block", 0)

        if delta >= VOTE_COOLDOWN_SECONDS:
            topgg_token = os.getenv('TOPGG_TOKEN')
            if not topgg_token:
                await ctx.send(embed=discord.Embed(
                    title="⚠️ Voting Unavailable",
                    description="The voting system is currently down. Please inform the bot owner.",
                    color=discord.Color.orange(),
                    timestamp=datetime.now(timezone.utc)
                ).set_footer(text="DTEMPEST"))
                return

            topgg_bot_id = self._get_topgg_bot_id()

            em = discord.Embed(
                title="🗳️ Cast Your Vote for DTEMPEST!",
                description=(
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "Vote for **DTEMPEST** on Top.gg to earn a **random token reward**!\n\n"
                    f"**[🔗 Click here to vote on Top.gg](https://top.gg/bot/{topgg_bot_id}/vote)**\n\n"
                    f"⏳ Checking your vote status every **{VOTE_CHECK_INTERVAL}s**...\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=discord.Color.from_rgb(88, 101, 242),
                timestamp=datetime.now(timezone.utc)
            )
            em.set_thumbnail(url=BOT_LOGO)
            em.set_footer(text="DTEMPEST")
            msg = await ctx.send(embed=em)

            result = None
            extra = None
            last_no_account = False

            for attempt in range(1, MAX_VOTE_CHECKS + 1):
                await asyncio.sleep(VOTE_CHECK_INTERVAL)

                remaining = MAX_VOTE_CHECKS - attempt
                result, extra = await self._check_vote(author.id, topgg_token)

                if result == VOTE_CONFIRMED:
                    break

                if result == VOTE_NO_ACCOUNT:
                    last_no_account = True
                    if remaining > 0:
                        em.title = "🔗 Link Your Top.gg Account"
                        em.description = (
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            "You need a **Top.gg account** linked to your Discord!\n\n"
                            "**Step 1:** [Log in to Top.gg](https://top.gg/) with Discord\n"
                            f"**Step 2:** [Vote for DTEMPEST](https://top.gg/bot/{topgg_bot_id}/vote)\n\n"
                            f"🔄 Rechecking in **{VOTE_CHECK_INTERVAL}s**... (attempt {attempt}/{MAX_VOTE_CHECKS})\n"
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                        )
                        em.color = discord.Color.from_rgb(88, 101, 242)
                        await msg.edit(embed=em)
                    continue

                if result == VOTE_NOT_DETECTED:
                    if remaining > 0:
                        em.title = "🗳️ Vote Not Yet Detected"
                        em.description = (
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"**[🔗 Click here to vote on Top.gg](https://top.gg/bot/{topgg_bot_id}/vote)**\n\n"
                            f"🔄 Rechecking in **{VOTE_CHECK_INTERVAL}s**... (attempt {attempt}/{MAX_VOTE_CHECKS})\n"
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                        )
                        em.color = discord.Color.from_rgb(255, 165, 0)
                        await msg.edit(embed=em)
                    continue

                if result is None:
                    if remaining > 0:
                        em.title = "⚠️ Temporary Error"
                        em.description = (
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            "Could not reach Top.gg API.\n\n"
                            f"🔄 Retrying in **{VOTE_CHECK_INTERVAL}s**... (attempt {attempt}/{MAX_VOTE_CHECKS})\n"
                            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                        )
                        em.color = discord.Color.red()
                        await msg.edit(embed=em)
                    continue

            if result == VOTE_CONFIRMED:
                bot_wallet = self.bot.wallets_collection.find_one({'user_id': 'bot'})

                def get_val(doc, key):
                    if not doc:
                        return 0.0
                    return doc.get(key, doc.get('balances', {}).get(key, 0.0))

                # Only offer tokens the bot's treasury actually has right now —
                # same "don't even offer what we can't pay" guard /faucet uses.
                eligible_tokens = [
                    token for token in self.tokens
                    if token.get('is_reward_eligible') and get_val(bot_wallet, token['symbol']) > 0
                ]
                if not eligible_tokens:
                    await ctx.send("🚫 The reward pool is currently empty. Please inform the bot owner.")
                    return

                token_info = random.choice(eligible_tokens)
                token_symbol = token_info['symbol']

                if token_symbol.upper() == "WAX":
                    token_reward = round(random.uniform(0.001, 0.005), token_info['precision'])
                else:
                    token_reward = round(random.uniform(0.01, 0.05), token_info['precision'])

                # Atomic deduction — only succeeds if the bot's live balance
                # actually covers it. This is the real guard against handing
                # out a reward with nothing behind it; the eligibility filter
                # above is just to avoid picking an empty token in the first
                # place. vote_block (the 12h cooldown) is only set on success,
                # so a dry-pool failure doesn't cost the user their next try.
                deduct_result = self.bot.wallets_collection.find_one_and_update(
                    {'user_id': 'bot', token_symbol: {'$gte': token_reward}},
                    {'$inc': {token_symbol: -token_reward}},
                    return_document=True
                )
                if not deduct_result:
                    await ctx.send("🚫 The reward pool for that token just ran out — try `/vote` again in a moment.")
                    return

                self.bot.wallets_collection.update_one(
                    {'user_id': user_id},
                    {
                        '$inc': {token_symbol: token_reward},
                        '$set': {
                            "vote_block": curr_time,
                            "last_vote_channel": str(ctx.channel.id),
                            "vote_notification_sent": False,
                        }
                    },
                    upsert=True
                )

                loop = asyncio.get_event_loop()
                vote_tx_hash = await create_onchain_tx(
                    loop, self.bot.transactions_collection,
                    tx_type="vote", from_addr="DTEMPEST_VOTE_REWARD", to_addr=user_id,
                    token_symbol=token_symbol, amount=token_reward,
                    precision=token_info.get('precision', 6),
                    description=f"Vote reward - {token_symbol}",
                    guild_id=ctx.guild.id if ctx.guild else None,
                    channel_id=ctx.channel.id
                )

                reward_embed = discord.Embed(
                    title="🎉 Vote Reward Claimed!",
                    description=(
                        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"Thank you for voting for **DTEMPEST**!\n\n"
                        f"Your support keeps us growing. 🚀\n"
                        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                    ),
                    color=discord.Color.green(),
                    timestamp=datetime.now(timezone.utc)
                )
                reward_embed.add_field(
                    name="💰 Reward",
                    value=self.format_quantity(token_reward, token_info),
                    inline=False
                )
                reward_embed.add_field(
                    name="⏰ Next Vote",
                    value="In 12 hours",
                    inline=False
                )
                reward_embed.add_field(name="🔗 Explorer", value=f"[View Transaction](https://bot.dtempest.site/explore/tx/{vote_tx_hash})", inline=False)
                reward_embed.set_image(url=VOTE_IMAGE)
                reward_embed.set_thumbnail(url=author.avatar.url if author.avatar else None)
                reward_embed.set_footer(text="DTEMPEST")

                await msg.edit(embed=reward_embed)
            elif last_no_account:
                em.title = "🔗 Top.gg Account Required"
                em.description = (
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "You need a **Top.gg account** linked to your Discord to vote!\n\n"
                    "**Step 1:** [Log in to Top.gg](https://top.gg/) with your Discord account\n"
                    f"**Step 2:** [Vote for DTEMPEST](https://top.gg/bot/{topgg_bot_id}/vote)\n"
                    "**Step 3:** Use `/vote` again to claim your reward!\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                )
                em.color = discord.Color.from_rgb(88, 101, 242)
                await msg.edit(embed=em)
            elif result == VOTE_NOT_DETECTED:
                em.title = "🔔 Vote Not Detected"
                em.description = (
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "It looks like you haven't voted yet.\n\n"
                    f"**[🔗 Click here to vote on Top.gg](https://top.gg/bot/{topgg_bot_id}/vote)**\n\n"
                    "Make sure you're logged in to Top.gg with your Discord account,\n"
                    "then try `/vote` again after voting!\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                )
                em.color = discord.Color.orange()
                await msg.edit(embed=em)
            else:
                em.title = "⚠️ Error Checking Vote"
                em.description = (
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "There was an issue verifying your vote.\n\n"
                    "Please try again in a few minutes.\n"
                    "If the problem persists, inform the bot owner.\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                )
                em.color = discord.Color.red()
                await msg.edit(embed=em)
        else:
            seconds = VOTE_COOLDOWN_SECONDS - delta
            hours, remainder = divmod(seconds, 3600)
            minutes, _ = divmod(remainder, 60)

            em = discord.Embed(
                title="⏳ Voting Cooldown",
                description=(
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"You've already voted recently!\n\n"
                    f"⏰ **Next Vote Available In:** `{int(hours)}h {int(minutes)}m`\n"
                    f"Come back then for more rewards! 🎁\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=discord.Color.from_rgb(255, 102, 0),
                timestamp=datetime.now(timezone.utc)
            )
            em.set_thumbnail(url=author.avatar.url if author.avatar else None)
            em.set_footer(text="DTEMPEST")
            await ctx.send(embed=em)

    @tasks.loop(seconds=60)
    async def check_vote_time(self):
        """Mirrors cogs/mine.py's check_mining_time — pings a user in the
        channel they last voted from once their 12h cooldown is back up."""
        if not self.bot.is_ready():
            return

        loop = asyncio.get_event_loop()
        try:
            query = {
                "vote_notification_sent": False,
                "vote_block": {"$exists": True},
                "last_vote_channel": {"$exists": True}
            }
            users_to_check = await loop.run_in_executor(
                None, lambda: list(self.bot.wallets_collection.find(query).sort("vote_block", 1).limit(50))
            )

            for user_doc in users_to_check:
                user_id = user_doc["user_id"]
                vote_block = user_doc["vote_block"]
                channel_id = user_doc["last_vote_channel"]

                if time.time() - vote_block >= VOTE_COOLDOWN_SECONDS:
                    channel = self.bot.get_channel(int(channel_id))
                    if channel:
                        try:
                            await channel.send(f"🗳️ <@{user_id}> you can vote again!")
                        except Exception as e:
                            log.error(f"Error sending vote notification to {user_id}: {e}")

                    await loop.run_in_executor(None, lambda uid=user_id: self.bot.wallets_collection.update_one(
                        {"user_id": uid},
                        {"$set": {"vote_notification_sent": True}}
                    ))

        except Exception as e:
            log.error(f"Error in check_vote_time loop: {e}")

    @check_vote_time.before_loop
    async def before_check_vote_time(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(VoteCommand(bot))
