import unittest
from unittest.mock import Mock
import writes

ID='a'*8+'-aaaa'*3+'-'+'a'*12
CLAIM='b'*8+'-bbbb'*3+'-'+'b'*12
ITEM='walter-msg:'+'c'*64
BRIDGE='d'*32
CHAT='Sandbox contact'
KEY='test-only'
GRANT={'connector_write_only':True,'all_chats':False,'ops':['reply'],'chats':[CHAT]}

def job(op='reply'):
    return dict(kind='draft',op=op,request_id=ID,claim=CLAIM,chat=CHAT,text='Exact 🌱\n message!',
                **({'item_id':ITEM} if op=='reply' else {}))

class WorkerWriteTest(unittest.TestCase):
    def test_reviewed_draft_uses_separate_signed_endpoint(self):
        reviewed=job()|{'kind':'reviewed','proof':'e'*64,'expires_at':123456}
        call=Mock(side_effect=[GRANT,{'state':'queued','id':BRIDGE}])
        out=writes.process(reviewed,{'reply':KEY},call)
        self.assertEqual(out['state'],'dispatching')
        self.assertEqual(call.call_args_list[1].args,('/v1/reviewed/reply',KEY,
                         {'chat':CHAT,'text':job()['text'],'item_id':ITEM,'request_id':ID,
                          'proof':'e'*64,'expires_at':123456},'walter-reviewed:'+ID))
        denied=Mock(return_value=GRANT|{'chats':['Other']})
        self.assertEqual(writes.process(reviewed,{'reply':KEY},denied)['state'],'denied')
        self.assertEqual(denied.call_count,1)

    def test_lost_review_ack_uses_get_without_resubmitting(self):
        reviewed=job()|{'kind':'reviewed','proof':'e'*64,'expires_at':123456}
        for lookup,expected in (({'id':BRIDGE},'dispatching'),(TimeoutError(),'unknown'),({},'unknown')):
            call=Mock(side_effect=[GRANT,TimeoutError(),lookup])
            out=writes.process(reviewed,{'reply':KEY},call)
            self.assertEqual(out['state'],expected)
            self.assertEqual(out.get('bridge_id'),BRIDGE if expected=='dispatching' else None)
            self.assertEqual(call.call_count,3)
            self.assertEqual(call.call_args.args,('/v1/reviewed/status/'+ID,KEY))
            self.assertEqual(call.call_args_list[1].args[0],'/v1/reviewed/reply')

    def test_reply_requires_named_grant_and_passes_exact_payload(self):
        call=Mock(side_effect=[GRANT,{'state':'pending','id':BRIDGE}])
        out=writes.process(job(),{'reply':KEY},call)
        self.assertEqual(out['state'],'pending')
        self.assertEqual(call.call_args_list[1].args,
                         ('/v1/reply',KEY,{'chat':CHAT,'text':job()['text'],'item_id':ITEM},'walter-chatgpt:'+ID))
        self.assertEqual(out['bridge_id'],BRIDGE)

    def test_broad_read_or_wrong_permission_never_writes(self):
        for scope in (
            GRANT|{'all_chats':True},
            GRANT|{'ops':['read','audio']},
            GRANT|{'ops':['send']},
            GRANT|{'chats':['Other']},
            GRANT|{'connector_write_only':False},
        ):
            call=Mock(return_value=scope)
            self.assertEqual(writes.process(job(),{'reply':KEY},call)['state'],'denied')
            self.assertEqual(call.call_count,1)
        call=Mock()
        self.assertEqual(writes.process(job('send'),{'reply':KEY},call)['state'],'denied')
        call.assert_not_called()

    def test_timeout_not_retried_and_status_reads_only(self):
        call=Mock(side_effect=[GRANT,TimeoutError()])
        self.assertEqual(writes.process(job(),{'reply':KEY},call)['state'],'unknown')
        self.assertEqual(call.call_count,2)
        get=Mock(return_value={'state':'sent'})
        out=writes.process(dict(kind='status',op='reply',request_id=ID,claim=CLAIM,bridge_id=BRIDGE),
                           {'reply':KEY},get)
        self.assertEqual(out['state'],'sent')
        get.assert_called_once_with('/v1/sends/'+BRIDGE,KEY)

if __name__=='__main__':
    unittest.main()
