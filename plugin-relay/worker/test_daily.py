import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import daily


def response(value):
    import io
    return io.BytesIO(json.dumps(value).encode())


class TestChatScope(unittest.TestCase):
    def test_worker_uses_local_scope_and_rejects_revoked_key(self):
        with patch('daily.build_opener') as opener:
            fake = opener.return_value.open
            for chats, flag, ops, permit in [
                (['Chat A','Chat B'],False,['read','audio'],True),
                (['Chat B'],False,['read','audio'],False),
                ([],True,['read','audio'],True),
                ([],True,['read'],False),
                ([],False,['read','audio','reply'],False),
            ]:
                fake.return_value = response(dict(chats=chats,all_chats=flag,ops=ops))
                self.assertEqual(daily.can_read('Chat A','key'),permit)
                self.assertEqual(fake.call_args.args[0].full_url,daily.SCOPE_URL)
            fake.side_effect=OSError('revoked')
            self.assertFalse(daily.can_read('Chat A','key'))

    def test_denied_never_opens_browser(self):
        with patch('daily.can_read',return_value=False),patch('daily.subprocess.run') as launch:
            result,_=daily.process(self.job(),None,'key')
            launch.assert_not_called()
            self.assertEqual(result['failure'],'chat_not_allowed')
            self.assertFalse(result['opened'])

    def test_scope_change_discards_transcript(self):
        raw=base64.b64encode(b'{"chat":"Chat A","transcript":"unreleased"}')
        with patch('daily.can_read',side_effect=[True,False]),patch('daily.subprocess.run',return_value=SimpleNamespace(stdout=b'PAYLOAD:'+raw)) as launch:
            result,_=daily.process(self.job(),None,'key')
            self.assertEqual(launch.call_args.kwargs['env']['WALTER_CHAT_NAME'],'Chat A')
            self.assertNotIn('transcript',result)
            self.assertTrue(result['opened'])

    def test_worker_modes_cannot_mix(self):
        with self.assertRaises(ValueError):
            daily.process(self.job(),'Legacy')
        with self.assertRaises(ValueError):
            daily.unpack(json.dumps(dict(relay_url='https://example.invalid',worker='a'*64,chat='Legacy',agent_key='a'*48)))

    def test_explicit_voice_modes_and_reply_scope(self):
        raw=base64.b64encode(b'{"verified":true}')
        with patch('daily.can_read',return_value=True), patch('daily.writes.request') as scope, patch(
                'daily.subprocess.run',return_value=SimpleNamespace(stdout=b'PAYLOAD:'+raw)) as launch:
            scope.return_value={'connector_write_only':True,'ops':['reply'],'chats':['Chat B']}
            out,paired=daily.process(self.job()|{'selection':'latest_voice_target'},None,'read',True,'reply')
            self.assertEqual(out['selection'],'latest_voice_target')
            self.assertEqual(launch.call_args.args[0][-1],'--target')
            self.assertEqual(launch.call_args.kwargs['env']['WALTER_REGISTER_REPLY_ITEMS'],'0')
            self.assertFalse(paired)
            scope.return_value={'connector_write_only':True,'ops':['reply'],'chats':['Chat A']}
            out,paired=daily.process(self.job()|{'selection':'latest_voice_batch','note_count':20},None,'read',True,'reply')
            self.assertEqual(out['note_count'],20)
            self.assertEqual(launch.call_args.args[0][-2:],['--batch','20'])
            self.assertEqual(launch.call_args.kwargs['env']['WALTER_REGISTER_REPLY_ITEMS'],'1')
            self.assertFalse(paired)
            for invalid in (False,0,21,'2',None):
                with self.assertRaisesRegex(ValueError,'selection'):
                    daily.process(self.job()|{'selection':'latest_voice_batch','note_count':invalid},None,'read')
            with self.assertRaisesRegex(ValueError,'selection'):
                daily.process(self.job()|{'selection':'latest_voice_target','note_count':2},None,'read')

    def test_text_only_has_no_reply_or_audio_scan(self):
        raw=base64.b64encode(b'{"verified":true,"messages":[],"truncated":false}')
        with patch('daily.can_read',return_value=True) as read, patch('daily.can_register_reply') as reply, patch(
                'daily.subprocess.run',return_value=SimpleNamespace(stdout=b'PAYLOAD:'+raw)) as launch:
            job=self.job()|{'selection':'latest_text_messages','message_count':25}
            out,paired=daily.process(job,None,'read',True,'reply')
            self.assertEqual(launch.call_args.args[0][-2:],['--texts','25'])
            self.assertEqual(launch.call_args.kwargs['env']['WALTER_REGISTER_REPLY_ITEMS'],'0')
            reply.assert_not_called()
            self.assertEqual(read.call_count,2)
            self.assertTrue(all(call.kwargs['audio'] is False for call in read.call_args_list))
            self.assertFalse(paired)
            self.assertEqual(out['messages'],[])
            for invalid in (False,0,51,'1',None):
                with self.assertRaisesRegex(ValueError,'selection'):
                    daily.process(job|{'message_count':invalid},None,'read')

    def test_helper_import_root_is_explicit_and_startup_failure_is_not_download_failure(self):
        import subprocess
        from pathlib import Path
        with patch.dict(daily.os.environ,{'PYTHONPATH':'incorrect'}), patch('daily.can_read',return_value=True), patch(
                'daily.subprocess.run',side_effect=subprocess.CalledProcessError(1,['fixture'])) as launch:
            result,_=daily.process(self.job(),None,'read')
            self.assertEqual(launch.call_args.kwargs['env']['PYTHONPATH'],str(Path(daily.__file__).resolve().parents[2]))
            self.assertEqual(result['failure'],'configuration')
            self.assertEqual(result['failure_reason'],'helper_error')

    @staticmethod
    def job():
        return dict(target=daily.SCOPED_TARGET,job_id='a'*8+'-aaaa'*3+'-'+'a'*12,claim='b'*8+'-bbbb'*3+'-'+'b'*12,chat='Chat A')


if __name__=='__main__':
    unittest.main()
