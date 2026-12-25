"""Single-owner bridge and durable queue. Browser I/O runs on one dedicated thread."""
import base64
import hashlib
import hmac
import io
import tempfile
import json
import os
import queue
import re
import secrets
import sqlite3
import ssl
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Flask, abort, jsonify, request, send_file
from waitress import serve
from werkzeug.exceptions import HTTPException
from webauthn import (generate_registration_options, generate_authentication_options,
                      verify_registration_response, verify_authentication_response, options_to_json)
from webauthn.helpers import bytes_to_base64url, base64url_to_bytes
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, ResidentKeyRequirement,
                                      UserVerificationRequirement, PublicKeyCredentialDescriptor)
from browser import Browser, UIError, SendUIError, SEND_STAGES, EXTENSIONS, FILE_LIMIT
from host_browser import HostBrowser, serve_one, prune

P = Path(os.environ.get('BRIDGE_DATA','./data')).resolve()
BASE = os.environ.get('WA_BASE_URL','http://localhost:8790').rstrip('/')
ASR = os.environ.get('ASR_URL','')
ASR_API = os.environ.get('ASR_API','/transcribe')
if ASR and urlparse(ASR).scheme not in ('https','http'):
    raise RuntimeError('ASR_URL must be HTTP(S)')
if not (BASE.startswith('https://') or urlparse(BASE).hostname in ('localhost','127.0.0.1')):
    raise RuntimeError('Non-local admin URL requires HTTPS')
app=Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH']=32*1024
Q=queue.Queue(maxsize=4)
HOST_BROWSER_IPC = os.environ.get('WA_HOST_BROWSER_IPC')
CONTAINER_CHANNEL = os.environ.get('WA_CONTAINER_BROWSER_CHANNEL') or None
WINDOWLESS_PILOT_OPS = frozenset({'status','catalog','latest_incoming_voice','voice_pair','latest_voice_target','latest_voice_batch','latest_text_messages','sidebar_diagnostic','sidebar_layout','dismiss_sidebar_intro','sidebar_intro_state','probe_reply_preview'})
if CONTAINER_CHANNEL not in (None,'chrome'):
    raise RuntimeError('Unsupported container browser channel')
STATE={'state':'starting','changed_at':int(time.time())}
LOCK=threading.RLock()
OPS=('read','audio','media','send','reply')
MEDIA_SLOTS=threading.BoundedSemaphore(2)
MODES=('off','approve','auto')
ADMIN_SESSIONS={}
ADMIN_SESSION_LOCK=threading.Lock()
ADMIN_COOKIE='walter_admin'
ADMIN_SESSION_TTL=7*24*60*60
CEREMONIES={}
CEREMONY_LOCK=threading.Lock()
PASSKEY_LOCK=threading.Lock()

def passkey():
    with db() as c:
        return get(c,'owner_passkey')

def begin_ceremony(kind,origin,options):
    now=time.monotonic()
    with CEREMONY_LOCK:
        for k, row in list(CEREMONIES.items()):
            if row[0] <= now: CEREMONIES.pop(k,None)
        if len(CEREMONIES)>=64: abort(429)
        challenge_id=secrets.token_urlsafe(24)
        CEREMONIES[challenge_id]=(now+180,kind,origin,options.challenge)
    return {'id':challenge_id,'publicKey':json.loads(options_to_json(options))}

def take_ceremony(kind,origin,body):
    ident=body.get('id')
    if not isinstance(ident,str) or len(ident)!=32 or not isinstance(body.get('credential'),dict):
        abort(400)
    with CEREMONY_LOCK:
        row=CEREMONIES.pop(ident,None)
    if not row or row[0]<=time.monotonic() or row[1]!=kind or row[2]!=origin: abort(403)
    return row[3]

def ceremony_origin():
    if not request.headers.get('Origin'): abort(403)
    origin=admin_origin()
    rp=urlparse(origin).hostname
    if rp!='localhost' and (not origin.startswith('https://') or not rp or ':' in rp or re.fullmatch(r'\d+(\.\d+){3}',rp)):
        return {'error':'Open Walter at http://localhost:8790 on CLX to use your passkey.'},None
    return origin,rp

@app.get('/admin/passkey')
def passkey_status():
    admin_origin()
    key=passkey()
    return {'enrolled':bool(key),'same_site':not key or key['origin']==admin_origin()}

@app.post('/admin/passkey/setup')
def passkey_setup():
    origin,rp=ceremony_origin()
    if not rp: return origin,400
    if passkey(): abort(409)
    supplied=token()
    if not supplied or not secrets.compare_digest(supplied,ADMIN): abort(401)
    options=generate_registration_options(rp_id=rp,rp_name='Walter',user_id=b'walter-owner',
        user_name='walter-owner',user_display_name='Walter admin',timeout=120000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED))
    return begin_ceremony('register',origin,options)

@app.post('/admin/passkey/register')
def passkey_register():
    origin,rp=ceremony_origin()
    if not rp: return origin,400
    body=js()
    challenge=take_ceremony('register',origin,body)
    try:
        verified=verify_registration_response(credential=body['credential'],
            expected_challenge=challenge,expected_origin=origin,expected_rp_id=rp,
            require_user_verification=True)
    except (WebAuthnException,ValueError,TypeError,KeyError):
        return {'error':'Passkey setup was not verified. No settings were changed.'},400
    with PASSKEY_LOCK:
        if passkey(): abort(409)
        with db() as c:
            put(c,'owner_passkey',{'id':bytes_to_base64url(verified.credential_id),
                'key':bytes_to_base64url(verified.credential_public_key),
                'count':verified.sign_count,'origin':origin})
        with ADMIN_SESSION_LOCK: ADMIN_SESSIONS.clear()
    return issue_admin_session(origin,body.get('remember') is True)

@app.post('/admin/passkey/challenge')
def passkey_challenge():
    origin,rp=ceremony_origin()
    if not rp: return origin,400
    key=passkey()
    if not key or key['origin']!=origin: abort(403)
    options=generate_authentication_options(rp_id=rp,timeout=120000,
        allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(key['id']))],
        user_verification=UserVerificationRequirement.REQUIRED)
    return begin_ceremony('signin',origin,options)

@app.post('/admin/passkey/signin')
def passkey_signin():
    origin,rp=ceremony_origin()
    if not rp: return origin,400
    body=js()
    challenge=take_ceremony('signin',origin,body)
    with PASSKEY_LOCK:
        key=passkey()
        if not key or key['origin']!=origin or body['credential'].get('id')!=key['id']: abort(403)
        try:
            verified=verify_authentication_response(credential=body['credential'],
                expected_challenge=challenge,expected_origin=origin,expected_rp_id=rp,
                credential_public_key=base64url_to_bytes(key['key']),
                credential_current_sign_count=key['count'],require_user_verification=True)
        except (WebAuthnException,ValueError,TypeError,KeyError):
            return {'error':'Passkey sign-in was not verified.'},401
        with db() as c:
            key['count']=verified.new_sign_count
            put(c,'owner_passkey',key)
    return issue_admin_session(origin,body.get('remember') is True)

def admin_origin():
    allowed={BASE,'http://localhost:8790','http://127.0.0.1:8790'}
    origin=request.headers.get('Origin')
    if origin:
        if origin not in allowed or urlparse(origin).netloc != request.host:
            abort(403)
        return origin
    for candidate in allowed:
        if urlparse(candidate).netloc == request.host:
            return candidate
    abort(403)

def admin_session_id():
    value=request.cookies.get(ADMIN_COOKIE,'')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',value): return None
    return hashlib.sha256(value.encode()).digest()

def issue_admin_session(origin,keep):
    ttl=ADMIN_SESSION_TTL if keep else 12*60*60
    value=secrets.token_urlsafe(32)
    now=time.monotonic()
    with ADMIN_SESSION_LOCK:
        for key,(_,expires) in list(ADMIN_SESSIONS.items()):
            if expires<=now: ADMIN_SESSIONS.pop(key,None)
        ADMIN_SESSIONS.pop(admin_session_id(),None)
        if len(ADMIN_SESSIONS)>=32:
            ADMIN_SESSIONS.pop(next(iter(ADMIN_SESSIONS)))
        ADMIN_SESSIONS[hashlib.sha256(value.encode()).digest()]=(origin,now+ttl)
    r=jsonify(ok=True)
    r.set_cookie(ADMIN_COOKIE,value,max_age=ttl if keep else None,
                 path='/admin',httponly=True,samesite='Strict',secure=origin.startswith('https://'))
    return r

@app.delete('/admin/session')
def end_admin_session():
    if not request.headers.get('Origin'): abort(403)
    origin=admin_origin()
    with ADMIN_SESSION_LOCK:
        sid=admin_session_id()
        row=ADMIN_SESSIONS.get(sid)
        if row and row[0]==origin: ADMIN_SESSIONS.pop(sid,None)
    r=jsonify(ok=True)
    r.delete_cookie(ADMIN_COOKIE,path='/admin',httponly=True,samesite='Strict',secure=origin.startswith('https://'))
    return r

@contextmanager
def db():
    c=sqlite3.connect(P/'bridge.db',timeout=10)
    c.row_factory=sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()

