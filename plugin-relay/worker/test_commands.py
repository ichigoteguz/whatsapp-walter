"""Synthetic command controller tests; no relay, network, WhatsApp, or real power actions."""
import json
import os
import sys
import unittest
from commands import unpack, verified_claim, execute

TOKEN = '2' * 64
ID = '12345678-1234-1234-1234-123456789abc'
def fixture():
    return dict(relay_url='https://example.test', command_token=TOKEN,
                commands={'fixture':dict(argv=[sys.executable,'-c','import os; assert os.environ["WALTER_COMMAND_ID"]=="fixture"; assert "X-Walter-Command" not in os.environ'],phase='before',timeout_seconds=3)})
def claim():
    return dict(job_id=ID,phase='before',command_id='fixture',claim=ID,worker_state='offline')

class ControllerTests(unittest.TestCase):
    def test_allowlist_and_status_only_metadata(self):
        base,headers,commands=unpack(json.dumps(fixture()))
        self.assertEqual(base,'https://example.test/relay/commands/')
        self.assertEqual(headers['X-Walter-Command'],TOKEN)
        self.assertTrue(verified_claim(claim()))
        self.assertEqual(execute(claim(),commands),'succeeded')
        self.assertEqual(execute({**claim(),'command_id':'unknown'},commands),'failed')
        self.assertEqual(execute({**claim(),'phase':'after'},commands),'failed')
        self.assertEqual(execute({**claim(),'argv':['unsafe']},commands),'failed')
    def test_invalid_policy_and_injection(self):
        for invalid in ('http://example.test','https://user:pass@example.test','https://example.test/path'):
            p=fixture();p['relay_url']=invalid
            with self.assertRaises(ValueError):unpack(json.dumps(p))
        p=fixture();p['commands']['fixture']['argv']=['relative']
        with self.assertRaises(ValueError):unpack(json.dumps(p))
        p=fixture();p['commands']['fixture']['timeout_seconds']=121
        with self.assertRaises(ValueError):unpack(json.dumps(p))
        p=fixture();p['commands']['fixture']['args']='untrusted'
        with self.assertRaises(ValueError):unpack(json.dumps(p))
    def test_timeout_and_nonzero_status(self):
        p=fixture();p['commands']['fixture']['argv']=[sys.executable,'-c','raise SystemExit(2)']
        self.assertEqual(execute(claim(),unpack(json.dumps(p))[2]),'failed')
        p['commands']['fixture']['argv']=[sys.executable,'-c','import time; time.sleep(5)']
        p['commands']['fixture']['timeout_seconds']=1
        self.assertEqual(execute(claim(),unpack(json.dumps(p))[2]),'failed')

if __name__=='__main__':
    unittest.main()
