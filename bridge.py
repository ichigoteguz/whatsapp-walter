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
from browser import Browser, UIError, EXTENSIONS, FILE_LIMIT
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
WINDOWLESS_PILOT_OPS = frozenset({'status','catalog','latest_incoming_voice','voice_pair','latest_voice_target','latest_voice_batch','latest_text_messages','sidebar_diagnostic','sidebar_layout','dismiss_sidebar_intro','sidebar_intro_state'})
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

def scope(c,agent,op,chat):
    r=c.execute('SELECT * FROM agents WHERE id=? AND enabled=1',(agent,)).fetchone()
    s=json.loads(r['scope']) if r else {}
    return op in s.get('ops',[]) and (
        chat in s.get('chats',[]) or
        (s.get('all_chats') is True and op in ('read','audio','media')))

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
    if v.get('mode')=='pilot' and isinstance(v.get('chat'),str) and 0<len(v['chat'])<=120:
        result.update(mode='pilot',chats=[v['chat']])
    elif v.get('mode')=='scoped':
        ident=v.get('agent_id')
        enabled=c.execute('SELECT scope FROM agents WHERE id=? AND enabled=1',(ident,)).fetchone() if isinstance(ident,str) and re.fullmatch(r'[a-f0-9]{32}',ident) else None
        if enabled:
            policy=json.loads(enabled['scope'])
            if set(policy.get('ops',[]))=={'read','audio'}:
                result.update(mode='scoped',chats=policy.get('chats',[]),all_chats=policy.get('all_chats') is True,agent_id=ident)
        if result['mode']!='scoped': result['mode']='key_unavailable'
        else:
            for op in ('send','reply'):
                writer=v.get(op+'_agent_id')
                grant=c.execute('SELECT scope FROM agents WHERE id=? AND enabled=1',(writer,)).fetchone() if isinstance(writer,str) and re.fullmatch(r'[a-f0-9]{32}',writer) else None
                if grant and get(c,op,'off')!='off':
                    policy=json.loads(grant['scope'])
                    if policy.get('connector_write_only') is True and op in policy.get('ops',[]) and not policy.get('all_chats'):
                        result[op]='approve'
                        result[op+'_chats']=policy.get('chats',[])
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
        policy={'ops':['read','audio'],'chats':[] if all_chats else list(dict.fromkeys(chats)),'all_chats':all_chats}
        c.execute('UPDATE agents SET scope=? WHERE id=? AND enabled=1',(json.dumps(policy),bound['agent_id']))
        return connector_config(c)

ASR_ACTIVE = None