def init():
    os.umask(0o077)
    P.mkdir(mode=0o700, parents=True,exist_ok=True)
    (P/'audio').mkdir(mode=0o700,exist_ok=True)
    p=P/'admin-token'
    if not p.exists():
        with p.open('x') as f: f.write(secrets.token_urlsafe(36))
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript("""
        CREATE TABLE IF NOT EXISTS cfg (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY,label TEXT NOT NULL,hash TEXT NOT NULL UNIQUE,scope TEXT NOT NULL,enabled INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS seen (chat TEXT NOT NULL,source TEXT NOT NULL,PRIMARY KEY(chat,source));
        CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,chat TEXT NOT NULL,source TEXT NOT NULL,body TEXT,
           kind TEXT NOT NULL,audio TEXT,transcript TEXT,state TEXT NOT NULL,created INTEGER NOT NULL,
           tries INTEGER NOT NULL DEFAULT 0, next INTEGER NOT NULL DEFAULT 0, UNIQUE(chat,source));
        CREATE TABLE IF NOT EXISTS walter_reply_refs(ref TEXT NOT NULL, chat TEXT NOT NULL,item_id TEXT NOT NULL, PRIMARY KEY(ref,chat));
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,item TEXT,chat TEXT,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sends(id TEXT PRIMARY KEY,agent TEXT NOT NULL,chat TEXT NOT NULL,
          op TEXT NOT NULL,body TEXT NOT NULL,reply TEXT,state TEXT NOT NULL,idem TEXT NOT NULL,created INTEGER NOT NULL,
          UNIQUE(agent,idem));
        """)
        if not get(c,'on_demand_v1',False):
            put(c,'capture',False)
            put(c,'pilot_until',0)
            c.execute("UPDATE items SET state='available' WHERE state='audio_pending'")
            c.execute("UPDATE items SET state='available' WHERE state='transcript_pending'")
            put(c,'on_demand_v1',True)
        c.execute("UPDATE sends SET state='unknown' WHERE state='dispatching'")
    return p.read_text().strip()

def get(c,key,default=None):
    r=c.execute('SELECT value FROM cfg WHERE key=?',(key,)).fetchone()
    return json.loads(r[0]) if r else default

def put(c,key,value):
    c.execute('INSERT OR REPLACE INTO cfg VALUES(?,?)',(key,json.dumps(value)))

def event(c,kind,item=None,chat=None):
    c.execute('INSERT INTO events(kind,item,chat,created) VALUES(?,?,?,?)',(kind,item,chat,int(time.time())))

def state(s):
    if s!=STATE['state']:
        STATE.update(state=s,changed_at=int(time.time()))
        with db() as c: event(c,'connection.'+s)

def token():
    h=request.headers.get('Authorization','')
    return h.removeprefix('Bearer ') if h.startswith('Bearer ') else ''

def admin():
    sid=admin_session_id()
    if not sid: abort(401)
    origin=admin_origin()
    if request.method not in ('GET','HEAD') and not request.headers.get('Origin'): abort(403)
    with ADMIN_SESSION_LOCK:
        row=ADMIN_SESSIONS.get(sid)
        if not row or row[0]!=origin: abort(401)
        if row[1]<=time.monotonic():
            ADMIN_SESSIONS.pop(sid,None)
            abort(401)

def agent_grant(c,ident):
    r=c.execute('SELECT scope FROM agents WHERE id=? AND enabled=1',(ident,)).fetchone()
    return json.loads(r['scope']) if r else {}


def operation_rule(grant,op):
    if op not in grant.get('ops',[]):
        return {'mode':'off','chats':[]}
    rules=grant.get('access_rules')
    if isinstance(rules,dict) and op in rules:
        return rules[op]
    chats=grant.get('chats',[])
    mode='all' if grant.get('all_chats') is True and op in ('read','audio','media') else ('selected' if chats else 'off')
    return {'mode':mode,'chats':chats if mode=='selected' else []}


def scope(c,agent,op,chat):
    if not isinstance(chat,str) or not chat or len(chat)>120 or chat!=chat.strip() or not chat.isprintable():
        return False
    grant=agent_grant(c,agent)
    rule=operation_rule(grant,op)
    return rule.get('mode')=='all' or (rule.get('mode')=='selected' and chat in rule.get('chats',[]))


def validate_connector_policy(value, supported):
    if not isinstance(value,dict) or set(value)!={'approval_required','rules'} or type(value['approval_required']) is not bool:
        abort(400)
    rules=value['rules']
    if not isinstance(rules,dict) or set(rules)!=set(supported):
        abort(400)
    clean={}
    for op in supported:
        rule=rules[op]
        if not isinstance(rule,dict) or set(rule)!={'mode','chats'} or rule['mode'] not in ('off','selected','all'):
            abort(400)
        chats=rule['chats']
        if (not isinstance(chats,list) or len(chats)>100 or (bool(chats)!=(rule['mode']=='selected'))
            or any(not isinstance(x,str) or not x or len(x)>120 or x!=x.strip() or not x.isprintable() for x in chats)):
            abort(400)
        clean[op]={'mode':rule['mode'],'chats':list(dict.fromkeys(chats))}
    return {'approval_required':value['approval_required'],'rules':clean}


def agent(c):
    h=hashlib.sha256(token().encode()).hexdigest()
    r=c.execute('SELECT id FROM agents WHERE hash=? AND enabled=1',(h,)).fetchone()
    if not r: abort(401)
    return r[0]

def js():
    v=request.get_json()
    if not isinstance(v,dict): abort(400)
    return v

@app.after_request
def harden(r):
    r.headers['Cache-Control']='no-store'
    r.headers['X-Content-Type-Options']='nosniff'
    r.headers['Referrer-Policy']='no-referrer'
    r.headers['Content-Security-Policy']="default-src 'none'; script-src 'self'; connect-src 'self'; img-src 'self' blob:; style-src 'unsafe-inline'; frame-ancestors 'none'"
    return r

@app.errorhandler(HTTPException)
def route_error(exc):
    if request.path.startswith('/v1/'):
        return {'error':exc.description},exc.code
    return exc

@app.get('/health')
def health():
    # A reviewed-write deployment must not look healthy without its verifier.
    if os.environ.get('WALTER_REQUIRE_REVIEW_KEY')=='1' and not review_key_configured():
        return {'ok':False,'reason':'approval_verifier_unconfigured'},503
    return {'ok':True}

def review_key_configured():
    return re.fullmatch(r'[a-f0-9]{64}',os.environ.get('WALTER_REVIEW_KEY','')) is not None

@app.get('/')
def homepage():
    return send_file(Path(__file__).with_name('admin.html'))

@app.get('/api')
def api_docs():
    return send_file(Path(__file__).with_name('API.md'),mimetype='text/plain',download_name='Walter-API.txt')

@app.get('/admin.js')
def ui():
    return send_file(Path(__file__).with_name('admin.js'),mimetype='application/javascript')

@app.get('/brand/walter-icon.png')
def walter_icon():
    return send_file(Path(__file__).with_name('walter-icon.png'),mimetype='image/png')


@app.get('/brand/walter-signin.png')
def walter_signin_art():
    return send_file(Path(__file__).with_name('walter-signin.png'),mimetype='image/png')

@app.get('/admin/status')
def status():
    admin()
    with db() as c:
        return {**STATE,'browser_mode':'dedicated_chrome' if HOST_BROWSER_IPC else 'docker','chat':get(c,'chat',''),'capture':False,'mode':'on_demand',
                'send':get(c,'send','off'),'reply':get(c,'reply','off'),
                'asr':get(c,'asr',ASR),'audio_hours':get(c,'audio_hours',24),
                'item_days':get(c,'item_days',14),**message_timezone(c)}

def valid_timezone(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9_+\-]+){0,3}',value) or len(value)>80:
        return False
    if value in ('localtime','posixrules') or value.startswith(('posix/','right/')):
        return False
    try:
        ZoneInfo(value)
        return True
    except (ZoneInfoNotFoundError,ValueError):
        return False

def host_timezone():
    for key in ('WA_HOST_TIMEZONE','TZ'):
        value=os.environ.get(key)
        if valid_timezone(value): return value
    try:
        value=Path('/etc/timezone').read_text(encoding='ascii').strip()
        if valid_timezone(value): return value
    except (OSError,UnicodeError):
        pass
    value=str(Path('/etc/localtime').resolve()).partition('/zoneinfo/')[2]
    return value if valid_timezone(value) else 'Etc/UTC'

def message_timezone(c):
    override=get(c,'message_timezone','')
    if not valid_timezone(override) or HOST_BROWSER_IPC:
        override=''
    system=host_timezone()
    return {'message_timezone':override,'host_timezone':system,
            'effective_timezone':override or system,'timezone_override_supported':not bool(HOST_BROWSER_IPC)}

CONNECTOR_RUNTIME = Path('/dev/shm/walter-daily/connector.json')

def connector_config(c):
    # The local worker writes only its mode and binding, never authentication secrets.
    try:
        with CONNECTOR_RUNTIME.open(encoding='utf-8') as stream:
            v=json.loads(stream.read(8192))
    except (OSError,ValueError):
        v={}
    if not isinstance(v,dict): v={}
    result={'mode':'unconfigured','chats':[],'all_chats':False,'send':'unavailable','reply':'unavailable'}
    if v.get('mode')=='unified':
        ident=v.get('agent_id')
        if ident!=get(c,'chatgpt_unified_agent'):
            return result
        grant=agent_grant(c,ident)
        if grant.get('connector_unified') is not True:
            return result
        read=operation_rule(grant,'read')
        result.update(mode='scoped',chats=read['chats'],all_chats=read['mode']=='all',agent_id=ident)
        for op in ('send','reply'):
            rule=operation_rule(grant,op)
            if rule['mode']!='off' and get(c,op,'off')!='off':
                required=(not hosted_policy_ready() or get(c,'connector_approval_chatgpt',True) or
                          get(c,op,'off')=='approve')
                result[op]='approve' if required else 'auto'
                result[op+'_chats']=rule['chats']
                result[op+'_all_chats']=rule['mode']=='all'
        return result
    if v.get('mode')=='pilot' and isinstance(v.get('chat'),str) and 0<len(v['chat'])<=120:
        result.update(mode='pilot',chats=[v['chat']])
    elif v.get('mode')=='scoped':
        ident=v.get('agent_id')
        enabled=c.execute('SELECT scope FROM agents WHERE id=? AND enabled=1',(ident,)).fetchone() if isinstance(ident,str) and re.fullmatch(r'[a-f0-9]{32}',ident) else None
        if enabled:
            policy=json.loads(enabled['scope'])
            if set(policy.get('ops',[]))=={'read','audio'}:
                read=operation_rule(policy,'read')
                result.update(mode='scoped',chats=read['chats'],all_chats=read['mode']=='all',agent_id=ident)
        if result['mode']!='scoped': result['mode']='key_unavailable'
        else:
            for op in ('send','reply'):
                writer=v.get(op+'_agent_id')
                grant=c.execute('SELECT scope FROM agents WHERE id=? AND enabled=1',(writer,)).fetchone() if isinstance(writer,str) and re.fullmatch(r'[a-f0-9]{32}',writer) else None
                if grant and get(c,op,'off')!='off':
                    policy=json.loads(grant['scope'])
                    rule=operation_rule(policy,op)
                    if policy.get('connector_write_only') is True and rule['mode']!='off':
                        result[op]='approve'
                        result[op+'_chats']=rule['chats']
                        result[op+'_all_chats']=rule['mode']=='all'
    return result

