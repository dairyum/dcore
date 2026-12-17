"""Frozen giveaway requirements, checked using fresh guild membership and WAX ownership."""
from datetime import datetime, timezone, timedelta
import asyncio
import re

import discord
from tools.nft_actions import NFTActionError


def rules_text(rules):
    lines = []
    if rules.get('role_id'):
        lines.append(f"Role: <@&{rules['role_id']}>")
    if rules.get('min_days'):
        lines.append(f"Server membership: at least {rules['min_days']} day(s)")
    if rules.get('collection'):
        lines.append(f"Verified WAX wallet: {rules['min_nfts']} NFT(s) from **{rules['collection']}**")
    return '\n'.join(lines) or 'Open to members with a DCORE wallet.'


async def validate_rules(bot, role, min_days, collection, min_nfts):
    if not 0 <= min_days <= 3650 or not 1 <= min_nfts <= 10000:
        raise NFTActionError('Use 0–3650 membership days and 1–10000 NFTs.')
    rules = {'role_id': str(role.id) if role else None, 'min_days': min_days,
             'collection': collection.strip().lower() if collection else None, 'min_nfts': min_nfts}
    if rules['collection']:
        if not re.fullmatch(r'[a-z1-5.]{1,12}', rules['collection']):
            raise NFTActionError('Enter a valid WAX collection name.')
        nft = bot.get_cog('NFTWallet')
        if not nft:
            raise NFTActionError('NFT verification is not available right now.')
        metadata = await nft.novopangea.api('/collections/' + rules['collection'])
        if not isinstance(metadata, dict) or metadata.get('collection_name') != rules['collection']:
            raise NFTActionError('That WAX collection could not be verified.')
    return rules if role or min_days or rules['collection'] else {}


async def check_rules(bot, guild_id, user_id, rules):
    guild = bot.get_guild(int(guild_id))
    if not guild:
        raise NFTActionError('Server membership verification is temporarily unavailable.')
    try:
        member = await guild.fetch_member(int(user_id))
    except discord.NotFound:
        return False, 'Member left the server.'
    except discord.HTTPException as exc:
        raise NFTActionError('Discord membership verification is temporarily unavailable.') from exc
    if member.bot:
        return False, 'Bots cannot enter.'
    if rules.get('role_id') and not member.get_role(int(rules['role_id'])):
        return False, 'Required role is missing.'
    if rules.get('min_days'):
        if not member.joined_at:
            raise NFTActionError('Membership start date could not be verified.')
        if member.joined_at > datetime.now(timezone.utc) - timedelta(days=rules['min_days']):
            return False, 'Minimum server membership age is not met.'
    if rules.get('collection'):
        profile = await asyncio.to_thread(bot.db['novo_passports'].find_one, {'_id': str(user_id)}) or {}
        if not profile.get('verified') or not profile.get('wax_account'):
            return False, 'Link and verify your WAX wallet with /nft passport link.'
        nft = bot.get_cog('NFTWallet')
        if not nft:
            raise NFTActionError('NFT ownership verification is temporarily unavailable.')
        eligible = await nft.holder_roles.nft_eligible({'collection': rules['collection'], 'min_count': rules['min_nfts'],
                                                      'source': 'wallet'}, str(user_id), profile['wax_account'])
        fresh = await asyncio.to_thread(bot.db['novo_passports'].find_one, {'_id': str(user_id)}) or {}
        if (fresh.get('wax_account'), fresh.get('verified')) != (profile['wax_account'], profile['verified']):
            raise NFTActionError('The verified wallet changed. Please try again.')
        if not eligible:
            return False, 'The verified wallet no longer holds the required NFTs.'
    return True, 'Requirements met.'
