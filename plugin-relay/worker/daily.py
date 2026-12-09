"""Walter CLX: service only for explicitly queued, owner-scoped read jobs."""
import base64, fcntl, json, os, re, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import writes

TARGET='approved-voice-read-only'
SCOPED_TARGET='agent-scoped-voice-read-only'
SCOPE_URL='http://127.0.0.1:8790/v1/chats'
ROOT=Path('/dev/shm/walter-daily')
MID=re.compile(r'walter-msg:[0-9a-f]{64}')
UUID=re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}')

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def mark(state,step='',job_id=None):
    x={'state':state,'step':step,'job_id':job_id,'utc':datetime.now(timezone.utc).isoformat()}
    p=ROOT/'status.tmp'
    p.write_text(json.dumps(x),encoding='utf-8')
    p.replace(ROOT/'status.json')

def unpack(raw):
    val=json.loads(raw)
    if not isinstance(val,dict) or set(val)-{'relay_url','site','worker','chat','agent_key','send_key','reply_key'}: raise ValueError('config')
    url=val['relay_url'].rstrip('/')
    u=urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
        raise ValueError('HTTPS relay origin required')
    if ('chat' in val)==('agent_key' in val): raise ValueError('configure one authorization mode')
    chat=val.get('chat')
    agent_key=val.get('agent_key')
    if 'chat' in val and not exact_chat(chat): raise ValueError('chat')
    if 'agent_key' in val and (not isinstance(agent_key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{48}',agent_key)):
        raise ValueError('agent_key')
    if not re.fullmatch(r'[0-9a-f]{64}',val['worker']): raise ValueError('worker')
    headers={'X-Walter-Live':val['worker']}
    if val.get('site'):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',val['site']): raise ValueError('site credential')
        headers['OAI-Sites-Authorization']='Bearer '+val['site']
    write_keys={op:val[op+'_key'] for op in ('send','reply') if op+'_key' in val}
    if write_keys and (not agent_key or any(not isinstance(k,str) or not re.fullmatch(r'[A-Za-z0-9_-]{48}',k) or k==agent_key for k in write_keys.values())):
        raise ValueError('Optional write keys must be separate dedicated keys')
    return url+'/relay/live/', headers,chat,agent_key,write_keys

def request(opener, base, headers, route, payload=None):
    if route not in {'check','presence','claim','complete','../write/claim','../write/complete','../write/capabilities'}: raise ValueError('route')
    body=json.dumps(payload or {},ensure_ascii=False).encode()
    path=base.removesuffix('live/')+'write/'+route.rsplit('/',1)[-1] if route.startswith('../write/') else base+route
    req=Request(path, data=body, headers={**headers,'Content-Type':'application/json; charset=utf-8'}, method='POST')
    with opener.open(req,timeout=15) as res:
        return json.loads(res.read(65536))

def exact_chat(chat):
    return isinstance(chat,str) and 0<len(chat)<=120 and chat==chat.strip() and chat.isprintable()

def local_scope(agent_key):
    try:
        req=Request(SCOPE_URL,headers={'Authorization':'Bearer '+agent_key})
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=5) as res:
            scope=json.loads(res.read(131072))
        ops,chats=scope.get('ops'),scope.get('chats')
        if not isinstance(ops,list) or set(ops) not in ({'read'},{'read','audio'}) or not isinstance(chats,list): return {}
        return scope
    except Exception:
        return {}

def can_read(chat,agent_key,*,audio=True):
    if not exact_chat(chat): return False
    scope=local_scope(agent_key)
    return ('read' in scope.get('ops',[]) and (not audio or 'audio' in scope['ops']) and
            (scope.get('all_chats') is True or chat in scope.get('chats',[])))

def report_connector(chat,agent_key,write_keys=None,enabled=None):
    v={'mode':'pilot','chat':chat} if not agent_key else {'mode':'scoped','agent_id':local_scope(agent_key).get('agent_id')}
    if write_keys and enabled:
        for op,key in write_keys.items():
            if enabled.get(op) is True:
                try:
                    conf=writes.request('/v1/chats',key)
                    if conf.get('connector_write_only') is True and op in conf.get('ops',[]):
                        v[op+'_agent_id']=conf.get('agent_id')
                except Exception:
                    pass
    p=ROOT/'connector.tmp'
    p.write_text(json.dumps(v),encoding='utf-8')
    p.replace(ROOT/'connector.json')

def can_register_reply(chat,reply_key):
    if not reply_key or not exact_chat(chat):
        return False
    try:
        conf=writes.request('/v1/chats',reply_key)
        return (conf.get('connector_write_only') is True and 'reply' in conf.get('ops',[]) and
                isinstance(conf.get('chats'),list) and chat in conf['chats'])
    except Exception:
        return False

def process(job,chat,agent_key=None,register_reply_items=False,reply_key=None):
    expected=SCOPED_TARGET if agent_key else TARGET
    if job.get('target')!=expected or not all(isinstance(job.get(k),str) and UUID.fullmatch(job[k]) for k in ('job_id','claim')):
        raise ValueError('invalid_claim')
    envelope={k:job[k] for k in ('job_id','claim','target','after_message_id','selection','note_count','message_count') if k in job}
    text_only=job.get('selection')=='latest_text_messages'
    if agent_key:
        chat=job.get('chat')
        if not can_read(chat,agent_key,audio=not text_only):
            return envelope|{'failure':'chat_not_allowed','opened':False},False
    elif 'chat' in job:
        raise ValueError('invalid_single_chat_claim')
    anchor=job.get('after_message_id'); mode=job.get('selection')
    count=job.get('note_count')
    batch=mode=='latest_voice_batch'
    message_count=job.get('message_count')
    if (mode not in (None,'latest_two','latest_voice_target','latest_voice_batch','latest_text_messages') or
            (anchor is not None and (mode is not None or not isinstance(anchor,str) or not MID.fullmatch(anchor))) or
            (batch and (type(count) is not int or not 1<=count<=20)) or
            (not batch and 'note_count' in job) or
            (text_only and (type(message_count) is not int or not 1<=message_count<=50)) or
            (not text_only and 'message_count' in job)):
        raise ValueError('invalid_selection')
    pair=bool(anchor or mode=='latest_two')
    selected=(['--texts',str(message_count)] if text_only else [anchor or '--latest'] if pair else ['--batch',str(count)] if batch else
              ['--target'] if mode=='latest_voice_target' else ['--single'])
    helper=Path(__file__).resolve().with_name('notes.py')
    # Direct script launches only put the worker directory on sys.path.
    # The supervised worker may import via sys.path without an exported PYTHONPATH.
    helper_env={**os.environ,'PYTHONPATH':str(helper.parents[2]),'WALTER_CHAT_NAME':chat}
    args=[sys.executable,str(helper),*selected]
    try:
        allow_reply=not text_only and register_reply_items and can_register_reply(chat,reply_key)
        proc=subprocess.run(args,env={**helper_env,'WALTER_REGISTER_REPLY_ITEMS':'1' if allow_reply else '0'},
                            capture_output=True,timeout=45 if text_only else 245 if batch else 178,check=True)
        lines=[s[8:] for s in proc.stdout.splitlines() if s.startswith(b'PAYLOAD:')]
        if len(lines)!=1: raise ValueError('output')
        payload=json.loads(base64.b64decode(lines[0],validate=True))
    except subprocess.TimeoutExpired:
        payload={'failure':'message_not_verified' if text_only else 'download_unavailable','failure_reason':'helper_timeout','opened':True}
    except Exception:
        # Never expose the helper stderr. A startup/protocol failure is not an audio download failure.
        payload={'failure':'configuration','failure_reason':'helper_error','opened':True}
    if agent_key and not can_read(chat,agent_key,audio=not text_only):
        payload={'failure':'chat_not_allowed','opened':True}
    return payload|envelope,pair

def browser_presence():
    # Status-only heartbeat. A parked browser does not open an inbox.
    from host_browser import HostBrowser
    try:
        st=HostBrowser('/dev/shm/walter-pilot-ipc').status()
        if isinstance(st,dict): st=st.get('status',st.get('state'))
        return 'online' if st in ('linked','idle') else 'link_required' if st=='relink_required' else 'offline'
    except Exception:
        return 'offline'

def loop(base,headers,chat,agent_key=None,write_keys=None):
    opener=build_opener(NoRedirect())
    last_beat=0; st='offline'; connected=False
    while True:
        job=None
        try:
            if not connected:
                if request(opener,base,headers,'check').get('worker_authenticated') is not True:
                    raise ValueError('preflight')
                connected=True
            if time.monotonic()-last_beat>=8:
                features={}
                if write_keys:
                    try: features=request(opener,base,headers,'../write/capabilities')
                    except Exception: pass
                report_connector(chat,agent_key,write_keys,features)
                st=browser_presence()
                if request(opener,base,headers,'presence',{'state':st}).get('worker_authenticated') is not True:
                    raise ValueError('presence')
                last_beat=time.monotonic()
            if st!='online':
                mark(st)
                time.sleep(4); continue
            job=request(opener,base,headers,'claim')
            if job.get('idle') is True:
                # Avoid claiming reviewed writes when the verifier is missing.
                # Leave the relay's existing expiry in charge; never replay a claim.
                if write_keys and (os.environ.get('WALTER_REQUIRE_REVIEW_KEY')!='1' or
                                   re.fullmatch(r'[a-f0-9]{64}',os.environ.get('WALTER_REVIEW_KEY',''))):
                    try:
                        draft=request(opener,base,headers,'../write/claim')
                        if not draft.get('idle'):
                            out=writes.process(draft,write_keys)
                            request(opener,base,headers,'../write/complete',out)
                    except Exception:
                        # Never retry an uncertain write claim. Read polling is independent.
                        pass
                if not (ROOT/'status.json').exists(): mark('waiting')
                time.sleep(4); continue
            j=job.get('job_id')
            mark('working',job_id=j if isinstance(j,str) and UUID.fullmatch(j) else None)
            payload,pair=process(job,chat,agent_key,register_reply_items=bool(write_keys and write_keys.get('reply')),
                                 reply_key=write_keys.get('reply') if write_keys else None)
            done=request(opener,base,headers,'complete',payload)
            if done.get('accepted') is not True: raise ValueError('completion')
            if done.get('stage')=='ready':
                mode=payload.get('selection')
                if mode=='latest_voice_batch':
                    notes=payload.get('notes',[])
                    partial=len(notes)!=payload['note_count'] or any(n.get('state')!='transcribed' for n in notes) or payload.get('context_truncated') is True
                    step='batch_partial' if partial else 'batch_complete'
                elif mode=='latest_text_messages':
                    step='text_ready'
                elif mode=='latest_voice_target':
                    step='target_verified'
                else:
                    step='pair_partial' if pair and any(n.get('state')!='transcribed' for n in payload.get('notes',[])) else 'pair_complete' if pair else 'single_complete'
                mark('ready',step,j)
            else:
                reason=payload.get('failure_reason','')
                mark('failed',reason if isinstance(reason,str) and re.fullmatch(r'[a-z_]{1,64}',reason) else 'job_failed',j)
            last_beat=0
        except Exception:
            mark('offline','relay_or_worker_error')
            last_beat=0; connected=False
            time.sleep(8)

def start(raw):
    ROOT.mkdir(mode=0o700,exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid!=os.getuid() or ROOT.stat().st_mode&0o077: raise ValueError('runtime')
    with (ROOT/'lock').open('a') as lock:
        try: fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return
        (ROOT/'pid').write_text(str(os.getpid()),encoding='ascii')
        signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
        base,headers,chat,agent_key,write_keys=unpack(raw)
        os.environ['WA_HOST_BROWSER_IPC']='/dev/shm/walter-pilot-ipc'
        mark('waiting')
        try: loop(base,headers,chat,agent_key,write_keys)
        finally:
            (ROOT/'pid').unlink(missing_ok=True)
            (ROOT/'connector.json').unlink(missing_ok=True)

if __name__=='__main__':
    start(sys.stdin.buffer.read(4096))
