import json
import unittest
from unittest.mock import MagicMock, patch
import notes


class TestVoiceNotes(unittest.TestCase):
    def test_target_does_not_need_asr_download_or_transcript(self):
        target={'message_id':'walter-msg:'+'a'*64,'source_id':'fixture_raw','sent_at':'9:30 AM'}
        with patch.object(notes,'DISPLAY','Fixture'), patch.object(notes,'db',MagicMock()), patch.object(
                notes,'get',side_effect=lambda conn,key,default: None if key=='asr' else False), patch.object(
                notes,'HostBrowser') as host, patch.object(notes,'Client') as asr, patch.object(
                notes,'store_voice_reply_ref',return_value=True) as register, patch.dict(
                notes.os.environ,{'WA_HOST_BROWSER_IPC':'fixture','WALTER_REGISTER_REPLY_ITEMS':'0'}):
            browser=host.return_value
            browser.catalog.return_value={'chats':['Fixture'],'more':False}
            browser.latest_voice_target.return_value=target
            info=notes.go(None,metadata=True)
            self.assertEqual(info,{'verified':True,'chat':'Fixture','opened':True,'reply_reference_available':False,
                                   'message_id':target['message_id'],'sent_at':'9:30 AM'})
            register.assert_not_called()
            asr.assert_not_called()
            browser.latest_incoming_voice.assert_not_called()
            browser.latest_voice_batch.assert_not_called()
            with patch.dict(notes.os.environ,{'WALTER_REGISTER_REPLY_ITEMS':'1'}):
                self.assertTrue(notes.go(None,metadata=True)['reply_reference_available'])
            register.assert_called_once_with('Fixture',target['source_id'],target['message_id'])

    def test_text_import_does_not_need_audio_or_asr(self):
        with patch.object(notes,'DISPLAY','Fixture'), patch.object(notes,'db',MagicMock()), patch.object(
                notes,'get',side_effect=lambda c,k,d: None if k=='asr' else False), patch.object(
                notes,'HostBrowser') as host, patch.object(notes,'Client') as asr, patch.object(
                notes,'store_voice_reply_ref') as register, patch.dict(
                notes.os.environ,{'WA_HOST_BROWSER_IPC':'fixture','WALTER_REGISTER_REPLY_ITEMS':'1'}):
            browser=host.return_value
            browser.catalog.return_value={'chats':['Fixture'],'more':False}
            messages=[{'text':'Fixture plain text','direction':'unknown'}]
            browser.latest_text_messages.return_value={'messages':messages,'truncated':False}
            self.assertEqual(notes.go(None,text_count=3),{'verified':True,'chat':'Fixture','opened':True,
                                                          'messages':messages,'truncated':False})
            browser.latest_text_messages.assert_called_once_with('Fixture',3)
            browser.latest_incoming_voice.assert_not_called()
            browser.latest_voice_batch.assert_not_called()
            asr.assert_not_called()
            register.assert_not_called()

    def test_transcription_updates_only_coarse_dashboard_state(self):
        cases=(
            ({'transcript':'Fictional content'},'ready'),
            ({'notes':[{'state':'transcribed'},{'state':'download_failed'}]},'partial'),
            ({'notes':[{'state':'download_failed'}]},'download_failed'),
            ({'failure':'transcription_failed'},'transcript_failed'),
        )
        for result,expected in cases:
            with self.subTest(expected=expected), patch.object(notes,'_go',return_value=result), patch.object(notes,'record_hosted_transcription') as record:
                self.assertEqual(notes.go(None),result)
                self.assertEqual([c.args for c in record.call_args_list],[('hosted_download',),(expected,)])
        with patch.object(notes,'_go',return_value={}), patch.object(notes,'record_hosted_transcription') as record:
            notes.go(None,metadata=True)
            notes.go(None,text_count=1)
            record.assert_not_called()

    def test_batch_fitting_never_truncates_transcript_or_hides_omitted_context(self):
        words='�'*20000
        value={'notes':[{'position':i,'state':'transcribed','transcript':words} for i in (1,2,3)],
               'context':[{'after_note_position':1,'direction':'incoming','text':'�'*4000} for _ in range(8)],
               'context_truncated':False}
        result=notes.fit_batch(value)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False).encode()),75000)
        self.assertEqual([n['position'] for n in result['notes']],[1,2,3])
        self.assertEqual(result['notes'][-1]['transcript'],words)
        self.assertEqual(result['notes'][0]['failure_reason'],'result_too_large')
        self.assertTrue(result['context_truncated'])
        self.assertTrue(all(c['text']=='�'*4000 for c in result['context']))


if __name__=='__main__':
    unittest.main()