@app.route('/admin/chatgpt-access',methods=['GET','PUT'])
def chatgpt_access():
    admin()
    if request.method=='GET':
        with db() as c: return connector_config(c)
    v=js()
    chats,all_chats=v.get('chats'),v.get('all_chats')
    if (set(v)!={'chats','all_chats'} or type(all_chats) is not bool or
            not isinstance(chats,list) or len(chats)>100 or any(
             not isinstance(n,str) or not n or len(n)>120 or n!=n.strip() or not n.isprintable() for n in chats)):
        abort(400)
    with LOCK,db() as c:
        bound=connector_config(c)
        if bound['mode']!='scoped': return {'error':'The dashboard-managed connector is not active.'},409
        if 'access_rules' in agent_grant(c,bound['agent_id']):
            return {'error':'Use the connector policy panel instead.'},409
        policy={'ops':['read','audio'],'chats':[] if all_chats else list(dict.fromkeys(chats)),'all_chats':all_chats}
        c.execute('UPDATE agents SET scope=? WHERE id=? AND enabled=1',(json.dumps(policy),bound['agent_id']))
        return connector_config(c)

# This API is for the owner dashboard, not installed model tools. It writes
# existing scope rows in place so the agent's secret never changes on an edit.
def connector_bindings(c,name):
    if name=='open-webui':
        ident=get(c,'open_webui_connector_agent')
        grant=agent_grant(c,ident)
        return {op:ident for op in OPS if grant.get('managed_connector')=='open-webui' and op in grant.get('ops',[])}
    if name!='chatgpt':
        abort(404)
    try:
        with CONNECTOR_RUNTIME.open(encoding='utf-8') as f:
            state=json.loads(f.read(8192))
    except (OSError,ValueError):
        return {}
    if not isinstance(state,dict):
        return {}
    if state.get('mode')=='unified':
        ident=state.get('agent_id')
        grant=agent_grant(c,ident)
        if ident==get(c,'chatgpt_unified_agent') and grant.get('connector_unified') is True:
            supported={'read','audio'} | {op for op in ('send','reply','media') if state.get(op+'_available') is True}
            return {op:ident for op in OPS if op in supported and op in grant.get('ops',[])}
        return {}
    if state.get('mode')!='scoped':
        return {}
    result={}
    for op in ('read','audio','media','send','reply'):
        ident=state.get(op+'_agent_id') if op in ('send','reply') else state.get('agent_id')
        if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{32}',ident):
            continue
        grant=agent_grant(c,ident)
        has_write=grant.get('connector_write_only') is True
        if op in grant.get('ops',[]) and has_write==(op in ('send','reply')):
            result[op]=ident
    return result


def hosted_policy_ready():
    try:
        with CONNECTOR_RUNTIME.open(encoding='utf-8') as f:
            reported=json.loads(f.read(8192))
        return (isinstance(reported,dict) and reported.get('policy_v2') is True and
                time.time()-CONNECTOR_RUNTIME.stat().st_mtime<35)
    except (OSError,ValueError):
        return False


def connector_policy_view(c,name,bindings):
    rules={op:operation_rule(agent_grant(c,ident),op) for op,ident in bindings.items()}
    locked=name=='chatgpt' and not hosted_policy_ready()
    configured=get(c,'connector_approval_'+name,True)
    return {'connector':name,'ready':bool(bindings),'rules':rules,
            'approval_effective':configured or locked,
            'approval_required_globally':[op for op in ('send','reply') if get(c,op,'off')=='approve'],
            'remote_review_configured':name=='open-webui' and bool(PHONE_ORIGIN) if 'PHONE_ORIGIN' in globals() else False,
            'remote_review_enrolled':name=='open-webui' and bool(get(c,'phone_review_passkey')),
            'approval_required':configured,
            'approval_configurable':name=='open-webui' or hosted_policy_ready(),
            'actions_off_globally':[op for op in ('send','reply') if get(c,op,'off')=='off']}


@app.route('/admin/connectors/<name>/policy',methods=['GET','PUT'])
def connector_policy(name):
    admin()
    with LOCK,db() as c:
        bindings=connector_bindings(c,name)
        prior=connector_policy_view(c,name,bindings)
        if request.method=='GET':
            return prior
        if not bindings:
            abort(409)
        next_policy=validate_connector_policy(js(),bindings)
        if name=='chatgpt' and not next_policy['approval_required'] and prior['approval_required'] and not hosted_policy_ready():
            return {'error':'The hosted ChatGPT relay still requires approval.'},409
        if next_policy=={'rules':prior['rules'],'approval_required':prior['approval_required']}:
            return prior
        # An edit must never release work prepared under different policy.
        for ident in set(bindings.values()):
            grant=agent_grant(c,ident)
            rules=dict(grant.get('access_rules',{}))
            rules.update({op:next_policy['rules'][op] for op,key in bindings.items()
                          if key==ident and next_policy['rules'][op]!=prior['rules'][op]})
            grant.update(access_rules=rules,managed_connector=name)
            c.execute('UPDATE agents SET scope=? WHERE id=? AND enabled=1',(json.dumps(grant),ident))
            c.execute("UPDATE sends SET state='cancelled' WHERE agent=? AND state IN ('pending','queued')",(ident,))
        put(c,'connector_approval_'+name,next_policy['approval_required'])
        put(c,'connector_policy_epoch_'+name,get(c,'connector_policy_epoch_'+name,0)+1)
        return connector_policy_view(c,name,bindings)


@app.post('/admin/connectors/open-webui/key')
def issue_open_webui_connector():
    admin()
    if js()!={}:
        abort(400)
    with LOCK,db() as c:
        if connector_bindings(c,'open-webui'):
            return {'error':'Revoke the existing managed key before issuing a replacement.'},409
        ident=uuid.uuid4().hex
        key=secrets.token_urlsafe(36)
        grant={'ops':list(OPS),'chats':[],'all_chats':False,'connector_write_only':True,
               'managed_connector':'open-webui','access_rules':{op:{'mode':'off','chats':[]} for op in OPS}}
        c.execute('INSERT INTO agents VALUES(?,?,?,?,1)',(ident,'Open WebUI managed connector',hashlib.sha256(key.encode()).hexdigest(),json.dumps(grant)))
        put(c,'open_webui_connector_agent',ident)
        put(c,'connector_approval_open-webui',True)
        return {'id':ident,'token':key},201


# Optional, separate HTTPS origin on a private VPN/reverse proxy. This origin
# is never added to admin_origin(): the remote credential can only review.
PHONE_ORIGIN=os.environ.get('WA_PHONE_REVIEW_ORIGIN','').rstrip('/')
if PHONE_ORIGIN:
    parsed=urlparse(PHONE_ORIGIN)
    if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password
        or parsed.path or parsed.query or parsed.fragment or not re.fullmatch(r'[a-z0-9.-]+',parsed.hostname)
        or '.' not in parsed.hostname or re.fullmatch(r'[0-9.]+',parsed.hostname)
        or parsed.netloc==urlparse(BASE).netloc):
        raise RuntimeError('Phone review needs its own HTTPS VPN hostname')

PHONE_LOCK=threading.RLock()
PHONE_SETUP=None
PHONE_SESSIONS={}
PHONE_COOKIE='walter_phone_review'

def phone_origin():
    if not PHONE_ORIGIN or request.host!=urlparse(PHONE_ORIGIN).netloc:
        abort(404)
    if request.method!='GET' and request.headers.get('Origin')!=PHONE_ORIGIN:
        abort(403)
    return PHONE_ORIGIN

def phone_session():
    origin=phone_origin()
    raw=request.cookies.get(PHONE_COOKIE,'')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',raw):
        abort(401)
    with PHONE_LOCK:
        if PHONE_SESSIONS.get(hashlib.sha256(raw.encode()).digest(),0)<=time.monotonic():
            abort(401)
    return origin

def phone_sign_in_response():
    secret=secrets.token_urlsafe(32)
    now=time.monotonic()
    with PHONE_LOCK:
        for k,until in list(PHONE_SESSIONS.items()):
            if until<=now:
                PHONE_SESSIONS.pop(k,None)
        if len(PHONE_SESSIONS)>=16:
            PHONE_SESSIONS.pop(next(iter(PHONE_SESSIONS)))
        PHONE_SESSIONS[hashlib.sha256(secret.encode()).digest()]=now+900
    r=jsonify(ok=True)
    r.set_cookie(PHONE_COOKIE,secret,max_age=900,path='/review-api',secure=True,httponly=True,samesite='Strict')
    return r

@app.post('/admin/connectors/open-webui/phone-enrollment')
def phone_enrollment():
    global PHONE_SETUP
    admin()
    if not PHONE_ORIGIN or js()!={}:
        abort(400)
    with PHONE_LOCK,db() as c:
        if get(c,'phone_review_passkey'):
            abort(409)
        key=secrets.token_urlsafe(24)
        PHONE_SETUP=(hashlib.sha256(key.encode()).digest(),time.monotonic()+300)
    return {'code':key,'url':PHONE_ORIGIN+'/review','expires_in':300}

