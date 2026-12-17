"""Persistent multi-round trivia with one confirmed budget and atomic payouts."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4

import discord
from pymongo import ReturnDocument
from tools.nft_actions import NFTActionError, transaction
from tools.community_budget import move_wallet_balance, reserve_budget, settle_budget


def now():
    return datetime.now(timezone.utc)


def allocate_prizes(scores, amount, precision):
    # Existing wallet balances are BSON doubles. Keep payouts within both
    # token precision and 15 significant decimal digits so float conversion
    # cannot manufacture a negative rounding refund for 18-decimal tokens.
    budget = Decimal(str(amount))
    payout_precision = min(precision, max(0, 14 - budget.adjusted()))
    units = int(budget * (10 ** payout_precision))
    positive = {uid: score for uid, score in scores.items() if score > 0}
    total = sum(positive.values())
    if not total:
        return {}
    shares = {uid: units * score // total for uid, score in positive.items()}
    remainder = units - sum(shares.values())
    order = sorted(positive, key=lambda uid: (-(units * positive[uid] % total), uid))
    for uid in order[:remainder]:
        shares[uid] += 1
    return {uid: float(Decimal(value).scaleb(-payout_precision)) for uid, value in shares.items() if value}


def round_card(row):
    question = row['questions'][row['round']]
    options = '\n'.join(f"**{'ABCD'[i]}.** {value}" for i, value in enumerate(question['options']))
    card = discord.Embed(title=f"Trivia · Round {row['round'] + 1}/{len(row['questions'])}",
        description=f"**{question['question']}**\n\n{options}", color=0x5865F2)
    card.add_field(name='Total tournament budget', value=f"{row['amount']} {row['token']}")
    card.add_field(name='Category / difficulty', value=f"{question['category']} · {question['difficulty']}")
    card.add_field(name='Answer time', value=f"{row['duration']} seconds per round")
    card.set_footer(text='One answer per member per round · Correct answers earn points · Final prizes proportional to points · ' + question['source'])
    return card


def final_card(row):
    rankings = sorted(row.get('scores', {}).items(), key=lambda item: (-item[1], item[0]))
    prizes = row.get('prizes', {})
    lines = [f"{index + 1}. <@{uid}> · **{score} point(s)** · {prizes.get(uid, 0):g} {row['token']}"
             for index, (uid, score) in enumerate(rankings[:20])]
    card = discord.Embed(title='Trivia tournament cancelled' if row.get('cancelled') else 'Trivia tournament completed', description='\n'.join(lines) or 'No correct answers.', color=0x2ECC71)
    card.add_field(name='Confirmed budget', value=f"{row['amount']} {row['token']}")
    card.add_field(name='Paid to participants', value=f"{sum(Decimal(str(v)) for v in prizes.values())} {row['token']}")
    if row.get('refund'):
        card.add_field(name='Returned to event budget' if row.get('budget_id') else 'Returned to organizer',
                       value=f"{row['refund']} {row['token']}")
    card.set_footer(text=f"DCORE · {len(row['questions'])} rounds · Session {row['_id']}")
    return card


class TriviaSessions:
    def __init__(self, bot):
        self.bot, self.db = bot, bot.db
        self.rows, self.wallets = bot.db['trivia_sessions'], bot.wallets_collection

    async def create(self, ctx, token, amount, duration, questions, budget_id=None):
        reference = uuid4().hex
        row = {'_id': reference, 'organizer': str(ctx.author.id), 'channel_id': ctx.channel.id,
               'guild_id': ctx.guild.id if ctx.guild else None, 'token': token['symbol'], 'precision': int(token.get('precision', 8)),
               'amount': str(amount), 'duration': duration, 'questions': questions, 'round': 0,
               'answers': {}, 'entrants': {}, 'scores': {}, 'state': 'ready', 'created': now().isoformat(), 'next_check': now().isoformat(),
               'budget_id': budget_id}
        member = None
        if budget_id:
            if not ctx.guild or token['symbol'] != 'NOVO':
                raise NFTActionError('Server budgets support NOVO tournaments in a server.')
            try:
                member = await ctx.guild.fetch_member(ctx.author.id)
            except discord.HTTPException as exc:
                raise NFTActionError('Your event organizer access could not be verified.') from exc

        def reserve(session):
            if budget_id:
                reserve_budget(self.db, budget_id, ctx.guild.id, member, 'trivia', reference, Decimal(str(amount)), session)
                self.rows.insert_one(row, session=session)
                return row
            wallet = self.wallets.find_one({'user_id': row['organizer']}, session=session)
            if not wallet:
                raise NFTActionError('Create a DCORE wallet before starting a tournament.')
            result = self.wallets.update_one({'_id': wallet['_id'], row['token']: {'$gte': float(amount)}},
                {'$inc': {row['token']: -float(amount)}}, session=session)
            if not result.modified_count:
                raise NFTActionError('Insufficient balance for the confirmed tournament budget.')
            saved = {**row, 'organizer_wallet': wallet['_id']}
            self.rows.insert_one(saved, session=session)
            return saved
        return await transaction(self.db, reserve)

    async def answer(self, interaction, reference, round_index, answer_index):
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = str(interaction.user.id)
        row = await asyncio.to_thread(self.rows.find_one, {'_id': reference, 'state': 'open', 'round': round_index})
        if (not row or row['ends'] <= now().isoformat() or row.get('message_id') != interaction.message.id
                or uid == row['organizer'] or interaction.user.bot):
            await interaction.followup.send('This round is closed, or you cannot enter your own tournament.', ephemeral=True)
            return
        wallet = await asyncio.to_thread(self.wallets.find_one, {'user_id': uid}, {'_id': 1})
        if not wallet:
            await interaction.followup.send('Open /balance to create your DCORE wallet before answering.', ephemeral=True)
            return
        path = f'answers.{round_index}.{uid}'
        result = await asyncio.to_thread(self.rows.update_one,
            {'_id': reference, 'state': 'open', 'round': round_index, 'ends': {'$gt': now().isoformat()}, path: {'$exists': False}},
            {'$set': {path: answer_index, f'entrants.{uid}': wallet['_id']}})
        await interaction.followup.send(f"Answer {'ABCD'[answer_index]} locked in." if result.modified_count
                                        else 'You already answered, or the round just closed.', ephemeral=True)

    async def close_round(self, row):
        if row['ends'] > now().isoformat():
            return
        question = row['questions'][row['round']]
        answers = row.get('answers', {}).get(str(row['round']), {})
        scores = dict(row.get('scores', {}))
        for uid, answer in answers.items():
            scores[uid] = scores.get(uid, 0) + int(answer == question['correct_index'])
        final = row['round'] + 1 == len(row['questions'])
        result = await asyncio.to_thread(self.rows.update_one,
            {'_id': row['_id'], 'state': 'open', 'round': row['round'], 'answers': row['answers'], 'ends': {'$lte': now().isoformat()}},
            {'$set': {'scores': scores, 'state': 'settling' if final else 'ready',
                      'round': row['round'] if final else row['round'] + 1}})
        if result.modified_count:
            try:
                message = self.bot.get_partial_messageable(row['channel_id']).get_partial_message(row['message_id'])
                await message.edit(content=f"Round {row['round'] + 1} closed. Correct answer: **{'ABCD'[question['correct_index']]}. {question['options'][question['correct_index']]}**",
                                   view=None, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    async def settle(self, reference):
        def pay(session):
            row = self.rows.find_one({'_id': reference}, session=session)
            if row['state'] != 'settling':
                return row
            prizes = {} if row.get('cancelled') else allocate_prizes(row['scores'], row['amount'], row['precision'])
            payouts = [(uid, row['entrants'][uid], value) for uid, value in prizes.items()]
            spent = sum((Decimal(str(value)) for value in prizes.values()), Decimal(0))
            refund = float(Decimal(row['amount']) - spent)
            if row.get('budget_id'):
                settle_budget(self.db, row['budget_id'], 'trivia', reference, spent, session, close=True)
            elif refund:
                payouts.append((row['organizer'], row['organizer_wallet'], refund))
            for uid, wallet_id, value in payouts:
                if row.get('budget_id'):
                    move_wallet_balance(self.wallets, {'_id': wallet_id, 'user_id': uid}, Decimal(str(value)), session)
                    continue
                result = self.wallets.update_one({'_id': wallet_id}, {'$inc': {row['token']: value}}, session=session)
                if not result.matched_count:
                    raise NFTActionError('A tournament wallet could not be found. Payout remains pending.')
            self.rows.update_one({'_id': reference}, {'$set': {'state': 'paid', 'prizes': prizes, 'refund': refund,
                'payouts': [{'user': uid, 'amount': value} for uid, _, value in payouts]}}, session=session)
            return self.rows.find_one({'_id': reference}, session=session)
        row = await transaction(self.db, pay)
        if row['state'] == 'paid':
            from cogs.mine import create_onchain_tx
            for payout in row['payouts']:
                await create_onchain_tx(asyncio.get_running_loop(), self.bot.transactions_collection,
                    tx_type='trivia', from_addr=row['organizer'], to_addr=payout['user'], token_symbol=row['token'],
                    amount=payout['amount'], precision=row['precision'], description='Trivia tournament reward / refund',
                    guild_id=row.get('guild_id'), channel_id=row['channel_id'], operation_id=f"trivia:{reference}:{payout['user']}")
            await asyncio.to_thread(self.rows.update_one, {'_id': reference, 'state': 'paid'},
                                    {'$set': {'state': 'completed', 'finished': now().isoformat()}})

    async def tick(self):
        rows = await asyncio.to_thread(lambda: list(self.rows.find({'state': {'$in': ['ready', 'open', 'settling', 'paid', 'completed']},
            'announced': {'$ne': True}}).sort('next_check', 1).limit(30)))
        for entry in rows:
            lease = uuid4().hex
            row = await asyncio.to_thread(self.rows.find_one_and_update,
                {'_id': entry['_id'], '$or': [{'lease_until': {'$exists': False}}, {'lease_until': {'$lt': now().isoformat()}}]},
                {'$set': {'lease': lease, 'lease_until': (now() + timedelta(minutes=2)).isoformat(), 'next_check': now().isoformat()}},
                return_document=ReturnDocument.AFTER)
            if not row:
                continue
            try:
                if row['state'] == 'ready':
                    view = session_view(row)
                    try:
                        channel = self.bot.get_channel(row['channel_id'])
                        if channel is None:
                            channel = await self.bot.fetch_channel(row['channel_id'])
                        message = await channel.send(embed=round_card(row), view=view, allowed_mentions=discord.AllowedMentions.none())
                    except (discord.Forbidden, discord.NotFound):
                        await asyncio.to_thread(self.rows.update_one, {'_id': row['_id']}, {'$set': {'state': 'settling', 'cancelled': True}})
                        continue
                    await asyncio.to_thread(self.rows.update_one, {'_id': row['_id'], 'state': 'ready', 'round': row['round']},
                        {'$set': {'state': 'open', 'message_id': message.id, 'ends': (now() + timedelta(seconds=row['duration'])).isoformat()}})
                elif row['state'] == 'open' and row['ends'] <= now().isoformat():
                    await self.close_round(row)
                elif row['state'] in ('settling', 'paid'):
                    await self.settle(row['_id'])
                elif row['state'] == 'completed':
                    if row.get('message_id'):
                        try:
                            message = self.bot.get_partial_messageable(row['channel_id']).get_partial_message(row['message_id'])
                            await message.edit(content=None, embed=final_card(row), view=None, allowed_mentions=discord.AllowedMentions.none())
                        except (discord.Forbidden, discord.NotFound):
                            pass
                    await asyncio.to_thread(self.rows.update_one, {'_id': row['_id']}, {'$set': {'announced': True}})
            except Exception:
                import logging
                logging.getLogger(__name__).exception('Trivia session %s will be recovered', row['_id'])
            finally:
                await asyncio.to_thread(self.rows.update_one, {'_id': row['_id'], 'lease': lease}, {'$set': {'lease_until': now().isoformat()}})


class TriviaAnswer(discord.ui.DynamicItem[discord.ui.Button], template=r'trivia:session:(?P<ref>[a-f0-9]{32}):(?P<round>[0-9]):(?P<answer>[0-3])'):
    def __init__(self, reference, round_index, answer_index):
        self.reference, self.round_index, self.answer_index = reference, round_index, answer_index
        super().__init__(discord.ui.Button(label='ABCD'[answer_index], custom_id=f'trivia:session:{reference}:{round_index}:{answer_index}', style=discord.ButtonStyle.primary))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['ref'], int(match['round']), int(match['answer']))

    async def callback(self, interaction):
        await interaction.client.get_cog('TriviaDrop').sessions.answer(interaction, self.reference, self.round_index, self.answer_index)


def session_view(row):
    view = discord.ui.View(timeout=None)
    for index in range(4):
        view.add_item(TriviaAnswer(row['_id'], row['round'], index))
    return view
