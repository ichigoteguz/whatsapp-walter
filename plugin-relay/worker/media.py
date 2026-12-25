
"""Fetch a single verified recent WhatsApp attachment using the managed local key."""
import base64, hashlib, hmac, json, re, time, tempfile, subprocess, math
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from writes import grant_allows, request as shared_json, NoRedirect

LIMIT=25*1024*1024
ID=re.compile(r'[0-9a-f]{32}')
UP={'image':{'image/jpeg','image/png','image/webp'},'video':{'video/mp4','video/webm','video/quicktime','video/3gpp','video/x-m4v'}}
URL='http://127.0.0.1:8790'

def local_json(path,key,body=None):
    """A history read may trigger browser startup/scrolling: do not reuse the write deadline."""
    if path!='/v1/messages':return shared_json(path,key,body)
    req=Request(URL+path,data=json.dumps(body,ensure_ascii=False).encode('utf-8'),method='POST',
                headers={'Authorization':'Bearer '+key,'Content-Type':'application/json; charset=utf-8'})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=60) as res:
        return json.loads(res.read(512*1024))

def policy(scope,key,audio=False):
    rules=scope.get('access_rules',{})
    granted=[rules.get(op,{}) for op in (('read','media','audio') if audio else ('read','media'))]
    if scope.get('connector_unified') is not True or any(r.get('mode') not in ('selected','all') for r in granted):
        return {'mode':'off','hashes':[]}
    sets=[set(r.get('chats',[])) for r in granted if r['mode']=='selected']
    if not sets:return {'mode':'all','hashes':[]}
    chatset=set.intersection(*sets)
    hashes=[hmac.new(key,json.dumps(['walter-media-scope-v1',n],ensure_ascii=False,separators=(',',':')).encode(),hashlib.sha256).hexdigest() for n in chatset]
    return {'mode':'selected' if hashes else 'off','hashes':sorted(hashes)}

def allowed(key,chat,audio=False):
    s=local_json('/v1/chats',key)
    return s.get('connector_unified') is True and all(grant_allows(s,op,chat) for op in (('read','media','audio') if audio else ('read','media')))

def video_preview(data,mime):
    """Return a sampled contact sheet, never replacing the original video."""
    suffix={'video/mp4':'.mp4','video/webm':'.webm','video/quicktime':'.mov','video/3gpp':'.3gp','video/x-m4v':'.m4v'}[mime]
    try:
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/('video'+suffix); dst=Path(folder)/'preview.jpg'
            src.write_bytes(data)
            probe=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm','-show_entries','format=duration','-of','default=noprint_wrappers=1:nokey=1',str(src)],capture_output=True,timeout=12,check=True)
            duration=float(probe.stdout)
            if not math.isfinite(duration) or duration<=0:return None
            fps=min(9/duration,30)
            vf=f'fps={fps:.9f},scale=384:216:force_original_aspect_ratio=decrease,pad=384:216:(ow-iw)/2:(oh-ih)/2:black,tile=3x3'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm','-i',str(src),'-an','-vf',vf,'-frames:v','1','-q:v','4','-y',str(dst)],capture_output=True,timeout=40,check=True)
            jpg=dst.read_bytes()
            if 0<len(jpg)<=768*1024 and jpg[:3]==b'\xff\xd8\xff':
                return base64.b64encode(jpg).decode('ascii')
    except (OSError,ValueError,subprocess.SubprocessError):pass
    return None

def retrieve(key,job,opener=None):
    ident=job.get('job_id',''); claim=job.get('claim','')
    ref=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
    if not ref.fullmatch(ident) or not ref.fullmatch(claim) or job.get('kind') not in (*UP,'video_audio'):
        raise ValueError('invalid media claim')
    chat=job.get('chat')
    if not isinstance(chat,str) or not 1<=len(chat)<=120 or chat.strip()!=chat or not chat.isprintable():
        raise ValueError('invalid media target')
    audio=job['kind']=='video_audio'
    kind='video' if audio else job['kind']
    out={'job_id':ident,'claim':claim}
    chosen=None
    def fail(error,opened):return out|{'error':error,'opened':opened}|({'item_id':chosen} if not audio and kind=='video' and chosen else {})
    try:
        if not allowed(key,chat,audio=audio):return fail('not_allowed',False)
    except Exception:return fail('not_allowed',False)
    try:
        ref=job.get('item_id')
        if ref is not None:
            if not audio or not isinstance(ref,str) or not ID.fullmatch(ref):return fail('not_found',False)
            item=local_json('/v1/items/'+ref,key)
            if item.get('id')!=ref or item.get('chat')!=chat or item.get('kind')!='video':return fail('not_found',False)
            chosen=ref
        else:
            snap=local_json('/v1/messages',key,{'chat':chat,'limit':25,'allow_read_receipt':True})
            matches=[r for r in snap['messages'] if r.get('kind')==kind and r.get('direction')=='incoming' and ID.fullmatch(r.get('id','')) and type(r.get('chat_position')) is int]
            if snap.get('chat')!=chat or not matches:return fail('not_found',True)
            chosen=max(matches,key=lambda r:r['chat_position'])['id']
        op=opener or build_opener(ProxyHandler({}),NoRedirect())
        if audio:
            target=URL+'/v1/items/'+chosen+'/transcribe'
            req=Request(target,data=b'{"allow_read_receipt":true}',method='POST',headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
            try:
                with op.open(req,timeout=100) as res:
                    item=json.loads(res.read(500000))
            except HTTPError as ex:
                return fail('no_audio' if ex.code==422 else 'not_allowed' if ex.code in (401,403,404) else 'transcription_failed',True)
            until=time.monotonic()+160
            while True:
                if not allowed(key,chat,audio=True):return fail('not_allowed',True)
                if item.get('state')=='ready' and isinstance(item.get('transcript'),str):
                    if len(item['transcript'])>100000:return fail('transcription_failed',True)
                    return out|{'transcript':item['transcript']}
                if item.get('state') not in ('transcript_pending','pending','queued','processing'):return fail('transcription_failed',True)
                if time.monotonic()>=until:return fail('transcription_timeout',True)
                time.sleep(2)
                item=local_json('/v1/items/'+chosen,key)
        target=URL+'/v1/items/'+chosen+'/media'
        req=Request(target,data=b'{"allow_read_receipt":true}',method='POST',headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        op=opener or build_opener(ProxyHandler({}),NoRedirect())
        with op.open(req,timeout=100) as response:
            mime=response.headers.get_content_type()
            if mime not in UP[kind]:return fail('unsupported',True)
            n=response.headers.get('Content-Length')
            if n and int(n)>LIMIT:return fail('too_large',True)
            data=response.read(LIMIT+1)
        if len(data)>LIMIT:return fail('too_large',True)
        if not data:return fail('download_failed',True)
        if not allowed(key,chat,audio=audio):return fail('not_allowed',True)
        payload=out|{'mime':mime,'data':base64.b64encode(data).decode('ascii')}
        if kind=='video':payload['item_id']=chosen
        preview=video_preview(data,mime) if kind=='video' else None
        if preview:payload['preview']=preview
        if not allowed(key,chat,audio=audio):return fail('not_allowed',True)
        return payload
    except HTTPError as ex:
        return fail('not_allowed' if ex.code in (401,403) else 'download_failed',True)
    except Exception:return fail('download_failed',True)