@app.get('/review')
@app.get('/review/<ident>')
def phone_review_page(ident=None):
    phone_origin()
    if ident is not None and not re.fullmatch(r'[0-9a-f]{32}',ident):
        abort(404)
    return send_file(Path(__file__).parent/'review.html')

@app.get('/review-ui.js')
def phone_review_script():
    phone_origin()
    return send_file(Path(__file__).parent/'review.js',mimetype='text/javascript')

@app.get('/review-api/status')
def phone_review_status():
    phone_origin()
    with db() as c:
        return {'enrolled':bool(get(c,'phone_review_passkey'))}

def enrollment_code(code):
    return (isinstance(code,str) and re.fullmatch(r'[A-Za-z0-9_-]{32}',code)
            and PHONE_SETUP and PHONE_SETUP[1]>time.monotonic()
            and secrets.compare_digest(PHONE_SETUP[0],hashlib.sha256(code.encode()).digest()))

@app.post('/review-api/passkey/<action>')
def phone_passkey(action):
    global PHONE_SETUP
    origin=phone_origin()
    rp=urlparse(origin).hostname
    body=js()
    with PHONE_LOCK,db() as c:
        key=get(c,'phone_review_passkey')
        if action in ('enroll','register'):
            if key or not enrollment_code(body.get('code')):
                abort(403)
            if action=='enroll':
                opts=generate_registration_options(rp_id=rp,rp_name='Walter review',user_id=b'walter-review-owner',
                    user_name='walter-review-owner',user_display_name='Walter review',timeout=120000,
                    authenticator_selection=AuthenticatorSelectionCriteria(
                        resident_key=ResidentKeyRequirement.REQUIRED,user_verification=UserVerificationRequirement.REQUIRED))
                return begin_ceremony('phone-register',origin,opts)
            challenge=take_ceremony('phone-register',origin,body)
            try:
                v=verify_registration_response(credential=body['credential'],expected_challenge=challenge,
                    expected_origin=origin,expected_rp_id=rp,require_user_verification=True)
            except (WebAuthnException,ValueError,TypeError,KeyError):
                abort(400)
            put(c,'phone_review_passkey',{'id':bytes_to_base64url(v.credential_id),
                'key':bytes_to_base64url(v.credential_public_key),'count':v.sign_count,'origin':origin})
            PHONE_SETUP=None
            return phone_sign_in_response()
        if not key or key['origin']!=origin:
            abort(403)
        if action=='challenge':
            opts=generate_authentication_options(rp_id=rp,timeout=120000,
                allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(key['id']))],
                user_verification=UserVerificationRequirement.REQUIRED)
            return begin_ceremony('phone-signin',origin,opts)
        if action!='signin':
            abort(404)
        challenge=take_ceremony('phone-signin',origin,body)
        if body['credential'].get('id')!=key['id']:
            abort(403)
        try:
            v=verify_authentication_response(credential=body['credential'],expected_challenge=challenge,
                expected_origin=origin,expected_rp_id=rp,credential_public_key=base64url_to_bytes(key['key']),
                credential_current_sign_count=key['count'],require_user_verification=True)
        except (WebAuthnException,ValueError,TypeError,KeyError):
            abort(401)
        key['count']=v.new_sign_count
        put(c,'phone_review_passkey',key)
        return phone_sign_in_response()

@app.delete('/admin/connectors/open-webui/phone-enrollment')
def revoke_phone_reviewer():
    global PHONE_SETUP
    admin()
    with PHONE_LOCK,db() as c:
        c.execute("DELETE FROM cfg WHERE key='phone_review_passkey'")
        PHONE_SETUP=None
        PHONE_SESSIONS.clear()
    return {'ok':True}

@app.route('/review-api/drafts/<ident>',methods=['GET','POST'])
def phone_draft(ident):
    phone_session()
    if not re.fullmatch(r'[0-9a-f]{32}',ident):
        abort(404)
    with LOCK,db() as c:
        row=c.execute('SELECT * FROM sends WHERE id=?',(ident,)).fetchone()
        if (not row or row['agent']!=get(c,'open_webui_connector_agent') or
                agent_grant(c,row['agent']).get('managed_connector')!='open-webui' or
                row['state']!='pending' or
                approval_expired(c,row) or not scope(c,row['agent'],row['op'],row['chat']) or
                get(c,row['op'],'off')=='off'):
            abort(404)
        quote=None
        if row['reply']:
            target=c.execute('SELECT kind,substr(body,1,300) AS excerpt FROM items WHERE id=? AND chat=?',(row['reply'],row['chat'])).fetchone()
            if not target:
                abort(404)
            quote=dict(target)
        if request.method=='GET':
            return {'chat':row['chat'],'text':row['body'],'op':row['op'],'quote':quote}
        if js()!={'decision':'approve'}:
            abort(400)
        c.execute("UPDATE sends SET state='queued' WHERE id=? AND state='pending'",(ident,))
        return {'state':'queued'}


# Open WebUI can request approval in its existing signed-in chat. This server
# credential is separate from the model connector's bearer key; no approval
# operation is included in the OpenAPI tools visible to the model.
@app.post('/admin/connectors/open-webui/native-approval-key')
def issue_native_review_key():
    admin()
    if js()!={}:
        abort(400)
    with LOCK,db() as c:
        bindings=connector_bindings(c,'open-webui')
        ident=bindings.get('send')
        if not ident:
            abort(409)
        key=secrets.token_urlsafe(36)
        put(c,'open_webui_native_review',{'agent':ident,'hash':hashlib.sha256(key.encode()).hexdigest()})
        return {'token':key},201


@app.delete('/admin/connectors/open-webui/native-approval-key')
def revoke_native_review_key():
    admin()
    with LOCK,db() as c:
        c.execute("DELETE FROM cfg WHERE key='open_webui_native_review'")
    return {'ok':True}


@app.route('/v1/ui-review/<ident>',methods=['GET','POST'])
def native_review_draft(ident):
    key=request.headers.get('X-Walter-UI-Approval','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{48}',key):
        abort(401)
    if not re.fullmatch(r'[0-9a-f]{32}',ident):
        abort(404)
    with LOCK,db() as c:
        a=agent(c)
        auth=get(c,'open_webui_native_review',{})
        if (auth.get('agent')!=a or a!=get(c,'open_webui_connector_agent') or
                not hmac.compare_digest(auth.get('hash',''),hashlib.sha256(key.encode()).hexdigest())):
            abort(403)
        row=c.execute("SELECT * FROM sends WHERE id=? AND agent=? AND state='pending'",(ident,a)).fetchone()
        if (not row or approval_expired(c,row) or get(c,row['op'],'off')=='off' or
                not scope(c,a,row['op'],row['chat'])):
            abort(404)
        quote=None
        if row['reply']:
            item=c.execute('SELECT kind,substr(body,1,300) AS excerpt FROM items WHERE id=? AND chat=?',(row['reply'],row['chat'])).fetchone()
            if not item:
                abort(404)
            quote=dict(item)
        digest=hashlib.sha256(json.dumps([ident,row['op'],row['chat'],row['body'],row['reply']],
                                       ensure_ascii=False,separators=(',',':')).encode('utf-8')).hexdigest()
        if request.method=='GET':
            return {'op':row['op'],'chat':row['chat'],'text':row['body'],'quote':quote,'digest':digest}
        confirmation=js()
        if set(confirmation)!={'decision','digest'} or confirmation['decision']!='approve' or not isinstance(confirmation['digest'],str) or not hmac.compare_digest(confirmation['digest'],digest):
            abort(409)
        c.execute("UPDATE sends SET state='queued' WHERE id=? AND state='pending'",(ident,))
        return {'id':ident,'state':'queued'}


ASR_ACTIVE = None
HOSTED_ASR_STATUS = 'hosted_transcription_status_v1'
HOSTED_ASR_LEASE = 255  # Longer than the hosted worker's bounded subprocess.
ACTIVE_TRANSCRIPTION_STATES = ('audio_pending','transcript_pending','hosted_download','hosted_transcribing')

def record_hosted_transcription(phase):
    """Store a dashboard-only status, never message identities or content."""
    if phase not in ('hosted_download','hosted_transcribing','ready','partial','download_failed','transcript_failed'):
        return
    now=int(time.time())
    try:
        with LOCK, db() as c:
            previous=get(c,HOSTED_ASR_STATUS,{})
            status={
                'state':phase,
                'created':now if phase=='hosted_download' else previous.get('created',now),
                'updated':now,
                'last_completed':now if phase in ('ready','partial') else previous.get('last_completed'),
            }
            put(c,HOSTED_ASR_STATUS,status)
    except (sqlite3.Error, ValueError, TypeError):
        # Reporting status must never break transcription.
        pass

@app.get('/admin/dashboard')
def dashboard():
    admin()
    now=int(time.time())
    with db() as c:
        select="""SELECT i.id,i.created,i.state,i.tries,i.next,
            (SELECT MAX(e.created) FROM events e WHERE e.item=i.id AND e.kind='item.audio') AS audio_at
            FROM items i WHERE i.kind='voice' """
        r=c.execute(select+"AND i.state!='available' ORDER BY i.created DESC,i.rowid DESC LIMIT 1").fetchone()
        running=ASR_ACTIVE
        active=c.execute(select+"AND i.state IN ('audio_pending','transcript_pending') ORDER BY (i.id=?) DESC,i.created,i.rowid LIMIT 1",
                         (running[0] if running else '',)).fetchone()
        last=c.execute("""SELECT MAX(e.created) FROM events e
                          JOIN items i ON i.id=e.item WHERE i.kind='voice' AND e.kind='item.transcript'""").fetchone()[0]
        def local_note(row):
            if row is None: return None
            note={k:row[k] for k in ('created','state','tries','audio_at')}
            note.update(source='local',retry_at=row['next'] if row['next']>now and row['state'] in ACTIVE_TRANSCRIPTION_STATES else None,
                        transcribing_since=running[1] if running and running[0]==row['id'] else None)
            return note
        hosted=get(c,HOSTED_ASR_STATUS,{})
        remote=None
        if hosted:
            phase=hosted['state']
            if phase in ACTIVE_TRANSCRIPTION_STATES and now-hosted['created']>HOSTED_ASR_LEASE:
                phase='hosted_interrupted'
            remote={'created':hosted['created'],'state':phase,'tries':0,'source':'chatgpt',
                    'audio_at':None,'retry_at':None,'transcribing_since':hosted['updated'] if phase=='hosted_transcribing' else None}
            last=max(last or 0,hosted.get('last_completed') or 0) or None
        recent=max(filter(None,(local_note(r),remote)),key=lambda n:n['created'],default=None)
        work=max(filter(None,(local_note(active),remote if remote and remote['state'] in ACTIVE_TRANSCRIPTION_STATES else None)),
                 key=lambda n:n['created'],default=None)
        return {'checked_at':now,'connection':STATE['state'],'since':STATE['changed_at'],
                'note':recent,'active_note':work,'last_transcribed':last,
                'mode':'on_demand','pilot_waiting':False,'pilot_anchor_missing':False,**message_timezone(c)}

