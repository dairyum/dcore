import asyncio
import time
import unittest
import discord
from discord.ext import commands
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from flask import Flask
from social_fakes import Database
from tools.media_sessions import MediaStore, position, youtube_id
from tools.cinema_web import create_cinema_blueprint
from cogs.media import Media, queue_embed, track_id


def item(key='one', video='abcdefghijk'):
    return {'id': key, 'video_id': video, 'title': 'A community video', 'duration': 120}


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.store = MediaStore(self.db['media_sessions'])
        self.store.start(1, 'cinema', 10, 100, [10, 20, 30])

    def test_youtube_links_reject_arbitrary_hosts_and_credentials(self):
        for url in ['https://youtu.be/abcdefghijk', 'https://www.youtube.com/watch?v=abcdefghijk', 'abcdefghijk', 'https://youtube.com/shorts/abcdefghijk']:
            self.assertEqual(youtube_id(url), 'abcdefghijk')
        for url in ['http://youtube.com/watch?v=abcdefghijk', 'https://youtube.com.evil.test/watch?v=abcdefghijk', 'https://evil.test/abcdefghijk', 'https://user@youtube.com/watch?v=abcdefghijk', 'https://youtube.com:8080/watch?v=abcdefghijk', 'https://youtube.com/playlist?list=abc']:
            with self.assertRaises(ValueError): youtube_id(url)

    def test_votes_change_and_ties_follow_queue_order(self):
        self.store.add(1, 'cinema', item(), 10)
        self.store.add(1, 'cinema', item('two', '12345678901'), 20)
        self.store.vote(1, 'one', 10)
        self.store.vote(1, 'two', 10)
        self.assertEqual(self.store.get(1, 'cinema')['votes'], {'10': 'two'})
        self.store.vote(1, 'one', 20)
        result = self.store.advance(1, 'cinema', user_id=10)
        self.assertEqual(result['current']['id'], 'one')
        self.assertEqual(result['votes'], {})

    def test_most_voted_wins_and_stale_completion_cannot_skip(self):
        for key, video in [('one','abcdefghijk'), ('two','12345678901')]: self.store.add(1,'cinema',item(key,video),10)
        self.store.vote(1,'two',20)
        self.assertEqual(self.store.advance(1,'cinema')['current']['id'], 'two')
        self.assertEqual(self.store.advance(1,'cinema',expected_id='old')['current']['id'], 'two')

    def test_membership_and_host_permissions(self):
        with self.assertRaises(PermissionError): self.store.add(1,'cinema',item(),99)
        with self.assertRaises(PermissionError): self.store.advance(1,'cinema',user_id=20)
        with self.assertRaises(PermissionError): self.store.pause(1,'cinema',True,user_id=20)
        with self.assertRaises(PermissionError): self.store.stop(1,'cinema',20)
        state = self.store.get(1,'cinema')
        with self.assertRaises(PermissionError): self.store.authorize(state,10,state['members_at']+46)

    def test_pause_freezes_clock_then_resume_continues(self):
        self.store.add(1,'cinema',item(),10)
        self.store.advance(1,'cinema',now=100)
        state = self.store.pause(1,'cinema',True,now=130)
        self.assertEqual(position(state,1000),30)
        state = self.store.pause(1,'cinema',False,now=1000)
        self.assertEqual(position(state,1010),40)
        self.assertEqual(position(state,9999),120)

    def test_queue_limits_duplicates_and_invalid_votes(self):
        self.store.add(1,'cinema',item(),10)
        with self.assertRaises(ValueError): self.store.add(1,'cinema',item('two'),20)
        with self.assertRaises(ValueError): self.store.vote(1,'missing',20)
        for index in range(9): self.store.add(1,'cinema',item(str(index),f'{index:011}'),10)
        with self.assertRaises(ValueError): self.store.add(1,'cinema',item('limit','zzzzzzzzzzz'),10)
        self.store.mutate(1,'cinema',lambda s:s.update(queue=[item(str(i),f'{i:011}') for i in range(50)]))
        with self.assertRaises(ValueError): self.store.add(1,'cinema',item('full','zzzzzzzzzzz'),20)

    def test_atomic_votes_keep_every_member(self):
        self.store.add(1,'cinema',item(),10)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda uid:self.store.vote(1,'one',uid),[10,20,30]))
        self.assertEqual(len(self.store.get(1,'cinema')['votes']),3)

    def test_host_transfer_removes_votes_and_empty_room_ends(self):
        self.store.add(1,'cinema',item(),10)
        self.store.vote(1,'one',10)
        state = self.store.refresh(1,'cinema',[20,30])
        self.assertEqual(state['host_id'],'20')
        self.assertEqual(state['votes'],{})
        self.assertFalse(self.store.refresh(1,'cinema',[])['active'])

    def test_stop_restart_keeps_playlist(self):
        self.store.add(1,'cinema',item(),10)
        self.store.stop(1,'cinema',10)
        state = self.store.start(1,'cinema',20,100,[20])
        self.assertEqual(state['queue'][0]['id'],'one')
        self.assertEqual(state['host_id'],'20')

    def test_dj_rotation_hourly_and_departure(self):
        now=time.time()
        self.store.start(1,'radio',10,100,[10,20,30],now=now)
        self.store.dj_action(1,20,'join')
        self.store.dj_action(1,30,'join')
        self.assertEqual(self.store.dj(self.store.refresh(1,'radio',[10,20,30],now+3599)),'10')
        self.assertEqual(self.store.dj(self.store.refresh(1,'radio',[10,20,30],now+3600)),'20')
        state=self.store.refresh(1,'radio',[10,20,30],now+10800)
        self.assertEqual(self.store.dj(state),'10')
        self.assertEqual(state['next_dj_at'],now+14400)
        state=self.store.refresh(1,'radio',[20,30],now+10801)
        self.assertEqual(self.store.dj(state),'20')

    def test_dj_pick_permissions_and_leave(self):
        self.store.start(1,'radio',10,100,[10,20,30])
        self.store.add(1,'radio',item(),10)
        self.store.add(1,'radio',item('two','12345678901'),20)
        self.store.dj_action(1,20,'join')
        with self.assertRaises(PermissionError): self.store.dj_action(1,20,'choose','two')
        self.store.dj_action(1,10,'choose','two')
        self.assertEqual(self.store.advance(1,'radio')['current']['id'],'two')
        self.store.dj_action(1,20,'leave')
        self.assertEqual(self.store.get(1,'radio')['djs'],['10'])

    def test_public_response_has_counts_not_private_votes(self):
        self.store.add(1,'cinema',item(),10)
        self.store.vote(1,'one',20)
        public=self.store.public(self.store.get(1,'cinema'),20)
        self.assertEqual(public['queue'][0]['votes'],1)
        self.assertTrue(public['queue'][0]['voted'])
        self.assertNotIn('members',public)
        self.assertNotIn('votes',public)

    def test_queue_embed_and_track_selection(self):
        self.store.add(1,'cinema',item(),10)
        state=self.store.get(1,'cinema')
        self.assertEqual(track_id(state,'1'),'one')
        self.assertEqual(track_id(state,'one'),'one')
        with self.assertRaises(ValueError): track_id(state,'9')
        self.assertLess(len(queue_embed(state)),6000)
        self.store.mutate(1,'cinema',lambda s:s.update(queue=[{**item(str(i),f'{i:011}'),'title':'X'*180} for i in range(50)]))
        embed=queue_embed(self.store.get(1,'cinema'),5)
        self.assertTrue(any('`41`' in field.value for field in embed.fields))
        self.assertTrue(all(len(field.value)<=1024 for field in embed.fields))


