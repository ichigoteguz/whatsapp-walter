
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import threading
from pathlib import Path
import os,json
from playwright.sync_api import sync_playwright, expect
root=Path('/app')
routes=['overview','outbox','connections','keys','instructions','settings']
calls=[]
class Server(SimpleHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        f=root/('admin.html' if self.path=='/' else self.path.split('?',1)[0].removeprefix('/'))
        if f in (root/'admin.html',root/'admin.js',root/'walter-icon.png'):
            self.send_response(200); self.send_header('Content-Type', {'html':'text/html','js':'application/javascript','png':'image/png'}[f.suffix[1:]]); self.end_headers(); self.wfile.write(f.read_bytes())
        else: self.send_error(404)
s=ThreadingHTTPServer(('127.0.0.1',0),Server)
threading.Thread(target=s.serve_forever,daemon=True).start()
URL=f'http://127.0.0.1:{s.server_port}'
rules={k:{'mode':'selected','chats':['Orchard Workshop']} for k in ('read','audio','send','reply')}
note=dict(state='ready',created=1791200100,tries=0)
draft=dict(id='test-1',chat='Orchard Workshop',state='pending',op='reply',body='Thanks.\n\nI’ll bring it.',created=1791200100,reply_kind='voice',reply_item='synthetic-id',source='open-webui')
uncertain=draft|dict(id='test-2',state='unknown',op='send')
base=dict(state='linked',browser_mode='docker',chat='',timezone_override_supported=True,host_timezone='America/New_York',effective_timezone='America/New_York',message_timezone='',asr='https://asr.example.test',send='approve',reply='approve',audio_hours=24,item_days=14)
state={'locked':False,'stale':False,'guide':{'Orchard Workshop':'Riley is the owner.'},'writes':[]}
def route(r):
    q=r.request; path=q.url.split(URL)[-1]; method=q.method; calls.append((method,path))
    if state['locked'] and path not in ('/admin/passkey',):
        return r.fulfill(status=401,json={'error':'Unauthorized'})
    if path=='/admin/passkey': value=dict(enrolled=True,same_site=True)
    elif path=='/admin/status': value=base
    elif path=='/admin/dashboard':
        if state['stale']: return r.fulfill(status=500,json={})
        value=dict(checked_at=1791200200,connection=base['state'],since=1791200000,note=note,active_note=(dict(state='hosted_transcribing',created=1791200180,transcribing_since=1791200185,source='chatgpt') if state.get('hosted') else None),last_transcribed=1791200125,effective_timezone='America/New_York')
    elif path=='/admin/chatgpt-access': value=dict(send='off',reply='approve',reply_chats=['Orchard Workshop'],chats=['Orchard Workshop'],all_chats=False,mode='scoped')
    elif path.endswith('/policy'):
        if method=='PUT': state['policy_write']=q.post_data_json
        value=dict(ready=True,rules=rules,approval_required=True,approval_configurable='open-webui' in path,actions_off_globally=['send'])
    elif path.endswith('/interpretation'):
        if method=='PUT':
            data=q.post_data_json; state['guide'][data['chat']]=data['instructions']
        value={'guides':state['guide']}
    elif path=='/admin/agents': value=[]
    elif path.startswith('/admin/chat-options'):
        if state.get('catalog_failure'): return r.fulfill(status=503,json={})
        limit=int(path.split('limit=')[1]); names=['Orchard Workshop']+[f'Studio {i}' for i in range(1,17)]
        value=dict(chats=names[:limit],more=len(names)>limit)
    elif path=='/admin/sends?dashboard=1&offset=0': value=dict(rows=[draft,uncertain],more=True)
    elif path=='/admin/sends?dashboard=1&offset=2': value=dict(rows=[draft|dict(id='historic',state='sent')],more=False)
    elif path.startswith('/admin/sends/test-1/approve'):
        assert method=='POST';state['writes'].append(path);draft['state']='queued';value=dict(ok=True)
    elif path=='/admin/settings': value=dict(ok=True)
    else: raise AssertionError(path)
    r.fulfill(json=value)
with sync_playwright() as w:
    browser=w.chromium.launch(args=['--no-sandbox'])
    tab=browser.new_page(viewport={'width':1280,'height':810})
    tab.route('**/admin/**',route)
    errors=[]
    tab.on('pageerror',lambda err:errors.append(str(err)))
    def elm(ident):return tab.locator('#'+ident)
    def dest(name):return tab.locator(f'.workspace-nav [data-view="{name}"]')
    tab.goto(URL)
    expect(elm('dashConnectionBadge')).to_have_text('Linked')
    expect(elm('dashWork')).to_contain_text('Idle')
    expect(elm('dashOutcome')).to_have_text('Transcript completed (local API)')
    state['hosted']=True
    elm('overviewRefresh').click()
    expect(elm('dashWork')).to_have_text('Parakeet is transcribing')
    state['hosted']=False
    elm('overviewRefresh').click()
    expect(elm('dashWork')).to_contain_text('Idle')
    expect(elm('attentionTitle')).to_contain_text('1')
    assert not any('chat-options' in p for m,p in calls),calls
    state['stale']=True;elm('overviewRefresh').click();expect(elm('dashUpdated')).to_contain_text('stale');state['stale']=False
    tab.locator('#attentionLink').click();expect(elm('view-outbox')).to_be_visible()
    tab.get_by_role('button',name='Review draft',exact=True).click()
    expect(elm('reviewBody')).to_have_text(draft['body'])
    assert elm('reviewBody').text_content()==draft['body']
    expect(elm('reviewQuote')).to_have_text('Voice note')
    assert not state['writes']
    tab.keyboard.press('Escape');expect(tab.get_by_role('button',name='Review draft',exact=True)).to_be_focused()
    tab.get_by_role('button',name='Review draft',exact=True).click()
    elm('reviewApprove').click();expect(elm('outboxStatus')).to_contain_text('Delivery has not been confirmed');assert len(state['writes'])==1
    elm('outboxFilter').select_option('issues')
    tab.get_by_role('button',name='View details').click()
    expect(elm('reviewHint')).to_contain_text('Check WhatsApp before retrying')
    expect(elm('reviewApprove')).to_be_hidden();elm('reviewBack').click()
    elm('outboxMore').click();elm('outboxFilter').select_option('history');expect(elm('sends')).to_contain_text('Sent confirmed')
    dest('connections').click();tab.get_by_role('link',name='Open WebUI',exact=True).click()
    expect(tab.locator('[data-connector=open-webui]')).to_be_visible()
    expect(tab.locator('[data-connector=chatgpt]')).to_be_hidden()
    expect(tab.locator('[data-connector=open-webui]')).to_contain_text('Blocked by global Send setting')
    panel=tab.locator('[data-connector=open-webui]')
    def read_rule(panel):
        return panel.locator('.policy-row').filter(has=tab.get_by_role('combobox',name='Read messages chat scope'))
    read=read_rule(panel)
    assert not any('chat-options' in p for m,p in calls),calls
    read.get_by_text('Choose chats').click()
    chips=read.get_by_role('group',name='Recent WhatsApp chats').get_by_role('button')
    expect(chips).to_have_count(5)
    state['catalog_failure']=True
    read.get_by_role('button',name='Load more chats').click()
    expect(read.get_by_role('button',name='Retry chat list')).to_be_visible()
    expect(chips).to_have_count(5)
    state['catalog_failure']=False
    read.get_by_role('button',name='Retry chat list').click()
    expect(chips).to_have_count(15)
    read.get_by_role('button',name='Add Studio 12',exact=True).click()
    expect(read.get_by_role('textbox')).to_have_value('Orchard Workshop\nStudio 12')
    expect(read.get_by_role('button',name='Remove Studio 12',exact=True)).to_be_focused()
    expect(panel).to_contain_text('Unsaved changes')
    panel.get_by_role('button',name='Save Open WebUI permissions').click()
    expect(elm('connectorPolicyFeedback')).to_have_text('Open WebUI permissions saved.')
    assert state['policy_write']['rules']['read']['chats']==['Orchard Workshop','Studio 12']
    assert state['policy_write']['rules']['audio']['chats']==['Orchard Workshop']
    tab.get_by_role('link',name='ChatGPT',exact=True).click()
    read=read_rule(tab.locator('[data-connector=chatgpt]'))
    read.get_by_text('Choose chats').click()
    expect(read.get_by_role('textbox')).to_have_value('Orchard Workshop')
    expect(read.get_by_role('button',name='Add Studio 12',exact=True)).to_be_visible()
    read.get_by_role('button',name='Load more chats').click()
    expect(read.get_by_role('group',name='Recent WhatsApp chats').get_by_role('button')).to_have_count(17)
    expect(read.get_by_role('button',name='Load more chats')).to_be_hidden()
    dest('instructions').click();elm('interpretationKnown').select_option('Orchard Workshop');expect(elm('interpretationText')).to_have_value('Riley is the owner.')
    elm('interpretationText').fill('Riley is the owner. Respect quoted attribution.')
    expect(elm('guideCount')).to_contain_text('Unsaved')
    elm('interpretationSave').click();expect(elm('interpretationStatus')).to_contain_text('saved')
    dest('settings').click();expect(elm('timezoneHint')).to_contain_text('America/New_York')
    dest('keys').click();expect(elm('chatOptions')).to_contain_text('Orchard Workshop')
    assert not errors,errors
    tab.reload();expect(elm('view-keys')).to_be_visible()
    tab.set_viewport_size({'width':320,'height':740});expect(elm('mobileMenu')).to_be_visible()
    elm('mobileMenu').click();dest('outbox').click();expect(elm('workspaceNav')).to_be_hidden()
    assert tab.evaluate('document.documentElement.scrollWidth === innerWidth')
    elm('outboxFilter').select_option('issues');tab.get_by_role('button',name='View details').click()
    assert elm('outReview').evaluate('el=>el.getBoundingClientRect().right <= innerWidth && el.getBoundingClientRect().left >= 0')
    elm('reviewBack').click()
    base['state']='link_required'
    elm('mobileMenu').click();dest('overview').click()
    expect(elm('overviewLink')).to_have_text('Link WhatsApp')
    elm('overviewLink').click();expect(elm('showqr')).to_be_visible()
    state['locked']=True;tab.reload();expect(elm('loginButton')).to_have_text('Sign in with passkey');expect(elm('app')).to_be_hidden();expect(elm('status')).to_be_empty()
    assert not errors,errors
    browser.close()
print('Dashboard browser checks passed: status, links, drafts, permissions, guides, keys, narrow phone layout, and sign-in.')