@app.get('/admin/dashboard')
def dashboard():
    admin()
    now=int(time.time())
    with db() as c:
        r=c.execute("""SELECT i.id,i.created,i.state,i.tries,i.next,
            (SELECT MAX(e.created) FROM events e WHERE e.item=i.id AND e.kind='item.audio') AS audio_at
            FROM items i WHERE i.kind='voice' AND i.state!='available' ORDER BY i.created DESC,i.rowid DESC LIMIT 1""").fetchone()
        last=c.execute("""SELECT MAX(e.created) FROM events e
                          JOIN items i ON i.id=e.item WHERE i.kind='voice' AND e.kind='item.transcript'""").fetchone()[0]
        running=ASR_ACTIVE
        note=None
        if r:
            now_running=running[1] if running and running[0]==r['id'] else None
            note={k:r[k] for k in ('created','state','tries','audio_at')}
            note['retry_at']=r['next'] if r['next']>now and r['state'] in ('audio_pending','transcript_pending') else None
            note['transcribing_since']=now_running
        return {'checked_at':now,'connection':STATE['state'],'since':STATE['changed_at'],
                'note':note,'last_transcribed':last,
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
                rec['source']='chatgpt' if json.loads(r['agent_scope']).get('connector_write_only') is True else 'agent'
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

@app.get('/v1/items/<ident>')
def item(ident):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT * FROM items WHERE id=?',(ident,)).fetchone()
        if not r or not scope(c,a,'read',r['chat']): abort(404)
        return {k:r[k] for k in ('id','chat','body','kind','transcript','state','created')}|{'audio_available':bool(r['audio'] and scope(c,a,'audio',r['chat'])),'untrusted_content':True}

@app.get('/v1/items/<ident>/audio')
def audio(ident):
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT * FROM items WHERE id=?',(ident,)).fetchone()
        if not r or not r['audio'] or not scope(c,a,'audio',r['chat']): abort(404)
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
        s=json.loads(r['scope'])
    if 'read' not in s.get('ops',[]): abort(403)
    if not 1<=len(query)<=120 or not query.isprintable(): abort(400)
    if s.get('all_chats') is not True:
        matches=[name for name in s['chats'] if query.casefold() in name.casefold()]
        return {'chats':matches[:limit],'more':len(matches)>limit,'untrusted_content':True}
    out,code=browser_call('catalog',limit,query)
    if code!=200: return out,code
    with db() as c:
        if agent(c)!=a: abort(403)
    return out['value']|{'untrusted_content':True}

@app.get('/v1/chats')
def allowed_chats():
    with db() as c:
        a=agent(c)
        r=c.execute('SELECT scope FROM agents WHERE id=?',(a,)).fetchone()
        return {'mode':'on_demand','agent_id':a,**json.loads(r['scope'])}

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
            item=c.execute("SELECT id,state FROM items WHERE chat=? AND source=?",(chat,source)).fetchone()
            out.append({'id':item['id'],'kind':kind,'text':body or None,'state':item['state'],
                        'direction':row.get('direction') if row.get('direction') in ('incoming','outgoing') else 'unknown',
                        'untrusted_content':True})
    return {'chat':chat,'messages':out,'read_receipt_possible':True,
            'coverage':'Visible recent messages only; oldest first.'}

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
            if code!=200: return response,code
            dest=response['value']
            with db() as c:
                if not scope(c,a,'read',r['chat']) or not scope(c,a,op,r['chat']): abort(404)
            if (dest.parent!=Path(folder) or dest.suffix not in EXTENSIONS[r['kind']]
                    or not 0<dest.stat().st_size<=FILE_LIMIT):
                abort(502)
            # Open before deleting its private temporary path on Linux. The WSGI
            # file wrapper closes the handle once the response finishes.
            if os.name=='nt':
                return send_file(io.BytesIO(dest.read_bytes()),as_attachment=True,download_name='whatsapp'+dest.suffix)
            handle=dest.open('rb')
            try:
                response=send_file(handle,as_attachment=True,download_name='whatsapp'+dest.suffix)
                response.content_length=dest.stat().st_size
                return response
            except Exception:
                handle.close()
                raise
    finally:
        MEDIA_SLOTS.release()

@app.post('/v1/items/<ident>/transcribe')
def transcribe_item(ident):
    v=js()
    a,r=get_media_item(ident,'audio')
    if r['kind']!='voice': abort(415)
    if r['state']=='ready' and r['transcript'] is not None:
        return {'id':ident,'state':'ready','transcript':r['transcript'],'untrusted_content':True}
    if r['state']=='transcript_pending': return {'id':ident,'state':'transcript_pending'},202
    need_receipt(v)
    with db() as c:
        if not get(c,'asr',ASR): return {'error':'No transcription service configured'},409
    if not MEDIA_SLOTS.acquire(blocking=False): abort(503)
    try:
        with tempfile.TemporaryDirectory(dir=P) as folder:
            response,code=browser_call('media',r['chat'],r['source'],'voice',Path(folder)/'file')
            if code!=200: return response,code
            dst=response['value']
            if (dst.parent!=Path(folder) or dst.suffix not in EXTENSIONS['voice']
                    or not 0<dst.stat().st_size<=FILE_LIMIT):
                abort(502)
            with LOCK,db() as c:
                if not scope(c,a,'read',r['chat']) or not scope(c,a,'audio',r['chat']): abort(404)
                latest=c.execute('SELECT state,transcript FROM items WHERE id=?',(ident,)).fetchone()
                if not latest: abort(404)
                if latest['state']=='ready' and latest['transcript'] is not None:
                    return {'id':ident,'state':'ready','transcript':latest['transcript'],'untrusted_content':True}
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
    return bool(row and json.loads(row['scope']).get('connector_write_only') is True)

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

def enqueue_message(op, reviewed, draft=False):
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
        chat=v.get('chat')
        if not isinstance(chat,str) or not scope(c,a,op,chat): abort(403)
        mode=get(c,op,'off')
        if mode=='off': abort(403)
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
            return {'id':old['id'],'state':old['state']}
        if c.execute("SELECT count(*) FROM sends WHERE agent=? AND created>?",(a,int(time.time())-3600)).fetchone()[0]>=12: abort(429)
        ident=uuid.uuid4().hex
        st='queued' if reviewed or (not draft and mode=='auto' and not connector_write_key(c,a)) else 'pending'
        c.execute('INSERT INTO sends VALUES(?,?,?,?,?,?,?,?,?)',(ident,a,chat,op,body,reply,st,idem,int(time.time())))
        return {'id':ident,'state':st},202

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
        except Exception:
            st='unknown'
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
                except Exception:
                    with db() as c:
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
