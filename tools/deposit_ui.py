"""DCORE deposit cards shared by the main view, guide and safety details."""
import discord

from tools.help_branding import ASSETS, COLOR, emoji

NETWORKS = {
    'wax': ('WAX Mainnet', None, 'Checked every 60 seconds'),
    'bnb': ('BNB Smart Chain · BEP20', '56', '12 confirmations'),
    'polygon': ('Polygon Mainnet', '137', '128 confirmations'),
    'arbitrum': ('Arbitrum One', '42161', 'Checked every 60 seconds'),
    'optimism': ('Optimism Mainnet', '10', 'Checked every 60 seconds'),
    'avalanche': ('Avalanche C-Chain', '43114', 'Checked every 60 seconds'),
    'sonic': ('Sonic Mainnet', '146', 'Checked every 60 seconds'),
    'base': ('Base Mainnet', '8453', 'Checked every 60 seconds'),
    'fantom': ('Fantom Opera', '250', 'Checked every 60 seconds'),
    'ethereum': ('Ethereum Mainnet', '1', 'After network confirmation'),
    'banano': ('Banano', None, 'Checked every 60 seconds'),
    'nano': ('Nano', None, 'Checked every 60 seconds'),
    'xrp': ('XRP Ledger', None, 'Checked every 60 seconds'),
    'stellar': ('Stellar', None, 'Checked every 60 seconds'),
    'solana': ('Solana Mainnet', None, 'Checked every 60 seconds'),
    'tron': ('TRON Mainnet', None, 'Checked every 60 seconds'),
    'ton': ('TON Mainnet', None, 'Checked every 60 seconds'),
    'doge': ('Dogecoin', None, 'After network confirmation'),
    'ltc': ('Litecoin', None, '1 confirmation · checked every 60 seconds'),
    'lightning': ('Bitcoin Lightning', None, 'After invoice payment is detected'),
}
ALIASES = {'arbitrum_one': 'arbitrum', 'op': 'optimism', 'avax': 'avalanche',
           'toncoin': 'ton', 'dogecoin': 'doge', 'litecoin': 'ltc',
           'btc': 'lightning', 'sats': 'lightning', 'ln': 'lightning'}
MEMO_LABELS = {'wax': 'Memo', 'xrp': 'Destination tag', 'stellar': 'Memo ID', 'ton': 'Comment / memo'}


def network_key(blockchain):
    key = blockchain.lower()
    return ALIASES.get(key, key)


def network_info(blockchain):
    key = network_key(blockchain)
    return NETWORKS.get(key, (blockchain.upper(), None, 'After network confirmation'))


def memo_label(blockchain):
    return MEMO_LABELS.get(network_key(blockchain))


def brand_card(bot, title, description, color=COLOR, artwork=True):
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_author(name='DCORE · Deposits')
    if artwork and (ASSETS / 'emojis' / 'dcore_mascot.png').is_file():
        embed.set_thumbnail(url='attachment://dcore-mascot.png')
    embed.set_footer(text='DCORE · Your wallet, your next move')
    return embed


def deposit_files():
    path = ASSETS / 'emojis' / 'dcore_mascot.png'
    return [discord.File(path, filename='dcore-mascot.png')] if path.is_file() else []


async def send_deposit_card(ctx, embed, view=None):
    files = deposit_files()
    try:
        try:
            message = await ctx.send(embed=embed, view=view, files=files, ephemeral=True)
        except discord.Forbidden:
            embed.set_thumbnail(url=None)
            message = await ctx.send(embed=embed, view=view, ephemeral=True)
        if view is not None:
            view.message = message
        return message
    finally:
        for file in files:
            file.close()