class CinemaAPITests(unittest.TestCase):
    def setUp(self):
        self.db=Database()
        self.store=MediaStore(self.db['media_sessions'])
        self.state=self.store.start(1,'cinema',10,100,[10,20])
        self.user={'user_id':'10'}
        app=Flask(__name__)
        app.register_blueprint(create_cinema_blueprint(self.db,lambda:self.user))
        self.client=app.test_client()

    def post(self,action,**extra):
        return self.client.post('/api/cinema/1',json={'action':action,'session_id':self.state['session_id'],**extra})

    def test_requires_login_and_live_voice_membership(self):
        self.user=None
        self.assertEqual(self.client.get('/api/cinema/1').status_code,401)
        self.user={'user_id':'99'}
        self.assertEqual(self.client.get('/api/cinema/1').status_code,403)
        self.user={'user_id':'10'}
        self.store.mutate(1,'cinema',lambda s:s.update(members_at=time.time()-46))
        self.assertEqual(self.client.get('/api/cinema/1').status_code,403)

    def test_add_vote_and_control_with_private_state(self):
        with patch('tools.cinema_web.youtube_metadata',return_value=item()):
            response=self.post('add',url='https://youtu.be/abcdefghijk')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.user={'user_id':'20'}
        self.assertEqual(self.post('vote',item_id='one').json['queue'][0]['votes'],1)
        self.assertEqual(self.post('next').status_code,403)
        self.user={'user_id':'10'}
        self.assertEqual(self.post('next').json['current']['id'],'one')
        self.assertTrue(self.post('pause').json['paused'])
        self.assertFalse(self.post('resume').json['paused'])
        self.assertFalse(self.post('stop').json['active'])

    def test_rejects_invalid_input_and_old_session_tabs(self):
        self.assertEqual(self.post('unknown').status_code,400)
        self.assertEqual(self.post('vote',item_id='missing').status_code,400)
        self.assertEqual(self.client.post('/api/cinema/1',json=[]).status_code,400)
        self.assertEqual(self.client.post('/api/cinema/1',json={'action':'stop','session_id':'old'}).status_code,400)

    def test_membership_rechecked_after_metadata_resolution(self):
        def metadata(_):
            self.store.refresh(1,'cinema',[20])
            return item()
        with patch('tools.cinema_web.youtube_metadata',side_effect=metadata):
            self.assertEqual(self.post('add',url='abcdefghijk').status_code,403)
        self.assertEqual(self.store.get(1,'cinema')['queue'],[])


class RadioPlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=Database()
        self.cog=Media(SimpleNamespace(db=self.db))
        self.state=self.cog.store.start(1,'radio',10,100,[10])
        self.cog.store.add(1,'radio',item(),10)
        self.state=self.cog.store.advance(1,'radio')
        self.vc=Mock()
        self.vc.is_connected.return_value=True
        self.guild=SimpleNamespace(id=1,voice_client=self.vc)

    async def test_audio_play_and_completion_advance_once(self):
        self.cog.store.add(1,'radio',item('two','12345678901'),10)
        with patch('cogs.media.youtube_audio',return_value='https://x.googlevideo.com/audio'),patch.object(self.cog,'ffmpeg',return_value='ffmpeg'),patch('cogs.media.discord.FFmpegOpusAudio') as source:
            await self.cog.play(self.guild,self.state)
            self.vc.play.assert_called_once()
            self.assertIn('-ss 0',source.call_args.kwargs['before_options'])
            oldgeneration=self.cog.generations[1]
            await self.cog.finished(self.guild,self.state['session_id'],'one',oldgeneration)
            self.assertEqual(self.cog.store.get(1,'radio')['current']['id'],'two')
            await self.cog.finished(self.guild,self.state['session_id'],'one',oldgeneration)
            self.assertEqual(self.vc.play.call_count,2)

    async def test_stale_session_callback_and_disconnection(self):
        self.cog.play=AsyncMock()
        await self.cog.finished(self.guild,'old','one',0)
        self.cog.play.assert_not_awaited()
        del self.cog.play
        self.vc.is_connected.return_value=False
        with self.assertRaises(ValueError): await self.cog.play(self.guild,self.state)
        self.assertFalse(self.cog.store.get(1,'radio')['active'])

    async def test_stream_failure_pauses_with_useful_error(self):
        with patch('cogs.media.youtube_audio',side_effect=ValueError('blocked')):
            with self.assertRaises(ValueError): await self.cog.play(self.guild,self.state)
        state=self.cog.store.get(1,'radio')
        self.assertTrue(state['paused'])
        self.assertIn('/radio next',state['playback_error'])

    async def test_cog_registers_both_slash_groups_without_network(self):
        bot=commands.Bot(command_prefix='.',intents=discord.Intents.none())
        bot.db=self.db
        with patch.object(Media,'cog_load',new=AsyncMock()):
            await bot.add_cog(Media(bot))
        self.assertIsNotNone(bot.tree.get_command('cinema'))
        self.assertIsNotNone(bot.tree.get_command('radio'))
        self.assertIsNotNone(bot.tree.get_command('radio').get_command('choose'))
        await bot.close()


if __name__=='__main__': unittest.main()
