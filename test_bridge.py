import hashlib
import json
import secrets
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import bridge as b

class Policy(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        b.P=Path(self.tmp.name)
        b.ADMIN=b.init()
        self.http=b.app.test_client()
        self.local='http://localhost:8790'
        self.admin={'Origin':self.local}
        cookie=secrets.token_urlsafe(32)
        b.ADMIN_SESSIONS.clear()
        b.ADMIN_SESSIONS[hashlib.sha256(cookie.encode()).digest()]=(self.local,time.monotonic()+600)
        self.http.set_cookie(b.ADMIN_COOKIE,cookie,path='/admin')
        self.assertEqual(self.http.post('/admin/settings',headers=self.admin,base_url=self.local,json={'chat':'Sandbox contact'}).status_code,200)
        r=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,json={'label':'test','ops':['read','send','reply']})
        self.assertEqual(r.status_code,201)
        self.agentid=r.json['id']
        self.agent={'Authorization':'Bearer '+r.json['token'],'Idempotency-Key':'fixture-key-1'}

    def send(self,chat='Sandbox contact',text='Hello'):
        return self.http.post('/v1/send',json={'chat':chat,'text':text},headers=self.agent)

    def config(self,**settings):
        self.assertEqual(self.http.post('/admin/settings',headers=self.admin,base_url=self.local,json=settings).status_code,200)

    def test_off_default_and_wrong_chat(self):
        self.assertEqual(self.send().status_code,403)
        self.config(send='auto')
        self.assertEqual(self.send(chat='Other').status_code,403)

    def test_approval_dedup_reply_scope_revoke(self):
        self.config(send='approve')
        x=self.send()
        self.assertEqual(x.status_code,202)
        self.assertEqual(self.send().json['id'],x.json['id'])
        self.assertEqual(self.send(text='different').status_code,409)
        self.assertEqual(x.json['state'],'pending')
        mock=Mock()
        b.dispatch(mock)
        mock.send.assert_not_called()
        self.http.post('/admin/sends/'+x.json['id']+'/approve',headers=self.admin,base_url=self.local)
        self.http.delete('/admin/agents/'+self.agentid,headers=self.admin,base_url=self.local)
        b.dispatch(mock)
        mock.send.assert_not_called()

    def test_mode_downgrade_and_disable(self):
        self.config(send='auto')
        x=self.send()
        self.assertEqual(x.json['state'],'queued')
        self.config(send='approve')
        self.assertEqual(self.http.get('/v1/sends/'+x.json['id'],headers=self.agent).json['state'],'pending')
        self.config(send='off')
        self.assertEqual(self.http.get('/v1/sends/'+x.json['id'],headers=self.agent).json['state'],'cancelled')

    def test_admin_auth_and_origin(self):
        self.assertEqual(b.app.test_client().get('/admin/status',headers=self.agent).status_code,401)
        self.assertEqual(self.http.post('/admin/qr',base_url=self.local,headers=self.admin|{'Origin':'https://other.example'}).status_code,403)
        self.assertEqual(b.app.test_client().post('/admin/login-image',base_url=self.local,headers=self.admin|self.agent).status_code,401)
        self.assertEqual(self.http.post('/admin/login-image',base_url=self.local,headers=self.admin|{'Origin':'https://other.example'}).status_code,403)
        with patch.object(b,'HOST_BROWSER_IPC',None), patch.object(b,'browser_call',return_value=({'value':'fixture'},200)) as queued:
            result=self.http.post('/admin/login-image',base_url=self.local,headers=self.admin)
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json,{'value':'fixture'})
            self.assertEqual(result.headers['Cache-Control'],'no-store')
            queued.assert_called_once_with('login_image')

    def test_browser_session_and_logout(self):
        self.assertEqual(self.http.get('/admin/status',base_url=self.local).status_code,200)
        self.assertEqual(self.http.get('/v1/events',base_url=self.local).status_code,401)
        self.assertEqual(self.http.post('/admin/settings',base_url=self.local,json={}).status_code,403)
        self.assertEqual(self.http.post('/admin/settings',base_url=self.local,headers={'Origin':'http://localhost:8765'},json={}).status_code,403)
        self.assertEqual(self.http.delete('/admin/session',base_url=self.local,headers=self.admin).status_code,200)
        self.assertEqual(self.http.get('/admin/status',base_url=self.local).status_code,401)

    def test_setup_key_is_not_a_login(self):
        client=b.app.test_client()
        headers=self.admin|{'Authorization':'Bearer '+b.ADMIN}
        self.assertEqual(client.get('/admin/status',base_url=self.local,headers=headers).status_code,401)
        self.assertEqual(client.post('/admin/session',base_url=self.local,headers=headers,json={}).status_code,405)
        self.assertEqual(client.post('/admin/passkey/setup',base_url=self.local,headers=self.admin).status_code,401)
        self.assertEqual(client.post('/admin/passkey/setup',base_url=self.local,headers=headers).status_code,200)

    def test_ambiguous_send_not_retried(self):
        self.config(send='auto')
        x=self.send()
        mock=Mock()
        mock.send.side_effect=RuntimeError('unclear')
        b.dispatch(mock)
        b.dispatch(mock)
        self.assertEqual(mock.send.call_count,1)
        self.assertEqual(self.http.get('/v1/sends/'+x.json['id'],headers=self.agent).json['state'],'unknown')


    def test_dashboard_message_timezone_defaults_overrides_and_resets(self):
        with patch.dict(b.os.environ,{'WA_HOST_TIMEZONE':'America/New_York'}):
            status=lambda: self.http.get('/admin/status',headers=self.admin,base_url=self.local).json
            save=lambda zone: self.http.post('/admin/settings',headers=self.admin,base_url=self.local,
                json={'message_timezone':zone})
            self.assertEqual(status()['effective_timezone'],'America/New_York')
            self.assertEqual(save('Asia/Kolkata').status_code,200)
            self.assertEqual(status()['effective_timezone'],'Asia/Kolkata')
            self.assertEqual(save('../../etc/passwd').status_code,400)
            self.assertEqual(status()['effective_timezone'],'Asia/Kolkata')
            self.assertEqual(save('').status_code,200)
            self.assertEqual(status()['effective_timezone'],'America/New_York')

    def test_browser_passes_timezone_to_persistent_context(self):
        from browser import Browser
        browser=Browser(Path('/tmp'))
        browser.timezone_id='America/New_York'
        with patch('browser.sync_playwright') as play, patch.object(browser,'park'):
            browser.start()
            args=play.return_value.start.return_value.chromium.launch_persistent_context.call_args
            self.assertEqual(args.kwargs['timezone_id'],'America/New_York')

class DedicatedChrome(unittest.TestCase):
    def test_local_status_and_expired_send(self):
        from host_browser import HostBrowser, atomic_json, get_json, serve_one
        import threading
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            browser = Mock()
            browser.status.return_value = 'relink_required'
            stop = threading.Event()
            def loop():
                while not stop.is_set():
                    if not serve_one(root, browser):
                        stop.wait(.01)
            worker = threading.Thread(target=loop)
            worker.start()
            try:
                self.assertEqual(HostBrowser(root).status(), 'relink_required')
            finally:
                stop.set()
                worker.join(timeout=3)
            send = 'a'*32
            atomic_json(root/f'req-{send}.json',
                        {'op':'send','args':['Pilot','Hello',None],'deadline':time.time()-1})
            self.assertTrue(serve_one(root,browser))
            self.assertIs(get_json(root/f'res-{send}.json')['ok'],False)
            browser.send.assert_not_called()
            self.assertFalse(serve_one(root,browser))

    def test_unsupported_browser_op_is_denied(self):
        from host_browser import atomic_json, get_json, serve_one
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ident = 'b'*32
            browser = Mock()
            atomic_json(root/f'req-{ident}.json',
                        {'op':'start','args':[],'deadline':time.time()+5})
            self.assertTrue(serve_one(root,browser))
            self.assertIs(get_json(root/f'res-{ident}.json')['ok'],False)
            self.assertEqual(browser.mock_calls, [])

class VoicePilot(unittest.TestCase):
    def test_never_backfills_on_missing_or_duplicated_anchor(self):
        from voice_pilot import after_anchor
        old={'id':'old','voice':True}
        anchor={'id':'baseline','voice':True}
        fresh={'id':'next','voice':True}
        self.assertEqual(after_anchor([old,anchor,fresh],'baseline'),[fresh])
        self.assertEqual(after_anchor([old,anchor],'baseline'),[])
        self.assertIsNone(after_anchor([old,fresh],'baseline'))
        self.assertIsNone(after_anchor([old,anchor,anchor,fresh],'baseline'))

