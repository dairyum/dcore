import ast
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask, jsonify, request
from social_fakes import Database
from tools.embed_payload import normalize_embed
from tools.announcement_draft import create_announcement_blueprint, draft_announcement


class EmbedPayloadTests(unittest.TestCase):
    def test_preserves_preview_values_and_normalizes_empty_fields(self):
        result = normalize_embed({'title':'Launch', 'description':'**Hello**', 'color':0,
            'fields':[{'name':'','value':'','inline':True}], 'timestamp':'2026-10-15T12:00:00Z'})
        self.assertEqual(result['description'], '**Hello**')
        self.assertEqual(result['fields'][0], {'name':'\u200b','value':'\u200b','inline':True})
        self.assertEqual(result['timestamp'], '2026-10-15T12:00:00+00:00')
    def test_rejects_overflow_instead_of_truncating(self):
        for embed in ({'title':'a'*257}, {'description':'x'*4097},
                      {'title':'😀'*129}, {'title':'t','fields':[{}]*26},
                      {'title':'t','fields':[{'name':'a','value':'b'*1025}]},
                      {'description':'x'*4096,'footer':{'text':'f'*2000}}):
            with self.assertRaises(ValueError): normalize_embed(embed)
    def test_urls_types_and_timestamps_are_validated(self):
        for embed in ({'title':'x','url':'javascript:alert(1)'}, {'title':{'bad':'value'}},
                      {'title':'x','image':{'url':'data:text/html,test'}}, {'title':'x','color':True},
                      {'title':'x','timestamp':'invalid'}):
            with self.assertRaises(ValueError): normalize_embed(embed)


class AnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.db=Database(); self.user={'user_id':'42'}
        self.access=Mock(return_value=True)
        self.app=Flask(__name__); self.app.register_blueprint(create_announcement_blueprint(self.db,lambda:self.user,self.access))
        self.client=self.app.test_client()
        self.body={'guild_id':'guild','points':['Mining event on Friday','Reward pool: 100 BAN','Join in the events channel'],'tone':'friendly'}
    def test_authorization_checked_before_ai_call(self):
        with patch('tools.announcement_draft.draft_announcement') as generator:
            self.user=None
            self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,401)
            self.user={'user_id':'42'}; self.access.return_value=False
            self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,403)
            generator.assert_not_called()
    def test_three_points_required(self):
        for points in ([], ['One','Two'],['One','','Three'],['x'*601,'Two','Three']):
            self.assertEqual(self.client.post('/api/announcements/draft',json={**self.body,'points':points}).status_code,400)
    def test_draft_does_not_send_and_has_rate_limit(self):
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'test'}),patch('tools.announcement_draft.draft_announcement',return_value={'title':'Event','description':'Review this.'}) as generator:
            response=self.client.post('/api/announcements/draft',json=self.body)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json['embed']['title'],'Event')
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,429)
            generator.assert_called_once()
        self.assertNotIn('embed_logs',self.db)
    def test_owner_has_no_draft_cooldown(self):
        self.user={'user_id':'1005571216679112775'}
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'test'}),patch('tools.announcement_draft.draft_announcement',return_value={'title':'Event','description':'Review this.'}):
            for _ in range(2): self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,200)
    def test_missing_configuration_and_provider_error_are_explicit(self):
        with patch.dict(os.environ,{'OPENCODE_API_KEY':''}):
            self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,503)
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'test'}),patch('tools.announcement_draft.draft_announcement',side_effect=ValueError('bad model output')):
            self.assertEqual(self.client.post('/api/announcements/draft',json=self.body).status_code,502)
    def test_generated_embed_strips_model_properties_and_mentions(self):
        response=Mock()
        response.json.return_value={'choices':[{'message':{'content':json.dumps({'title':'Event @everyone','description':'**Hello** <@123>','url':'javascript:bad','image':{'url':'https://evil.test/img'},'fields':[]})}}]}
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'test'}),patch('tools.announcement_draft.requests.post',return_value=response) as post:
            embed=draft_announcement(self.body['points'])
        self.assertNotIn('url',embed); self.assertNotIn('image',embed)
        self.assertNotIn('@everyone',embed['title']); self.assertNotIn('<@123>',embed['description'])
        self.assertEqual(post.call_args.kwargs['json']['chat_template_kwargs'],{'thinking':False})
    def test_non_json_model_output_is_rejected(self):
        response=Mock(); response.json.return_value={'choices':[{'message':{'content':'not JSON'}}]}
        with patch.dict(os.environ,{'OPENCODE_API_KEY':'test'}),patch('tools.announcement_draft.requests.post',return_value=response):
            with self.assertRaises(ValueError): draft_announcement(self.body['points'])


class EditorSendTests(unittest.TestCase):
    def setUp(self):
        # Exercise the actual route without importing the dashboard's live database/background jobs.
        source=Path('dashboard/app.py'); tree=ast.parse(source.read_text(encoding='utf-8-sig'))
        node=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='api_embed_send')
        self.app=Flask(__name__); self.http=Mock(); self.db=Database()
        response=Mock(status_code=200); response.json.return_value={'id':'receipt'}
        self.http.post.return_value=response
        namespace={'app':self.app,'get_current_user':lambda:{'user_id':'42'},'EMBED_BOT_TOKEN':'test',
                   'request':request,'jsonify':jsonify,'_get_user_guilds_with_bot':lambda uid:[{'id':'g'}],
                   '_get_guild_text_channels':lambda gid:[{'id':'c'}],'requests':self.http,'db':self.db,
                   'datetime':datetime,'timezone':timezone}
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(source),'exec'),namespace)
        self.client=self.app.test_client()
    def test_sends_exact_preview_text_and_disables_unintended_pings(self):
        embed={'title':'Event','description':'**Hello**','color':0x00F0FF}
        result=self.client.post('/api/embed',json={'channel_id':'c','embeds':[embed]})
        self.assertEqual(result.status_code,200)
        payload=self.http.post.call_args.kwargs['json']
        self.assertEqual(payload['embeds'][0],embed)
        self.assertEqual(payload['allowed_mentions'],{'parse':[]})
    def test_invalid_or_empty_payload_is_not_sent(self):
        for body in ({'channel_id':'c','embeds':[{'title':'x'*257}]}, {'channel_id':'c'},
                     {'channel_id':'c','embeds':[{'description':'x'*3500},{'description':'x'*3500}]}):
            self.assertEqual(self.client.post('/api/embed',json=body).status_code,400)
        self.http.post.assert_not_called()
