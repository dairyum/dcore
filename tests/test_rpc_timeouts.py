import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image
import requests

from cogs.deposit_handlers import solana as deposits
from tools import nft_gallery as gallery
from tools import solana_helper as sol


class SolanaTimeouts(unittest.TestCase):
    def test_408_then_success(self):
        error = requests.Response()
        error.status_code = 408
        good = Mock()
        good.json.return_value = {'result': {'value': 250000000}}
        with patch.object(sol, '_get_session') as session, patch.object(sol.time, 'sleep') as sleep:
            post = session.return_value.post
            post.side_effect = [error, good]
            self.assertEqual(sol.check_balance('test'), .25)
            sleep.assert_called_once()
            self.assertEqual([c.kwargs['json']['method'] for c in post.call_args_list], ['getBalance'] * 2)

    def test_no_fake_zero_and_no_write_retry(self):
        with patch.object(sol, '_rpc_call', side_effect=requests.Timeout) as rpc, patch.object(sol.time, 'sleep'):
            with self.assertRaises(sol.SolanaReadError):
                sol.check_balance('test')
            self.assertEqual(rpc.call_count, 3)
            with self.assertRaises(ValueError):
                sol._read('sendTransaction', [])
            self.assertEqual(rpc.call_count, 3)
        with patch.object(sol, '_rpc_call', side_effect=[{}, {'value': 0}]):
            with self.assertRaises(sol.SolanaReadError):
                sol.check_balance('test')
            self.assertEqual(sol.check_balance('test'), 0.0)

    def test_unavailable_transaction_is_not_a_zero_deposit(self):
        with patch.object(sol, '_rpc_call', return_value=None), patch.object(sol.time, 'sleep'):
            with self.assertRaises(sol.SolanaReadError):
                sol.get_incoming_amount('sig', 'wallet')


class DepositTimeouts(unittest.IsolatedAsyncioTestCase):
    async def test_idle_and_partial_reads_do_not_sweep_or_advance(self):
        wallets = Mock()
        handler = deposits.SolanaDeposit(Mock(), wallets, None)
        handler.notify_user = AsyncMock()
        handler.log_deposit = AsyncMock()
        args = (asyncio.get_running_loop(), '7', 'wallet', {'solana_seed_index': 2, 'solana_last_sig': 'old'})
        batch = [{'signature': 'latest'}, {'signature': 'first'}]
        with (patch.object(deposits, 'get_new_signatures', side_effect=[[], batch, batch, batch]),
              patch.object(deposits, 'get_incoming_amount', side_effect=[1, sol.SolanaReadError(), 1, .5, 1, .5]),
              patch.object(deposits, 'sweep_user_wallet_to_main', return_value={}) as sweep):
            await handler._check_and_sweep_user(*args)
            with self.assertRaises(sol.SolanaReadError):
                await handler._check_and_sweep_user(*args)
            wallets.update_one.assert_not_called()
            sweep.assert_not_called()
            wallets.update_one.return_value.modified_count = 1
            await handler._check_and_sweep_user(*args)
            wallets.update_one.assert_called_once_with(
                {'user_id': '7', 'solana_address': 'wallet', 'solana_last_sig': 'old'},
                {'$set': {'solana_last_sig': 'latest'}, '$inc': {'SOL': 1.5}})
            wallets.update_one.return_value.modified_count = 0
            await handler._check_and_sweep_user(*args)
            handler.notify_user.assert_awaited_once()
            sweep.assert_called_once()


class ThumbnailTimeouts(unittest.IsolatedAsyncioTestCase):
    async def test_slow_gateway_uses_second_then_disk_after_restart(self):
        image = Image.new('RGBA', (32, 40), 'teal')
        async def gateway(session, base, key):
            if base == gallery.GATEWAYS[0]:
                await asyncio.sleep(30)
            return image
        media = gallery.GalleryMedia(None)
        media._gateway = AsyncMock(side_effect=gateway)
        fields = {'image': 'Qm' + 'A' * 44}
        with (tempfile.TemporaryDirectory(dir='.') as folder, patch.object(gallery, 'THUMB_DIR', Path(folder)),
              patch.object(gallery, 'GATEWAY_DELAY', .01)):
            a, b = await asyncio.wait_for(asyncio.gather(media._art(fields), media._art(fields)), 5)
            self.assertIs(a, b)
            self.assertEqual(media._gateway.await_count, 2)
            restarted = gallery.GalleryMedia(None)
            restarted._download = AsyncMock()
            cached = await restarted._art(fields)
            self.assertEqual(cached.tobytes(), image.tobytes())
            restarted._download.assert_not_awaited()

    async def test_slow_video_can_finish_while_backup_loads(self):
        media = gallery.GalleryMedia(None)
        finish = asyncio.Event()
        async def fetch(key):
            if key[1]:
                await finish.wait()
                return 'video'
            return 'backup'
        media._fetch = AsyncMock(side_effect=fetch)
        fields = {'video': 'Qm' + 'X' * 44, 'imgback': 'Qm' + 'Y' * 44}
        with patch.object(gallery, 'BACKUP_DELAY', .01):
            self.assertEqual(await media._art(fields), 'backup')
            finish.set()
            self.assertEqual(await asyncio.gather(*media.pending.values()), ['video'])
