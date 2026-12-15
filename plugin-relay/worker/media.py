
"""Fetch a single verified recent WhatsApp attachment using the managed local key."""
import base64, hashlib, hmac, json, re
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from writes import request as local_json, NoRedirect

LIMIT=8*1024*1024
ID=re.compile(r'[0-9a-f]{32}')
UP={'image':{'image/jpeg','image/png','image/webp'},'video':{'video/mp4','video/webm','video/quicktime'}}
URL='http://127.0.0.1:8790'

def policy(scope,key):
    r=scope.get('access_rules',{}).get('read',{})
    m=scope.get('access_rules',{}).get('media',{})
    if scope.get('connector_unified') is not True or not set((r.get('mode'),m.get('mode'))) <= {'selected','all'}:
        return {'mode':'off','hashes':[]}
    if r['mode']==m['mode']=='all':return {'mode':'all','hashes':[]}
    rs=set(r.get('chats',[]));ms=set(m.get('chats',[]))
    chatset=(ms if r['mode']=='all' else rs if m['mode']=='all' else rs & ms)
    hashes=[hmac.new(key,json.dumps(['walter-media-scope-v1',n],ensure_ascii=False,separators=(',',':')).encode(),hashlib.sha256).hexdigest() for n in chatset]
    return {'mode':'selected' if hashes else 'off','hashes':sorted(hashes)}

def grant_allows(grants,op,chat):
    rule=grants.get('access_rules',{}).get(op,{})
    return rule.get('mode')=='all' or (rule.get('mode')=='selected' and chat in rule.get('chats',[]))

def allowed(key,chat):
    s=local_json('/v1/chats',key)
    return s.get('connector_unified') is True and grant_allows(s,'read',chat) and grant_allows(s,'media',chat)

def retrieve(key,job,opener=None):
    ident=job.get('job_id',''); claim=job.get('claim','')
    ref=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
    if not ref.fullmatch(ident) or not ref.fullmatch(claim) or job.get('kind') not in UP:
        raise ValueError('invalid media claim')
    chat=job.get('chat')
    if not isinstance(chat,str) or not 1<=len(chat)<=120 or chat.strip()!=chat or not chat.isprintable():
        raise ValueError('invalid media target')
    out={'job_id':ident,'claim':claim}
    def fail(error,opened):return out|{'error':error,'opened':opened}
    try:
        if not allowed(key,chat):return fail('not_allowed',False)
    except Exception:return fail('not_allowed',False)
    try:
        snap=local_json('/v1/messages',key,{'chat':chat,'limit':25,'allow_read_receipt':True})
        matches=[r for r in snap['messages'] if r.get('kind')==job['kind'] and r.get('direction')=='incoming' and ID.fullmatch(r.get('id','')) and type(r.get('chat_position')) is int]
        if snap.get('chat')!=chat or not matches:return fail('not_found',True)
        chosen=max(matches,key=lambda r:r['chat_position'])['id']
        target=URL+'/v1/items/'+chosen+'/media'
        req=Request(target,data=b'{"allow_read_receipt":true}',method='POST',headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        op=opener or build_opener(ProxyHandler({}),NoRedirect())
        with op.open(req,timeout=45) as response:
            mime=response.headers.get_content_type()
            if mime not in UP[job['kind']]:return fail('unsupported',True)
            n=response.headers.get('Content-Length')
            if n and int(n)>LIMIT:return fail('too_large',True)
            data=response.read(LIMIT+1)
        if len(data)>LIMIT:return fail('too_large',True)
        if not data:return fail('download_failed',True)
        if not allowed(key,chat):return fail('not_allowed',True)
        return out|{'mime':mime,'data':base64.b64encode(data).decode('ascii')}
    except HTTPError as ex:
        return fail('not_allowed' if ex.code in (401,403) else 'download_failed',True)
    except Exception:return fail('download_failed',True)