def build_deposit_embed(bot, blockchain, token, address, extra, *, artwork=True):
    network, chain_id, processing = network_info(blockchain)
    key = network_key(blockchain)
    label = memo_label(blockchain)
    description = f'{emoji(bot, "economy")} Send **{token}** on **{network}** only.'
    if label:
        description += f'\n**{label} required** · Include it with every transfer.'
    embed = brand_card(bot, f'Deposit {token}', description, artwork=artwork)
    address_label = 'Destination account' if key == 'wax' else 'Deposit address'
    if key == 'lightning':
        address_label = 'Payment invoice · BOLT11'
    if len(str(address)) <= 990:
        embed.add_field(name=address_label, value=f'```\n{address}\n```', inline=False)
    else:
        embed.add_field(name=address_label, value='Use **Copy invoice** to get the complete payment request.', inline=False)
    if label:
        embed.add_field(name=f'⚠ {label.upper()} — REQUIRED', value=f'```\n{extra}\n```', inline=False)
        embed.add_field(name='Before you send',
                        value=f'Without the correct **{label.lower()}**, your deposit cannot be matched to your account.',
                        inline=False)
    embed.add_field(name='Network', value=network, inline=True)
    if chain_id:
        embed.add_field(name='Chain ID', value=f'`{chain_id}`', inline=True)
    embed.add_field(name='Crediting', value=processing, inline=True)
    embed.set_footer(text='DCORE · Verify the network and deposit details before confirming')
    return embed


def build_guide_embed(bot, blockchain, token, address, extra, *, artwork=True):
    network, _, processing = network_info(blockchain)
    label = memo_label(blockchain)
    embed = brand_card(bot, f'How to deposit {token}', f'Three steps · **{network}**', artwork=artwork)
    if network_key(blockchain) == 'lightning':
        steps = ('Open a Lightning-compatible wallet.',
                 'Choose **Pay invoice** and paste the invoice or scan its QR code.',
                 'Verify the amount and invoice validity, then confirm payment.')
    else:
        steps = (f'Open your wallet and select **{network}**.',
                 f'Select **Send {token}** and use **Copy details** on your deposit card.' if label else
                 f'Select **Send {token}** and paste your deposit address.',
                 f'Include your **{label.lower()}** exactly as shown, then confirm.' if label else
                 'Verify the token, network and full address, then confirm.')
    for number, step in enumerate(steps, 1):
        embed.add_field(name=f'{number:02d}', value=step, inline=False)
    if label:
        embed.add_field(name=f'{label} · required', value=f'`{extra}`', inline=False)
    embed.set_footer(text=f'DCORE · {processing}')
    return embed


def build_safety_embed(bot, blockchain, token, extra, *, artwork=True):
    network, _, _ = network_info(blockchain)
    label = memo_label(blockchain)
    embed = brand_card(bot, 'Before you deposit', f'Check these details for **{token}**.',
                       color=0xFFB703, artwork=artwork)
    embed.add_field(name='Correct network', value=f'Send only on **{network}**. An address alone does not identify the network.', inline=False)
    if label:
        embed.add_field(name=f'{label} required', value=f'Use **your own** {label.lower()}: `{extra}`. Missing or incorrect details prevent automatic crediting.', inline=False)
    if network_key(blockchain) == 'lightning':
        embed.add_field(name='Lightning invoice only', value='Pay this request with a Lightning wallet. Do not send an on-chain Bitcoin transfer.', inline=False)
    else:
        embed.add_field(name='Supported token only', value=f'Send **{token}**. Keep the transaction ID until your deposit appears in your balance.', inline=False)
    if network_key(blockchain) in ('bnb', 'polygon', 'arbitrum', 'optimism', 'avalanche', 'sonic', 'base', 'ethereum', 'fantom'):
        embed.add_field(name='Sending fees', value='Your sending wallet needs the native network token to pay gas.', inline=False)
    if network_key(blockchain) == 'wax':
        embed.add_field(name='Token transfers only', value='Do not send NFTs through this token deposit flow.', inline=False)
    embed.set_footer(text='DCORE · Check first, confirm second')
    return embed


def build_overview(bot, tokens, prefix, *, artwork=True):
    embed = brand_card(bot, 'Fund your DCORE wallet',
        f'{emoji(bot, "economy")} Choose a token to get your deposit details.\n'
        f'**Use** `/deposit TOKEN` or `{prefix}deposit TOKEN`.', artwork=artwork)
    embed.add_field(name='Try a deposit', value='`/deposit WAX` · `/deposit NOVO` · `/deposit POL`', inline=False)
    symbols = sorted({token['symbol'] for token in tokens})
    display = '  ·  '.join(f'`{symbol}`' for symbol in symbols[:24])
    if len(symbols) > 24:
        display += f'\n+ {len(symbols) - 24} more tokens'
    embed.add_field(name='Supported tokens', value=display or 'No tokens available right now.', inline=False)
    embed.set_footer(text='DCORE · Your next screen shows the exact network and any required memo')
    return embed