@app.post('/admin/settings')
def settings():
    admin()
    v=js()
    if 'message_timezone' in v:
        zone=v['message_timezone']
        if zone!='' and (HOST_BROWSER_IPC or not valid_timezone(zone)):
            return {'error':'Enter a valid timezone such as America/New_York, or leave it blank to use the host timezone.'},400
    with LOCK,db() as c:
        if 'message_timezone' in v: put(c,'message_timezone',v['message_timezone'])
        chat=v.get('chat',get(c,'chat',''))
        if not isinstance(chat,str) or len(chat)>120 or chat!=chat.strip(): abort(400)
        old=get(c,'chat','')
        if old and chat!=old:
            return {'error':'The legacy default is fixed. Set exact chat names when issuing a new key.'},409
        put(c,'chat',chat)
        for op in ('send','reply'):
            old_mode=get(c,op,'off')
            mode=v.get(op,old_mode)
            if mode not in MODES: abort(400)
            put(c,op,mode)
            if old_mode=='auto' and mode=='approve':
                c.execute("UPDATE sends SET state='pending' WHERE op=? AND state='queued'",(op,))
            if mode=='off':
                c.execute("UPDATE sends SET state='cancelled' WHERE op=? AND state IN ('queued','pending')",(op,))
        if v.get('capture',False) is not False:
            return {'error':'Walter now works on demand only'},409
        put(c,'capture',False)
        for key,lo,hi,default in [('audio_hours',1,168,24),('item_days',1,90,14)]:
            x=v.get(key,get(c,key,default))
            if type(x) is not int or not lo<=x<=hi: abort(400)
            put(c,key,x)
        url=v.get('asr',get(c,'asr',ASR))
        if not isinstance(url,str) or len(url)>300: abort(400)
        p=urlparse(url)
        if url and (p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment): abort(400)
        put(c,'asr',url)
    return {'ok':True}

@app.get('/admin/agents')
def agents():
    admin()
    with db() as c:
        return [dict(x)|{'scope':json.loads(x['scope'])} for x in c.execute('SELECT id,label,scope,enabled FROM agents')]

@app.post('/admin/agents')
def issue():
    admin()
    v=js()
    label,ops=v.get('label'),v.get('ops')
    if not isinstance(label,str) or not label.strip() or len(label)>100:
        return {'error':'Enter an agent name (1 to 100 characters).'},400
    if not isinstance(ops,list) or not ops or any(x not in OPS for x in ops):
        return {'error':'Select at least one valid permission.'},400
    all_chats=v.get('all_chats',False)
    if type(all_chats) is not bool: abort(400)
    connector_write_only=v.get('connector_write_only',False)
    if (type(connector_write_only) is not bool or
            (connector_write_only and (all_chats or not set(ops)<={'send','reply'} or not v.get('chats')))):
        return {'error':'Connector writes need explicit named chats, only Send or Reply, and no All chats grant.'},400
    if all_chats and 'read' not in ops:
        return {'error':'All chats requires the Read messages permission.'},400
    key=secrets.token_urlsafe(36)
    ident=uuid.uuid4().hex
    with LOCK,db() as c:
        default=None if all_chats else get(c,'chat')
        chats=v.get('chats',[default] if default else [])
        if chats==[] and not all_chats:
            return {'error':'Enter at least one exact WhatsApp chat name. No default chat is set.'},400
        if (not isinstance(chats,list) or len(chats)>100
                or any(not isinstance(x,str) or not x or len(x)>120 or x!=x.strip()
                       or any(not k.isprintable() for k in x) for x in chats)):
            return {'error':'Use up to 100 exact chat names, each up to 120 characters.'},400
        if all_chats and not chats and any(op in ops for op in ('send','reply')):
            return {'error':'Choose specific chats to grant Send or Reply.'},400
        c.execute('INSERT INTO agents VALUES(?,?,?,?,1)',(ident,label.strip(),hashlib.sha256(key.encode()).hexdigest(),json.dumps({'ops':ops,'chats':list(dict.fromkeys(chats)),'all_chats':all_chats,**({'connector_write_only':True} if connector_write_only else {})})))
    return {'id':ident,'token':key},201

@app.delete('/admin/agents/<ident>')
def revoke(ident):
    admin()
    with LOCK,db() as c:
        c.execute('UPDATE agents SET enabled=0 WHERE id=?',(ident,))
        c.execute("UPDATE sends SET state='cancelled' WHERE agent=? AND state IN ('queued','pending')",(ident,))
    return {'ok':True}

def browser_call(cmd,*args):
    box=queue.Queue(1)
    expiry=time.monotonic()+4
    try:
        Q.put_nowait((cmd,args,box,expiry))
        ok,value=box.get(timeout=40)
    except (queue.Full,queue.Empty):
        return {'error':'Browser busy'},503
    return ({'value':value},200) if ok else ({'error':value},409)

@app.post('/admin/pair')
def pair():
    admin()
    return {'error':'Phone-number pairing is paused. Do not use an SMS code to link this bridge.'},410

@app.post('/admin/qr')
@app.post('/admin/login-image')
def login_image():
    admin()
    if HOST_BROWSER_IPC:
        return {'error':'Scan the QR displayed by the dedicated Chrome window on CLX.'},409
    return browser_call('login_image')

@app.get('/admin/sends')
def pending():
    admin()
    dashboard = request.args.get('dashboard') == '1'
    if dashboard:
        raw_offset = request.args.get('offset','0')
        if not re.fullmatch(r'[0-9]{1,6}',raw_offset):
            abort(400)
        offset = int(raw_offset)
        with db() as c:
            managed = get(c,'open_webui_connector_agent')
            rows = c.execute('''SELECT s.id,s.agent,s.chat,s.op,s.body,s.state,s.created,s.reply AS reply_item,
                i.kind AS reply_kind, substr(i.body,1,300) AS reply_excerpt, a.scope AS agent_scope
                FROM sends s JOIN agents a ON a.id=s.agent
                LEFT JOIN items i ON i.id=s.reply AND i.chat=s.chat
                ORDER BY CASE WHEN s.state='pending' AND s.created >
                    ? - CASE WHEN json_extract(a.scope,'$.connector_write_only')=1 THEN 300 ELSE 3600 END
                    THEN 0 WHEN s.state IN ('queued','dispatching') THEN 1 ELSE 2 END,
                    s.created DESC,s.rowid DESC LIMIT 26 OFFSET ?''',(int(time.time()),offset)).fetchall()
            payload=[]
            for r in rows[:25]:
                rec={k:r[k] for k in ('id','chat','op','body','state','created','reply_item','reply_kind','reply_excerpt')}
                if r['state'] in ('pending','queued') and approval_expired(c,r):
                    rec['state']='expired'
                grant=json.loads(r['agent_scope'])
                rec['source']='open-webui' if r['agent']==managed else 'chatgpt' if grant.get('connector_write_only') is True or grant.get('connector_unified') is True else 'agent'
                payload.append(rec)
            return {'rows':payload,'more':len(rows)>25}
    with db() as c:
        rows=c.execute('''SELECT s.id,s.chat,s.op,s.body,s.state,s.created,s.reply AS reply_item,
            i.kind AS reply_kind,substr(i.body,1,300) AS reply_excerpt,
            a.scope AS agent_scope FROM sends s JOIN agents a ON a.id=s.agent
            LEFT JOIN items i ON i.id=s.reply AND i.chat=s.chat
            ORDER BY s.created DESC LIMIT 25''')
        return [{k:r[k] for k in ('id','chat','op','body','state','created','reply_item','reply_kind','reply_excerpt')}|
                {'connector_draft':json.loads(r['agent_scope']).get('connector_write_only') is True}
                for r in rows]

@app.post('/admin/sends/<ident>/<decision>')
def decide(ident,decision):
    admin()
    if decision not in ('approve','cancel'): abort(404)
    with LOCK,db() as c:
        r=c.execute('SELECT * FROM sends WHERE id=?',(ident,)).fetchone()
        if not r or r['state'] not in ('pending','queued'): abort(409)
        if decision=='approve':
            if r['state']!='pending': abort(409)
            if get(c,r['op'],'off')=='off' or not scope(c,r['agent'],r['op'],r['chat']): abort(403)
            if approval_expired(c,r): abort(409)
            if r['reply'] and not c.execute('SELECT 1 FROM items WHERE id=? AND chat=?',(r['reply'],r['chat'])).fetchone(): abort(409)
        c.execute('UPDATE sends SET state=? WHERE id=?',('queued' if decision=='approve' else 'cancelled',ident))
    return {'ok':True}

@app.get('/v1/events')
def feed():
    try: cursor=max(0,int(request.args.get('after','0')))
    except ValueError: abort(400)
    with db() as c:
        a=agent(c)
        rows=c.execute('SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT 100',(cursor,)).fetchall()
        return {'next':rows[-1]['seq'] if rows else cursor,'events':[
            dict(x)|{'untrusted_content':True} for x in rows if x['chat'] is None or scope(c,a,'read',x['chat'])]}

