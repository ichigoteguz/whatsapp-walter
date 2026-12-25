
import unittest
from unittest.mock import patch, MagicMock
from media import policy,retrieve,local_json
u={'connector_unified':True,'ops':['read','audio','media','send','reply'],
   'access_rules':{'read':{'mode':'selected','chats':['Demo A','Demo B']},'media':{'mode':'selected','chats':['Demo B','Demo C']}}}
job={'job_id':'a0000000-0000-4000-8000-000000000001','claim':'a0000000-0000-4000-8000-000000000002','kind':'image','chat':'Demo B'}
class MediaWorker(unittest.TestCase):
 def test_intersection_and_explicit_grants(self):
  self.assertEqual(len(policy(u,b'x'*32)['hashes']),1)
  self.assertEqual(policy({'access_rules':u['access_rules']},b'x'*32)['mode'],'off')
  self.assertEqual(policy(u|{'access_rules':{'read':{'mode':'all'},'media':{'mode':'off'}}},b'x'*32)['mode'],'off')
 @patch('media.allowed',return_value=False)
 @patch('media.local_json')
 def test_no_whatsapp_io_on_denied(self,http,allow):
  self.assertEqual(retrieve('fixture',job)['error'],'not_allowed')
  http.assert_not_called()
 @patch('media.allowed',return_value=True)
 @patch('media.local_json',return_value={'chat':'Demo B','messages':[{'id':'0'*32,'direction':'outgoing','kind':'image','chat_position':9},{'id':'1'*32,'direction':'unknown','kind':'image','chat_position':10}]})
 def test_never_substitute_wrong_direction(self,http,allow):
  self.assertEqual(retrieve('fixture',job)['error'],'not_found')

class VideoAudioWorker(unittest.TestCase):
 def test_audio_scope_is_intersection(self):
  self.assertEqual(policy(u,b'x'*32,audio=True)['mode'],'off')
  scope=u|{'access_rules':u['access_rules']|{'audio':{'mode':'selected','chats':['Demo B']}}}
  self.assertEqual(policy(scope,b'x'*32,audio=True),policy(u,b'x'*32))
 @patch('media.allowed',return_value=True)
 @patch('media.local_json',return_value={'chat':'Demo B','messages':[{'id':'0'*32,'direction':'incoming','kind':'voice','chat_position':9},{'id':'1'*32,'direction':'incoming','kind':'video','chat_position':10}]})
 def test_video_audio_uses_verified_video_transcribe_endpoint(self,http,allow):
  opener=MagicMock()
  opener.open.return_value.__enter__.return_value.read.return_value=b'{"state":"ready","transcript":"Synthetic audio"}'
  out=retrieve('fixture',job|{'kind':'video_audio'},opener)
  self.assertEqual(out['transcript'],'Synthetic audio')
  self.assertTrue(opener.open.call_args.args[0].full_url.endswith('/v1/items/'+'1'*32+'/transcribe'))
  self.assertNotIn('data',out)
 @patch('media.allowed',return_value=False)
 @patch('media.local_json')
 def test_disabled_audio_never_opens_chat(self,http,allow):
  self.assertEqual(retrieve('fixture',job|{'kind':'video_audio'})['error'],'not_allowed')
  http.assert_not_called()

 @patch('media.allowed',return_value=True)
 @patch('media.local_json',return_value={'chat':'Demo B','id':'2'*32,'kind':'video','state':'available'})
 def test_existing_video_reference_skips_latest_search(self,http,allow):
  opener=MagicMock()
  opener.open.return_value.__enter__.return_value.read.return_value=b'{"state":"ready","transcript":"Synthetic audio"}'
  out=retrieve('fixture',job|{'kind':'video_audio','item_id':'2'*32},opener)
  self.assertEqual(out['transcript'],'Synthetic audio')
  self.assertEqual(http.call_args.args[0],'/v1/items/'+'2'*32)
  self.assertTrue(opener.open.call_args.args[0].full_url.endswith('/v1/items/'+'2'*32+'/transcribe'))

 @patch('media.build_opener')
 def test_snapshot_timeout_is_media_only(self,build):
  build.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"messages":[]}'
  self.assertEqual(local_json('/v1/messages','fixture',{'limit':25}),{'messages':[]})
  self.assertEqual(build.return_value.open.call_args.kwargs['timeout'],60)
