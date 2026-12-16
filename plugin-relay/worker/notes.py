import base64, io, json, math, os, re, ssl, subprocess, sys, tempfile, unicodedata, time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import urlparse
from bridge import ASR, ASR_API, P, db, get, record_hosted_transcription, store_voice_reply_ref
from host_browser import HostBrowser
from gradio_client import Client, handle_file

DISPLAY=os.environ.get('WALTER_CHAT_NAME','').strip()

def normalized(s):
    return ''.join(c for c in unicodedata.normalize('NFD',s.casefold()) if not unicodedata.combining(c))

def measured_duration(path):
    if path is None:
        return None
    try:
        probe=subprocess.run(
            ['ffprobe','-v','error','-protocol_whitelist','file',
             '-format_whitelist','ogg,mp3,mov,wav,matroska,aac','-select_streams','a:0',
             '-show_entries','stream=duration:format=duration','-of','json',str(path)],
            check=True,capture_output=True,timeout=1)
        info=json.loads(probe.stdout)
        if not info.get('streams'):
            return None
        first=info['streams'][0]
        for value in (first.get('duration'), info.get('format',{}).get('duration')):
            try:
                seconds=float(value)
                if math.isfinite(seconds) and seconds>=0:
                    return seconds
            except (TypeError,ValueError):
                pass
    except (OSError,ValueError,subprocess.SubprocessError):
        pass
    return None

def fit_batch(value):
    # Keep complete transcripts and whole text messages. An oversized result
    # must not turn a frozen note into a different note or alter its wording.
    def size(candidate):
        return len(json.dumps(candidate,ensure_ascii=False).encode('utf-8'))
    limit=75000   # room for the authenticated relay claim envelope
    unfiltered=value.pop('context')
    value['context']=[]
    # Reserve the chronology scaffold and as many complete transcripts as
    # fit, preferring newer notes if the combined transcript budget is full.
    for note in value['notes']:
        if note['state']=='transcribed':
            note['state']='transcription_failed'
    results=[(note,note.pop('transcript')) for note in value['notes'] if 'transcript' in note]
    for note,transcript in reversed(results):
        note.update(state='transcribed',transcript=transcript)
        if size(value)>limit:
            note.pop('transcript')
            note['state']='transcription_failed'
            note['failure_reason']='result_too_large'
    for entry in unfiltered:
        value['context'].append(entry)
        if size(value)>limit:
            value['context'].pop()
            value['context_truncated']=True
            break
    return value