# Stored in Walter's private data volume, never in connector exports.
GUIDE_KEY='open_webui_interpretation_guides_v1'
CHAT_ORDER='WhatsApp chat order, oldest first. Use chat_position to order notes and intervening messages. Do not sort by download, polling, or transcription completion time.'

def interpretation_context(c, actor, chat):
    if agent_grant(c,actor).get('managed_connector')!='open-webui' or not scope(c,actor,'read',chat):
        return {}
    guide=get(c,GUIDE_KEY,{}).get(chat)
    return {'owner_interpretation_guide':guide} if guide else {}

@app.route('/admin/connectors/open-webui/interpretation',methods=['GET','PUT'])
def admin_interpretation():
    admin()
    if request.method=='GET':
        with db() as c:
            return {'guides':get(c,GUIDE_KEY,{})}
    v=js()
    if not isinstance(v,dict) or set(v)!={'chat','instructions'}:
        abort(400)
    chat,instructions=v['chat'],v['instructions']
    if (not isinstance(chat,str) or not 1<=len(chat)<=120 or chat!=chat.strip() or not chat.isprintable()
            or not isinstance(instructions,str) or len(instructions)>4000
            or any(not ch.isprintable() and ch not in '\n\r\t' for ch in instructions)):
        abort(400)
    with LOCK,db() as c:
        guides=get(c,GUIDE_KEY,{})
        if instructions.strip():
            if chat not in guides and len(guides)>=24: abort(409)
            guides[chat]=instructions.strip()
        else:
            guides.pop(chat,None)
        put(c,GUIDE_KEY,guides)
    return {'guides':guides}

@app.get('/v1/items/<ident>')
def item(ident):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT * FROM items WHERE id=?',(ident,)).fetchone()
        if not r or not scope(c,a,'read',r['chat']): abort(404)
        if r['kind']=='video' and (not scope(c,a,'audio',r['chat']) or not scope(c,a,'media',r['chat'])):
            return {k:r[k] for k in ('id','chat','body','kind','created')}|{'state':'available','transcript':None,'audio_available':False,'untrusted_content':True}|interpretation_context(c,a,r['chat'])
        return {k:r[k] for k in ('id','chat','body','kind','transcript','state','created')}|{'audio_available':bool(r['audio'] and scope(c,a,'audio',r['chat'])),'untrusted_content':True}|interpretation_context(c,a,r['chat'])

@app.get('/v1/items/<ident>/audio')
def audio(ident):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT * FROM items WHERE id=?',(ident,)).fetchone()
        if not r or not r['audio'] or not scope(c,a,'audio',r['chat']): abort(404)
        if r['kind']=='video' and (not scope(c,a,'read',r['chat']) or not scope(c,a,'media',r['chat'])): abort(404)
        p=P/'audio'/Path(r['audio']).name
        if not p.is_file(): abort(404)
        return send_file(p,as_attachment=True)

def catalog_limit(default, maximum):
    try: limit=int(request.args.get('limit',default))
    except ValueError: abort(400)
    if not 1<=limit<=maximum: abort(400)
    return limit

@app.get('/admin/chat-options')
def chat_options():
    admin()
    limit=catalog_limit(5,100)
    out,code=browser_call('catalog',limit,'')
    return (out['value'] if code==200 else out),code

@app.get('/v1/chats/search')
def search_chats():
    query=request.args.get('q','').strip()
    limit=catalog_limit(10,25)
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT scope FROM agents WHERE id=?',(a,)).fetchone()
        s=operation_rule(json.loads(r['scope']),'read')
    if s['mode']=='off': abort(403)
    if not 1<=len(query)<=120 or not query.isprintable(): abort(400)
    if s['mode']!='all':
        matches=[name for name in s['chats'] if query.casefold() in name.casefold()]
        return {'chats':matches[:limit],'more':len(matches)>limit,'untrusted_content':True}
    out,code=browser_call('catalog',limit,query)
    if code!=200: return out,code
    with db() as c:
        if agent(c)!=a or operation_rule(agent_grant(c,a),'read')!=s: abort(403)
    return out['value']|{'untrusted_content':True}

@app.get('/v1/chats')
def allowed_chats():
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT scope FROM agents WHERE id=?',(a,)).fetchone()
        grant=json.loads(r['scope'])
        if 'access_rules' not in grant:
            profile=grant.get('managed_connector','')
            return {'mode':'on_demand','agent_id':a,**grant,
                    'approval_required':get(c,'connector_approval_'+profile,True),
                    'policy_epoch':get(c,'connector_policy_epoch_'+profile,0)}
        read=operation_rule(grant,'read')
        return {'mode':'on_demand','agent_id':a,'ops':grant.get('ops',[]),
                'chats':read['chats'],'all_chats':read['mode']=='all','legacy_chats':grant.get('chats',[]),
                'connector_write_only':grant.get('connector_write_only') is True,
                'connector_unified':grant.get('connector_unified') is True,
                'global_writes':{op:get(c,op,'off') for op in ('send','reply')},
                'access_rules':grant['access_rules'],
                'approval_required':get(c,'connector_approval_'+grant.get('managed_connector',''),True),
                'policy_epoch':get(c,'connector_policy_epoch_'+grant.get('managed_connector',''),0)}

def need_receipt(v):
    if v.get('allow_read_receipt') is not True:
        abort(400,description='Opening a chat may mark it as read; set allow_read_receipt to true.')

@app.post('/v1/messages')
def recent_messages():
    v=js()
    chat,limit=v.get('chat'),v.get('limit',10)
    if not isinstance(chat,str) or not chat or type(limit) is not int or not 1<=limit<=25: abort(400)
    with db() as c:
        a=agent(c)
        if not scope(c,a,'read',chat): abort(403)
    need_receipt(v)
    result,code=browser_call('recent',chat,limit)
    if code!=200: return result,code
    rows=result['value']
    if not isinstance(rows,list) or len(rows)>limit: abort(502)
    out=[]
    with LOCK,db() as c:
        if not scope(c,a,'read',chat): abort(403)
        for row in rows:
            if not isinstance(row,dict): continue
            source,kind,body=row.get('id'),row.get('kind'),row.get('text')
            if (not isinstance(source,str) or not re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII)
                    or kind not in ('text','voice','image','video') or not isinstance(body,str) or len(body)>16000): continue
            if sum(x.get('id')==source for x in rows if isinstance(x,dict))!=1: continue
            ident=uuid.uuid4().hex
            c.execute("""INSERT OR IGNORE INTO items(id,chat,source,body,kind,state,created)
                         VALUES(?,?,?,?,?,'available',?)""",(ident,chat,source,body or None,kind,int(time.time())))
            # Older versions could mistake a video-content bubble for an image.
            # Repair only the same verified row when no transcript/audio exists.
            if kind=='video':
                c.execute("UPDATE items SET kind='video' WHERE chat=? AND source=? AND kind IN ('image','text') AND state='available' AND audio IS NULL AND transcript IS NULL",(chat,source))
            item=c.execute("SELECT id,state FROM items WHERE chat=? AND source=?",(chat,source)).fetchone()
            out.append({'id':item['id'],'kind':kind,'text':body or None,'state':item['state'],'chat_position':len(out)+1,
                        'direction':row.get('direction') if row.get('direction') in ('incoming','outgoing') else 'unknown',
                        'untrusted_content':True})
        guide=interpretation_context(c,a,chat)
    return {'chat':chat,'messages':out,'read_receipt_possible':True,'order':'oldest_first',
            'ordering_rule':CHAT_ORDER,'coverage':'Verified recent history only.'}|guide

def get_media_item(ident, op):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT * FROM items WHERE id=?',(ident,)).fetchone()
        if not r or not scope(c,a,'read',r['chat']) or not scope(c,a,op,r['chat']): abort(404)
        return a,r

@app.post('/v1/items/<ident>/media')
def pull_media(ident):
    v=js()
    with db() as c:
        agent(c)
        kind=c.execute('SELECT kind FROM items WHERE id=?',(ident,)).fetchone()
    op='audio' if kind and kind[0]=='voice' else 'media'
    a,r=get_media_item(ident,op)
    if r['kind'] not in EXTENSIONS: abort(415)
    need_receipt(v)
    if not MEDIA_SLOTS.acquire(blocking=False): abort(503)
    try:
        with tempfile.TemporaryDirectory(dir=P) as folder:
            response,code=browser_call('media',r['chat'],r['source'],r['kind'],Path(folder)/'file')
            if code!=200:
                if r['kind']=='video':
                    known={'WhatsApp did not offer Download for this message','WhatsApp did not start the download',
                           'A previous download menu is still open','Verified video viewer is unavailable',
                           'Verified video viewer could not be opened','A previous media viewer is still open',
                           'Video viewer download control was ambiguous','Video viewer was ambiguous',
                           'WhatsApp did not start the video viewer download',
                           'WhatsApp did not offer Download in the verified video viewer',
                           'Downloaded file is empty or exceeds 25 MiB','Unsupported downloaded file type',
                           'Original message is not visible','Browser busy'}
                    stage=response.get('error')
                    print('Walter video retrieval:', stage if stage in known else 'download failed',flush=True)
                return response,code
            dest=response['value']
            with db() as c:
                if not scope(c,a,'read',r['chat']) or not scope(c,a,op,r['chat']): abort(404)
            if (dest.parent!=Path(folder) or dest.suffix not in EXTENSIONS[r['kind']]
                    or not 0<dest.stat().st_size<=FILE_LIMIT):
                abort(502)
            # Open before deleting its private temporary path on Linux. The WSGI
            # file wrapper closes the handle once the response finishes.
            mime={'.3gp':'video/3gpp','.m4v':'video/mp4'}.get(dest.suffix)
            if os.name=='nt':
                return send_file(io.BytesIO(dest.read_bytes()),mimetype=mime,as_attachment=True,download_name='whatsapp'+dest.suffix)
            handle=dest.open('rb')
            try:
                response=send_file(handle,mimetype=mime,as_attachment=True,download_name='whatsapp'+dest.suffix)
                response.content_length=dest.stat().st_size
                return response
            except Exception:
                handle.close()
                raise
    finally:
        MEDIA_SLOTS.release()