class DashboardPrivacy(Policy):
    def test_latest_dashboard_metadata_without_message_contents(self):
        for url in ('/admin/dashboard',):
            unauth=b.app.test_client().get(url,base_url=self.local)
            self.assertEqual(unauth.status_code,401)
        with b.db() as c:
            c.execute("INSERT INTO items(id,chat,source,body,kind,transcript,state,created) VALUES(?,?,?,?,?,?,?,?)",
              ('dash-test','private-name','private-source','private-body','voice','private-transcript','ready',123))
            b.event(c,'item.transcript','dash-test','private-name')
        r=self.http.get('/admin/dashboard',base_url=self.local)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['note']['created'],123)
        self.assertEqual(r.json['note']['state'],'ready')
        self.assertIsInstance(r.json['last_transcribed'],int)
        for secret in ('private-name','private-body','private-source','private-transcript','dash-test'):
            self.assertNotIn(secret,r.get_data(as_text=True))

    def test_hosted_transcription_metadata_and_interrupted_lease(self):
        mock_start=int(time.time())-300
        with patch.object(b.time,'time',return_value=mock_start):
            b.record_hosted_transcription('hosted_download')
        status=self.http.get('/admin/dashboard',base_url=self.local).json
        self.assertIsNone(status['active_note'])
        self.assertEqual(status['note']['state'],'hosted_interrupted')
        b.record_hosted_transcription('hosted_download')
        b.record_hosted_transcription('hosted_transcribing')
        status=self.http.get('/admin/dashboard',base_url=self.local).json
        self.assertEqual(status['active_note']['source'],'chatgpt')
        self.assertIsNotNone(status['active_note']['transcribing_since'])
        b.record_hosted_transcription('partial')
        status=self.http.get('/admin/dashboard',base_url=self.local).json
        self.assertIsNone(status['active_note'])
        self.assertEqual(status['note']['state'],'partial')
        self.assertIsInstance(status['last_transcribed'],int)

    def test_connector_access_passkey_bound_scope_only(self):
        path='/admin/chatgpt-access'
        self.assertEqual(b.app.test_client().get(path,base_url=self.local).status_code,401)
        with tempfile.TemporaryDirectory() as root:
            marker=Path(root)/'connector.json'
            with patch.object(b,'CONNECTOR_RUNTIME',marker):
                marker.write_text(json.dumps({'mode':'pilot','chat':'Fixture A'}))
                self.assertEqual(self.http.get(path,base_url=self.local).json['chats'],['Fixture A'])
                req=lambda **p:self.http.put(path,headers=self.admin,base_url=self.local,json=p)
                self.assertEqual(req(chats=[],all_chats=True).status_code,409)
                r=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,
                    json={'label':'Connector test','ops':['read','audio'],'chats':['Fixture A']})
                self.assertEqual(r.status_code,201)
                marker.write_text(json.dumps({'mode':'scoped','agent_id':r.json['id']}))
                self.assertEqual(req(chats=['Fixture B'],all_chats=False).json['chats'],['Fixture B'])
                self.assertTrue(req(chats=[],all_chats=True).json['all_chats'])
                self.assertEqual(req(chats=[],all_chats=False).json['chats'],[])
                self.assertEqual(req(chats=[],all_chats=True,reply=True).status_code,400)
                self.assertEqual(self.http.get(path,base_url=self.local).json['reply'],'unavailable')

    def test_chatgpt_write_key_cannot_bypass_human_outbox_even_in_auto_mode(self):
        self.assertEqual(self.http.post('/admin/settings',headers=self.admin,base_url=self.local,
            json={'send':'auto','reply':'auto'}).status_code,200)
        def issue(**overrides):
            payload={'label':'Writer','ops':['send'],'chats':['Sandbox contact'],
                     'connector_write_only':True}|overrides
            return self.http.post('/admin/agents',headers=self.admin,base_url=self.local,json=payload)
        self.assertEqual(issue(all_chats=True,ops=['read','send']).status_code,400)
        self.assertEqual(issue(ops=['audio','send']).status_code,400)
        self.assertEqual(issue(chats=[]).status_code,400)
        r=issue()
        self.assertEqual(r.status_code,201)
        auth={'Authorization':'Bearer '+r.json['token'],'Idempotency-Key':'exact-draft-fixture'}
        req=lambda chat,txt:self.http.post('/v1/send',headers=auth,base_url=self.local,json={'chat':chat,'text':txt})
        self.assertEqual(req('Other', 'Not this chat').status_code,403)
        created=req('Sandbox contact','First exact 🌱 draft')
        self.assertEqual(created.status_code,202)
        self.assertEqual(created.json['state'],'pending')
        self.assertEqual(req('Sandbox contact','Edited draft').status_code,409)
        self.assertEqual(self.http.post('/v1/reply',headers=auth,base_url=self.local,
            json={'chat':'Sandbox contact','text':'Same chat, but no Reply permission','item_id':'a'*32}).status_code,403)
        transport=Mock()
        b.dispatch(transport)
        transport.send.assert_not_called()
        ident=created.json['id']
        approval='/admin/sends/'+ident+'/approve'
        self.assertEqual(b.app.test_client().post(approval,base_url=self.local).status_code,401)
        self.assertEqual(self.http.post(approval,headers=self.admin,base_url=self.local).status_code,200)
        self.assertEqual(self.http.post(approval,headers=self.admin,base_url=self.local).status_code,409)
        b.dispatch(transport)
        b.dispatch(transport)
        transport.send.assert_called_once_with('Sandbox contact','First exact 🌱 draft',None)

    def test_chatgpt_voice_reply_needs_verified_same_chat_and_expires(self):
        self.assertEqual(self.http.post('/admin/settings',headers=self.admin,base_url=self.local,
            json={'reply':'approve'}).status_code,200)
        r=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,json={
            'label':'Reply key','ops':['reply'],'chats':['Sandbox contact','Other'],
            'connector_write_only':True})
        self.assertEqual(r.status_code,201)
        auth={'Authorization':'Bearer '+r.json['token'],'Idempotency-Key':'voice-reply-fixture'}
        source='false_voice_123'
        ref='walter-msg:'+hashlib.sha256(('Sandbox contact\0'+source).encode()).hexdigest()
        req=lambda chat:self.http.post('/v1/reply',headers=auth,base_url=self.local,
                                      json={'chat':chat,'text':'Text in reply','item_id':ref})
        self.assertEqual(req('Sandbox contact').status_code,404)
        b.store_voice_reply_ref('Sandbox contact',source,ref)
        self.assertEqual(req('Other').status_code,404)
        created=req('Sandbox contact')
        self.assertEqual(created.json['state'],'pending')
        outbox=self.http.get('/admin/sends',headers=self.admin,base_url=self.local).json
        self.assertEqual(outbox[0]['reply_kind'],'voice')
        self.assertTrue(outbox[0]['connector_draft'])
        ident=created.json['id']
        with b.db() as c: c.execute('UPDATE sends SET created=? WHERE id=?',(int(time.time())-301,ident))
        self.assertEqual(self.http.post('/admin/sends/'+ident+'/approve',headers=self.admin,base_url=self.local).status_code,409)
        self.assertEqual(self.http.get('/v1/sends/'+ident,headers=auth,base_url=self.local).json['state'],'cancelled')

    def test_review_proof_binds_destination_text_and_dispatches_once(self):
        import hmac, uuid
        from unittest.mock import patch
        self.assertEqual(self.http.post('/admin/settings',headers=self.admin,base_url=self.local,
            json={'send':'approve'}).status_code,200)
        r=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,
            json={'label':'Reviewed write','ops':['send'],'chats':['Sandbox contact'],'connector_write_only':True})
        self.assertEqual(r.status_code,201)
        uid=str(uuid.uuid4())
        key='1'*64
        chat='Sandbox contact'
        body='Exact review 🌱\nAnd a second line.'
        exp=int(time.time())+30
        auth={'Authorization':'Bearer '+r.json['token'],'Idempotency-Key':'walter-reviewed:'+uid}
        sign=json.dumps(['walter-reviewed-v1',uid,'send',chat,body,'',exp],ensure_ascii=False,separators=(',',':')).encode()
        v={'chat':chat,'text':body,'request_id':uid,'expires_at':exp,'proof':hmac.new(bytes.fromhex(key),sign,hashlib.sha256).hexdigest()}
        post=lambda val:self.http.post('/v1/reviewed/send',headers=auth,base_url=self.local,json=val)
        with patch.dict(b.os.environ,{'WALTER_REVIEW_KEY':key}):
            self.assertEqual(post(v|{'text':'Changed'}).status_code,403)
            self.assertEqual(post(v|{'chat':'Other contact'}).status_code,403)
            self.assertEqual(post(v|{'expires_at':exp-10}).status_code,403)
            self.assertEqual(post(v|{'proof':'0'*64}).status_code,403)
            first=post(v)
            self.assertEqual(first.status_code,202)
            self.assertEqual(first.json['state'],'queued')
            self.assertEqual(post(v).json['id'],first.json['id'])
            url='/v1/reviewed/status/'+uid
            found=self.http.get(url,base_url=self.local,headers=auth)
            self.assertEqual(found.json,{'id':first.json['id']})
            self.assertEqual(self.http.get(url,base_url=self.local,headers=self.agent).status_code,403)
            other=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,
                json={'label':'Different agent','ops':['send'],'chats':[chat],'connector_write_only':True})
            self.assertEqual(other.status_code,201)
            self.assertEqual(self.http.get(url,base_url=self.local,
                headers={'Authorization':'Bearer '+other.json['token']}).status_code,404)
            transport=Mock()
            b.dispatch(transport)
            b.dispatch(transport)
            transport.send.assert_called_once_with(chat,body,None)

    def test_review_health_fails_closed_only_when_required(self):
        with patch.dict(b.os.environ,{'WALTER_REQUIRE_REVIEW_KEY':'1','WALTER_REVIEW_KEY':''}):
            self.assertEqual(self.http.get('/health').status_code,503)
            with patch.dict(b.os.environ,{'WALTER_REVIEW_KEY':'a'*64}):
                self.assertEqual(self.http.get('/health').status_code,200)
        with patch.dict(b.os.environ,{'WALTER_REQUIRE_REVIEW_KEY':'0','WALTER_REVIEW_KEY':''}):
            self.assertEqual(self.http.get('/health').status_code,200)

