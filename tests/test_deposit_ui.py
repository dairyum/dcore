import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from tools.deposit_ui import (build_deposit_embed, build_guide_embed, build_safety_embed,
                              build_overview, send_deposit_card, network_info)


class DepositCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace()

    async def test_required_memos_stay_visible_and_exact(self):
        for chain in ('wax', 'xrp', 'stellar', 'ton', 'toncoin'):
            embed = build_deposit_embed(self.bot, chain, 'TEST', 'destination.account', '0012345')
            field = next(f for f in embed.fields if 'REQUIRED' in f.name)
            self.assertIn('0012345', field.value)
            self.assertFalse(field.inline)
            self.assertIn('required', embed.description)
            self.assertIn('0012345', str(build_guide_embed(self.bot, chain, 'TEST', 'account', '0012345').to_dict()))
            self.assertIn('0012345', str(build_safety_embed(self.bot, chain, 'TEST', '0012345').to_dict()))

    async def test_evm_addresses_are_not_shortened(self):
        address = '0x' + 'a' * 40
        for chain in ('bnb', 'polygon', 'arbitrum', 'optimism', 'avalanche', 'sonic', 'base'):
            embed = build_deposit_embed(self.bot, chain, 'TEST', address, '')
            self.assertIn(address, embed.fields[0].value)
            self.assertFalse(any('REQUIRED' in f.name for f in embed.fields))
            self.assertTrue(any(f.name == 'Chain ID' for f in embed.fields))

    async def test_lightning_payment_hash_is_not_presented_as_memo(self):
        embed = build_deposit_embed(self.bot, 'lightning', 'SATS', 'lnbc123456', 'payment_hash')
        self.assertIn('BOLT11', embed.fields[0].name)
        self.assertNotIn('payment_hash', str(embed.to_dict()))
        self.assertFalse(any('REQUIRED' in f.name for f in embed.fields))
        long_invoice = 'lnbc' + 'a' * 1500
        embed = build_deposit_embed(self.bot, 'lightning', 'SATS', long_invoice, '')
        self.assertIn('Copy invoice', embed.fields[0].value)
        self.assertLess(len(embed.fields[0].value), 1024)

    async def test_network_aliases_keep_chain_identity(self):
        self.assertEqual(network_info('arbitrum_one'), network_info('arbitrum'))
        self.assertEqual(network_info('toncoin'), network_info('ton'))
        self.assertIn('128 confirmations', network_info('polygon')[2])

    async def test_supported_tokens_overview_uses_current_prefix(self):
        embed = build_overview(self.bot, [{'symbol': 'NOVO'}, {'symbol': 'WAX'}], '!')
        self.assertIn('!deposit TOKEN', embed.description)
        self.assertIn('NOVO', embed.fields[1].value)
        self.assertNotIn('/help deposit', str(embed.to_dict()))

    async def test_missing_attachment_permission_keeps_deposit_details(self):
        error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing Attach Files')
        ctx = SimpleNamespace(send=AsyncMock(side_effect=[error, 'message']))
        embed = build_deposit_embed(self.bot, 'wax', 'NOVO', 'tempestgame1', '12345678')
        view = SimpleNamespace(message=None)
        await send_deposit_card(ctx, embed, view)
        self.assertEqual(view.message, 'message')
        self.assertEqual(ctx.send.await_count, 2)
        self.assertIn('12345678', str(ctx.send.call_args.kwargs['embed'].to_dict()))
        self.assertFalse(ctx.send.call_args.kwargs['embed'].thumbnail.url)


if __name__ == '__main__':
    unittest.main()
