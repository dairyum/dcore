import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from PIL import Image

from social_fakes import Database
from tools.academy import AcademyStore, utcnow, verify_certificate_nft
from tools.academy_content import COURSE_VERSION, MODULES, SCENARIOS
from tools.academy_ui import attempt_embed, certificate_card, lesson_embed, progress_embed
from cogs.academy import Academy, AttemptView, CertificateView, HomeView, PersonalView


class AcademyTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.store = AcademyStore(self.db)
        self.store.indexes()

    def pass_activity(self, uid, kind, content_id, wrong=False):
        attempt = self.store.start(uid, kind, content_id)
        content = self.store.content(attempt)
        questions = content['questions'] if kind == 'module' else content['steps']
        points = 0
        for index, question in enumerate(questions):
            answer = (question['answer'] + 1) % len(question['options']) if wrong and index == 0 else question['answer']
            attempt, correct, explanation, points = self.store.answer(uid, attempt['_id'], index, answer)
            self.assertTrue(explanation)
        return attempt, points

    def graduate(self, uid=10):
        for module in MODULES: self.pass_activity(uid, 'module', module['id'])
        for scenario in SCENARIOS: self.pass_activity(uid, 'scenario', scenario['id'])
        return self.store.certificate(uid)

    def seed_stock(self, owner='1005571216679112775', asset_id='1000'):
        self.db['user_nfts'].insert_one({'_id': asset_id, 'asset_id': asset_id, 'user_id': owner,
            'owner': 'tempestgame1', 'status': 'deposited', 'name': 'DCORE Academy Graduate'})
        self.store.stock(owner, asset_id, {'asset_id': asset_id, 'collection': 'dcoreacademy', 'template_id': '123', 'custodian':'tempestgame1'})

    def test_later_quizzes_are_locked_until_previous_modules_pass(self):
        with self.assertRaises(ValueError): self.store.start(10,'module',MODULES[1]['id'])
        with self.assertRaises(ValueError): self.store.start(10,'module','not-a-module')
        with self.assertRaises(ValueError): self.store.start(10,'other',MODULES[0]['id'])
        self.pass_activity(10,'module',MODULES[0]['id'])
        self.assertEqual(self.store.start(10,'module',MODULES[1]['id'])['status'],'active')

    def test_failed_quiz_gives_feedback_without_unlocking(self):
        attempt, points=self.pass_activity(10,'module',MODULES[0]['id'],wrong=True)
        self.assertEqual(attempt['status'],'failed')
        self.assertEqual(attempt['correct'],2)
        self.assertEqual(points,0)
        self.assertEqual(self.store.get(10)['modules'],[])
        self.assertEqual(self.store.get(10)['points'],0)

    def test_retake_and_replay_never_duplicate_xp(self):
        self.pass_activity(10,'module',MODULES[0]['id'],wrong=True)
        _, points=self.pass_activity(10,'module',MODULES[0]['id'])
        self.assertEqual(points,100)
        _, points=self.pass_activity(10,'module',MODULES[0]['id'])
        self.assertEqual(points,0)
        self.assertEqual(self.store.get(10)['points'],100)

    def test_ownership_expiry_invalid_choice_and_duplicate_clicks(self):
        attempt=self.store.start(10,'scenario',SCENARIOS[0]['id'])
        with self.assertRaises(PermissionError): self.store.answer(20,attempt['_id'],0,1)
        for choice in [-1,3,True,'1']:
            with self.assertRaises(ValueError): self.store.answer(10,attempt['_id'],0,choice)
        self.store.answer(10,attempt['_id'],0,1)
        with self.assertRaises(ValueError): self.store.answer(10,attempt['_id'],0,1)
        self.store.attempts.update_one({'_id':attempt['_id']},{'$set':{'expires_at':utcnow()-timedelta(seconds=1)}})
        with self.assertRaises(ValueError): self.store.answer(10,attempt['_id'],1,0)

    def test_parallel_click_records_only_one_answer(self):
        attempt=self.store.start(10,'scenario',SCENARIOS[0]['id'])
        def answer(_):
            try: return self.store.answer(10,attempt['_id'],0,1)
            except ValueError: return None
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(answer,[1,2]))
        self.assertEqual(sum(value is not None for value in results),1)
        self.assertEqual(self.store.attempts.find_one({'_id':attempt['_id']})['answers'],[1])

    def test_progress_reconciles_after_final_answer_write_crash(self):
        attempt=self.store.start(10,'scenario',SCENARIOS[0]['id'])
        self.store.answer(10,attempt['_id'],0,1)
        with patch.object(self.store,'record_pass',side_effect=RuntimeError('temporary database failure')):
            with self.assertRaises(RuntimeError): self.store.answer(10,attempt['_id'],1,0)
        self.assertEqual(self.store.get(10)['points'],0)
        self.assertEqual(self.store.reconcile(10)['points'],40)
        self.assertEqual(self.store.reconcile(10)['points'],40)

    def test_completed_module_alone_cannot_create_certificate(self):
        with self.assertRaises(ValueError): self.store.certificate(10)
        for module in MODULES: self.pass_activity(10,'module',module['id'])
        with self.assertRaises(ValueError): self.store.claim(10)
        self.assertEqual(self.store.get(10)['points'],600)

    def test_full_route_earns_stable_certificate_and_840_points(self):
        certificate=self.graduate()
        self.assertEqual(self.store.get(10)['points'],840)
        self.assertEqual(certificate['certificate_id'],self.store.certificate('10')['certificate_id'])
        self.assertTrue(self.store.eligible(self.store.get(10)))
        self.assertEqual(len(self.store.certificates.find()),1)
        self.assertEqual(certificate['status'],'earned')

    def test_empty_stock_preserves_eligibility_then_can_be_replenished(self):
        self.graduate()
        self.assertIsNone(self.store.claim(10))
        self.assertEqual(self.store.certificate(10)['status'],'awaiting_stock')
        self.seed_stock()
        nft=self.store.claim(10)
        self.assertEqual(nft['asset_id'],'1000')
        self.assertEqual(nft['user_id'],'10')
        self.assertEqual(nft['status'],'deposited')

    def test_stock_rejects_other_owners_locked_assets_and_mismatch(self):
        self.db['user_nfts'].insert_one({'asset_id':'1000','user_id':'20','status':'deposited'})
        verified={'asset_id':'1000','collection':'academy','template_id':'1','custodian':'tempestgame1'}
        with self.assertRaises(ValueError): self.store.stock('10','1000',verified)
        with self.assertRaises(ValueError): self.store.stock('20','1000',{**verified,'asset_id':'bad'})
        self.db['user_nfts'].update_one({'asset_id':'1000'},{'$set':{'status':'market_locked'}})
        with self.assertRaises(ValueError): self.store.stock('20','1000',verified)

    def test_donation_removes_personal_owner_and_is_not_repeatable(self):
        self.seed_stock()
        nft=self.db['user_nfts'].find_one({'asset_id':'1000'})
        self.assertIsNone(nft['user_id'])
        self.assertEqual(nft['academy_stock_owner'],'1005571216679112775')
        self.assertEqual(nft['status'],'academy_stock')
        with self.assertRaises(ValueError): self.store.stock('1005571216679112775','1000',{'asset_id':'1000','collection':'dcoreacademy','template_id':'123','custodian':'tempestgame1'})

    def test_stock_clears_legacy_discord_owner_field(self):
        self.db['user_nfts'].insert_one({'asset_id':'legacy','user_id':'10','owner':'10','status':'deposited'})
        self.store.stock('10','legacy',{'asset_id':'legacy','collection':'academy','template_id':'1','custodian':'tempestgame1'})
        nft=self.db['user_nfts'].find_one({'asset_id':'legacy'})
        self.assertEqual(nft['owner'],'tempestgame1')
        self.assertIsNone(nft['user_id'])

    def test_repeat_claim_after_withdrawal_does_not_reset_or_replace_nft(self):
        self.graduate()
        self.seed_stock(asset_id='1000')
        self.seed_stock(asset_id='2000')
        self.assertEqual(self.store.claim(10)['asset_id'],'1000')
        self.db['user_nfts'].update_one({'asset_id':'1000'},{'$set':{'status':'withdrawn','withdraw_to':'student.wam'}})
        self.assertEqual(self.store.claim(10)['status'],'withdrawn')
        self.assertEqual(self.db['user_nfts'].find_one({'asset_id':'2000'})['status'],'academy_stock')

    def test_claim_recovers_after_allocation_before_receipt_crash(self):
        self.graduate()
        self.seed_stock(asset_id='1000')
        self.seed_stock(asset_id='2000')
        original=self.store.certificates.update_one
        def update(query,data,*args,**kwargs):
            if data.get('$set',{}).get('status')=='awarded': raise RuntimeError('receipt unavailable')
            return original(query,data,*args,**kwargs)
        with patch.object(self.store.certificates,'update_one',side_effect=update):
            with self.assertRaises(RuntimeError): self.store.claim(10)
        self.assertEqual(self.store.claim(10)['asset_id'],'1000')
        self.assertEqual(self.db['user_nfts'].find_one({'asset_id':'2000'})['status'],'academy_stock')

    def test_active_claim_lease_blocks_parallel_awards(self):
        cert=self.graduate()
        self.store.certificates.update_one({'_id':cert['_id']},{'$set':{'claim_until':utcnow()+timedelta(seconds=90)}})
        with self.assertRaises(ValueError): self.store.claim(10)

    def test_two_graduates_cannot_receive_the_same_stock_asset(self):
        self.graduate(10)
        self.graduate(20)
        self.seed_stock()
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(self.store.claim,[10,20]))
        self.assertEqual(sum(item is not None for item in results),1)

    def test_content_constraints_and_embed_limits(self):
        for module in MODULES:
            self.assertEqual(len(module['questions']),3)
            self.assertLess(len(lesson_embed(module,1)),6000)
            for question in module['questions']:
                self.assertEqual(len(question['options']),3)
                self.assertIn(question['answer'],range(3))
        for scenario in SCENARIOS:
            self.assertEqual(len(scenario['steps']),2)
            attempt=self.store.start(10,'scenario',scenario['id'])
            embed=attempt_embed(self.store,attempt)
            self.assertIn('TRAINING',embed.title)
            self.assertNotIn('https://',embed.description)
        self.assertLess(len(progress_embed(self.store.get(10))),6000)

    def test_certificate_image_uses_only_one_referenced_attachment(self):
        certificate=self.graduate()
        result=certificate_card('Dairyum',certificate)
        with Image.open(result) as image: self.assertEqual(image.size,(1200,650))
        directory=Path('assets/academy')
        directory.mkdir(parents=True,exist_ok=True)
        result.seek(0)
        (directory/'certificate-preview.png').write_bytes(result.read())
        with Image.open(certificate_card('A very long username '*10,certificate)) as image:
            self.assertEqual(image.size,(1200,650))