def extract_video_audio(video, target):
    """Decode only the first audio stream, with bounded runtime and output.
    No remote protocols, metadata, video frames, or subtitle tracks leave Walter.
    """
    try:
        subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file',
                        '-format_whitelist','mov,matroska,webm,3gp,mp4','-i',str(video),
                        '-map','0:a:0','-vn','-sn','-dn','-map_metadata','-1',
                        '-ac','1','-ar','16000','-c:a','libmp3lame','-b:a','64k',
                        '-fs',str(FILE_LIMIT+1),'-y',str(target)],
                       check=True,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if not 0 < target.stat().st_size < FILE_LIMIT:
            raise ValueError('Audio exceeds size limit')
    except (OSError,subprocess.SubprocessError,ValueError):
        target.unlink(missing_ok=True)
        return False
    return True

@app.post('/v1/items/<ident>/transcribe')
def transcribe_item(ident):
    v=js()
    a,r=get_media_item(ident,'audio')
    if r['kind'] not in ('voice','video'): abort(415)
    if r['kind']=='video':
        with db() as c:
            if not scope(c,a,'media',r['chat']): abort(404)
    if r['state']=='ready' and r['transcript'] is not None:
        with db() as c:
            return {'id':ident,'chat':r['chat'],'state':'ready','transcript':r['transcript'],'untrusted_content':True}|interpretation_context(c,a,r['chat'])
    if r['state']=='transcript_pending': return {'id':ident,'state':'transcript_pending'},202
    need_receipt(v)
    with db() as c:
        if not get(c,'asr',ASR): return {'error':'No transcription service configured'},409
    if not MEDIA_SLOTS.acquire(blocking=False): abort(503)
    try:
        with tempfile.TemporaryDirectory(dir=P) as folder:
            response,code=browser_call('media',r['chat'],r['source'],r['kind'],Path(folder)/'file')
            if code!=200: return response,code
            dst=response['value']
            if (dst.parent!=Path(folder) or dst.suffix not in EXTENSIONS[r['kind']]
                    or not 0<dst.stat().st_size<=FILE_LIMIT):
                abort(502)
            if r['kind']=='video':
                audio_path=Path(folder)/'soundtrack.mp3'
                if not extract_video_audio(dst,audio_path):
                    return {'error':'Video has no accessible audio track or conversion failed','state':'audio_extraction_failed'},422
                dst=audio_path
            with LOCK,db() as c:
                if not scope(c,a,'read',r['chat']) or not scope(c,a,'audio',r['chat']): abort(404)
                if r['kind']=='video' and not scope(c,a,'media',r['chat']): abort(404)
                latest=c.execute('SELECT state,transcript FROM items WHERE id=?',(ident,)).fetchone()
                if not latest: abort(404)
                if latest['state']=='ready' and latest['transcript'] is not None:
                    return {'id':ident,'chat':r['chat'],'state':'ready','transcript':latest['transcript'],'untrusted_content':True}|interpretation_context(c,a,r['chat'])
                if latest['state']!='transcript_pending':
                    name=uuid.uuid4().hex+dst.suffix
                    dst.replace(P/'audio'/name)
                    c.execute("""UPDATE items SET audio=?,state='transcript_pending',tries=0,next=0,
                                 created=? WHERE id=?""",(name,int(time.time()),ident))
                    if r['audio']: (P/'audio'/Path(r['audio']).name).unlink(missing_ok=True)
                    event(c,'item.audio',ident,r['chat'])
            return {'id':ident,'state':'transcript_pending'},202
    finally:
        MEDIA_SLOTS.release()

def store_voice_reply_ref(chat, source, message_id):
    # Called locally with a verified browser result; never accept a connector-supplied source.
    if (not isinstance(chat,str) or not isinstance(source,str) or
            not re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII) or
            message_id!='walter-msg:'+hashlib.sha256((chat+'\0'+source).encode()).hexdigest()):
        return
    with LOCK,db() as c:
        c.execute('INSERT OR IGNORE INTO items(id,chat,source,body,kind,state,created) VALUES(?,?,?,?,?,?,?)',
                  (uuid.uuid4().hex,chat,source,None,'voice','available',int(time.time())))
        item=c.execute('SELECT id FROM items WHERE chat=? AND source=? AND kind=?',(chat,source,'voice')).fetchone()
        if item:
            c.execute('INSERT OR REPLACE INTO walter_reply_refs VALUES(?,?,?)',(message_id,chat,item['id']))
        return bool(item)

def connector_write_key(c,agent_id):
    row=c.execute('SELECT scope FROM agents WHERE id=?',(agent_id,)).fetchone()
    grant=json.loads(row['scope']) if row else {}
    return grant.get('connector_write_only') is True or (grant.get('managed_connector')=='chatgpt' and grant.get('connector_unified') is True)

def approval_expired(c,row):
    age=300 if connector_write_key(c,row['agent']) else 3600
    return row['created']<=int(time.time())-age

@app.post('/v1/<op>')
def enqueue(op):
    return enqueue_message(op, reviewed=False)

@app.post('/v1/reviewed/<op>')
def enqueue_reviewed(op):
    return enqueue_message(op, reviewed=True)

def verify_review_proof(v, op, idem, key, now):
    if not re.fullmatch(r'[a-f0-9]{64}', key or '') or not isinstance(v,dict):
        return False
    expected={'chat','text','request_id','expires_at','proof'} | ({'item_id'} if op=='reply' else set())
    uid,exp,proof=v.get('request_id'),v.get('expires_at'),v.get('proof')
    if (set(v)!=expected or op not in ('send','reply') or not isinstance(uid,str)
        or not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',uid)
        or idem!='walter-reviewed:'+uid or type(exp) is not int or not now<exp<=now+60
        or not isinstance(proof,str) or not re.fullmatch(r'[a-f0-9]{64}',proof)
        or any(not isinstance(v.get(k),str) for k in ('chat','text')+ (('item_id',) if op=='reply' else ()))):
        return False
    try:
        payload=json.dumps(['walter-reviewed-v1',uid,op,v['chat'],v['text'],v.get('item_id',''),exp],ensure_ascii=False,separators=(',',':')).encode('utf-8')
    except UnicodeError:
        return False
    want=hmac.new(bytes.fromhex(key),payload,hashlib.sha256).hexdigest()
    return hmac.compare_digest(proof,want)

@app.post('/v1/drafts/<op>')
def enqueue_connector_draft(op):
    return enqueue_message(op, reviewed=False, draft=True)

@app.post('/v1/connector-auto/<op>')
def enqueue_automatic_connector_message(op):
    return enqueue_message(op, reviewed=False, draft=True, direct_profile='chatgpt')


@app.post('/v1/direct/<op>')
def enqueue_direct_open_webui_message(op):
    return enqueue_message(op, reviewed=False, draft=True, direct_profile='open-webui')

