
"""One-key migration for Walter. Input secret is supplied on stdin, never printed."""
import hashlib,json,os,re,sys,uuid
from pathlib import Path
import bridge as b
ROOT=Path('/dev/shm/walter-daily')
PENDING='chatgpt_unified_migration'
def read_state():
    return json.loads((ROOT/'connector.json').read_text(encoding='utf-8'))
def ensure_no_writes(c, ids):
    if not ids:
        raise ValueError('No verified source credentials')
    fields=','.join('?' for _ in ids)
    if c.execute(f"SELECT 1 FROM sends WHERE agent IN ({fields}) AND state IN ('pending','queued','dispatching') AND created>? LIMIT 1",(*ids,int(__import__('time').time())-300)).fetchone():
        raise ValueError('Existing ChatGPT drafts have not settled')
def stage(c, state, secret):
    if not re.fullmatch(r'[A-Za-z0-9_-]{48}',secret):
        raise ValueError('Invalid unified credential')
    if b.get(c,'chatgpt_unified_agent') or state.get('mode')!='scoped':
        raise ValueError('The current worker is not a legacy scoped binding')
    rd=state.get('agent_id')
    g=b.agent_grant(c,rd)
    if set(g.get('ops',[]))!={'read','audio'} or g.get('connector_write_only') is True:
        raise ValueError('Legacy read binding not verified')
    ids={rd}
    rules={op:{'mode':'off','chats':[]} for op in b.OPS}
    for op in ('read','audio'):
        rules[op]=b.operation_rule(g,op)
    for op in ('send','reply'):
        ident=state.get(op+'_agent_id')
        q=b.agent_grant(c,ident)
        if not q:continue
        if q.get('connector_write_only') is not True or op not in q.get('ops',[]):
            raise ValueError('Legacy write binding not verified')
        ids.add(ident)
        rules[op]=b.operation_rule(q,op)
    ensure_no_writes(c,sorted(ids))
    ident=uuid.uuid4().hex
    grant={'ops':list(b.OPS),'managed_connector':'chatgpt','connector_unified':True,'access_rules':rules}
    c.execute('INSERT INTO agents VALUES(?,?,?,?,1)',(ident,'ChatGPT managed connector',hashlib.sha256(secret.encode()).hexdigest(),json.dumps(grant)))
    b.put(c,'chatgpt_unified_agent',ident)
    b.put(c,PENDING,{'old':sorted(ids),'new':ident})
    return rules
def finish(c,state):
    prev=b.get(c,PENDING,{})
    if not prev or state.get('mode')!='unified' or state.get('agent_id')!=prev.get('new') or state.get('policy_v2') is not True:
        raise ValueError('Unified relay has not acknowledged its policy')
    ids=prev['old'];ensure_no_writes(c,ids)
    for ident in ids:
        c.execute('UPDATE agents SET enabled=0 WHERE id=?',(ident,))
    c.execute('DELETE FROM cfg WHERE key=?',(PENDING,))
def rollback(c):
    prev=b.get(c,PENDING,{})
    if not prev:return
    if c.execute("SELECT 1 FROM sends WHERE agent=? AND state IN ('queued','dispatching')",(prev['new'],)).fetchone():
        raise ValueError('Unified writes are active; rollback postponed')
    c.execute('UPDATE agents SET enabled=0 WHERE id=?',(prev['new'],))
    c.execute("DELETE FROM cfg WHERE key IN (?,?)",(PENDING,'chatgpt_unified_agent'))
if __name__=='__main__':
    try:
        action=sys.argv[1]
        with b.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if action=='stage':stage(c,read_state(),sys.stdin.read(256).strip())
            elif action=='finish':finish(c,read_state())
            elif action=='rollback':rollback(c)
            else:raise ValueError('Unknown migration step')
        print('Migration '+action+' passed')
    except ValueError as e:
        print('Migration not applied: '+str(e));sys.exit(2)