class OnDemand(Policy):
    def allow(self, ops, chats=None):
        r=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,
            json={'label':'agent','ops':ops,**({'chats':chats} if chats is not None else {})})
        self.assertEqual(r.status_code,201)
        return {'Authorization':'Bearer '+r.json['token']}

    def fetch(self, headers, chat='Sandbox contact', receipt=True, limit=10):
        return self.http.post('/v1/messages',headers=headers,
            json={'chat':chat,'allow_read_receipt':receipt,'limit':limit})

    def test_denied_before_browser_and_no_capture(self):
        r=self.http.post('/admin/settings',headers=self.admin,base_url=self.local,json={'capture':True})
        self.assertEqual(r.status_code,409)
        with patch.object(b,'browser_call') as browser:
            self.assertEqual(self.fetch({},receipt=True).status_code,401)
            self.assertEqual(self.fetch(self.agent,chat='Other').status_code,403)
            self.assertEqual(self.fetch(self.agent,receipt=False).status_code,400)
            self.assertEqual(self.fetch(self.agent,limit=100).status_code,400)
            browser.assert_not_called()

    def test_recent_ids_and_per_key_multi_chat_scope(self):
        headers=self.allow(['read'],['Sandbox contact','Another chat'])
        chats=self.http.get('/v1/chats',headers=headers).json
        self.assertEqual(chats['chats'],['Sandbox contact','Another chat'])
        self.assertEqual(chats['mode'],'on_demand')
        rows=[{'id':'source'+str(i),'kind':kind,'text':kind,'direction':'incoming'}
              for i,kind in enumerate(['text','image','video','voice'])]
        with patch.object(b,'browser_call',return_value=({'value':rows},200)) as browser:
            result=self.fetch(headers, chat='Another chat')
            browser.assert_called_once_with('recent','Another chat',10)
            msgs=result.json['messages']
            self.assertEqual([m['kind'] for m in msgs],['text','image','video','voice'])
            self.assertTrue(all(m['untrusted_content'] for m in msgs))
            self.assertEqual(self.fetch(headers,chat='Another chat').json['messages'],msgs)
            for m in msgs:
                self.assertEqual(self.http.get('/v1/items/'+m['id'],headers=self.agent).status_code,404)
                self.assertNotIn('source',str(m))

    def test_media_and_transcript_scope_explicit_calls_only(self):
        self.config(asr='https://asr.example')
        all_ops=self.allow(['read','media','audio'])
        body={'allow_read_receipt':True}
        with b.db() as c:
            for kind in ('image','video','voice','text'):
                c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,?,?,?)",
                          (kind,'Sandbox contact','source-'+kind,kind,'available',int(time.time())))
        def download(op,chat,source,kind,p):
            self.assertEqual(op,'media')
            self.assertEqual(chat,'Sandbox contact')
            ext={'image':'.png','video':'.mp4','voice':'.ogg'}[kind]
            dst=p.with_suffix(ext)
            dst.write_bytes(b'fixture')
            return {'value':dst},200
        with patch.object(b,'browser_call',side_effect=download) as browser, patch.object(b,'ASR','https://asr.example'):
            self.assertEqual(self.http.post('/v1/items/image/media',headers=self.agent,json=body).status_code,404)
            self.assertEqual(self.http.post('/v1/items/voice/transcribe',headers=self.agent,json=body).status_code,404)
            browser.assert_not_called()
            for kind in ('image','video'):
                response=self.http.post('/v1/items/'+kind+'/media',headers=all_ops,json=body)
                self.assertEqual(response.status_code,200)
                self.assertIn('attachment',response.headers['Content-Disposition'])
                self.assertEqual(response.data,b'fixture')
                response.close()
            for _ in range(2):
                r=self.http.post('/v1/items/voice/transcribe',headers=all_ops,json=body)
                self.assertEqual(r.status_code,202)
            self.assertEqual(browser.call_count,3)
        with b.db() as c:
            c.execute("UPDATE items SET transcript=?,state='ready' WHERE id='voice'",('raw [?]',))
        self.assertEqual(self.http.get('/v1/items/voice',headers=all_ops).json['transcript'],'raw [?]')

    def test_verified_video_repairs_cached_thumbnail_kind(self):
        granted=self.allow(['read','media','audio'])
        with b.db() as c:
            c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,?,?,?)",
                      ('cached-video','Sandbox contact','opaque-one','image','available',int(time.time())))
        rows=[{'id':'opaque-one','kind':'video','direction':'incoming','text':''}]
        with patch.object(b,'browser_call',return_value=({'value':rows},200)):
            result=self.http.post('/v1/messages',headers=granted,json={'chat':'Sandbox contact','limit':25,'allow_read_receipt':True})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['messages'][0]['id'],'cached-video')
        self.assertEqual(result.json['messages'][0]['kind'],'video')
        self.assertEqual(self.http.get('/v1/items/cached-video',headers=granted).json['kind'],'video')

    def test_video_no_speech_is_not_a_transcription_error(self):
        from gradio_client.exceptions import AppError
        self.assertTrue(b.no_speech_in_video('video',AppError('No speech was detected in this recording.')))
        self.assertFalse(b.no_speech_in_video('voice',AppError('No speech was detected in this recording.')))
        self.assertFalse(b.no_speech_in_video('video',RuntimeError('No speech was detected in this recording.')))
        self.assertFalse(b.no_speech_in_video('video',AppError('ASR unavailable')))

    def test_video_transcription_queues_only_extracted_audio_and_enforces_scope(self):
        self.config(asr='https://asr.example')
        granted=self.allow(['read','media','audio'])
        no_audio=self.allow(['read','media'])
        no_media=self.allow(['read','audio'])
        body={'allow_read_receipt':True}
        with b.db() as c:
            for ident in ('video-track','video-silent'):
                c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,?,?,?)",
                          (ident,'Sandbox contact','source-'+ident,'video','available',int(time.time())))
        def download(op,chat,source,kind,p):
            self.assertEqual((op,kind),('media','video'))
            dst=p.with_suffix('.mp4')
            dst.write_bytes(b'video fixture')
            return {'value':dst},200
        def extract(src,dst):
            self.assertEqual(src.read_bytes(),b'video fixture')
            self.assertEqual(dst.suffix,'.mp3')
            dst.write_bytes(b'audio fixture')
            return True
        with patch.object(b,'browser_call',side_effect=download) as call, patch.object(b,'extract_video_audio',side_effect=extract):
            for headers in (no_audio,no_media):
                self.assertEqual(self.http.post('/v1/items/video-track/transcribe',headers=headers,json=body).status_code,404)
            call.assert_not_called()
            r=self.http.post('/v1/items/video-track/transcribe',headers=granted,json=body)
            self.assertEqual(r.status_code,202)
            self.assertEqual(self.http.post('/v1/items/video-track/transcribe',headers=granted,json=body).status_code,202)
            self.assertEqual(call.call_count,1)
            with b.db() as c:
                row=c.execute("SELECT audio,state FROM items WHERE id='video-track'").fetchone()
                self.assertEqual(row['state'],'transcript_pending')
                self.assertEqual(Path(row['audio']).suffix,'.mp3')
                self.assertEqual((b.P/'audio'/row['audio']).read_bytes(),b'audio fixture')
                c.execute("UPDATE items SET transcript='fixture words',state='ready' WHERE id='video-track'")
            self.assertIsNone(self.http.get('/v1/items/video-track',headers=no_media).json['transcript'])
            self.assertIsNone(self.http.get('/v1/items/video-track',headers=no_audio).json['transcript'])
            self.assertEqual(self.http.get('/v1/items/video-track/audio',headers=no_media).status_code,404)
            self.assertEqual(self.http.get('/v1/items/video-track',headers=granted).json['transcript'],'fixture words')
        with patch.object(b,'browser_call',side_effect=download), patch.object(b,'extract_video_audio',return_value=False):
            r=self.http.post('/v1/items/video-silent/transcribe',headers=granted,json=body)
            self.assertEqual(r.status_code,422)
            self.assertEqual(r.json['state'],'audio_extraction_failed')
            r=self.http.post('/v1/items/video-silent/media',headers=no_audio,json=body)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.data,b'video fixture')
            r.close()

    def test_chat_search_scope_and_all_chats_never_grants_writes(self):
        caller=self.allow(['read'],['Oak Club'])
        url='/v1/chats/search?q=club'
        with patch.object(b,'browser_call') as call:
            self.assertEqual(self.http.get(url,headers=caller).json['chats'],['Oak Club'])
            call.assert_not_called()
        self.assertEqual(b.app.test_client().get('/admin/chat-options?limit=5',base_url=self.local).status_code,401)
        res=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,
            json={'label':'fixture','ops':['read','media','send'],'chats':['Oak Club'],'all_chats':True})
        headers={'Authorization':'Bearer '+res.json['token'],'Idempotency-Key':'fixture-all-1'}
        self.assertTrue(self.http.get('/v1/chats',headers=headers).json['all_chats'])
        with patch.object(b,'browser_call',return_value=({'value':{'chats':['Other Club'],'more':False}},200)) as call:
            self.assertEqual(self.http.get(url,headers=headers).json['chats'],['Other Club'])
            call.assert_called_once_with('catalog',10,'club')
        self.config(send='auto')
        self.assertEqual(self.http.post('/v1/send',headers=headers,json={'chat':'Other Club','text':'No'}).status_code,403)
        self.assertEqual(self.http.post('/v1/send',headers=headers,json={'chat':'Oak Club','text':'Yes'}).status_code,202)

    def test_reply_requires_write_mode_and_keeps_target(self):
        with b.db() as c:
            c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,?,?,?)",
                      ('replytarget','Sandbox contact','source1','text','available',int(time.time())))
        req={'chat':'Sandbox contact','item_id':'replytarget','text':'My edited reply'}
        self.assertEqual(self.http.post('/v1/reply',headers=self.agent,json=req).status_code,403)
        self.config(reply='approve')
        r=self.http.post('/v1/reply',headers=self.agent,json=req)
        self.assertEqual(r.status_code,202)
        self.assertEqual(r.json['state'],'pending')
        with b.db() as c:
            row=c.execute("SELECT body,reply FROM sends WHERE id=?",(r.json['id'],)).fetchone()
            self.assertEqual(tuple(row),('My edited reply','replytarget'))


class ConnectorDraftAPI(Policy):
    def test_openapi_body_reference_requires_scoped_approval(self):
        self.config(send='auto',reply='auto')
        issued=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,json={
            'label':'Fixture writer','ops':['send','reply'],'chats':['Sandbox contact'],'connector_write_only':True})
        self.assertEqual(issued.status_code,201)
        auth={'Authorization':'Bearer '+issued.json['token']}
        ref='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        data={'chat':'Sandbox contact','text':'Exact draft','draft_ref':ref}
        route='/v1/drafts/send'
        self.assertEqual(self.http.post(route,headers={'Authorization':self.agent['Authorization']},json=data).status_code,403)
        self.assertEqual(self.http.post(route,headers=auth,json=data|{'chat':'Other'}).status_code,403)
        self.assertEqual(self.http.post(route,headers=auth,json=data|{'draft_ref':'invalid'}).status_code,400)
        self.assertEqual(self.http.post(route,headers=auth,json=data|{'approved':True}).status_code,400)
        self.assertEqual(self.http.post(route,headers=auth|{'Idempotency-Key':'static-header'},json=data).status_code,400)
        self.assertEqual(self.http.post('/v1/send',headers=auth|{'Idempotency-Key':'walter-draft:'+ref},json=data).status_code,403)
        made=self.http.post(route,headers=auth,json=data)
        self.assertEqual(made.status_code,202)
        self.assertEqual(made.json['state'],'pending')
        self.assertEqual(self.http.post(route,headers=auth,json=data).json,made.json)
        self.assertEqual(self.http.post(route,headers=auth,json=data|{'text':'changed'}).status_code,409)
        with b.db() as c:
            c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,?,?,?)",
                      ('fixture-target','Sandbox contact','fixture_source','text','available',int(time.time())))
        quoted=data|{'draft_ref':'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeef','item_id':'fixture-target'}
        self.assertEqual(self.http.post('/v1/drafts/reply',headers=auth,json=quoted|{'item_id':'wrong'}).status_code,404)
        reply=self.http.post('/v1/drafts/reply',headers=auth,json=quoted)
        self.assertEqual(reply.status_code,202)
        self.assertEqual(reply.json['state'],'pending')
        self.assertNotEqual(made.json['id'],reply.json['id'])
        with b.db() as c:
            row=c.execute('SELECT body,reply FROM sends WHERE id=?',(reply.json['id'],)).fetchone()
            self.assertEqual(tuple(row),('Exact draft','fixture-target'))
        browser=Mock()
        b.dispatch(browser)
        browser.send.assert_not_called()
        self.assertEqual(self.http.get('/v1/sends/'+reply.json['id'],headers=auth).json['state'],'pending')
        self.http.post('/admin/sends/'+reply.json['id']+'/approve',headers=self.admin,base_url=self.local)
        self.http.delete('/admin/agents/'+issued.json['id'],headers=self.admin,base_url=self.local)
        b.dispatch(browser)
        browser.send.assert_not_called()
        self.assertEqual(self.http.get('/v1/sends/'+reply.json['id'],headers=auth).status_code,401)