class NFTVerificationTests(unittest.TestCase):
    def setUp(self):
        self.environment=patch.dict(os.environ,{'ACADEMY_NFT_COLLECTION':'dcoreacademy','ACADEMY_NFT_TEMPLATE_ID':'123'})
        self.environment.start()
        self.module=patch.dict(sys.modules,{'cogs.nft':SimpleNamespace(WAX_ACCOUNT='tempestgame1')})
        self.module.start()
        self.data={'asset_id':'1000','owner':'tempestgame1','collection':{'collection_name':'dcoreacademy'},'template':{'template_id':'123'}}

    def tearDown(self): self.environment.stop(); self.module.stop()

    def response(self,data):
        response=Mock()
        response.json.return_value={'success':True,'data':data}
        return response

    def test_verifies_real_owner_collection_template_and_asset_id(self):
        with patch('requests.get',return_value=self.response(self.data)):
            self.assertEqual(verify_certificate_nft('1000')['asset_id'],'1000')
        for data in [{**self.data,'owner':'someoneelse'}, {**self.data,'asset_id':'other'},
                     {**self.data,'collection':{'collection_name':'counterfeit'}}, {**self.data,'template':None}]:
            with patch('requests.get',return_value=self.response(data)):
                with self.assertRaises(ValueError): verify_certificate_nft('1000')

    def test_missing_config_and_invalid_ids_never_request_network(self):
        with patch('requests.get') as get:
            with self.assertRaises(ValueError): verify_certificate_nft('https://evil.invalid')
            with patch.dict(os.environ,{'ACADEMY_NFT_COLLECTION':''}):
                with self.assertRaises(ValueError): verify_certificate_nft('1000')
            get.assert_not_called()

    def test_read_only_verification_falls_back_after_endpoint_failure(self):
        import requests
        with patch('requests.get',side_effect=[requests.Timeout(),self.response(self.data)]) as get:
            self.assertEqual(verify_certificate_nft('1000')['template_id'],'123')
            self.assertEqual(get.call_count,2)
        with patch('requests.get',side_effect=requests.Timeout()):
            with self.assertRaises(ValueError): verify_certificate_nft('1000')


class AcademyViewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=Database()
        self.bot=SimpleNamespace(db=self.db,is_owner=AsyncMock(return_value=False))
        self.cog=Academy(self.bot)

    async def test_personal_buttons_refuse_other_users(self):
        view=PersonalView(self.cog,10)
        interaction=SimpleNamespace(user=SimpleNamespace(id=20),response=SimpleNamespace(send_message=AsyncMock()))
        self.assertFalse(await view.interaction_check(interaction))
        interaction.response.send_message.assert_awaited_once()
        interaction.user.id=10
        self.assertTrue(await view.interaction_check(interaction))

    async def test_home_only_offers_unlocked_modules(self):
        view=HomeView(self.cog,10,self.cog.store.get(10))
        self.assertEqual([option.value for option in view.children[0].options],['basics'])
        laboratory=HomeView(self.cog,10,self.cog.store.get(10),True)
        self.assertEqual(len(laboratory.children[0].options),6)

    async def test_answer_button_advances_the_actual_stored_attempt(self):
        attempt=self.cog.store.start(10,'scenario','support')
        view=AttemptView(self.cog,10,attempt)
        interaction=SimpleNamespace(user=SimpleNamespace(id=10),response=SimpleNamespace(defer=AsyncMock()),edit_original_response=AsyncMock())
        await view.children[1].callback(interaction)
        stored=self.cog.store.attempts.find_one({'_id':attempt['_id']})
        self.assertEqual(stored['index'],1)
        self.assertEqual(stored['correct'],1)
        interaction.edit_original_response.assert_awaited_once()

    async def test_non_owner_cannot_donate_stock_even_as_server_admin(self):
        ctx=SimpleNamespace(author=SimpleNamespace(id=20),defer=AsyncMock(),send=AsyncMock())
        with patch('cogs.academy.verify_certificate_nft') as verify:
            with self.assertRaises(PermissionError): await Academy.stock.callback(self.cog,ctx,'1000')
            verify.assert_not_called()

    async def test_explicit_project_owner_can_fund_own_stock(self):
        uid=1005571216679112775
        self.db['user_nfts'].insert_one({'asset_id':'1000','user_id':str(uid),'status':'deposited'})
        ctx=SimpleNamespace(author=SimpleNamespace(id=uid),defer=AsyncMock(),send=AsyncMock())
        with patch('cogs.academy.verify_certificate_nft',return_value={'asset_id':'1000','collection':'academy','template_id':'1','custodian':'tempestgame1'}):
            await Academy.stock.callback(self.cog,ctx,'1000')
        self.assertEqual(self.db['user_nfts'].find_one({'asset_id':'1000'})['status'],'academy_stock')

    async def test_module_numbers_and_next_lesson(self):
        progress=self.cog.store.get(10)
        self.assertEqual(self.cog.module_for(progress,0)[0]['id'],'basics')
        for number in [-1,7,2]:
            with self.assertRaises(ValueError): self.cog.module_for(progress,number)

    async def test_cog_registers_english_commands_without_network(self):
        bot=commands.Bot(command_prefix='.',intents=discord.Intents.none())
        bot.db=self.db
        await bot.add_cog(Academy(bot))
        self.assertIsNotNone(bot.tree.get_command('academy').get_command('claim'))
        self.assertIsNotNone(bot.tree.get_command('scamtest').get_command('start'))
        await bot.close()


if __name__=='__main__': unittest.main()