def enqueue_message(op, reviewed, draft=False, direct_profile=None):
    if op not in ('send','reply'): abort(404)
    v=js()
    body=v.get('text','')
    idem=request.headers.get('Idempotency-Key','')
    if draft:
        fields={'chat','text','draft_ref'} | ({'item_id'} if op=='reply' else set())
        ref=v.get('draft_ref')
        if (set(v)!=fields or idem or not isinstance(ref,str) or not re.fullmatch(
                r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',ref)):
            abort(400)
        idem='walter-draft:'+ref
    elif idem.startswith('walter-draft:'):
        abort(403)
    if not isinstance(body,str) or not body.strip() or len(body)>4000 or not re.fullmatch(r'[A-Za-z0-9._:-]{8,128}',idem): abort(400)
    if reviewed and not verify_review_proof(v,op,idem,os.environ.get('WALTER_REVIEW_KEY',''),int(time.time())): abort(403)
    if not reviewed and idem.startswith('walter-reviewed:'): abort(403)
    with LOCK,db() as c:
        a=agent(c)
        if (reviewed or draft) and not connector_write_key(c,a): abort(403)
        if direct_profile and (agent_grant(c,a).get('managed_connector')!=direct_profile or
                               get(c,'connector_approval_'+direct_profile,True) is not False): abort(403)
        chat=v.get('chat')
        if not isinstance(chat,str) or not scope(c,a,op,chat): abort(403)
        mode=get(c,op,'off')
        if mode=='off' or direct_profile=='chatgpt' and mode!='auto': abort(403)
        reply=v.get('item_id') if op=='reply' else None
        if op=='reply':
            if not isinstance(reply,str): abort(400)
            if re.fullmatch(r'walter-msg:[a-f0-9]{64}',reply):
                target=c.execute('SELECT item_id FROM walter_reply_refs WHERE ref=? AND chat=?',(reply,chat)).fetchone()
                if not target: abort(404)
                reply=target['item_id']
            if not c.execute('SELECT 1 FROM items WHERE id=? AND chat=?',(reply,chat)).fetchone(): abort(404)
        old=(c.execute('SELECT * FROM sends WHERE idem=?',(idem,)).fetchone() if reviewed
             else c.execute('SELECT * FROM sends WHERE agent=? AND idem=?',(a,idem)).fetchone())
        if old:
            if old['agent']!=a: abort(409)
            if (old['op'],old['chat'],old['body'],old['reply'])!=(op,chat,body,reply): abort(409)
            profile=agent_grant(c,a).get('managed_connector')
            return {'id':old['id'],'state':old['state'],**(
                {'review_url':PHONE_ORIGIN+'/review/'+old['id']} if PHONE_ORIGIN and draft and
                profile=='open-webui' and old['state']=='pending' and not approval_expired(c,old) else {})}
        if c.execute("SELECT count(*) FROM sends WHERE agent=? AND created>?",(a,int(time.time())-3600)).fetchone()[0]>=12: abort(429)
        ident=uuid.uuid4().hex
        grant=agent_grant(c,a)
        managed=grant.get('managed_connector')
        # A draft-only request never sends, even when direct sending is enabled.
        st='queued' if reviewed or direct_profile or (not draft and mode=='auto' and not connector_write_key(c,a)) else 'pending'
        c.execute('INSERT INTO sends VALUES(?,?,?,?,?,?,?,?,?)',(ident,a,chat,op,body,reply,st,idem,int(time.time())))
        return {'id':ident,'state':st,**(
            {'review_url':PHONE_ORIGIN+'/review/'+ident} if PHONE_ORIGIN and draft and
            managed=='open-webui' and st=='pending' else {})},202

@app.get('/v1/drafts/by-ref/<draft_ref>')
def connector_draft_ref_status(draft_ref):
    if not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',draft_ref):
        abort(404)
    with db() as c:
        a=agent(c)
        if not connector_write_key(c,a):
            abort(403)
        row=c.execute('SELECT id FROM sends WHERE idem=? AND agent=?',('walter-draft:'+draft_ref,a)).fetchone()
        if not row:
            abort(404)
        return {'id':row['id']}


@app.get('/v1/reviewed/status/<request_id>')
def reviewed_status(request_id):
    # Reconcile by approval ID without touching the outbox or opening WhatsApp.
    if not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',request_id):
        abort(404)
    with db() as c:
        a=agent(c)
        if not connector_write_key(c,a): abort(403)
        r=c.execute('SELECT id FROM sends WHERE idem=? AND agent=?',
                    ('walter-reviewed:'+request_id,a)).fetchone()
        if not r: abort(404)
        return {'id':r['id']}

@app.get('/v1/sends/<ident>')
def send_status(ident):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT id,state,created,agent FROM sends WHERE id=? AND agent=?',(ident,a)).fetchone()
        if not r: abort(404)
        return {'id':r['id'],'state':'cancelled' if r['state'] in ('queued','pending') and approval_expired(c,r) else r['state'],'created':r['created']}

def dispatch(b):
    with LOCK:
        with db() as c:
            r=c.execute("SELECT * FROM sends WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if not r: return
            mode=get(c,r['op'],'off')
            if (mode=='off' or not scope(c,r['agent'],r['op'],r['chat'])
                    or approval_expired(c,r)):
                c.execute("UPDATE sends SET state='cancelled' WHERE id=?",(r['id'],)); return
            src=None
            if r['reply']:
                x=c.execute('SELECT source FROM items WHERE id=? AND chat=?',(r['reply'],r['chat'])).fetchone()
                if not x:
                    c.execute("UPDATE sends SET state='cancelled' WHERE id=?",(r['id'],)); return
                src=x[0]
            c.execute("UPDATE sends SET state='dispatching' WHERE id=?",(r['id'],))
        try:
            if isinstance(b,Browser): b.prepare_action()
            b.send(r['chat'],r['body'],src)
            st='sent'
        except Exception as exc:
            st='unknown'
            # Fixed codes only; never log the chat, content, quote ID, or exception.
            stage=exc.stage if isinstance(exc,SendUIError) and exc.stage in SEND_STAGES else 'dispatch'
            print(f'Walter write {r["id"]} ended unconfirmed: {stage}',flush=True)
            # Never automatically resend an uncertain delivery.
        finally:
            if isinstance(b,Browser):
                try: b.park()
                except Exception: b.close()
        with db() as c:
            c.execute('UPDATE sends SET state=? WHERE id=?',(st,r['id']))

def browser_main():
    b=HostBrowser(HOST_BROWSER_IPC) if HOST_BROWSER_IPC else Browser(P,container_channel=CONTAINER_CHANNEL)
    first=time.monotonic()
    mailbox=None
    prune_after=0
    if not HOST_BROWSER_IPC and os.environ.get('WA_WINDOWLESS_PILOT')=='1':
        mailbox=Path('/dev/shm/walter-pilot-ipc')
        mailbox.mkdir(mode=0o700,exist_ok=True)
        if mailbox.is_symlink() or not mailbox.is_dir() or mailbox.stat().st_uid!=os.getuid() or mailbox.stat().st_mode & 0o077:
            raise RuntimeError('Unsafe local pilot mailbox')
    while True:
        try:
            if isinstance(b,Browser):
                with db() as c: zone=message_timezone(c)['effective_timezone']
                if b.timezone_id!=zone:
                    b.close()
                    b.timezone_id=zone
            if isinstance(b,Browser) and (b.page is None or b.page.is_closed()):
                b.close()
                b.start()
                first=time.monotonic()
            if isinstance(b,Browser) and b.container_channel:
                b.limit_windowless_tabs()
            s=b.status()
            if s=='loading' and time.monotonic()-first>120:
                state('ui_unavailable')
            else: state(s)
            if mailbox is not None:
                if time.monotonic() >= prune_after:
                    prune(mailbox)
                    prune_after=time.monotonic()+30
                serve_one(mailbox,b,allowed_ops=WINDOWLESS_PILOT_OPS)
            try:
                cmd,args,answer,expiry=Q.get(timeout=2)
                try:
                    if time.monotonic()>expiry: raise ValueError()
                    if cmd=='login_image':
                        result=base64.b64encode(b.login_image()).decode()
                    elif cmd in ('catalog','recent','media') and s in ('linked','idle','loading'):
                        try:
                            if isinstance(b,Browser): b.prepare_action()
                            result=getattr(b,cmd)(*args)
                        finally:
                            if isinstance(b,Browser):
                                try: b.park()
                                except Exception: b.close()
                    else:
                        raise UIError('WhatsApp is not linked or available.')
                    answer.put((True,result))
                except UIError as exc:
                    answer.put((False,str(exc)))
                except Exception:
                    answer.put((False,'WhatsApp Web could not complete the requested action.'))
            except queue.Empty:
                if s in ('linked','idle'):
                    try:
                        dispatch(b)
                    except Exception:
                        # Fail closed on selector drift without logging page content.
                        STATE['capture_check']='needs_review'
                    else:
                        STATE.pop('capture_check',None)
        except Exception:
            state('offline')
            try: b.close()
            except Exception: pass
            time.sleep(8)

def no_speech_in_video(kind,error):
    from gradio_client.exceptions import AppError
    return (kind=='video' and isinstance(error,AppError) and
            str(error).strip().lower().rstrip('.')=='no speech was detected in this recording')

def transcripts():
    global ASR_ACTIVE
    from gradio_client import Client, handle_file
    while True:
        try:
            with db() as c:
                url=get(c,'asr',ASR)
                r=c.execute("SELECT * FROM items WHERE state='transcript_pending' AND next<=? ORDER BY created LIMIT 1",(int(time.time()),)).fetchone()
            if url and r:
                ASR_ACTIVE=(r['id'],int(time.time()))
                try:
                    src=P/'audio'/Path(r['audio']).name
                    verify=True
                    ca=P/'asr-ca.pem'
                    if urlparse(url).hostname==os.environ.get('ASR_CA_HOST') and ca.is_file():
                        verify=ssl.create_default_context()
                        verify.load_verify_locations(cafile=str(ca))
                    client=Client(url,verbose=False,ssl_verify=verify,
                                  httpx_kwargs={'timeout':30.0},analytics_enabled=False)
                    job=client.submit(handle_file(str(src)),api_name=ASR_API)
                    try: t=job.result(timeout=120)
                    except TimeoutError:
                        job.cancel()
                        raise
                    if not isinstance(t,str): raise RuntimeError('Unexpected result')
                    with db() as c:
                        c.execute("UPDATE items SET transcript=?,state='ready' WHERE id=?",(t,r['id']))
                        event(c,'item.transcript',r['id'],r['chat'])
                except Exception as error:
                    with db() as c:
                        if no_speech_in_video(r['kind'],error):
                            c.execute("UPDATE items SET transcript='',state='ready' WHERE id=?",(r['id'],))
                            event(c,'item.transcript',r['id'],r['chat'])
                        else:
                            c.execute("UPDATE items SET state='transcript_failed',tries=tries+1,next=0 WHERE id=?",(r['id'],))
                            event(c,'item.transcript_failed',r['id'],r['chat'])
                finally:
                    ASR_ACTIVE=None
        except Exception:
            pass
        time.sleep(4)

def cleanup():
    while True:
        time.sleep(60)
        try:
            now=int(time.time())
            with db() as c:
                cutoff=now-get(c,'audio_hours',24)*3600
                age=now-get(c,'item_days',14)*86400
                for r in c.execute('SELECT id,audio,state FROM items WHERE audio IS NOT NULL AND (created<? OR created<?)',(cutoff,age)).fetchall():
                    (P/'audio'/Path(r['audio']).name).unlink(missing_ok=True)
                    c.execute("UPDATE items SET audio=NULL,state=? WHERE id=?",('audio_expired' if r['state']=='transcript_pending' else r['state'],r['id']))
                c.execute('DELETE FROM items WHERE created<?',(age,))
                c.execute('DELETE FROM events WHERE created<?',(age,))
                c.execute("UPDATE sends SET state='cancelled' WHERE created<? AND state IN ('queued','pending')",(now-3600,))
                for row in c.execute("SELECT id,agent,created FROM sends WHERE created<=? AND state IN ('pending','queued')",(now-300,)).fetchall():
                    if approval_expired(c,row):
                        c.execute("UPDATE sends SET state='cancelled' WHERE id=?",(row['id'],))
                c.execute('DELETE FROM walter_reply_refs WHERE item_id NOT IN (SELECT id FROM items)')
                c.execute("UPDATE sends SET body='' WHERE created<?",(age,))
        except Exception: pass

if __name__=='__main__':
    ADMIN=init()
    for f in [browser_main,transcripts,cleanup]:
        threading.Thread(target=f,daemon=True).start()
    serve(app,host='0.0.0.0',port=8790,threads=8)