class ManagedConnectorPolicy(Policy):

    def test_private_guides_scope_and_chronological_positions(self):
        route='/admin/connectors/open-webui/interpretation'
        public=b.app.test_client()
        self.assertEqual(public.get(route,base_url=self.local,headers=self.agent).status_code,401)
        guide={'chat':'Sandbox contact','instructions':'Riley is me. Preserve uncertainty.\nUse the chat order.'}
        def save(data,origin=None):
            return self.http.put(route,base_url=self.local,headers={'Origin':origin or self.local},json=data)
        self.assertEqual(save(guide,'https://invalid.example').status_code,403)
        self.assertEqual(save(guide|{'instructions':'x'*4001}).status_code,400)
        self.assertEqual(save(guide).json['guides'],{'Sandbox contact':guide['instructions']})
        issued=self.http.post('/admin/connectors/open-webui/key',headers=self.admin,base_url=self.local,json={})
        auth={'Authorization':'Bearer '+issued.json['token']}
        policy_route='/admin/connectors/open-webui/policy'
        rules=self.http.get(policy_route,base_url=self.local).json['rules']
        rules['read']={'mode':'all','chats':[]}
        self.assertEqual(self.http.put(policy_route,base_url=self.local,headers=self.admin,
            json={'rules':rules,'approval_required':True}).status_code,200)
        source=[{'id':'demo-old','kind':'voice','text':'','direction':'incoming'},
                {'id':'demo-middle','kind':'text','text':'A fictional reply','direction':'outgoing'},
                {'id':'demo-new','kind':'voice','text':'','direction':'incoming'}]
        with patch.object(b,'browser_call',return_value=({'value':source},200)):
            def recent(headers,chat):
                return self.http.post('/v1/messages',headers=headers,json={'chat':chat,'allow_read_receipt':True}).json
            x=recent(auth,guide['chat'])
            self.assertEqual(x['order'],'oldest_first')
            self.assertEqual([v['chat_position'] for v in x['messages']],[1,2,3])
            self.assertEqual(x['owner_interpretation_guide'],guide['instructions'])
            self.assertNotIn('owner_interpretation_guide',recent(auth,'Fictional other chat'))
            self.assertNotIn('owner_interpretation_guide',recent(self.agent,guide['chat']))
            item='/v1/items/'+x['messages'][0]['id']
            self.assertEqual(self.http.get(item,headers=auth).json['owner_interpretation_guide'],guide['instructions'])
            self.assertNotIn('owner_interpretation_guide',self.http.get(item,headers=self.agent).json)
            self.assertEqual(save(guide|{'instructions':''}).json['guides'],{})
            self.assertNotIn('owner_interpretation_guide',self.http.get(item,headers=auth).json)

    def test_owner_edit_keeps_key_and_rechecks_each_operation(self):
        path='/admin/connectors/open-webui/policy'
        endpoint='/admin/connectors/open-webui/key'
        self.assertEqual(b.app.test_client().get(path,headers=self.agent,base_url=self.local).status_code,401)
        self.assertFalse(self.http.get(path,base_url=self.local).json['ready'])
        issued=self.http.post(endpoint,json={},headers=self.admin,base_url=self.local)
        self.assertEqual(issued.status_code,201)
        bearer={'Authorization':'Bearer '+issued.json['token']}
        self.assertEqual(self.http.post(endpoint,json={},headers=self.admin,base_url=self.local).status_code,409)
        policy=self.http.get(path,base_url=self.local).json
        self.assertTrue(policy['approval_required'])
        self.assertTrue(all(r['mode']=='off' for r in policy['rules'].values()))
        self.config(send='approve',reply='approve')
        refs=iter('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee'+x for x in 'abcdef')
        def draft(chat='Sandbox contact',route='/v1/drafts/send'):
            return self.http.post(route,headers=bearer,json={'chat':chat,'text':'Synthetic test','draft_ref':next(refs)})
        self.assertEqual(draft().status_code,403)
        rules=policy['rules']|{'read':{'mode':'all','chats':[]},'send':{'mode':'selected','chats':['Sandbox contact']}}
        def save(required,rs=rules):
            return self.http.put(path,base_url=self.local,headers=self.admin,json={'approval_required':required,'rules':rs})
        self.assertEqual(save(True,rules|{'audio':{'mode':'all','chats':['Bad input']}}).status_code,400)
        self.assertEqual(save(True).status_code,200)
        self.assertEqual(draft('Different contact').status_code,403)
        pending=draft(); self.assertEqual(pending.json['state'],'pending')
        self.assertEqual(save(False).status_code,200)
        self.assertEqual(self.http.get('/v1/sends/'+pending.json['id'],headers=bearer).json['state'],'cancelled')
        self.assertEqual(draft().json['state'],'pending')
        queued=draft(route='/v1/direct/send'); self.assertEqual(queued.json['state'],'queued')
        self.assertEqual(save(True).status_code,200)
        self.assertEqual(self.http.get('/v1/sends/'+queued.json['id'],headers=bearer).json['state'],'cancelled')
        model=Mock(); b.dispatch(model); model.send.assert_not_called()
        with b.db() as c:
            ident=issued.json['id']
            self.assertTrue(b.scope(c,ident,'read','A different chat'))
            self.assertFalse(b.scope(c,ident,'audio','Sandbox contact'))
            self.assertFalse(b.scope(c,ident,'reply','Sandbox contact'))
            self.assertFalse(b.scope(c,ident,'send','A different chat'))
        self.config(send='off')
        self.assertEqual(draft().status_code,403)

    def test_chatgpt_keeps_legacy_keys_bound_and_does_not_enable_auto(self):
        with patch.object(b,'CONNECTOR_RUNTIME',Path(self.tmp.name)/'connector.json'):
            def issue(ops,write=False):
                z=self.http.post('/admin/agents',headers=self.admin,base_url=self.local,json={
                    'label':'Fixture connector','ops':ops,'chats':['Sandbox contact'],'connector_write_only':write})
                self.assertEqual(z.status_code,201); return z.json
            read=issue(['read','audio']); send=issue(['send'],True); reply=issue(['reply'],True)
            b.CONNECTOR_RUNTIME.write_text(json.dumps({'mode':'scoped','agent_id':read['id'],'send_agent_id':send['id'],'reply_agent_id':reply['id']}))
            endpoint='/admin/connectors/chatgpt/policy'
            p=self.http.get(endpoint,base_url=self.local).json
            self.assertEqual(set(p['rules']),{'read','audio','send','reply'})
            self.assertTrue(all(x['mode']=='selected' for x in p['rules'].values()))
            rules=p['rules']|{'read':{'mode':'off','chats':[]},'send':{'mode':'all','chats':[]}}
            self.assertEqual(self.http.put(endpoint,headers=self.admin,base_url=self.local,
                json={'approval_required':False,'rules':rules}).status_code,409)
            self.assertEqual(self.http.put(endpoint,headers=self.admin,base_url=self.local,
                json={'approval_required':True,'rules':rules}).status_code,200)
            with b.db() as c:
                self.assertFalse(b.scope(c,read['id'],'read','Sandbox contact'))
                self.assertTrue(b.scope(c,read['id'],'audio','Sandbox contact'))
                self.assertTrue(b.scope(c,send['id'],'send','Any synthetic chat'))
                self.assertFalse(b.scope(c,reply['id'],'reply','Any synthetic chat'))
            self.assertEqual(self.http.put('/admin/chatgpt-access',headers=self.admin,base_url=self.local,
                json={'chats':['Other'],'all_chats':False}).status_code,409)


class PhoneReviewPolicy(Policy):
    def test_remote_review_only_authorizes_exact_pending_managed_draft(self):
        remote='https://review.example.test'
        with patch.object(b,'PHONE_ORIGIN',remote):
            self.config(send='approve')
            issued=self.http.post('/admin/connectors/open-webui/key',json={},headers=self.admin,base_url=self.local)
            self.assertEqual(issued.status_code,201)
            key=issued.json['token']
            bearer={'Authorization':'Bearer '+key}
            policy=self.http.get('/admin/connectors/open-webui/policy',base_url=self.local).json
            policy['rules']['send']={'mode':'selected','chats':['Sandbox contact']}
            self.assertEqual(self.http.put('/admin/connectors/open-webui/policy',base_url=self.local,headers=self.admin,json={'rules':policy['rules'],'approval_required':True}).status_code,200)
            ref='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
            payload={'chat':'Sandbox contact','text':'Fixture exact message','draft_ref':ref}
            draft=self.http.post('/v1/drafts/send',headers=bearer,json=payload)
            self.assertEqual(draft.status_code,202)
            ident=draft.json['id']; path='/review-api/drafts/'+ident
            self.assertEqual(draft.json['review_url'],remote+'/review/'+ident)
            self.assertEqual(self.http.post('/v1/direct/send',headers=bearer,json=payload).status_code,403)
            phone=b.app.test_client()
            self.assertEqual(phone.get(path,base_url=self.local).status_code,404)
            self.assertEqual(phone.get(path,base_url=remote).status_code,401)
            raw=secrets.token_urlsafe(32)
            h=hashlib.sha256(raw.encode()).digest()
            with b.PHONE_LOCK: b.PHONE_SESSIONS[h]=time.monotonic()+40
            self.addCleanup(b.PHONE_SESSIONS.pop,h,None)
            phone.set_cookie(b.PHONE_COOKIE,raw,domain='review.example.test',path='/review-api')
            self.assertEqual(phone.get('/admin/agents',base_url=remote).status_code,401)
            self.assertEqual(phone.get(path,base_url=remote).json['text'],'Fixture exact message')
            self.assertEqual(phone.post(path,base_url=remote,headers={'Origin':'https://elsewhere.example'},json={'decision':'approve'}).status_code,403)
            self.assertEqual(phone.post(path,base_url=remote,headers={'Origin':remote},json={'decision':'approve','text':'Modified'}).status_code,400)
            self.assertEqual(phone.post(path,base_url=remote,headers={'Origin':remote},json={'decision':'approve'}).json,{'state':'queued'})
            self.assertEqual(phone.post(path,base_url=remote,headers={'Origin':remote},json={'decision':'approve'}).status_code,404)
            self.assertEqual(self.http.get('/v1/sends/'+ident,headers=bearer).json['state'],'queued')


class NativeReviewPolicy(Policy):
    def test_model_key_cannot_approve_and_ui_approval_is_bound_to_exact_draft(self):
        self.config(send='approve')
        issue=self.http.post('/admin/connectors/open-webui/key',base_url=self.local,headers=self.admin,json={})
        bearer={'Authorization':'Bearer '+issue.json['token']}
        config='/admin/connectors/open-webui/policy'
        rules=self.http.get(config,base_url=self.local).json['rules']
        rules['send']={'mode':'selected','chats':['Sandbox contact']}
        self.assertEqual(self.http.put(config,base_url=self.local,headers=self.admin,json={'approval_required':True,'rules':rules}).status_code,200)
        proof=self.http.post('/admin/connectors/open-webui/native-approval-key',base_url=self.local,headers=self.admin,json={})
        ui=bearer|{'X-Walter-UI-Approval':proof.json['token']}
        refs=('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee','aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeef')
        ids=[self.http.post('/v1/drafts/send',headers=bearer,json={
            'chat':'Sandbox contact','text':'Fixture '+str(i),'draft_ref':ref}).json['id'] for i,ref in enumerate(refs)]
        path='/v1/ui-review/'+ids[0]
        self.assertEqual(self.http.get(path,headers=bearer).status_code,401)
        self.assertEqual(self.http.get(path,headers=self.agent|{'X-Walter-UI-Approval':proof.json['token']}).status_code,403)
        prepared=self.http.get(path,headers=ui)
        self.assertEqual(prepared.json['text'],'Fixture 0')
        requested={'decision':'approve','digest':prepared.json['digest']}
        self.assertEqual(self.http.post('/v1/ui-review/'+ids[1],headers=ui,json=requested).status_code,409)
        self.assertEqual(self.http.post(path,headers=bearer,json=requested).status_code,401)
        self.assertEqual(self.http.post(path,headers=ui,json=requested).json['state'],'queued')
        self.assertEqual(self.http.post(path,headers=ui,json=requested).status_code,404)
        self.assertEqual(self.http.get('/v1/sends/'+ids[1],headers=bearer).json['state'],'pending')
        self.http.delete('/admin/connectors/open-webui/native-approval-key',base_url=self.local,headers=self.admin)
        self.assertEqual(self.http.get('/v1/ui-review/'+ids[1],headers=ui).status_code,403)


