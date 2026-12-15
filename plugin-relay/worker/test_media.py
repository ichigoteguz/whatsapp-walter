
import unittest
from unittest.mock import patch
from media import policy,retrieve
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
