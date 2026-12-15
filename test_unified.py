
import hashlib,json,tempfile,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
import bridge as b
import unify_chatgpt as m

class Unified(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=b.P
        b.P=Path(self.temp.name);b.init()
        self.token='u'*48; self.rd='r'*32;self.rep='q'*32
        with b.db() as c:
            c.execute('INSERT INTO agents VALUES(?,?,?,?,1)',(self.rd,'Legacy read','r',json.dumps({'ops':['read','audio'],'chats':['Example chat'],'managed_connector':'chatgpt'})))
            c.execute('INSERT INTO agents VALUES(?,?,?,?,1)',(self.rep,'Legacy reply','q',json.dumps({'ops':['reply'],'chats':['Example chat'],'managed_connector':'chatgpt','connector_write_only':True})))
            b.put(c,'connector_approval_chatgpt',False);b.put(c,'send','approve');b.put(c,'reply','auto')
        self.state={'mode':'scoped','agent_id':self.rd,'reply_agent_id':self.rep}
        self.h={'Authorization':'Bearer '+self.token}
    def tearDown(self):
        b.P=self.old;self.temp.cleanup()
    def test_retain_only_active_grants(self):
        with b.db() as c:
            r=m.stage(c,self.state,self.token);i=b.get(c,'chatgpt_unified_agent')
            self.assertEqual(r['send']['mode'],'off')
            self.assertEqual(r['media']['mode'],'off')
            self.assertEqual(r['reply']['chats'],['Example chat'])
            self.assertTrue(b.connector_write_key(c,i))
            with self.assertRaisesRegex(ValueError,'not acknowledged'):m.finish(c,{'mode':'unified','agent_id':i})
            m.finish(c,{'mode':'unified','agent_id':i,'policy_v2':True})
            self.assertFalse(b.agent_grant(c,self.rd)); self.assertFalse(b.agent_grant(c,self.rep))
    def test_global_gate_blocks_automatic_writes(self):
        with b.db() as c:
            m.stage(c,self.state,self.token);i=b.get(c,'chatgpt_unified_agent')
            g=b.agent_grant(c,i)
            g['access_rules']['send']={'mode':'selected','chats':['Example chat']}
            c.execute('UPDATE agents SET scope=? WHERE id=?',(json.dumps(g),i))
        with b.app.test_client() as app:
            args={'chat':'Example chat','text':'Fictional draft','draft_ref':str(uuid.uuid4())}
            self.assertEqual(app.post('/v1/connector-auto/send',json=args,headers=self.h).status_code,403)
            with b.db() as c: b.put(c,'send','auto')
            self.assertEqual(app.post('/v1/connector-auto/send',json=args,headers=self.h).json['state'],'queued')
    def test_relay_not_synced_is_fail_closed(self):
        with b.db() as c,patch.object(b,'hosted_policy_ready',return_value=False):
            m.stage(c,self.state,self.token)
            v=b.connector_policy_view(c,'chatgpt',{})
            self.assertFalse(v['approval_required'])
            self.assertTrue(v['approval_effective'])
            self.assertEqual(v['approval_required_globally'],['send'])
if __name__=='__main__':unittest.main()
