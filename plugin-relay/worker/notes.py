import base64, hashlib, io, json, os, re, ssl, sys, tempfile, unicodedata, time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import urlparse
from bridge import ASR, ASR_API, P, db, get, store_voice_reply_ref
from host_browser import HostBrowser
from gradio_client import Client, handle_file

DISPLAY=os.environ.get('WALTER_CHAT_NAME','').strip()

def normalized(s):
    return ''.join(c for c in unicodedata.normalize('NFD',s.casefold()) if not unicodedata.combining(c))

def go(anchor, single=False):
    failure='configuration'
    opened=False
    try:
        if anchor is not None and not re.fullmatch(r'walter-msg:[a-f0-9]{64}',anchor):
            raise ValueError()
        with db() as c:
            url=get(c,'asr',ASR)
            if get(c,'capture',False):
                raise RuntimeError()
        parsed=urlparse(url)
        ca=P/'asr-ca.pem'
        if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or not DISPLAY or len(DISPLAY)>120):
            raise RuntimeError()
        context=ssl.create_default_context()
        if parsed.hostname==os.environ.get('ASR_CA_HOST') and ca.is_file():
            context=ssl.create_default_context(cafile=str(ca))
        failure='browser_offline'
        browser=HostBrowser(os.environ['WA_HOST_BROWSER_IPC'])
        catalog=browser.catalog(10,DISPLAY)
        failure='chat_not_verified'
        names=[name for name in catalog['chats'] if name==DISPLAY]
        if len(names)!=1 or catalog['more']:
            raise RuntimeError()
        with tempfile.TemporaryDirectory(dir=P) as folder:
            failure='message_not_verified'
            opened=True
            if single:
                raw_id,path=browser.latest_incoming_voice(DISPLAY,Path(folder)/'note')
                mid='walter-msg:'+hashlib.sha256((DISPLAY+'\0'+raw_id).encode()).hexdigest()
                slots=[{'message_id':mid,'path':path,'source_id':raw_id}]
            else:
                slots=browser.voice_pair(DISPLAY,anchor.removeprefix('walter-msg:') if anchor else None,Path(folder),DISPLAY)
            if os.environ.get('WALTER_REGISTER_REPLY_ITEMS')=='1':
                for slot in slots:
                    store_voice_reply_ref(DISPLAY,slot.get('source_id'),slot['message_id'])
            notes=[{'position':i+1,'message_id':slot['message_id'],
                    'state':'transcription_failed' if slot['path'] is not None else 'download_failed',
                    **({'failure_reason':slot.get('failure_reason','download_unavailable')} if slot['path'] is None else {})}
                   for i,slot in enumerate(slots)]
            jobs=[]
            if any(slot['path'] is not None for slot in slots):
                try:
                    client=Client(url,verbose=False,ssl_verify=context,
                                  httpx_kwargs={'timeout':35.0},analytics_enabled=False)
                    for i,slot in enumerate(slots):
                        if slot['path'] is not None:
                            try: jobs.append((i,client.submit(handle_file(str(slot['path'])),api_name=ASR_API)))
                            except Exception: pass
                except Exception: pass
            deadline=time.monotonic()+115
            for i,job in jobs:
                try:
                    transcript=job.result(timeout=max(0.2,deadline-time.monotonic()))
                    if isinstance(transcript,str) and transcript.strip() and len(transcript)<=60000:
                        notes[i].update(state='transcribed',transcript=transcript)
                except Exception:
                    try: job.cancel()
                    except Exception: pass
            if single:
                if notes[0]['state']!='transcribed':
                    return {'failure':'transcription_failed','opened':True}
                return {'verified':True,'chat':DISPLAY,'opened':True,'message_id':notes[0]['message_id'],'transcript':notes[0]['transcript']}
            return {'verified':True,'chat':DISPLAY,'opened':True,'notes':notes}
    except Exception as exc:
        known={
          'WhatsApp search could not open the verified pilot chat':('chat_not_verified','search_open_failed',True),
          'No incoming voice notes loaded':('message_not_verified','no_incoming_voice_note',True),
          'Only one incoming voice note loaded':('message_not_verified','only_one_note_loaded',True),
          'Previous voice note is not uniquely visible':('message_not_verified','anchor_not_visible',True),
          'Exactly two new incoming voice notes were not verified':('message_not_verified','exact_pair_not_verified',True),
          'WhatsApp sidebar target was obstructed by a page overlay':('chat_not_verified','sidebar_page_overlay',False),
          'WhatsApp sidebar target was obstructed':('chat_not_verified','sidebar_click_failed',False),
          'WhatsApp sidebar target could not be evaluated':('chat_not_verified','sidebar_click_failed',False),
          'WhatsApp did not open the selected sidebar row':('chat_not_verified','sidebar_click_failed',True),
          'Chat not found in the WhatsApp sidebar':('chat_not_verified','sidebar_missing',False),
          'Chat not uniquely visible in sidebar':('chat_not_verified','sidebar_title_unavailable',False),
          'More than one WhatsApp chat has that name':('chat_not_verified','sidebar_duplicate',False),
          'WhatsApp chat list changed; try again':('chat_not_verified','sidebar_changed',False),
          'Selected chat header could not be verified':('chat_not_verified','header_unverified',True),
          'Chrome is not linked':('browser_offline','browser_unlinked',False),
          'Dedicated Chrome helper did not respond':('browser_offline','helper_timeout',opened),
          'Invalid local audio response':('download_unavailable','download_type',opened),
        }
        state=str(exc).removeprefix('Selected chat header could not be verified:')
        header_states={'expected_header_present','other_header_visible','body_without_header','empty_main','main_missing','inspection_unavailable'}
        stage,reason,possible=known.get(str(exc),(failure,'helper_error',opened))
        if state in header_states:
            stage,reason,possible='chat_not_verified','header_'+state,True
        return {'failure':stage,'failure_reason':reason,'opened':possible and opened}

if __name__=='__main__':
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        value=go(None if sys.argv[1] in ('--latest','--single') else sys.argv[1],sys.argv[1]=='--single') if len(sys.argv)==2 else {'failure':'configuration','opened':False}
    print('PAYLOAD:'+base64.b64encode(json.dumps(value,ensure_ascii=False).encode()).decode())