def _go(anchor, single=False, metadata=False, count=None, text_count=None):
    failure='configuration'
    opened=False
    try:
        if anchor is not None and not re.fullmatch(r'walter-msg:[a-f0-9]{64}',anchor):
            raise ValueError()
        with db() as c:
            url=get(c,'asr',ASR)
            if get(c,'capture',False):
                raise RuntimeError()
        if not DISPLAY or len(DISPLAY)>120 or (count is not None and (type(count) is not int or not 1<=count<=20)):
            raise RuntimeError()
        if not metadata and text_count is None:
            parsed=urlparse(url)
            ca=P/'asr-ca.pem'
            if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment):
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
        if text_count is not None:
            failure='message_not_verified'
            opened=True
            messages=browser.latest_text_messages(DISPLAY,text_count)
            return {'verified':True,'chat':DISPLAY,'opened':True,**messages}
        if metadata:
            failure='message_not_verified'
            opened=True
            item=browser.latest_voice_target(DISPLAY,DISPLAY)
            available=(os.environ.get('WALTER_REGISTER_REPLY_ITEMS')=='1' and
                       store_voice_reply_ref(DISPLAY,item['source_id'],item['message_id']))
            return {'verified':True,'chat':DISPLAY,'opened':True,'reply_reference_available':bool(available),
                    **{k:item[k] for k in ('message_id','sent_at') if k in item}}
        with tempfile.TemporaryDirectory(dir=P) as folder:
            failure='message_not_verified'
            opened=True
            if single or count is not None:
                batch=browser.latest_voice_batch(DISPLAY,1 if single else count,Path(folder),DISPLAY)
                slots=batch['slots']
            else:
                slots=browser.voice_pair(DISPLAY,anchor.removeprefix('walter-msg:') if anchor else None,Path(folder),DISPLAY)
            if os.environ.get('WALTER_REGISTER_REPLY_ITEMS')=='1':
                for slot in slots:
                    store_voice_reply_ref(DISPLAY,slot.get('source_id'),slot['message_id'])
            notes=[{'position':i+1,'message_id':slot['message_id'],
                    **{k:slot[k] for k in ('sent_at','sent_date','sent_timezone') if k in slot},
                    'state':'transcription_failed' if slot['path'] is not None else 'download_failed',
                    **({'failure_reason':slot.get('failure_reason','download_unavailable')} if slot['path'] is None else {})}
                   for i,slot in enumerate(slots)]
            jobs=[]
            for slot,note in zip(slots,notes):
                duration=measured_duration(slot['path'])
                if duration is not None:
                    note['duration_seconds']=duration
            if any(slot['path'] is not None for slot in slots):
                record_hosted_transcription('hosted_transcribing')
                try:
                    client=Client(url,verbose=False,ssl_verify=context,
                                  httpx_kwargs={'timeout':35.0},analytics_enabled=False)
                    for i,slot in enumerate(slots):
                        if slot['path'] is not None:
                            try: jobs.append((i,client.submit(handle_file(str(slot['path'])),api_name=ASR_API)))
                            except Exception: pass
                except Exception: pass
            deadline=time.monotonic()+(100 if count is not None else 115)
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
                return {'verified':True,'chat':DISPLAY,'opened':True,**{k:notes[0][k] for k in ('message_id','transcript','sent_at','sent_date','sent_timezone','duration_seconds') if k in notes[0]}}
            result={'verified':True,'chat':DISPLAY,'opened':True,'notes':notes}
            if count is not None:
                result.update(context=batch['context'],context_truncated=batch['context_truncated'])
                return fit_batch(result)
            return result
    except Exception as exc:
        known={
          'WhatsApp search could not open the verified pilot chat':('chat_not_verified','search_open_failed',True),
          'Voice message identity could not be verified':('message_not_verified','message_id_unverified',True),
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

def go(anchor, single=False, metadata=False, count=None, text_count=None):
    if metadata or text_count is not None:
        return _go(anchor,single,metadata,count,text_count)
    record_hosted_transcription('hosted_download')
    result={'failure':'configuration'}
    try:
        result=_go(anchor,single,metadata,count,text_count)
        return result
    finally:
        notes=result.get('notes',[])
        complete=sum(n.get('state')=='transcribed' for n in notes)
        outcome=('ready' if result.get('transcript') or complete and complete==len(notes)
                 else 'partial' if complete else 'download_failed'
                 if result.get('failure')=='download_unavailable' or notes and all(n.get('state')=='download_failed' for n in notes)
                 else 'transcript_failed')
        record_hosted_transcription(outcome)

if __name__=='__main__':
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        args=sys.argv[1:]
        if len(args)==1:
            mode=args[0]
            value=go(None if mode in ('--latest','--single','--target') else mode,mode=='--single',metadata=mode=='--target')
        elif len(args)==2 and args[0]=='--batch' and re.fullmatch(r'(?:[1-9]|1[0-9]|20)',args[1]):
            value=go(None,count=int(args[1]))
        elif len(args)==2 and args[0]=='--texts' and re.fullmatch(r'(?:[1-9]|[1-4][0-9]|50)',args[1]):
            value=go(None,text_count=int(args[1]))
        else:
            value={'failure':'configuration','opened':False}
    print('PAYLOAD:'+base64.b64encode(json.dumps(value,ensure_ascii=False).encode()).decode())
