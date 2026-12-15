"""Submit a dashboard draft or forward an immutable, signed browser approval."""
import json
import re
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from urllib.request import HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def exact_chat(chat):
    return isinstance(chat,str) and 0<len(chat)<=120 and chat==chat.strip() and chat.isprintable()

UUID=re.compile(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}')

BASE='http://127.0.0.1:8790'
ID=re.compile(r'[a-f0-9]{32}')
REF=re.compile(r'(?:[a-f0-9]{32}|walter-msg:[a-f0-9]{64})')

def request(path,key,body=None,idem=None):
    headers={'Authorization':'Bearer '+key}
    if body is not None:
        headers['Content-Type']='application/json; charset=utf-8'
    if idem is not None:
        headers['Idempotency-Key']=idem
    data=json.dumps(body,ensure_ascii=False).encode('utf-8') if body is not None else None
    req=Request(BASE+path,data=data,headers=headers)
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=5) as res:
        return json.loads(res.read(131072))

def grant_allows(grants,op,chat):
    if not exact_chat(chat) or not isinstance(grants,dict) or op not in grants.get('ops',[]):
        return False
    rules=grants.get('access_rules')
    if isinstance(rules,dict) and op in rules:
        rule=rules[op]
        return isinstance(rule,dict) and (rule.get('mode')=='all' or
                rule.get('mode')=='selected' and chat in rule.get('chats',[]))
    return (chat in grants.get('legacy_chats',grants.get('chats',[])) or
            grants.get('all_chats') is True and op in ('read','audio','media'))


def reconcile_reviewed(res,key,call,automatic=False):
    # The POST may already have queued and sent the message. Recovery is GET-only.
    try:
        local=call(('/v1/drafts/by-ref/' if automatic else '/v1/reviewed/status/')+res['request_id'],key).get('id')
        if isinstance(local,str) and ID.fullmatch(local):
            # The relay can now use its ordinary status poll to get the final state.
            return res|{'state':'dispatching','bridge_id':local}
    except Exception:
        pass
    return res|{'state':'unknown'}

def process(job,keys,call=request):
    op=job.get('op')
    ident=job.get('request_id')
    claim=job.get('claim')
    if op not in ('send','reply') or any(not isinstance(x,str) or not UUID.fullmatch(x) for x in (ident,claim)):
        raise ValueError('invalid write claim')
    res={'request_id':ident,'claim':claim}
    key=keys.get(op)
    if job.get('kind')=='status':
        local=job.get('bridge_id')
        if not key or not isinstance(local,str) or not ID.fullmatch(local): return res|{'state':'denied'}
        try:
            s=call('/v1/sends/'+local,key).get('state')
        except HTTPError as exc:
            return res|{'state':'denied' if exc.code in (401,403,404) else 'unknown'}
        except Exception:
            return res|{'state':'unknown'}
        return res|{'state':{'queued':'dispatching'}.get(s,s) if s in
                    {'pending','queued','dispatching','sent','cancelled','unknown'} else 'unknown'}
    reviewed=job.get('kind')=='reviewed'
    automatic=job.get('kind')=='automatic'
    if job.get('kind') not in ('draft','reviewed','automatic'):
        raise ValueError('unknown write request')
    chat,body,item=job.get('chat'),job.get('text'),job.get('item_id')
    expected={'request_id','claim','kind','op','chat','text'}|({'item_id'} if op=='reply' else set())
    if reviewed: expected|={'expires_at','proof'}
    if (not key or set(job)!=expected or not exact_chat(chat) or not isinstance(body,str) or
            not body.strip() or len(body)>4000 or (op=='reply' and (not isinstance(item,str) or not REF.fullmatch(item)))):
        return res|{'state':'denied'}
    try:
        grants=call('/v1/chats',key)
        if (not (grants.get('connector_write_only') is True or grants.get('connector_unified') is True) or
                (not grants.get('access_rules') and grants.get('all_chats') is not False) or
                not grant_allows(grants,op,chat) or
                (automatic and (grants.get('approval_required') is not False or
                    grants.get('global_writes',{}).get(op,'auto')!='auto'))):
            return res|{'state':'denied'}
    except Exception:
        return res|{'state':'denied'} # No write attempted.
    payload={'chat':chat,'text':body}|({'item_id':item} if op=='reply' else {})
    if reviewed:
        payload|={'request_id':ident,'expires_at':job['expires_at'],'proof':job['proof']}
    try:
        if automatic:
            out=call('/v1/connector-auto/'+op,key,payload|{'draft_ref':ident})
        else:
            out=call('/v1/'+('reviewed/' if reviewed else '')+op,key,payload,('walter-reviewed:' if reviewed else 'walter-chatgpt:')+ident)
    except HTTPError as exc:
        if exc.code in (400,401,403,404,429): return res|{'state':'denied'}
        return reconcile_reviewed(res,key,call,automatic=automatic) if reviewed or automatic else res|{'state':'unknown'}
    except Exception:
        return reconcile_reviewed(res,key,call,automatic=automatic) if reviewed or automatic else res|{'state':'unknown'}
    local=out.get('id') if isinstance(out,dict) else None
    if not isinstance(local,str) or not ID.fullmatch(local) or out.get('state')!=('queued' if reviewed or automatic else 'pending'):
        return reconcile_reviewed(res,key,call,automatic=automatic) if reviewed or automatic else res|{'state':'unknown'}
    return res|{'state':'dispatching' if reviewed or automatic else 'pending','bridge_id':local}