class WhatsAppUIFixture(unittest.TestCase):
    def test_full_unlinked_viewport_only_and_no_fresh_reload(self):
        import struct
        from browser import Browser, UIError, WEB
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as work, sync_playwright() as pw:
            chrome=pw.chromium.launch(headless=True)
            try:
                browser=Browser(Path(work))
                browser.page=chrome.new_page(viewport={'width':1024,'height':768})
                requests=[]
                def login(route):
                    requests.append(1)
                    route.fulfill(content_type='text/html',body="""<!doctype html><h1>Link a device</h1>
                        <p>Open WhatsApp on your phone</p>
                        <canvas aria-label="QR code" width="256" height="256"></canvas>
                        <button hidden onclick="this.hidden=true">Select to reload QR code</button>
                        <footer>Legal and help</footer>""")
                browser.page.route(WEB,login)
                browser.page.goto(WEB)
                shot=browser.login_image()
                self.assertEqual(shot[:8], b'\x89PNG\r\n\x1a\n')
                self.assertEqual(struct.unpack('>II',shot[16:24]),(1024,768))
                self.assertEqual(len(requests),1)
                browser.page.locator('button').evaluate('(e)=>e.hidden=false')
                browser.login_image()
                self.assertFalse(browser.page.locator('button').is_visible())
                self.assertEqual(len(requests),1)
                with patch.object(browser,'_signed_out_login',side_effect=[True,True,False]):
                    with self.assertRaisesRegex(UIError,'changed'):
                        browser.login_image()
                browser.page.evaluate("()=>document.body.insertAdjacentHTML('beforeend','<div id=pane-side>Private inbox</div>')")
                self.assertEqual(browser.status(),'linked')
                with self.assertRaisesRegex(UIError,'not available'):
                    browser.login_image()
            finally:
                chrome.close()

    def test_video_viewer_download_fallback_uses_exact_bubble(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                browser=Browser(Path(d))
                browser.page=chromium.new_context(accept_downloads=True).new_page()
                browser.page.set_content('''<button aria-label="Download" onclick="window.wrong=true">Other download</button>
                <div id="main"><header>Sandbox contact</header>
                <div data-id="opaque-one"><span data-icon="tail-in"></span><div data-testid="video-content" style="width:150px;height:100px;background:#ddd">Video</div></div>
                </div><script>window.wrong=false;
                document.querySelector('[data-testid="video-content"]').onclick=()=>{
                  const viewer=document.createElement('div');viewer.setAttribute('role','dialog');
                  const b=document.createElement('button');b.setAttribute('aria-label','Download');b.textContent='Download';
                  b.onclick=()=>{const a=document.createElement('a');a.download='video.mp4';a.href='data:video/mp4;base64,dmlkZW8=';a.click();};
                  viewer.append(b);document.body.append(viewer);
                };</script>''')
                got=browser.download_message_media(browser.message('opaque-one'),'video',Path(d)/'movie')
                self.assertEqual(got.read_bytes(),b'video')
                self.assertFalse(browser.page.evaluate('window.wrong'))
            finally:
                chromium.close()

    def test_opaque_video_content_and_tail_direction(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                browser=Browser(Path(d))
                browser.page=chromium.new_page()
                browser.page.set_content('''<div id="main"><header>Sandbox contact</header>
                <div data-id="opaque-one"><span data-icon="tail-in"></span><div data-testid="video-content"><img width="100" height="100" src="data:image/png;base64,AA"></div></div>
                <div data-id="opaque-two"><span data-icon="tail-out"></span><div data-testid="video-content"></div></div>
                <div data-id="opaque-three"><span data-icon="tail-in"></span><span data-icon="tail-out"></span><div data-testid="video-thumb"></div></div>
                </div>''')
                rows=browser.recent_snapshot('Sandbox contact')
                self.assertEqual([(r['kind'],r['direction']) for r in rows],[('video','incoming'),('video','outgoing'),('video','unknown')])
            finally:
                chromium.close()

    def test_video_direct_download_control_and_quoted_video_exclusion(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                browser=Browser(Path(d))
                browser.page=chromium.new_context(accept_downloads=True).new_page()
                browser.page.set_content('''<div id="main"><header>Sandbox contact</header>
                <div data-id="false_quote"><div data-testid="quoted-video"><button aria-label="Play video">Quote</button></div><span class="selectable-text">Reply</span></div>
                <div data-id="false_movie"><button aria-label="Download video">Download video</button></div>
                </div><script>
                document.querySelector('[aria-label="Download video"]').onclick=()=>{const link=document.createElement('a');link.download='movie.mp4';link.href='data:video/mp4;base64,dmlkZW8=';document.body.append(link);link.click();};
                </script>''')
                self.assertEqual([x['kind'] for x in browser.recent_snapshot('Sandbox contact')],['text','video'])
                got=browser.media('Sandbox contact','false_movie','video',Path(d)/'movie')
                self.assertEqual(got.read_bytes(),b'video')
            finally:
                chromium.close()

    def test_recent_message_types_and_download(self):
        from browser import Browser, UIError
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                browser=Browser(Path(d))
                browser.page=chromium.new_context(accept_downloads=True).new_page()
                browser.page.set_default_timeout(2500)
                browser.page.set_content("""
                    <div id="pane-side"><div role="row"><button><span dir="auto" title="Sandbox contact">Sandbox contact</span></button></div></div>
                    <div id="main"><header>Sandbox contact</header>
                      <div data-id="true_a"><span class="selectable-text">Hello</span></div>
                      <div data-id="pic"><img width="100" height="100" src="data:image/png;base64,AA"></div>
                      <div data-id="movie" style="height:20px"><button aria-label="Play video">Video</button></div>
                      <div data-id="false_note"><button aria-label="Play voice message">Voice</button></div>
                      <div data-id="stale"><span class="selectable-text">Download</span></div>
                    </div>
                    <script>
                      let played=0, opened=0;
                      document.querySelector('[aria-label="Play voice message"]').onclick=()=>played++;
                      document.querySelector('[data-id="false_note"]').oncontextmenu=e=>{
                        e.preventDefault(); if(++opened===1) return;
                        const menu=document.createElement('div'); menu.setAttribute('role','menu');
                        const a=document.createElement('a'); a.setAttribute('role','menuitem'); a.textContent='Download';
                        a.download='note.ogg'; a.href='data:audio/ogg;base64,T2dnUw==';
                        menu.append(a);document.body.append(menu);
                      };
                    </script>""")
                recent=browser.recent('Sandbox contact',10)
                self.assertEqual([x['kind'] for x in recent],['text','image','video','voice','text'])
                self.assertEqual(recent[0]['direction'],'outgoing')
                self.assertEqual(recent[3]['direction'],'incoming')
                self.assertEqual(browser.media('Sandbox contact','false_note','voice',Path(d)/'note').read_bytes(),b'OggS')
                self.assertEqual(browser.page.evaluate('played'),0)
                self.assertEqual(browser.page.evaluate('opened'),2)
                browser.page.evaluate("() => {document.querySelector('[role=menu]').remove(); opened=0}")
                self.assertEqual(browser.voice('Sandbox contact','false_note',Path(d)/'pilot').read_bytes(),b'OggS')
                self.assertEqual(browser.page.evaluate('opened'),2)
                self.assertEqual(browser.page.evaluate('played'),0)
                with self.assertRaises(UIError):
                    browser.recent('Unknown contact',10)
                # Escape on this fixture doesn't close the chat. Parking has
                # to leave the open conversation, not just report idle.
                browser.park()
                self.assertEqual(browser.page.url,'about:blank')
                self.assertEqual(browser.status(),'idle')
            finally:
                chromium.close()


    def test_voice_menu_does_not_close_the_chat_after_download(self):
        from browser import Browser,UIError
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
            chrome=pw.chromium.launch(headless=True)
            try:
                b=Browser(Path(d)); b.page=chrome.new_context(accept_downloads=True).new_page()
                b.page.set_content("""
                    <div id="main" style="height:400px"><header>Fixture</header>
                      <div data-id="false_1"><button aria-label="Message options">Menu</button></div>
                      <div data-id="false_2"><button aria-label="Message options">Menu</button></div>
                      <div data-id="false_3" style="height:24px">No menu here</div>
                    </div>
                    <script>
                    document.addEventListener('keydown',e=>{
                      if(e.key==='Escape'&&!document.querySelector('[role="menu"]'))document.querySelector('#main').remove();
                    });
                    document.querySelector('#main').addEventListener('click',e=>{
                      if(e.target.id==='main')document.querySelector('[role="menu"]')?.remove();
                    });
                    for(const [i,button] of [...document.querySelectorAll('button')].entries())button.onclick=()=>{
                      const menu=document.createElement('div');menu.setAttribute('role','menu');
                      const a=document.createElement('a');a.setAttribute('role','menuitem');a.textContent='Download';
                      a.download='voice.ogg';a.href='data:audio/ogg;base64,'+['T2dnUw==','U2Vjb25k'][i];
                      a.onclick=()=>{if(i===1)setTimeout(()=>menu.remove(),0)};
                      menu.append(a);setTimeout(()=>document.body.append(menu),500);
                    };
                    document.querySelector('[data-id="false_3"]').oncontextmenu=e=>e.preventDefault();
                    </script>""")
                self.assertEqual(b.voice('Fixture','false_1',Path(d)/'note').read_bytes(),b'OggS')
                self.assertEqual(b.voice('Fixture','false_2',Path(d)/'second').read_bytes(),b'Second')
                with self.assertRaisesRegex(UIError,'did not offer Download'):
                    b.voice('Fixture','false_3',Path(d)/'no')
                b.require_chat('Fixture')
            finally:
                chrome.close()

class TextImport(unittest.TestCase):
    def test_latest_text_excludes_media_and_quoted_content(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                b=Browser(Path(d))
                b.page=chromium.new_page()
                b.page.set_content("""<div id=main><header>Fixture</header>
                  <div data-id=false_1><span class=selectable-text>Old plain message</span></div>
                  <div data-id=false_2><button aria-label="Play voice message">Play</button>
                    <span class=selectable-text>Exclude voice transcript</span></div>
                  <div data-id=true_3 data-pre-plain-text="[9:33 AM, 12/9/2026] Fixture:">
                    <span class=selectable-text>Plain reply</span><div data-testid=quoted-message>
                    <span class=selectable-text>Exclude quoted copy</span></div></div>
                  <div data-id=false_4><div data-testid=image-thumb>Photo</div>
                    <span class=selectable-text>Exclude media caption</span></div>
                  <div data-id=opaque_5><span data-testid=selectable-text>Recent plain text</span>
                    <span data-testid=msg-time>9:34</span></div>
                </div>""")
                b.open_voice_chat=Mock()
                b.move_pilot_history=Mock()
                b.voice=Mock()
                b.download_message_media=Mock()
                self.assertEqual(b.latest_text_messages('Fixture',2),{
                    'messages':[{'text':'Plain reply','direction':'outgoing','sent_at':'9:33 AM'},
                                {'text':'Recent plain text','direction':'unknown','sent_at':'9:34'}],
                    'truncated':False})
                b.timezone_id='America/New_York'
                stamped=b.latest_text_messages('Fixture',2)['messages']
                self.assertEqual([m['sent_at'] for m in stamped],
                    ['9:33 AM (America/New_York)','9:34 (America/New_York)'])
                b.voice.assert_not_called()
                b.download_message_media.assert_not_called()
            finally:
                chromium.close()

class ExplicitVoiceSelection(unittest.TestCase):
    def test_target_has_no_download_and_partial_batch_keeps_newest_order(self):
        from browser import Browser
        with tempfile.TemporaryDirectory() as d:
            b=Browser(Path(d))
            newest=[{'id':'t','voice':False},{'id':'c','voice':True}]
            older=[{'id':'a','voice':True},{'id':'b','voice':True}]+newest
            b.open_voice_chat=Mock()
            b.latest_pilot_window=Mock(return_value=newest)
            b.load_older_pilot_rows=Mock(side_effect=[True,False])
            b.pilot_window=Mock(return_value=older)
            b.message=Mock()
            b.voice=Mock()
            b.voice_selection_details=Mock(return_value={'timestamps':[{'sent_at':'9:34 AM'}]})
            target=b.latest_voice_target('Fixture','Fixture')
            self.assertEqual(target['source_id'],'c')
            self.assertEqual(target['sent_at'],'9:34 AM')
            b.voice.assert_not_called()
            b.load_older_pilot_rows.assert_not_called()
            b.voice_selection_details.assert_called_once_with('Fixture',['c'])
            self.assertEqual(b.latest_voice_selection('Fixture',5,'Fixture')[1],['a','b','c'])
            b.load_older_pilot_rows=Mock(return_value=True)
            b.pilot_window=Mock(return_value=older[:-2]+newest[1:])
            self.assertEqual(b.latest_voice_selection('Fixture',3,'Fixture')[1],['c'])

    def test_extracts_only_intervening_text_and_original_display_timestamps(self):
        from browser import Browser,UIError
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d,sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                b=Browser(Path(d))
                b.page=chromium.new_page()
                b.page.set_content("""<div id=main><header>Fixture</header>
                    <div data-id=false_before><span class=selectable-text>Exclude before</span></div>
                    <div data-id=false_1 data-pre-plain-text='[9:31 AM, 12/19/2026] Test Person:'><button aria-label='Play voice message'>Play</button></div>
                    <div data-id=true_t1 data-pre-plain-text='[9:32, 12/9/2026] Test Sender:'><span class=selectable-text>First text</span>
                      <div data-testid=quoted-message><span class=selectable-text data-pre-plain-text="[10:11 AM, 1/22/2026] Quote:">Do not include quote</span></div></div>
                    <div data-id=false_t2><span class=selectable-text>Second text</span><span data-testid=msg-time>9:33</span></div>
                    <div data-id=Opaque0003><span class=selectable-text>Grouped text</span></div>
                    <div data-id=false_2><button aria-label='Download voice message'>Download</button><div data-testid=msg-meta><span>9:34 AM</span></div></div>
                    <div data-id=false_after><span class=selectable-text>Exclude after</span></div></div>""")
                one=b.voice_selection_details('Fixture',['false_2'])
                self.assertEqual(one,{'timestamps':[{'sent_at':'9:34 AM'}],'context':[],'context_truncated':False})
                both=b.voice_selection_details('Fixture',['false_1','false_2'],True)
                self.assertEqual(both['timestamps'],[{'sent_at':'9:31 AM, 12/19/2026','sent_date':'2026-12-19'},{'sent_at':'9:34 AM'}])
                self.assertEqual(both['context'],[
                    {'after_note_position':1,'text':'First text','direction':'outgoing','sent_at':'9:32'},
                    {'after_note_position':1,'text':'Second text','direction':'incoming','sent_at':'9:33'},
                    {'after_note_position':1,'text':'Grouped text','direction':'unknown'}])
                self.assertFalse(both['context_truncated'])
                b.page.locator('[data-id=false_t2] .selectable-text').evaluate("(el)=>el.textContent='x'.repeat(4001)")
                self.assertTrue(b.voice_selection_details('Fixture',['false_1','false_2'],True)['context_truncated'])
                with self.assertRaisesRegex(UIError,'identity'):
                    b.voice_selection_details('Fixture',['false_2','false_1'],True)
            finally:
                chromium.close()

class SidebarCatalog(unittest.TestCase):
    def test_preview_exclusion_order_and_exact_name_beyond_initial_list(self):
        from browser import Browser, UIError
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
            cr=pw.chromium.launch(headless=True)
            try:
                b=Browser(Path(d)); b.page=cr.new_page()
                b.page.set_content('<div id="pane-side" style="height:100px;overflow:auto">' +
                    ''.join(f'<div role="row" style="height:34px"><button onclick="document.querySelector(\'header\').textContent=\'Sample {n}\'">'+
                            f'<span dir="auto" title="Sample {n}">Sample {n}</span></button>'+
                            '<span dir="auto" title="Private preview">Private preview</span></div>' for n in range(12))+
                    '</div><div id="main"><header></header></div>')
                self.assertEqual(b.catalog(5,'')['chats'],[f'Sample {n}' for n in range(5)])
                self.assertTrue(b.catalog(5,'')['more'])
                self.assertEqual(b.catalog(10,'private')['chats'],[])
                b.page.evaluate('() => {window.requestAnimationFrame=() => 0}')
                b.page.add_style_tag(content='button > span {pointer-events:none}')
                pane=b.page.locator('#pane-side')
                pane.evaluate('el=>el.scrollTop=145')
                self.assertGreater(pane.evaluate('el=>el.scrollTop'),0)
                b.select_chat('Sample 11')
                self.assertEqual(b.page.locator('#main header').inner_text(),'Sample 11')
                b.page.locator('#main header').evaluate("(el)=>el.textContent=''")
                b.page.locator('#pane-side').evaluate('''pane=>{
                  const cover=document.createElement('div');
                  cover.id='sidebar-cover';
                  cover.style.cssText='position:fixed;inset:0;z-index:9999';
                  document.body.append(cover);
                }''')
                with self.assertRaisesRegex(UIError,'sidebar target was obstructed'):
                    b.select_chat('Sample 11')
                self.assertEqual(b.page.locator('#main header').inner_text(),'')
                b.page.locator('#sidebar-cover').evaluate('(el)=>{setTimeout(()=>el.remove(),550)}')
                b.select_chat('Sample 11')
                self.assertEqual(b.page.locator('#main header').inner_text(),'Sample 11')
                b.page.locator('#pane-side').evaluate("""pane=>pane.append(pane.lastElementChild.cloneNode(true))""")
                with self.assertRaisesRegex(UIError,'More than one'):
                    b.select_chat('Sample 11')
            finally: cr.close()

class AgentKeyDashboard(unittest.TestCase):
    def test_issue_button_without_default_chat(self):
        from playwright.sync_api import sync_playwright, expect
        from werkzeug.serving import make_server, WSGIRequestHandler
        import threading
        class QuietHandler(WSGIRequestHandler):
            def log_request(self,*args,**kwargs): pass
        with tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
            b.P=Path(d)
            b.init()
            url='http://localhost:8790'
            cookie=secrets.token_urlsafe(32)
            b.ADMIN_SESSIONS.clear()
            b.ADMIN_SESSIONS[hashlib.sha256(cookie.encode()).digest()]=(url,time.monotonic()+60)
            def sidebar(op,limit,query):
                self.assertEqual((op,query),('catalog',''))
                return {'value':{'chats':[f'Chat {i}' for i in range(min(limit,8))],'more':limit<8}},200
            fixture=patch.object(b,'browser_call',side_effect=sidebar)
            fixture.start()
            httpd=make_server('127.0.0.1',8790,b.app,request_handler=QuietHandler)
            th=threading.Thread(target=httpd.serve_forever,daemon=True); th.start()
            chromium=pw.chromium.launch(headless=True)
            try:
                ctx=chromium.new_context()
                ctx.add_cookies([{'name':b.ADMIN_COOKIE,'value':cookie,'domain':'localhost','path':'/admin','httpOnly':True}])
                page=ctx.new_page(); page.goto(url+'#keys')
                page.get_by_text('Configure a new key',exact=True).click()
                issue=page.get_by_role('button',name='Issue key',exact=True)
                issue.click()
                expect(page.locator('#issueStatus')).to_have_text('Enter an agent name.')
                page.locator('#label').fill('UI fixture')
                issue.click()
                expect(page.locator('#issueStatus')).to_have_text('Enter at least one exact WhatsApp chat name.')
                expect(page.locator('#chatOptions button')).to_have_count(5)
                page.get_by_role('button',name='Load more chats').click()
                expect(page.locator('#chatOptions button')).to_have_count(8)
                page.get_by_role('button',name='Add Chat 7',exact=True).click()
                expect(page.locator('#agentChats')).to_have_value('Chat 7')
                page.locator('input[name="ops"][value="audio"]').check()
                with page.expect_response(lambda r:r.url.endswith('/admin/agents') and r.request.method=='POST') as request_info:
                    issue.click()
                self.assertEqual(request_info.value.status,201)
                expect(page.locator('#issueStatus')).to_contain_text('Key issued.')
                self.assertTrue(page.locator('#copyKey').is_visible())
                token=page.locator('#issued').text_content()
                res=ctx.request.get(url+'/v1/chats',headers={'Authorization':'Bearer '+token})
                self.assertEqual(res.status,200)
                self.assertEqual(res.json()['chats'],['Chat 7'])
                self.assertEqual(res.json()['ops'],['read','audio'])
            finally:
                chromium.close()
                httpd.shutdown(); httpd.server_close(); th.join(timeout=3)
                b.ADMIN_SESSIONS.clear(); fixture.stop()


class ConnectorBrowserWrite(unittest.TestCase):
    def test_confirmation_tracks_new_outgoing_message_not_bubble_count(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                page=chromium.new_page()
                browser=Browser(Path('/tmp'))
                browser.page=page
                browser.select_chat=Mock()
                browser.require_chat=Mock()
                page.set_content("""
                  <div id="main">
                    <div class="message-out" data-id="true_old"><span class="selectable-text">Discarded</span></div>
                    <div class="message-out" data-id="true_previous"><span class="selectable-text">Approved text</span></div>
                    <footer><div contenteditable="true"></div></footer>
                  </div>
                  <script>
                    let presses=0;
                    const editor=document.querySelector('[contenteditable]');
                    editor.addEventListener('keydown', e=>{
                      if(e.key!=='Enter') return;
                      e.preventDefault();
                      presses++;
                      const body=editor.innerText;
                      editor.textContent='';
                      document.querySelector('[data-id=true_old]').remove();
                      const row=document.createElement('div');
                      row.className='message-out';
                      row.dataset.id='true_new';
                      const text=document.createElement('span');
                      text.className='selectable-text';
                      text.textContent=body;
                      row.append(text);
                      document.querySelector('footer').before(row);
                    });
                  </script>""")
                browser.send('Sandbox contact','Approved text',None)
                self.assertEqual(page.evaluate('presses'),1)
                self.assertEqual(page.locator('.message-out').count(),2)
            finally:
                chromium.close()

    def test_confirmation_accepts_modern_opaque_outgoing_row(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                page=chromium.new_page()
                browser=Browser(Path('/tmp'))
                browser.page=page
                browser.select_chat=Mock()
                browser.require_chat=Mock()
                page.set_content("""
                  <div id="main">
                    <div data-id="ABC0003" data-testid="conv-msg-ABC0003"><span data-testid="selectable-text">Previous text</span></div>
                    <footer><div contenteditable="true"></div></footer>
                  </div>
                  <script>
                    window.presses=0;
                    const editor=document.querySelector('[contenteditable]');
                    editor.addEventListener('keydown', e=>{
                      if(e.key!=='Enter') return;
                      e.preventDefault();
                      window.presses++;
                      const body=editor.innerText;
                      editor.textContent='';
                      document.querySelector('footer').insertAdjacentHTML('beforebegin',
                        '<div data-id="ABC0004" data-testid="conv-msg-ABC0004"><div data-virtualized><div data-testid="msg-container"><div data-pre-plain-text=""><span dir="ltr" data-testid="selectable-text"></span></div><div data-testid="msg-meta"><span aria-label=" Read "></span></div></div></div></div>');
                      document.querySelector('[data-id=ABC0004] [data-testid=selectable-text]').textContent=body;
                    });
                  </script>""")
                browser.send('Sandbox contact','Approved text',None)
                self.assertEqual(page.evaluate('window.presses'),1)
            finally:
                chromium.close()

    def test_confirmation_rejects_incoming_or_stale_matching_bubble(self):
        from browser import Browser, SendUIError
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                page=chromium.new_page()
                for incoming in ('stale', 'legacy', 'modern', 'quoted', 'pending'):
                    with self.subTest(incoming=incoming):
                        browser=Browser(Path('/tmp'))
                        browser.page=Mock(wraps=page)
                        browser.page.wait_for_function.side_effect=lambda script,**args: page.wait_for_function(script,arg=args['arg'],timeout=500)
                        browser.select_chat=Mock()
                        browser.require_chat=Mock()
                        page.set_content("""
                          <div id="main">
                            <div class="message-out" data-id="true_old"><span class="selectable-text">Approved text</span></div>
                            <footer><div contenteditable="true"></div></footer>
                          </div>
                          <script>
                            window.presses=0;
                            const editor=document.querySelector('[contenteditable]');
                            editor.addEventListener('keydown', e=>{
                              if(e.key!=='Enter') return;
                              e.preventDefault();
                              window.presses++;
                              editor.textContent='';
                              if(INCOMING!=='stale') document.querySelector('footer').insertAdjacentHTML('beforebegin',
                                INCOMING==='legacy'
                                ? '<div class="message-in" data-id="false_new"><span class="selectable-text">Approved text</span></div>'
                                : '<div data-id="ABC0004"><div data-testid="quoted-message"><span data-icon="tail-out"></span></div><span data-testid="selectable-text">Approved text</span>'+(INCOMING==='modern'?'<span data-icon="tail-in"></span>':INCOMING==='pending'?'<span data-icon="tail-out"></span><div data-testid="msg-meta"><span aria-label=" Pending "></span></div>':'')+'</div>');
                            });
                          </script>""".replace('INCOMING',repr(incoming)))
                        with self.assertRaises(SendUIError) as raised:
                            browser.send('Sandbox contact','Approved text',None)
                        self.assertEqual(raised.exception.stage,'verify_delivery')
                        self.assertEqual(page.evaluate('window.presses'),1)
            finally:
                chromium.close()

    def test_send_refuses_composer_text_drift(self):
        from browser import Browser, UIError
        browser=Browser(Path('/tmp'))
        browser.page=Mock()
        browser.select_chat=Mock()
        browser.require_chat=Mock()
        editor=browser.page.locator.return_value
        editor.count.return_value=1
        editor.inner_text.side_effect=['','', 'not the approved text']
        with self.assertRaisesRegex(UIError,'exact approved text'):
            browser.send('Sandbox contact','Approved text',None)
        editor.press.assert_not_called()

    def test_reply_waits_for_exact_bubble_menu_and_delayed_preview(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                page=chromium.new_page()
                browser=Browser(Path('/tmp'))
                browser.page=page
                browser.select_chat=Mock()
                browser.require_chat=Mock()
                page.set_content("""
                  <style>[data-id] button{visibility:hidden}[data-id]:hover button{visibility:visible}</style>
                  <div id="main">
                    <div class="message-out" data-id="true_target"><span class="selectable-text">Prior text</span>
                        <button aria-label="Message options">Menu</button></div>
                    <div class="message-out" data-id="true_other"><span class="selectable-text">Other text</span></div>
                    <div role="menu" hidden><button>Reply</button></div>
                    <footer><div contenteditable="true"></div></footer>
                  </div>
                  <script>
                    window.presses=0;
                    const target=document.querySelector('[data-id=true_target]');
                    const menu=document.querySelector('[role=menu]');
                    const editor=document.querySelector('[contenteditable]');
                    const footer=document.querySelector('footer');
                    target.querySelector('button').onclick=()=>{menu.hidden=false};
                    menu.querySelector('button').onclick=()=>{
                      menu.hidden=true;
                      setTimeout(()=>footer.insertAdjacentHTML('afterbegin','<button aria-label="Cancel reply">Prior text</button>'),180);
                    };
                    editor.addEventListener('keydown',e=>{
                      if(e.key!=='Enter') return;
                      e.preventDefault();
                      window.presses++;
                      if(!footer.querySelector('[aria-label="Cancel reply"]') || editor.innerText!=='Approved reply') return;
                      footer.insertAdjacentHTML('beforebegin','<div class="message-out" data-id="true_new"><div data-testid="quoted-message">Prior text</div><span class="selectable-text">Approved reply</span></div>');
                      editor.textContent='';
                    });
                  </script>
                """)
                browser.send('Sandbox contact','Approved reply','true_target')
                self.assertEqual(page.evaluate('window.presses'),1)
                self.assertEqual(page.locator('[data-id=true_new] [data-testid=quoted-message]').inner_text(),'Prior text')
            finally:
                chromium.close()

    def test_reply_preview_accepts_nested_menu_with_one_action_and_cancels(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(headless=True)
            try:
                for extra in ('','<div role="menu"><button role="menuitem">Reply</button></div>'):
                    with self.subTest(ambiguous=bool(extra)):
                        page=chromium.new_page()
                        b=Browser(Path('/tmp'))
                        b.page=page
                        b.select_chat=Mock()
                        b.require_chat=Mock()
                        page.set_content('''
                        <div id="main">
                          <div data-id="target"><button aria-label="Message options">Menu</button></div>
                          <div id="popup" role="menu" hidden>
                            <div role="menu"><button id="reply" role="menuitem">Reply</button></div>
                            EXTRA
                          </div>
                          <footer><div contenteditable="true"></div></footer>
                        </div>
                        <script>
                          window.presses=0;
                          document.addEventListener('keydown',e=>{if(e.key==='Enter')window.presses++});
                          document.querySelector('[data-id] button').onclick=()=>popup.hidden=false;
                          reply.onclick=()=>{
                            popup.hidden=true;
                            document.querySelector('footer').insertAdjacentHTML('afterbegin',
                              '<div><span data-testid="quoted-message">Quote</span><button aria-label="Cancel" onclick="this.parentElement.remove()">×</button></div>');
                          };
                        </script>
                        '''.replace('EXTRA',extra))
                        result=b.probe_reply_preview('Sandbox contact','target')
                        self.assertEqual(result['preview'],not extra)
                        self.assertEqual(result['cancelled'],not extra)
                        self.assertEqual(page.evaluate('window.presses'),0)
                        self.assertEqual(page.locator('[contenteditable]').inner_text(),'')
                        self.assertEqual(page.get_by_role('button',name='Cancel',exact=True).count(),0)
                        page.close()
            finally:
                chromium.close()

    def test_reply_fails_closed_when_quote_preview_is_absent(self):
        from browser import Browser, SendUIError
        browser=Browser(Path('/tmp'))
        browser.page=Mock()
        browser.select_chat=Mock()
        browser.require_chat=Mock()
        browser.open_download_menu=Mock()
        browser.message=Mock()
        editor=browser.page.locator.return_value
        editor.count.return_value=1
        editor.inner_text.return_value=''
        menu=browser.page.get_by_role.return_value.filter.return_value
        menu.count.side_effect=[0,1]
        menu.get_by_text.return_value.filter.return_value.count.return_value=1
        editor.get_by_role.return_value.filter.return_value.count.return_value=0
        with self.assertRaisesRegex(SendUIError,'Quoted reply preview') as raised:
            browser.send('Sandbox contact','Approved reply','false_voice_123')
        self.assertEqual(raised.exception.stage,'quote_preview')
        browser.message.assert_called_once_with('false_voice_123')
        browser.open_download_menu.assert_called_once_with(browser.message.return_value)
        editor.press.assert_not_called()


class ScopedVoiceOperation(unittest.TestCase):
    def test_atomic_sidebar_message_and_download(self):
        from browser import Browser,UIError
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            obj=Browser(folder)
            obj.select_chat=Mock()
            obj.require_chat=Mock()
            obj.pilot_window=Mock(return_value=[{'id':'old','voice':True},{'id':'latest','voice':True},{'id':'sent','voice':False}])
            obj.message=Mock()
            obj.voice=Mock(return_value=folder/'note.ogg')
            self.assertEqual(obj.latest_incoming_voice('Fixture',folder/'note'),('latest',folder/'note.ogg'))
            obj.select_chat.assert_called_once_with('Fixture')
            obj.message.assert_called_once_with('latest')
            obj.voice.assert_called_once_with('Fixture','latest',folder/'note')
            obj.require_chat.side_effect=UIError('Selected chat header could not be verified')
            obj.voice.reset_mock()
            with self.assertRaises(UIError):
                obj.latest_incoming_voice('Fixture',folder/'note')
            obj.voice.assert_not_called()

    def test_sidebar_recovers_once_without_clicking_through_cover(self):
        from browser import Browser,UIError
        with tempfile.TemporaryDirectory() as d:
            b=Browser(Path(d))
            b.page=Mock(url='https://web.whatsapp.com/')
            b.prepare_action=Mock()
            b.dismiss_sidebar_intro=Mock(return_value=False)
            b.sidebar_layout=Mock(return_value={'clear':18,'covered':0})
            b.require_chat=Mock()
            b.page.locator.return_value.filter.return_value.count.return_value=0
            b.click_verified_sidebar_control=Mock()
            b._sidebar_point=Mock(side_effect=[None,{'x':100,'y':200}])
            b.select_chat('Fixture')
            b.page.reload.assert_called_once()
            b.require_chat.assert_called_once_with('Fixture')
            b.click_verified_sidebar_control.assert_called_once_with('Fixture',{'x':100,'y':200})
            b.page.reset_mock()
            b.page.locator.return_value.filter.return_value.count.return_value=1
            b.click_verified_sidebar_control=Mock()
            b._sidebar_point=Mock(return_value=None)
            with self.assertRaisesRegex(UIError,'obstructed'):
                b.select_chat('Fixture')
            b.page.reload.assert_not_called()
            b.click_verified_sidebar_control.assert_not_called()

    def test_chat_retry_requires_no_visible_conversation(self):
        from browser import Browser, UIError
        with tempfile.TemporaryDirectory() as d:
            b=Browser(Path(d)); b.page=Mock()
            b.click_verified_sidebar_control=Mock()
            b._sidebar_point=Mock(return_value={'x':5,'y':8})
            header=b.page.locator.return_value.filter.return_value
            header.count.return_value=0
            b.require_chat=Mock(side_effect=[UIError('missing'),None])
            b.select_chat('Fixture')
            self.assertEqual(b.click_verified_sidebar_control.call_count,2)
            self.assertEqual(b._sidebar_point.call_count,2)
            header.count.return_value=1
            b.click_verified_sidebar_control.reset_mock()
            b.require_chat.side_effect=UIError('not the requested chat')
            with self.assertRaisesRegex(UIError,'not the requested chat'):
                b.select_chat('Fixture')
            b.click_verified_sidebar_control.assert_called_once()

    def test_unknown_sidebar_overlay_is_not_removed_or_clicked(self):
        from browser import Browser,UIError
        with tempfile.TemporaryDirectory() as folder:
            b=Browser(Path(folder),container_channel='chrome')
            b.page=Mock(url='https://web.whatsapp.com/')
            b.click_verified_sidebar_control=Mock()
            b._sidebar_point=Mock(return_value=None)
            b.dismiss_sidebar_intro=Mock(return_value=False)
            b.sidebar_layout=Mock(return_value={'clear':0,'covered':18,'modal':18})
            with self.assertRaisesRegex(UIError,'obstructed by a page overlay'):
                b.select_chat('Fixture')
            b.page.reload.assert_not_called()
            b.click_verified_sidebar_control.assert_not_called()

    def test_windowless_browser_keeps_only_walter_page(self):
        from browser import Browser
        with tempfile.TemporaryDirectory() as folder:
            b=Browser(Path(folder),container_channel='chrome')
            b.page=Mock()
            restored,spawned=Mock(),Mock()
            b.ctx=Mock(pages=[b.page,restored])
            b.limit_windowless_tabs()
            b.ctx.pages=[b.page,spawned]
            b.limit_windowless_tabs()
            b.ctx.on.assert_not_called()
            b.page.close.assert_not_called()
            restored.close.assert_called_once_with(run_before_unload=False)
            spawned.close.assert_called_once_with(run_before_unload=False)

    def test_new_dismissible_overlays_but_not_protected_prompts_can_be_closed(self):
        from browser import Browser
        with tempfile.TemporaryDirectory() as d:
            b=Browser(Path(d)); b.page=Mock(url='https://web.whatsapp.com/')
            b.status=Mock(return_value='linked')
            header,dialogs=Mock(),Mock()
            header.filter.return_value.count.return_value=0
            dialogs.filter.return_value.count.return_value=1
            b.page.locator.side_effect=lambda sel: header if sel.startswith('#main') else dialogs
            dialog=dialogs.filter.return_value.first
            button=Mock()
            button.count.return_value=1
            button.is_visible.return_value=True
            dialog.get_by_role.return_value.filter.return_value=button
            dialog.locator.return_value.filter.return_value.count.return_value=0
            dialog.locator.return_value.filter.return_value.evaluate_all.return_value=''
            dialog.inner_text.return_value='Verify your device to continue.'
            self.assertFalse(b.dismiss_sidebar_intro())
            button.click.assert_not_called()
            b.status.return_value='relink_required'
            self.assertFalse(b.dismiss_sidebar_intro())
            button.click.assert_not_called()
            b.status.return_value='linked'
            dialog.inner_text.return_value='A fresh look for your chat list.'
            self.assertTrue(b.dismiss_sidebar_intro())
            button.click.assert_called_once()

    def test_voice_pair_freezes_chat_order_and_does_not_backfill(self):
        from browser import Browser,UIError
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            b=Browser(folder)
            b.select_chat=Mock(); b.require_chat=Mock(); b.message=Mock()
            b.pilot_window=Mock(return_value=[{'id':'historic','voice':True},{'id':'anchor','voice':True},
                {'id':'first','voice':True},{'id':'text','voice':False},{'id':'second','voice':True}])
            b.voice=Mock(side_effect=[UIError('fixture'),folder/'pair-1.ogg'])
            anchor=hashlib.sha256(b'Fixture\0anchor').hexdigest()
            result=b.voice_pair('Fixture',anchor,folder/'pair')
            self.assertEqual([x['ext'] for x in result],[None,'.ogg'])
            self.assertEqual(result[0]['failure_reason'],'download_unknown')
            self.assertEqual(len({x['message_id'] for x in result}),2)
            self.assertEqual([c.args[1] for c in b.voice.call_args_list],['first','second'])
            b.select_chat.assert_called_once_with('Fixture')
            b.voice.reset_mock()
            b.pilot_window.return_value.append({'id':'third','voice':True})
            with self.assertRaisesRegex(UIError,'Exactly two'):
                b.voice_pair('Fixture',anchor,folder/'pair')
            b.voice.assert_not_called()

    def test_voice_pair_reopens_the_same_message_after_a_sticky_menu(self):
        from browser import Browser, UIError
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            b=Browser(folder)
            b.select_chat=Mock(); b.require_chat=Mock()
            b.park=Mock(); b.prepare_action=Mock()
            one={'id':'one','voice':True}; two={'id':'two','voice':True}
            b.latest_pilot_window=Mock(side_effect=[[one,two],[one]])
            b.load_older_pilot_rows=Mock(return_value=True)
            b.pilot_window=Mock(return_value=[one,two])
            b.voice=Mock(side_effect=[folder/'note1.ogg',UIError('A previous download menu is still open'),folder/'note2.ogg'])
            out=b.voice_pair('Fixture',None,folder/'pair')
            self.assertEqual([x['ext'] for x in out],['.ogg','.ogg'])
            self.assertEqual([x.args[1] for x in b.voice.call_args_list],['one','two','two'])
            self.assertEqual([x.args for x in b.select_chat.call_args_list],[('Fixture',),('Fixture',)])
            b.park.assert_called_once()
            b.prepare_action.assert_called_once()
            b.load_older_pilot_rows.assert_called_once_with('Fixture')

    def test_pilot_only_searches_if_initial_click_did_not_open_any_chat(self):
        from browser import Browser,UIError
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            b=Browser(folder); b.require_chat=Mock()
            b.select_chat=Mock(side_effect=UIError('Selected chat header could not be verified:main_missing'))
            b.pilot_search_chat=Mock(return_value=True)
            b.latest_pilot_window=Mock(return_value=[{'id':'one','voice':True},{'id':'two','voice':True}])
            b.voice=Mock(return_value=folder/'sample.ogg')
            self.assertEqual(len(b.voice_pair('Fixture',None,folder/'pair')),2)
            b.pilot_search_chat.assert_called_once_with('Fixture')
            b.pilot_search_chat.reset_mock()
            b.select_chat.side_effect=UIError('Selected chat header could not be verified:other_header_visible')
            with self.assertRaisesRegex(UIError,'other_header_visible'):
                b.voice_pair('Fixture',None,folder/'pair')
            b.pilot_search_chat.assert_not_called()

    def test_latest_pair_ignores_older_notes_and_preserves_chat_order(self):
        from browser import Browser,UIError
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            b=Browser(folder)
            b.select_chat=Mock(); b.require_chat=Mock(); b.message=Mock()
            b.move_pilot_history=Mock()
            b.load_older_pilot_rows=Mock(return_value=False)
            b.page=Mock()
            b.voice=Mock(return_value=folder/'audio.ogg')
            b.pilot_window=Mock(return_value=[
                {'id':'older','voice':True},{'id':'first','voice':True},
                {'id':'outgoing','voice':False},{'id':'second','voice':True},
                {'id':'newer-text','voice':False}])
            self.assertEqual(len(b.voice_pair('Fixture',None,folder/'pair')),2)
            self.assertEqual([c.args[1] for c in b.voice.call_args_list],['first','second'])
            self.assertEqual([c.args for c in b.move_pilot_history.call_args_list],[('Fixture',False)]*2)
            b.load_older_pilot_rows.assert_not_called()
            b.voice.reset_mock()
            b.pilot_window.return_value=[{'id':'only','voice':True}]
            with self.assertRaisesRegex(UIError,'Only one'):
                b.voice_pair('Fixture',None,folder/'pair')
            b.voice.assert_not_called()
            b.load_older_pilot_rows.return_value=True
            note={'id':'only','voice':True}
            b.pilot_window.side_effect=[[note]]*6+[[{'id':'previous','voice':True},note]]
            self.assertEqual(len(b.voice_pair('Fixture',None,folder/'pair')),2)
            self.assertEqual([c.args[1] for c in b.voice.call_args_list],['previous','only'])

    def test_voice_pair_loads_older_anchor_but_refuses_gaps(self):
        from browser import Browser,UIError
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            b=Browser(folder)
            b.select_chat=Mock(); b.require_chat=Mock(); b.message=Mock()
            b.load_older_pilot_rows=Mock(return_value=True)
            b.voice=Mock(return_value=folder/'audio.ogg')
            a={'id':'anchor','voice':False}
            n1={'id':'first','voice':True}
            n2={'id':'second','voice':True}
            tail={'id':'latest-text','voice':False}
            digest=hashlib.sha256(b'Fixture\0anchor').hexdigest()
            b.pilot_window=Mock(side_effect=[[n2,tail],[a,n1,n2,tail]])
            result=b.voice_pair('Fixture',digest,folder/'pair')
            self.assertEqual(len(result),2)
            self.assertEqual([c.args[1] for c in b.voice.call_args_list],['first','second'])
            b.load_older_pilot_rows.assert_called_once_with('Fixture')
            for window in ([a,n1,n2], [a,a,n1,n2,tail]):
                b.pilot_window.side_effect=[[n2,tail],window]
                b.voice.reset_mock()
                with self.assertRaisesRegex(UIError,'Previous voice'):
                    b.voice_pair('Fixture',digest,folder/'pair')
                b.voice.assert_not_called()
            b.pilot_window.side_effect=None; b.pilot_window.return_value=[n1,n2,tail]
            b.load_older_pilot_rows.reset_mock()
            with self.assertRaisesRegex(UIError,'Previous voice'):
                b.voice_pair('Fixture',digest,folder/'pair')
            self.assertEqual(b.load_older_pilot_rows.call_count,5)
            b.voice.assert_not_called()

    def test_message_history_scroll_is_scoped_to_message_pane(self):
        from browser import Browser
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as d, sync_playwright() as pw:
            chrome=pw.chromium.launch(headless=True)
            try:
                b=Browser(Path(d)); b.page=chrome.new_page()
                b.page.set_content("""
                    <div id="pane-side" style="height:80px;overflow:auto"><div style="height:400px"></div></div>
                    <div id="main"><header>Fixture</header>
                    <div id="history" style="height:100px;overflow:auto">
                      <div data-id="false_tail" style="height:500px"></div>
                    </div></div>
                    <script>
                      const h=document.querySelector('#history');
                      document.querySelector('#pane-side').scrollTop=55;
                      h.scrollTop=400;
                      h.addEventListener('scroll',()=>{
                        if(h.scrollTop>=399 || h.querySelector('[data-id="false_older"]')) return;
                        const row=document.createElement('div');
                        row.setAttribute('data-id','false_older');
                        row.style.height='20px';
                        h.prepend(row);
                      });
                    </script>""")
                self.assertTrue(b.load_older_pilot_rows('Fixture'))
                self.assertEqual(b.pilot_window('Fixture')[0]['id'],'false_older')
                self.assertEqual(b.page.locator('#pane-side').evaluate('el=>el.scrollTop'),55)
            finally:
                chrome.close()

    def test_mailbox_reopens_only_for_the_scoped_call_and_parks(self):
        from host_browser import atomic_json,get_json,serve_one
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            ident='c'*32
            browser=Mock()
            browser.latest_incoming_voice.return_value=('verified',root/f'media-{ident}.ogg')
            atomic_json(root/f'req-{ident}.json',{'op':'latest_incoming_voice','args':['Fixture'],'deadline':time.time()+10})
            self.assertTrue(serve_one(root,browser))
            self.assertEqual(get_json(root/f'res-{ident}.json')['value'],{'source':'verified','ext':'.ogg'})
            self.assertEqual([x[0] for x in browser.mock_calls],['prepare_action','latest_incoming_voice','park'])

if __name__=='__main__': unittest.main()
