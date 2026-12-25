"""The adapter uses only WhatsApp Web's visible UI. No account protocol or page internals."""
import re
import json
import time
import hashlib
import unicodedata
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

WEB = 'https://web.whatsapp.com/'
PHONE = re.compile(r'(?:link|log in) with phone number', re.I)
QR = re.compile(r'(?:scan this qr code|qr code)', re.I)
CODE = re.compile(r'^[A-Z0-9]{4}[- ]?[A-Z0-9]{4}$')
ROWS = '#main .message-in [data-id], #main [data-id] .message-in'

EXTENSIONS = {
    'voice': {'.ogg','.opus','.mp3','.m4a','.wav','.webm','.aac'},
    'image': {'.jpg','.jpeg','.png','.webp','.gif','.heic','.heif'},
    'video': {'.mp4','.webm','.mov','.3gp','.m4v'},
}
FILE_LIMIT = 25*1024*1024

class UIError(RuntimeError):
    pass

SEND_STAGES = frozenset({
    'select_chat', 'composer_check', 'reply_target', 'reply_menu', 'quote_preview',
    'prepare_text', 'send_pressed', 'verify_delivery',
})

class SendUIError(UIError):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


def verified_sent_fields(stamp, zone):
    """Use only the verified message row's clock; never guess an ambiguous date."""
    import datetime
    if not isinstance(stamp,str):
        return {}
    clock=re.search(r'(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[AP]M)?(?!\d)',stamp,re.I)
    if not clock:
        return {}
    date=re.search(r'(?<!\d)(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})(?!\d)',stamp)
    fields={'sent_at':clock[0]}
    if date:
        a,b,c=map(int,date.groups())
        y=m=d=None
        if len(date[1])==4:
            y,m,d=a,b,c
        elif len(date[3])==4:
            y=c
            if a>12 or a==b:
                d,m=a,b
            elif b>12:
                m,d=a,b
        if None not in (y,m,d):
            try:
                fields['sent_date']=datetime.date(y,m,d).isoformat()
                fields['sent_at']=stamp
            except ValueError:
                pass
    if zone:
        fields['sent_timezone']=zone  # WhatsApp's local display timezone, not the sender's timezone.
        fields['sent_at']+=f' ({zone})'
    return fields

class Browser:
    def __init__(self, data, *, profile=None, chrome=False, container_channel=None):
        self.data = data
        self.profile = profile or (data/'profile')
        self.chrome = chrome
        self.container_channel = container_channel
        self.pw = None
        self.ctx = None
        self.page = None
        self.parked = False
        self.timezone_id = None

    def start(self):
        self.pw = sync_playwright().start()
        geometry = {'no_viewport': True, 'channel': 'chrome'} if self.chrome else {
            'viewport': {'width': 1365, 'height': 900}, 'device_scale_factor': 1}
        if not self.chrome and self.container_channel is not None:
            geometry['channel'] = self.container_channel
            # Keep Chrome's own popup blocker enabled; the automation
            # library otherwise explicitly disables it.
            geometry['ignore_default_args'] = ['--disable-popup-blocking']
        if self.timezone_id:
            geometry['timezone_id'] = self.timezone_id
        self.ctx = self.pw.chromium.launch_persistent_context(
            str(self.profile), headless=False, accept_downloads=True, **geometry)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        if not self.chrome and self.container_channel:
            self.limit_windowless_tabs()
        self.page.set_default_timeout(2500)
        self.parked = False
        self.page.goto(WEB, wait_until='domcontentloaded', timeout=30000)
        self.park()

    def limit_windowless_tabs(self):
        # This Chrome context is owned by Walter alone. Keep its one Web
        # page even if a site-generated tab survives native popup blocking.
        def close_extra(page):
            if page is not self.page:
                try: page.close(run_before_unload=False)
                except Exception: pass
        for page in list(self.ctx.pages):
            close_extra(page)

    def close(self):
        if self.ctx:
            try:
                self.ctx.close()
            except Exception:
                pass
            self.ctx = None
        if self.pw:
            self.pw.stop()
            self.pw = None
        self.page = None

    def status(self):
        if not self.page or self.page.is_closed():
            return 'offline'
        if self.parked and self.page.url=='about:blank':
            return 'idle'
        if urlparse(self.page.url).hostname != 'web.whatsapp.com':
            return 'offline'
        if self.page.locator('#pane-side').is_visible():
            return 'linked'
        if (self.page.get_by_text(PHONE, exact=True).first.is_visible()
                or self.page.get_by_text('Link device with phone number', exact=False).first.is_visible()
                or self.qr_locator().first.is_visible()):
            return 'relink_required'
        if self.page.get_by_text('Update Google Chrome', exact=True).first.is_visible():
            return 'browser_unsupported'
        return 'loading'

    def qr_locator(self):
        return self.page.locator('[data-ref] canvas, canvas[aria-label*="QR" i], img[alt*="QR" i]').or_(
            self.page.get_by_role('img', name=QR))

    def _signed_out_login(self):
        if not self.page or self.page.is_closed():
            return False
        url=urlparse(self.page.url)
        # This image is pairing material, not a general screenshot facility.
        return (url.scheme=='https' and url.netloc=='web.whatsapp.com' and
                not self.page.locator('#pane-side, #main header').count() and
                self.status()=='relink_required')

    def login_image(self):
        if not self._signed_out_login():
            raise UIError('WhatsApp login page is not available.')
        qr=self.qr_locator().filter(visible=True).first
        expired=self.page.get_by_text('Select to reload QR code',exact=False).filter(visible=True).first
        try:
            qr.or_(expired).first.wait_for(state='visible',timeout=10000)
        except Exception:
            raise UIError('WhatsApp has not rendered a pairing code yet.') from None
        # Keep a valid code. Asking WhatsApp to reload every time invalidates
        # the code currently on the owner's screen even if it was still fresh.
        if expired.is_visible():
            expired.click(timeout=3500)
            expired.wait_for(state='hidden',timeout=6500)
            qr.wait_for(state='visible',timeout=6500)
        if not self._signed_out_login() or not qr.is_visible() or expired.is_visible():
            raise UIError('WhatsApp login page changed; request a fresh image.')
        png=self.page.screenshot(type='png',full_page=True,scale='css',timeout=6500,
            style='html:has(#pane-side, #main header) body { display:none !important; }')
        # If pairing completed during capture, discard the frame even if the
        # browser masked it. Never return signed-in WhatsApp page content.
        if not self._signed_out_login() or not qr.is_visible() or expired.is_visible():
            raise UIError('WhatsApp login page changed; request a fresh image.')
        return png

    def prepare_action(self):
        if self.parked:
            self.parked = False
            self.page.goto(WEB,wait_until='domcontentloaded',timeout=8000)
        if self.status() == 'loading':
            try: self.page.locator('#pane-side').wait_for(state='visible',timeout=8000)
            except Exception: pass
        if self.status() != 'linked':
            raise UIError('Chrome is not linked')

    def park(self):
        if not self.page or self.page.is_closed():
            return
        header=self.page.locator('#main header').first
        if header.is_visible():
            try:
                self.page.keyboard.press('Escape')
                header.wait_for(state='hidden',timeout=500)
            except Exception:
                # Don't leave a conversation open while idle: WhatsApp might
                # otherwise mark later arrivals as read without an agent call.
                self.page.goto('about:blank',wait_until='commit',timeout=2500)
                self.parked = True

    def entries(self):
        return self.page.locator('#pane-side')

    def title_rows(self):
        return self.entries().locator(
            '[role="row"] span[title][dir], [role="listitem"] span[title][dir]')

    def sidebar_snapshot(self, move=None):
        return self.entries().evaluate(r"""(pane,move)=>{
          const candidates=[pane,...pane.querySelectorAll('div')];
          const scroller=candidates.find(e=>e.clientHeight>=60 && e.scrollHeight>e.clientHeight+3
              && /auto|scroll/.test(getComputedStyle(e).overflowY)) || pane;
          if(move!==null) scroller.scrollTop=move;
          const rows=[...pane.querySelectorAll('[role="row"],[role="listitem"]')];
          const entries=rows.flatMap(r=>{
            if (r.parentElement.closest('[role="row"],[role="listitem"]') || !r.getClientRects().length) return [];
            const title=r.querySelector('span[title][dir]');
            const name=title?.getAttribute('title')?.trim();
            if (!name || name.length>120 || title.textContent.trim()!==name) return [];
            const pos=title.getBoundingClientRect().top-scroller.getBoundingClientRect().top+scroller.scrollTop;
            return [{name,pos:Math.round(pos)}];
          });
          return {entries,top:scroller.scrollTop,step:Math.max(60,Math.floor(scroller.clientHeight*.70)),
                  bottom:scroller.scrollTop+scroller.clientHeight>=scroller.scrollHeight-3};
        }""",move)

    def scan_chats(self, need, query='', exact=False):
        if not self.entries().is_visible():
            raise UIError('WhatsApp chat list is unavailable')
        self.sidebar_snapshot(0)
        found={}
        q=query.casefold()
        bottom=False
        self.page.wait_for_timeout(100)
        for _ in range(50):
            snap=self.sidebar_snapshot()
            for row in snap['entries']:
                name=row['name']
                if (name==query if exact else q in name.casefold()):
                    # Virtual rows show up in adjacent viewports. The absolute
                    # sidebar position distinguishes same-named real rows.
                    stack=found.setdefault(name,[])
                    if not any(abs(pos-row['pos'])<5 for pos,_ in stack):
                        stack.append((row['pos'],snap['top']))
            bottom=snap['bottom']
            if bottom or len(found)>=need or (exact and len(found.get(query,[]))>1):
                break
            self.sidebar_snapshot(snap['top']+snap['step'])
            self.page.wait_for_timeout(95)
        return found,bottom

    def catalog(self, limit, query):
        n=int(limit)
        if not 1<=n<=101 or len(query)>120:
            raise UIError('Invalid chat lookup')
        try:
            found,bottom=self.scan_chats(n+1,query)
            return {'chats':list(found)[:n],'more':len(found)>n or not bottom}
        finally:
            if self.entries().is_visible(): self.sidebar_snapshot(0)

    def _exact_sidebar_title(self, name):
        found,bottom=self.scan_chats(2,name,exact=True)
        hits=found.get(name,[])
        if len(hits)>1:
            raise UIError('More than one WhatsApp chat has that name')
        if not bottom:
            raise UIError('Could not verify a unique WhatsApp chat within the current search limit')
        if len(hits)!=1:
            raise UIError('Chat not found in the WhatsApp sidebar')
        pos,scroll=hits[0]
        self.sidebar_snapshot(scroll)
        self.page.wait_for_timeout(110)
        if self.sidebar_snapshot()['top']!=scroll:
            raise UIError('WhatsApp chat list changed; try again')
        item=self.title_rows().filter(visible=True)
        exact=item.locator('xpath=self::*[normalize-space(@title)='+self.xpath_string(name)+']')
        if exact.count()!=1:
            raise UIError('Chat not uniquely visible in sidebar')
        return exact

    def sidebar_layout(self):
        # Geometry-only reference: no row labels, message previews, HTML,
        # avatars, IDs, or screenshots leave the page.
        return self.page.evaluate(r"""()=>{
          const p=document.querySelector('#pane-side');
          if(!p || !p.getClientRects().length) return {ready:false};
          const r=p.getBoundingClientRect();
          const l=Math.max(0,r.left), t=Math.max(0,r.top);
          const w=Math.min(innerWidth,r.right)-l, h=Math.min(innerHeight,r.bottom)-t;
          if(w<30 || h<60)return {ready:false};
          let clear=0, covered=0, modal=0;
          for(const x of [.18,.5,.82]) for(const y of [.06,.14,.27,.44,.65,.84]){
            const hit=document.elementFromPoint(l+x*w,t+y*h);
            if(hit && p.contains(hit)) clear++;
            else {
              covered++;
              if(hit?.closest('[role="dialog"],[aria-modal="true"]')) modal++;
            }
          }
          return {ready:true,viewport:[innerWidth,innerHeight],
            pane:[r.left,r.top,r.width,r.height].map(Math.round),clear,covered,modal};
        }""")

    def sidebar_diagnostic(self,name):
        exact=self._exact_sidebar_title(name)
        return exact.evaluate(r"""(title,expected)=>{
          const pane=title.closest('#pane-side');
          const row=title.closest('[role="row"],[role="listitem"]');
          if(!pane || !row) return {category:'row_missing'};
          title.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
          const semantics=e=>{
            if(!e)return 'none';
            const role=e.getAttribute('role');
            if(['button','dialog','menu','gridcell','presentation','row','listitem','banner'].includes(role)) return role;
            return ['DIV','SPAN','BUTTON','IMG','BODY','HTML','SVG'].includes(e.tagName)?e.tagName.toLowerCase():'other';
          };
          const tally={};
          function scan(rect,bucket){
            for(const dx of [.15,.3,.5,.7,.85]) for(const dy of [.2,.5,.8]){
              const x=rect.left+rect.width*dx,y=rect.top+rect.height*dy;
              const hit=document.elementFromPoint(x,y);
              let group=!hit?'outside_viewport':title.contains(hit)||hit.contains(title)&&row.contains(hit)?'verified_label':
                row.contains(hit)?'row_sibling':pane.contains(hit)?'sidebar_other':'outside_sidebar';
              const dialog=hit?.closest('[role="dialog"],[aria-modal="true"],[role="menu"]');
              const hint=group+':'+semantics(hit)+':'+(dialog?semantics(dialog):'none');
              bucket[hint]=(bucket[hint]||0)+1;
            }
          }
          const rect=title.getBoundingClientRect(), rr=row.getBoundingClientRect(), pp=pane.getBoundingClientRect();
          const q=r=>[r.left,r.top,r.width,r.height].map(Math.round);
          const label={},rowhits={};scan(rect,label);scan(rr,rowhits);
          const hints={};
          const flags=[
            'use here','another window','another tab','open somewhere else','logging out','log in again',
            'sync','notification','enable','turn on','not now','maybe later','skip','no thanks','dismiss','close',
            'got it','okay','continue','update','new version','get started','welcome','whatsapp web','phone',
            'continue to whatsapp web','continue using whatsapp web','continue on whatsapp web',
            'get whatsapp','download whatsapp','desktop app','whatsapp for windows','whatsapp for linux','whatsapp for mac',
            'get the app','new features','shortcuts','download','continue in browser','continue in your browser',
            'install','switch','use whatsapp web','stay on web','device','keep','browser','privacy','terms','loading',
            'encryption','backup','pin','passkey','security','verify','keyboard shortcuts','what\\u2019s new'
          ];
          for(const e of document.querySelectorAll('[role="dialog"],[aria-modal="true"]')){
            if(!e.getClientRects().length)continue;
            const text=(e.innerText||'').toLowerCase();
            for(const f of flags) if(text.includes(f)) hints[f]=true;
            const buttons=[...e.querySelectorAll('button,[role="button"],a')].filter(b=>b.getClientRects().length);
            for(const f of flags) if(buttons.some(b=>(b.innerText||b.getAttribute('aria-label')||'').toLowerCase().trim()===f)) hints['button:'+f]=true;
          }
          return {viewport:[innerWidth,innerHeight],label_rect:q(rect),row_rect:q(rr),pane_rect:q(pp),
            label_hits:label,row_hits:rowhits,title_pointer:getComputedStyle(title).pointerEvents,
            row_semantics:semantics(row), dialog_hints:hints, semantic_title_match:title.getAttribute('title')?.trim()===expected, displayed_title_match:title.textContent.trim()===expected};
        }""",name,timeout=2500)

    def _sidebar_point(self, name):
        exact=self._exact_sidebar_title(name)
        try:
            # The name label can have pointer-events:none. A locator click
            # waits forever for that label to receive the event, even when
            # its containing chat control is the actual visible hit target.
            hit_test=r"""(title, expected)=>{
              const row=title.closest('[role="row"],[role="listitem"]');
              if(!row || !row.closest('#pane-side')) return null;
              title.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
              if(!title.isConnected || !row.contains(title) || !row.closest('#pane-side') ||
                 title.getAttribute('title')?.trim()!==expected || title.textContent.trim()!==expected)
                return null;
              const box=title.getBoundingClientRect();
              const left=Math.max(0,box.left), right=Math.min(innerWidth,box.right);
              const top=Math.max(0,box.top), bottom=Math.min(innerHeight,box.bottom);
              if(right-left<2 || bottom-top<2) return null;
              for(const [dx,dy] of [[.5,.5],[.3,.5],[.7,.5],[.5,.25],[.5,.75]]){
                const x=left+(right-left)*dx, y=top+(bottom-top)*dy;
                const hit=document.elementFromPoint(x,y);
                // No forced click, global keyboard action, or clicking an
                // unrelated control. The hit must be the title or its wrapper
                // within the exact matched sidebar row.
                if(hit && row.contains(hit) && (hit.contains(title)||title.contains(hit)))
                  return {x,y};
              }
              return null;
            }"""
            point=None
            # Wait only before the first click, and recheck the exact
            # element and visible hit each time. Never click through a cover.
            for attempt in range(8):
                point=exact.evaluate(hit_test,name,timeout=1000)
                if point is not None:
                    break
                if attempt < 7:
                    self.page.wait_for_timeout(175)
        except Exception:
            raise UIError('WhatsApp sidebar target could not be evaluated') from None
        return point

    def sidebar_intro_state(self):
        return self.dismiss_sidebar_intro(report=True)

    def dismiss_sidebar_intro(self, *, report=False):
        deny=lambda reason: reason if report else False
        # Do not require specific walkthrough copy. A live connected page,
        # one visible dialog, and an unambiguous Close control are required.
        # No protected prompts, forms, login, or affirmative actions.
        if urlparse(self.page.url).hostname!='web.whatsapp.com' or self.status()!='linked':
            return deny('not_linked')
        header=self.page.locator('#main header, #main [data-testid="conversation-header"], #main [role="banner"]').filter(visible=True)
        if header.count():
            return deny('header_present')
        dialogs=self.page.locator('[role="dialog"],[aria-modal="true"]').filter(visible=True)
        count=dialogs.count()
        if count==0 or (count>1 and not dialogs.evaluate_all('els=>els.every(e=>els[0].contains(e))')):
            return deny('dialog_count')
        # WhatsApp can nest its visible dialog shell inside an aria-modal
        # wrapper. Treat them as one only if no unrelated dialog is visible.
        d=dialogs.first
        if d.locator('form,input,select,textarea,[contenteditable="true"],[role="textbox"]').filter(visible=True).count():
            return deny('protected_fields')
        words=d.inner_text(timeout=900)
        labels=d.locator('button,[role="button"],a').filter(visible=True).evaluate_all(
            """els=>els.flatMap(e=>[e.getAttribute('aria-label'),e.getAttribute('title')]).filter(Boolean).join(' ')""")
        if re.search(r'\b(?:captcha|consent|allow|enable|verify|verification|password|passkey|recovery|security|privacy|terms|permission|notification|disconnect|reconnect|relink|sign[ -]?(?:in|out)|log[ -]?(?:in|out)|account|qr(?: code)?|link(?:ed|ing)? (?:a )?device|another (?:tab|window)|encrypt(?:ed|ion)?|sync(?:ing)?|backup|install|update|required)\b',words+' '+labels,re.I):
            return deny('protected_prompt')
        close=d.get_by_role('button',name='Close',exact=True).filter(visible=True)
        if close.count()!=1 or not close.is_enabled():
            return deny('button_shape')
        if not close.evaluate("""e=>!e.closest('a,[href],form') && (e.tagName==='BUTTON' || e.getAttribute('role')==='button')""",timeout=800):
            return deny('button_shape')
        if report:
            return "eligible"
        try:
            close.click(timeout=1200)
            d.wait_for(state='hidden',timeout=2200)
        except Exception:
            return deny('close_unconfirmed')
        return True

    def click_verified_sidebar_control(self, name, point):
        # Use an actionability-checked locator for the exact row control;
        # screen coordinates alone become stale when the virtual list moves.
        labels=self.title_rows().filter(visible=True)
        title=labels.locator('xpath=self::*[normalize-space(@title)='+self.xpath_string(name)+']')
        if title.count()!=1 or title.text_content(timeout=700).strip()!=name:
            raise UIError('WhatsApp chat list changed; try again')
        target=title.locator('xpath=ancestor::*[(self::button or @role="button" or @role="gridcell") and ancestor::*[@id="pane-side"]][1]')
        if target.count()!=1:
            target=title
        box=target.bounding_box(timeout=700)
        if not box:
            raise UIError('WhatsApp sidebar target was obstructed')
        x,y=point['x']-box['x'],point['y']-box['y']
        if not (0<x<box['width'] and 0<y<box['height']):
            raise UIError('WhatsApp chat list changed; try again')
        try:
            target.click(position={'x':x,'y':y},timeout=1800)
        except Exception:
            raise UIError('WhatsApp did not open the selected sidebar row') from None

    def select_chat(self, name):
        point=self._sidebar_point(name)
        if point is None and self.dismiss_sidebar_intro():
            point=self._sidebar_point(name)
        if point is None and urlparse(self.page.url).hostname=='web.whatsapp.com':
            layout=self.sidebar_layout()
            if layout.get('covered',0):
                # Never strip an unknown layer. It may be asking to relink
                # or warning about the account rather than decorating the UI.
                raise UIError('WhatsApp sidebar target was obstructed by a page overlay')
            # Retry before any click. Reload only the dedicated sidebar when
            # no conversation is open, and reverify the exact target from scratch.
            header=self.page.locator('#main header, #main [data-testid="conversation-header"], #main [role="banner"]').filter(visible=True)
            if not header.count():
                try:
                    self.page.reload(wait_until='domcontentloaded',timeout=7500)
                    self.prepare_action()
                except Exception:
                    raise UIError('WhatsApp sidebar target was obstructed') from None
                point=self._sidebar_point(name)
        if point is None:
            raise UIError('WhatsApp sidebar target was obstructed')
        self.click_verified_sidebar_control(name,point)
        try:
            self.require_chat(name)
        except UIError:
            # A cold page can show its sidebar before the click handler
            # is ready. Retry once only if no conversation is visible.
            header=self.page.locator('#main header, #main [data-testid="conversation-header"], #main [role="banner"]').filter(visible=True)
            if header.count():
                raise
            point=self._sidebar_point(name)
            if point is None:
                raise
            self.click_verified_sidebar_control(name,point)
            self.require_chat(name)

    @staticmethod
    def xpath_string(s):
        if '"' not in s: return '"'+s+'"'
        if "'" not in s: return "'"+s+"'"
        return "concat(" + ',\'"\','.join('"'+part+'"' for part in s.split('"')) + ")"

    def pilot_search_chat(self,name):
        # Only use the WhatsApp chat search, never the message composer or a
        # matching message preview. Full sidebar selection already checked
        # uniqueness; a second exact title is still rejected here.
        if urlparse(self.page.url).hostname!='web.whatsapp.com' or self.status()!='linked':
            return False
        fields=self.page.locator('#side [role="textbox"][contenteditable="true"]').filter(visible=True)
        if fields.count()!=1:
            return False
        field=fields.first
        label=(field.get_attribute('aria-label',timeout=800) or '').casefold()
        if 'search' not in label or (field.text_content(timeout=800) or '').strip():
            return False
        try:
            field.fill(name,timeout=1200)
            results=self.title_rows().filter(visible=True).locator(
                'xpath=self::*[normalize-space(@title)='+self.xpath_string(name)+']')
            if not results.count():
                try: results.first.wait_for(state='visible',timeout=2000)
                except Exception: return False
            if results.count()!=1 or results.text_content(timeout=700).strip()!=name:
                return False
            # Click the labeled chat control, not the search input or any
            # message results outside the regular chat-list container.
            target=results.locator('xpath=ancestor::*[(self::button or @role="button" or @role="gridcell") and ancestor::*[@id="pane-side"]][1]')
            if target.count()!=1:
                target=results
            target.click(timeout=1800)
            self.require_chat(name)
            return True
        finally:
            try:
                if field.is_visible() and (field.text_content(timeout=500) or '').strip()==name:
                    field.fill('',timeout=600)
            except Exception:
                pass

    def chat_header_diagnostic(self,name):
        try:
            return self.page.evaluate(r'''name=>{
              const visible=e=>!!e?.getClientRects().length;
              const main=document.querySelector('#main');
              const heads=[...document.querySelectorAll('#main header, #main [data-testid="conversation-header"], #main [role="banner"]')].filter(visible);
              const match=e=>visible(e)&&(e.getAttribute('title')||e.textContent||'').trim()===name;
              const same=heads.some(h=>match(h)||[...h.querySelectorAll('[title],[dir],span')].some(match));
              const body=!!main?.querySelector('[data-id],footer [contenteditable]');
              if (same) return 'expected_header_present';
              if (heads.length) return 'other_header_visible';
              if (body) return 'body_without_header';
              return visible(main)?'empty_main':'main_missing';
            }''',name)
        except Exception:
            return 'inspection_unavailable'

    def require_chat(self,name):
        try:
            self.page.wait_for_function("""name=>{
              const hs=[...document.querySelectorAll('#main header, #main [data-testid="conversation-header"], #main [role="banner"]')];
              return hs.some(h=>!!h.getClientRects().length && (h.innerText.trim()===name ||
                 [...h.querySelectorAll('[title],[dir],span')].some(el=>!!el.getClientRects().length &&
                   (el.getAttribute('title')||el.textContent).trim()===name)));
            }""",arg=name,timeout=5000,polling=120)
        except Exception:
            raise UIError('Selected chat header could not be verified:'+self.chat_header_diagnostic(name)) from None

    def has_unread(self,name):
        title = self.entries().get_by_text(name, exact=True)
        if title.count()!=1:
            return None
        row = title.locator('xpath=ancestor::*[@role="row"][1]')
        if row.count()!=1:
            row = title.locator('xpath=ancestor::*[@role="listitem"][1]')
        if row.count()!=1:
            return None
        return row.locator('[aria-label*="unread message" i]').count()>0

    def rows(self,name):
        self.require_chat(name)
        return self.page.locator('#main [data-id^="false_"], #main .message-in').evaluate_all("""els => els.map(el => {
          const n=el.closest('[data-id]') || el.querySelector('[data-id]');
          if (!n || (el!==n && n.getAttribute('data-id').startsWith('false_'))) return {};
          const text=Array.from(el.querySelectorAll('.selectable-text')).map(x=>x.innerText).join('\\n').trim();
          const voice=!!el.querySelector('[aria-label*="voice message" i], [data-icon*="audio-play"], [data-icon="ptt"]');
          return {id:n?.getAttribute('data-id'),text,voice};
        }).filter(x=>x.id && (x.text || x.voice))""")

    def pilot_window(self, name):
        self.require_chat(name)
        return self.page.locator('#main').evaluate("""root=>{
          const bounds=root.getBoundingClientRect();
          const rows=[...root.querySelectorAll('[data-id]')].filter(el=>!el.parentElement.closest('[data-id]'));
          return rows.flatMap(row=>{
            const id=row.getAttribute('data-id');
            if (!id || !/^[A-Za-z0-9_@.:+\\-]{1,300}$/.test(id)) return [];
            const v=row.querySelector('button[aria-label*="voice message" i], [data-icon*="audio-play"], [data-icon="ptt"]');
            const own=id.startsWith('true_') || row.matches('.message-out') || !!row.querySelector('.message-out');
            const definiteIn=id.startsWith('false_') || row.matches('.message-in') || !!row.querySelector('.message-in');
            const r=v?.getBoundingClientRect();
            const left=!!r && r.width>0 && bounds.width>0 && (r.left+r.width/2-bounds.left)/bounds.width<.40;
            return [{id, voice:!!v && !own && (definiteIn || left)}];
          });
        }""")

    def inspect_voice(self, name):
        self.require_chat(name)
        return self.page.locator('#main').evaluate("""root=>{
          const nodes=Array.from(root.querySelectorAll('.message-in, .message-out, [data-id]')).slice(-28);
          const ui=/voice|audio|play|download|microphone|speaking|ptt/i;
          return nodes.map(el=>{
            const buttons=Array.from(el.querySelectorAll('[aria-label], [data-icon], audio, button')).filter(x=>ui.test((x.getAttribute('aria-label')||'')+' '+(x.getAttribute('data-icon')||'')+' '+x.nodeName));
            return {own:el.classList.contains('message-out'), incoming:el.classList.contains('message-in'),
              id:el.hasAttribute('data-id'), par:!!el.parentElement.closest('[data-id]'), child:!!el.querySelector('[data-id]'),
              ui:buttons.map(x=>({tag:x.nodeName,icon:(x.getAttribute('data-icon')||'').split(/[^A-Za-z0-9_-]/)[0],
                words:(x.getAttribute('aria-label')||'').toLowerCase().match(/voice|message|audio|play|download|microphone|paused|resume|loading|minute|second/g)||[]})).slice(0,12)};
          }).slice(-14);
        }""")

    def latest_voice_id(self, name):
        self.require_chat(name)
        return self.page.locator('#main').evaluate("""root=>{
          const row=[...root.querySelectorAll('[data-id]')].reverse().find(el=>!el.parentElement.closest('[data-id]'));
          if (!row) return {kind:'no rows'};
          const voice=row.querySelector('button[aria-label*="voice message" i], [data-icon*="audio-play"], [data-icon="ptt"]');
          if (!voice) return {kind:'last row is not voice'};
          const id=row.getAttribute('data-id');
          const nub=voice.closest('[role="row"]')||row;
          const bounds=root.getBoundingClientRect(), v=voice.getBoundingClientRect();
          const side=(v.x+v.width/2-bounds.x)/bounds.width;
          const direction=id.startsWith('false_')?'incoming':id.startsWith('true_')?'outgoing':row.matches('.message-in')||!!row.querySelector('.message-in')?'incoming':row.matches('.message-out')||!!row.querySelector('.message-out')?'outgoing':'unknown';
          return {kind:'voice',direction,idLength:id.length,idValid:/^[A-Za-z0-9_@.:+\\-]{1,300}$/.test(id),
            side:Math.round(side*10), nearbyTags:[row.tagName,row.parentElement.tagName,nub.tagName],
            attributeNames:[...row.attributes].map(a=>a.name),
            id:direction==='incoming' || (direction==='unknown' && side<.55) ? id : null};
        }""")

    def message(self, source_id):
        # CSS attribute escaping in a literal string; reject unusual DOM keys.
        if not re.fullmatch(r'[\w@.:+\-]{1,300}',source_id,flags=re.ASCII):
            raise UIError('Unsupported message identifier')
        loc = self.page.locator('#main [data-id="'+source_id+'"]')
        if loc.count()!=1:
            raise UIError('Original message is not visible')
        return loc

    def open_menu(self, row):
        row.click(button='right')

    def voice_probe(self, name, source_id):
        try:
            self.require_chat(name)
        except Exception:
            self.select_chat(name)
        row=self.message(source_id)
        def info():
            labels=row.evaluate("""node=>Array.from(node.querySelectorAll('button,[aria-label]')).map(el=>({
                terms:(el.getAttribute('aria-label')||'').toLowerCase().match(/(?:voice|message|audio|play|download|menu|paused|resume|loading|speed)/g)||[],
                shown:!!el.getClientRects().length
            })).filter(x=>x.terms.length)""")
            return {'buttons':labels,'menus':self.page.get_by_role('menu').count(),
                    'download_exact':self.page.get_by_text('Download',exact=True).filter(visible=True).count(),
                    'menu_terms':self.page.get_by_role('menu').evaluate_all("""es=>es.map(e=>(e.innerText||'').toLowerCase().match(/download|save|reply|forward|delete|react|star|pin|select|play|info|transcribe|report|copy|message|audio|voice|mark|unread/g)||[])""")}
        report={'before':info()}
        try:
            self.open_menu(row)
            self.page.wait_for_timeout(400)
            report['after']=info()
        except Exception as e:
            report['open_error']=type(e).__name__
        finally:
            self.page.keyboard.press('Escape')
        return report

    def voice(self, name, source_id, where):
        self.require_chat(name)
        return self.download_message_media(self.message(source_id),'voice',where)

    def recent_snapshot(self, name):
        self.require_chat(name)
        return self.page.locator('#main').evaluate(r"""root=>{
          const visible = e => e && !!e.getClientRects().length;
          const bounds=root.getBoundingClientRect();
          const rows = [...root.querySelectorAll('[data-id]')].filter(e =>
              !e.parentElement.closest('[data-id]') &&
              /^[A-Za-z0-9_@.:+\-]{1,300}$/.test(e.getAttribute('data-id') || ''));
          // The WhatsApp DOM can be newest-first while flex reverses its
          // visual order. Use the verified top-to-bottom chat geometry when
          // all rows have distinct rendered positions; otherwise keep DOM order.
          const positioned=rows.map(el=>({el,y:el.getBoundingClientRect().top}));
          const ordered=rows.every(el=>visible(el) && el.getBoundingClientRect().height>0) &&
            new Set(positioned.map(x=>x.y)).size===rows.length ?
            positioned.sort((a,b)=>a.y-b.y).map(x=>x.el) : rows;
          return ordered.map(r=>{
            const id = r.getAttribute('data-id');
            const own = id.startsWith('true_') || !!r.closest('.message-out') || !!r.querySelector('.message-out,[data-icon="tail-out"]');
            const incoming = id.startsWith('false_') || !!r.closest('.message-in') || !!r.querySelector('.message-in,[data-icon="tail-in"]');
            const controls = [...r.querySelectorAll('[aria-label*="voice message" i],[data-icon*="audio-play"],[data-icon^="ptt"]')];
            const candidates=controls.filter(e=>!e.closest('[data-testid*="quoted" i],[data-testid*="reply-preview" i]'));
            const voice=candidates.length>0;
            // Match the dedicated voice selector's left-side check only for
            // rendered audio controls with no reliable DOM direction marker.
            const leftVoice=candidates.some(e=>{
              const rect=e.getBoundingClientRect();
              return rect.width>0 && bounds.width>0 &&
                (rect.left+rect.width/2-bounds.left)/bounds.width<.40;
            });
            const video = [...r.querySelectorAll('video,[data-testid="video-content"],[data-testid*="video-thumb" i],[aria-label*="play video" i],[aria-label*="download video" i],[data-icon="media-play"],[data-icon="video-play"]')].some(e=>!e.closest('[data-testid*="quoted" i],[data-testid*="reply-preview" i]'));
            const image = [...r.querySelectorAll('img')].some(e=>visible(e) &&
                /^(blob:|data:image\/)/i.test(e.getAttribute('src') || '') &&
                e.clientWidth >= 64 && e.clientHeight >= 64 &&
                !e.closest('[data-testid*="sticker" i],[data-testid*="avatar" i],[data-testid*="quoted" i]'));
            const parts = [...r.querySelectorAll('.selectable-text')].filter(e=>visible(e) &&
                !e.parentElement.closest('.selectable-text,[data-testid*="quoted" i]'));
            const text = parts.map(e=>e.innerText).join('\n').trim().slice(0,16000);
            const kind = voice?'voice':video?'video':image?'image':text?'text':null;
            return {id,kind,text,direction:own&&incoming?'unknown':own?'outgoing':incoming||leftVoice?'incoming':'unknown'};
          });
        }""")


    @staticmethod
    def merge_recent_history(older, newer):
        """Join adjacent DOM windows only when their message identities overlap."""
        o=[r['id'] for r in older]
        n=[r['id'] for r in newer]
        if len(set(o))!=len(o) or len(set(n))!=len(n):
            return None
        for overlap in range(min(len(o),len(n)),0,-1):
            if o[-overlap:]==n[:overlap] and not set(o[:-overlap]).intersection(n):
                return older[:-overlap]+newer
        return None

    def recent(self, name, limit):
        self.open_voice_chat(name)
        self.move_pilot_history(name,False)
        rows=self.recent_snapshot(name)
        # A verified header can be visible before the oldest recent bubbles sync.
        for _ in range(3):
            if len(rows)>=limit: break
            self.page.wait_for_timeout(450)
            self.move_pilot_history(name,False)
            rows=self.recent_snapshot(name)
        deadline=time.monotonic()+6
        for _ in range(7):
            if not rows or len(rows)>=limit or time.monotonic()>=deadline:
                break
            if not self.load_older_pilot_rows(name):
                break
            candidate=self.recent_snapshot(name)
            joined=self.merge_recent_history(candidate,rows)
            if joined is None:
                break
            rows=joined
        self.require_chat(name)
        return [r for r in rows[-limit:] if r['kind']]

    def media(self, name, source_id, kind, where):
        if kind not in EXTENSIONS:
            raise UIError('Unsupported media type')
        try:
            self.require_chat(name)
        except UIError:
            self.open_voice_chat(name)
        # An exact, previously verified media item can be outside the current
        # viewport but inside the same chat's recent history. Never substitute.
        try:
            row=self.message(source_id)
        except UIError:
            self.move_pilot_history(name,False)
            row=None
            for _ in range(8):
                self.require_chat(name)
                try:
                    row=self.message(source_id)
                    break
                except UIError:
                    if not self.load_older_pilot_rows(name):
                        break
            if row is None:
                raise UIError('Original message is not visible')
        self.require_chat(name)
        return self.download_message_media(row,kind,where)

    def open_download_menu(self,row):
        # WhatsApp exposes a bubble's own menu on hover. Right-click is only
        # the fallback for builds without that control.
        voice=row.get_by_role('button',name=re.compile(r'^(?:play|download) voice message',re.I)).filter(visible=True)
        if voice.count()!=1:
            voice=row.locator('[data-icon="audio-play"],[data-icon="ptt"]').filter(visible=True)
        surface=voice if voice.count()==1 else row
        surface.hover(timeout=1400)
        self.page.wait_for_timeout(120)
        options=row.locator('[role="button"], button').filter(visible=True)
        marked=options.filter(has=self.page.locator('[data-icon="down-context"]'))
        labeled=row.get_by_role('button',name=re.compile(r'^(?:message options|message menu|open message menu)$',re.I)).filter(visible=True)
        arrow=row.locator('[data-icon="down-context"]').filter(visible=True)
        targets=marked.or_(labeled)
        if targets.count()==1:
            targets.click(timeout=1400)
        elif targets.count()==0 and arrow.count()==1:
            arrow.click(timeout=1400)
        else:
            self.open_menu(surface)

    def download_action(self):
        menuitem=self.page.get_by_role('menuitem',name='Download',exact=True)
        menu=self.page.locator('[role="menu"], [data-testid*="dropdown" i]')
        exact=menu.get_by_role('button',name='Download',exact=True).or_(
            menu.get_by_text('Download',exact=True))
        icon=self.page.locator('[role="button"],button').filter(
            has=self.page.locator('[data-icon="download"]')).filter(has_text=re.compile(r'^\s*Download\s*$'))
        return menuitem.filter(visible=True),exact.filter(visible=True),icon.filter(visible=True)

    def dismiss_stale_download_menu(self,actions):
        # Click inert space inside the conversation, never a message or
        # control. Escape may close the entire chat when the menu is gone.
        point=self.page.locator('#main').evaluate(r"""root=>{
          const r=root.getBoundingClientRect();
          const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right);
          const top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
          if(right-left<40||bottom-top<40)return null;
          const blocked='header,footer,[data-id],button,a,input,textarea,label,[role="button"],[role="link"],[role="menu"],[role="menuitem"],[role="dialog"],[aria-modal="true"],[tabindex],[contenteditable]';
          for(const px of [.04,.09,.96,.90,.45,.55])
            for(const py of [.35,.55,.73,.22,.83]){
              const x=left+(right-left)*px,y=top+(bottom-top)*py;
              const hit=document.elementFromPoint(x,y);
              if(hit&&root.contains(hit)&&!hit.closest(blocked))return {x,y};
            }
          return null;
        }""",timeout=1200)
        if point is None:
            return False
        self.page.mouse.click(point['x'],point['y'])
        end=time.monotonic()+1.2
        while time.monotonic()<end:
            if not any(a.count() for a in actions):
                return True
            self.page.wait_for_timeout(100)
        return False

    def download_video_viewer(self,row,where):
        # Modern WhatsApp video menus may omit Download. The verified video
        # bubble opens a dedicated viewer with its own download control.
        menus=self.page.get_by_role('menu').filter(visible=True)
        if menus.count() and not self.dismiss_stale_download_menu((menus,)):
            if menus.count()!=1: raise UIError('A previous download menu is still open')
            try: menus.press('Escape',timeout=1200)
            except Exception: raise UIError('A previous download menu is still open') from None
            if menus.count() or row.count()!=1: raise UIError('A previous download menu is still open')
        candidates=row.locator('[data-testid="video-content"],[data-testid*="video-thumb" i]').filter(visible=True)
        if candidates.count()!=1 or not candidates.evaluate(r"e=>!e.closest('[data-testid*=\"quoted\" i],[data-testid*=\"reply-preview\" i]')"):
            raise UIError('Verified video viewer is unavailable')
        viewers=self.page.locator('[role="dialog"],[data-testid*="media-viewer" i]').filter(visible=True)
        if viewers.count():
            raise UIError('A previous media viewer is still open')
        try: candidates.click(timeout=2000)
        except Exception: raise UIError('Verified video viewer could not be opened') from None
        end=time.monotonic()+8
        while time.monotonic()<end:
            if viewers.count()==1:
                viewer=viewers
                # Bind the action to the newly opened viewer only.
                labeled=viewer.get_by_role('button',name='Download',exact=True).filter(visible=True)
                titled=viewer.locator('[title="Download" i],[aria-label="Download" i]').filter(visible=True)
                icon=viewer.locator('button,[role="button"]').filter(has=self.page.locator('[data-icon="download"]')).filter(visible=True)
                controls=labeled.or_(titled).or_(icon)
                if controls.count()==1:
                    try:
                        with self.page.expect_download(timeout=12000) as info:
                            controls.click(timeout=2000)
                        return self.save_message_download(info.value,'video',where)
                    except UIError: raise
                    except Exception: raise UIError('WhatsApp did not start the video viewer download') from None
                if controls.count()>1: raise UIError('Video viewer download control was ambiguous')
            if viewers.count()>1: raise UIError('Video viewer was ambiguous')
            self.page.wait_for_timeout(150)
        summary=self.page.locator('body').evaluate(r"""body=>{
          const visible=e=>!!e.getClientRects().length;
          return {dialogs:[...body.querySelectorAll('[role="dialog"]')].filter(visible).length,
                  videoTags:[...body.querySelectorAll('video')].filter(visible).length,
                  downloadButtons:[...body.querySelectorAll('[aria-label="Download" i],[title="Download" i],[data-icon="download"]')].filter(visible).length,
                  viewerMarkers:[...new Set([...body.querySelectorAll('[data-testid]')].filter(visible).map(e=>e.getAttribute('data-testid')).filter(s=>/^(?:media|video)[a-z0-9_-]*(?:viewer|player|modal|download|header|toolbar)[a-z0-9_-]*$/i.test(s||'')))].slice(0,12)};
        }""")
        print('Walter video viewer diagnostic:',json.dumps(summary),flush=True)
        raise UIError('WhatsApp did not offer Download in the verified video viewer')

    def download_message_media(self, row, kind, where):
        if kind == 'video':
            loader=row.get_by_role('button',name=re.compile(r'^download video(?: message)?$',re.I)).filter(visible=True)
            if loader.count()==1 and loader.evaluate(r"e=>!e.closest('[data-testid*=\"quoted\" i],[data-testid*=\"reply-preview\" i]')"):
                # Some WhatsApp builds load the video in the bubble instead of
                # starting a browser download. Never click Play or a quote.
                try:
                    with self.page.expect_download(timeout=3000) as info:
                        loader.click(timeout=1800)
                except Exception:
                    pass  # Continue with the exact bubble's menu.
                else:
                    return self.save_message_download(info.value,kind,where)
            # The current video-content layout does not expose Download in
            # its message context menu; invoke the exact viewer directly.
            if row.locator('[data-testid="video-content"]').filter(visible=True).count()==1:
                return self.download_video_viewer(row,where)
        if kind == 'voice':
            loader = row.get_by_role('button', name=re.compile(r'^download voice message$',re.I))
            if loader.count()==1 and loader.is_visible():
                try: loader.click(timeout=1800)
                except Exception: raise UIError('Voice readiness control was unavailable') from None
        for attempt in range(2):
            actions=self.download_action()
            if any(a.count() for a in actions) and not self.dismiss_stale_download_menu(actions):
                raise UIError('A previous download menu is still open')
            try: self.open_download_menu(row)
            except Exception:
                if kind=='video': return self.download_video_viewer(row,where)
                raise UIError('Message menu could not be opened') from None
            # Don't freeze the selector before WhatsApp renders the menu.
            # Prefer the semantic action; never search message text globally.
            action=None
            end=time.monotonic()+2.2
            while time.monotonic()<end:
                for option in actions:
                    n=option.count()
                    if n==1:
                        action=option
                        break
                    if n>1:
                        raise UIError('Download menu was ambiguous')
                if action is not None: break
                self.page.wait_for_timeout(115)
            if action is None:
                if kind=='video': return self.download_video_viewer(row,where)
                if attempt: raise UIError('WhatsApp did not offer Download for this message')
                continue
            try:
                with self.page.expect_download(timeout=12000 if kind=='video' else 5500) as info:
                    action.click(timeout=1500)
                d = info.value
            except Exception:
                raise UIError('WhatsApp did not start the download')
            return self.save_message_download(d,kind,where)

    def save_message_download(self,d,kind,where):
        ext = Path(d.suggested_filename).suffix.lower()
        dst=None
        try:
            if ext not in EXTENSIONS[kind]:
                raise UIError('Unsupported downloaded file type')
            dst=where.with_suffix(ext)
            try: d.save_as(str(dst))
            except Exception: raise UIError('Browser could not save the downloaded file') from None
            if not 0 < dst.stat().st_size <= FILE_LIMIT:
                raise UIError('Downloaded file is empty or exceeds 25 MiB')
            return dst
        except Exception:
            if dst is not None: dst.unlink(missing_ok=True)
            raise
        finally:
            try: d.delete()
            except Exception: pass

    def latest_incoming_voice(self, name, where):
        # Keep preparation and both identity checks in the same owned browser call.
        self.select_chat(name)
        self.require_chat(name)
        rows=self.pilot_window(name)
        notes=[r.get('id') for r in rows if r.get('voice')]
        if not notes:
            raise UIError('No incoming voice note is visible')
        source=notes[-1]
        if (not isinstance(source,str) or not re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII)
                or sum(r.get('id')==source for r in rows)!=1):
            raise UIError('Voice message identity could not be verified')
        self.message(source)
        try:
            path=self.voice(name,source,where)
        except UIError:
            raise
        except Exception:
            raise UIError('Verified voice note could not be downloaded')
        self.require_chat(name)
        return source,path

    def move_pilot_history(self, name, older):
        self.require_chat(name)
        # Scroll only the message pane. Never use page-wide keyboard input.
        moved=self.page.locator('#main').evaluate("""(root,older)=>{
          const rows=[...root.querySelectorAll('[data-id]')].filter(e=>!e.parentElement.closest('[data-id]'));
          if (!rows.length) return false;
          for (let e=rows[0].parentElement;e && root.contains(e);e=e.parentElement) {
            if (!e.contains(rows.at(-1)) ||
                !/^(auto|scroll)$/.test(getComputedStyle(e).overflowY) ||
                e.scrollHeight <= e.clientHeight + 1) continue;
            const before=e.scrollTop;
            const reversed=before<0 || getComputedStyle(e).flexDirection==='column-reverse';
            const delta=Math.max(1,Math.floor(e.clientHeight*.8));
            e.scrollTop=older ? before-delta : (reversed ? 0 : e.scrollHeight);
            return Math.abs(e.scrollTop-before)>1;
          }
          return false;
        }""",older)
        if moved:
            self.page.wait_for_timeout(650)
        return moved

    def load_older_pilot_rows(self, name):
        return self.move_pilot_history(name,True)

    def latest_pilot_window(self, name):
        # Chat header can appear before cloud history and voice controls.
        # Let the message pane settle before treating its tail as the newest.
        self.move_pilot_history(name,False)
        rows=self.pilot_window(name)
        deadline=time.monotonic()+2.5
        for _ in range(5):
            if time.monotonic()>=deadline:
                break
            self.page.wait_for_timeout(440)
            self.move_pilot_history(name,False)
            newer=self.pilot_window(name)
            stable=newer==rows and sum(bool(r.get('voice')) for r in newer)>=2
            rows=newer
            if stable:
                break
        return rows

    def open_voice_chat(self, name):
        try:
            self.select_chat(name)
        except UIError as exc:
            if str(exc) not in {'Selected chat header could not be verified:main_missing',
                                'Selected chat header could not be verified:empty_main'}:
                raise
            try:
                recovered=self.pilot_search_chat(name)
            except Exception:
                recovered=False
            if not recovered:
                raise UIError('WhatsApp search could not open the verified pilot chat') from None
        self.require_chat(name)

    def latest_voice_selection(self, name, count, canonical):
        def normalized(value):
            return ''.join(c for c in unicodedata.normalize('NFD',value.casefold()) if not unicodedata.combining(c))
        if type(count) is not int or not 1 <= count <= 20 or normalized(name)!=normalized(canonical):
            raise UIError('Voice message identity could not be verified')
        self.open_voice_chat(name)
        rows=self.latest_pilot_window(name)
        latest=[r['id'] for r in rows]
        if latest and sum(bool(r.get('voice')) for r in rows)<count:
            until=time.monotonic()+7
            for _ in range(9):
                if time.monotonic()>=until or not self.load_older_pilot_rows(name):
                    break
                candidate=self.pilot_window(name)
                ids=[r['id'] for r in candidate]
                # Never fill a gap with newly scrolled rows that do not
                # preserve the whole previously verified window.
                if ids[-len(latest):]!=latest:
                    break
                rows=candidate
                latest=ids
                if sum(bool(r.get('voice')) for r in rows)>=count:
                    break
        notes=[r['id'] for r in rows if r.get('voice')][-count:]
        if not notes:
            raise UIError('No incoming voice notes loaded')
        if len(set(notes))!=len(notes) or any(latest.count(source)!=1 for source in notes):
            raise UIError('Voice message identity could not be verified')
        return rows,notes

    def voice_selection_details(self,name,notes,include_context=False,*,text_count=None):
        self.require_chat(name)
        details=self.page.locator('#main').evaluate(r"""(root,{notes,include_context,text_count})=>{
          const rows=[...root.querySelectorAll('[data-id]')].filter(el=>!el.parentElement.closest('[data-id]'));
          const rowid=row=>row.getAttribute('data-id');
          if(notes.some(n=>rows.filter(r=>rowid(r)===n).length!==1)) return null;
          const idx=notes.map(n=>rows.findIndex(r=>rowid(r)===n));
          if(idx.some((x,i)=>i>0&&idx[i-1]>=x)) return null;
          const excluded='[data-testid*="quoted" i],[data-testid*="reply-preview" i],[data-testid*="quoted-message" i]';
          const present=e=>e.getClientRects().length&&!e.closest(excluded);
          const clock=/(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[AP]M)?/i;
          const clockOnly=new RegExp('^'+clock.source+'$','i');
          const date=/\d{1,4}[./-]\d{1,2}[./-]\d{1,4}/;
          const dateTime=new RegExp('^(?:'+clock.source+'\\s*,\\s*'+date.source+'|'+date.source+'\\s*,?\\s*'+clock.source+')$','i');
          function time(row){
            const values=[...row.querySelectorAll('[data-pre-plain-text]')];
            if(row.hasAttribute('data-pre-plain-text')) values.unshift(row);
            const exact=new Set();
            for(const e of values.filter(present)){
              const match=/^\[([^\]\r\n]{1,120})\]/.exec(e.getAttribute('data-pre-plain-text')||'');
              const shown=match?.[1].trim();
              if(shown&&dateTime.test(shown)) exact.add(shown);
            }
            if(exact.size>1) return undefined;
            if(exact.size===1) return [...exact][0];
            for(const e of row.querySelectorAll('[data-testid="msg-meta"] span,[data-testid="msg-time"],[data-testid="msg-meta"] time')){
              const text=e.innerText?.trim();
              if(present(e)&&text&&clockOnly.test(text)) exact.add(text);
            }
            return exact.size===1?[...exact][0]:undefined;
          }
          // WhatsApp's message row IDs can carry the chat address. Check only
          // the chat-address field, not a quoted sender or participant ID.
          const addresses=new Set(rows.flatMap(r=>{
            const match=/^(?:true|false)_([^_]+@[^_]+)_/i.exec(rowid(r)||'');
            return match?[match[1].toLowerCase()]:[];
          }));
          const directChat=addresses.size===1 &&
            /^[0-9]+(?::[0-9]+)?@(?:c\.us|s\.whatsapp\.net|lid)$/i.test([...addresses][0]);
          function alignedDirection(row,parts){
            const pane=root.getBoundingClientRect(), rowRect=row.getBoundingClientRect();
            if(!Number.isFinite(pane.width)||pane.width<200||!rowRect.height) return 'unknown';
            const lane=rowRect.width>=pane.width*.75?rowRect:pane;
            const boxes=new Set();
            if(lane===pane) boxes.add(row);
            for(const part of parts){
              for(let p=part.parentElement;p&&p!==row;p=p.parentElement){
                if(present(p)) boxes.add(p);
              }
            }
            const options=[...boxes].map(el=>el.getBoundingClientRect()).filter(r=>
              r.height>0&&r.width>=24&&r.width<=lane.width*.92&&
              r.left>=lane.left-2&&r.right<=lane.right+2).sort((a,b)=>b.width-a.width);
            if(!options.length) return 'unknown';
            const bubble=options[0], left=bubble.left-lane.left, right=lane.right-bubble.right;
            if(Math.min(left,right)>lane.width*.24||Math.abs(left-right)<Math.max(24,lane.width*.11))
              return 'unknown';
            return left<right?'incoming':'outgoing';
          }
          const groupAddress=[...addresses].some(a=>/@g\.us$/i.test(a));
          const textSelector='.selectable-text,[data-testid="selectable-text"]';
          const messageParts=row=>[...row.querySelectorAll(textSelector)].filter(e=>
            present(e)&&!e.parentElement.closest(textSelector));
          function explicitDirection(row){
            const id=rowid(row)||'';
            const marker=s=>[...row.querySelectorAll(s)].some(present);
            const ancestor=s=>{const e=row.closest(s);return !!e&&root.contains(e)&&present(e);};
            const own=id.startsWith('true_')||ancestor('.message-out')||marker('.message-out,[data-icon="tail-out"]');
            const incoming=id.startsWith('false_')||ancestor('.message-in')||marker('.message-in,[data-icon="tail-in"]');
            return own&&incoming?'unknown':own?'outgoing':incoming?'incoming':null;
          }
          let corroborated;
          function canUseAlignment(){
            if(directChat) return true;
            if(groupAddress||addresses.size) return false;
            if(corroborated!==undefined) return corroborated;
            // Some Web layouts expose no chat address. For direction only,
            // calibrate against explicitly incoming and outgoing text bubbles
            // in the same verified pane. This does not identify a group author.
            const sides=new Set();
            for(const row of rows){
              const given=explicitDirection(row);
              if(!given||given==='unknown') continue;
              const rendered=alignedDirection(row,messageParts(row));
              if(rendered==='unknown') continue;
              if(rendered!==given) return corroborated=false;
              sides.add(given);
            }
            return corroborated=sides.size===2;
          }
          function textMessage(row,textOnly) {
            const media='audio,video,[aria-label*="voice message" i],[data-icon="ptt"],[data-icon*="audio-play"],[data-testid*="media-caption" i]';
            const extra=',[aria-label*="play video" i],[data-icon="video-play"],[data-testid*="image-thumb" i],[data-testid*="video-thumb" i],[data-testid*="sticker" i],[data-testid*="document-thumb" i]';
            if([...row.querySelectorAll(media+(textOnly?extra:''))].some(present)) return null;
            if(textOnly && [...row.querySelectorAll('img[src^="blob:"],img[src^="data:image/"]')].some(e=>
                present(e)&&e.clientWidth>=64&&e.clientHeight>=64&&!e.closest('[data-testid*="avatar" i]'))) return null;
            const parts=messageParts(row);
            const text=parts.map(e=>e.innerText).join('\n').trim();
            if(!text) return null;
            const sent_at=time(row);
            // No geometry override for explicit or conflicting direction.
            const direction=explicitDirection(row)??(canUseAlignment()?alignedDirection(row,parts):'unknown');
            return {text,direction,...(sent_at?{sent_at}:{})};
          }
          if(text_count!==null){
            const verified=rows.filter(r=>/^[A-Za-z0-9_@.:+\-]{1,300}$/.test(rowid(r)||''));
            // The message pane may render newest-first DOM in reverse flex order.
            const positions=verified.map(el=>({el,rect:el.getBoundingClientRect()}));
            if(positions.every(({rect})=>rect.height>0) &&
               new Set(positions.map(({rect})=>rect.top)).size===positions.length)
              verified.splice(0,verified.length,...positions.sort((a,b)=>a.rect.top-b.rect.top).map(({el})=>el));
            const ids=verified.map(rowid), entries=[], message_ids=[];
            if(new Set(ids).size!==ids.length) return null;
            let truncated=false, used=0;
            for(let i=verified.length-1;i>=0&&entries.length<text_count;i--){
              const m=textMessage(verified[i],true);
              if(!m) continue;
              if(m.text.length>4000){m.text=Array.from(m.text).slice(0,2000).join('');truncated=true;}
              const size=new TextEncoder().encode(JSON.stringify(m)).length;
              if(used+size>50000){truncated=true;break;}
              used+=size;
              entries.push(m);
              message_ids.push(ids[i]);
            }
            return {ids,messages:entries.reverse(),message_ids:message_ids.reverse(),truncated};
          }
          const timestamps=idx.map(i=>time(rows[i])||null);
          const context=[];
          let context_truncated=false, text_size=0;
          if(include_context) for(let slot=0;slot<idx.length-1;slot++){
            for(const row of rows.slice(idx[slot]+1,idx[slot+1])){
              const m=textMessage(row,false);
              if(!m) continue;
              if(context.length>=200||m.text.length>4000||text_size+m.text.length>10000){
                context_truncated=true;
                continue;
              }
              text_size+=m.text.length;
              context.push({after_note_position:slot+1,...m});
            }
          }
          return {timestamps,context,context_truncated};
        }""",{'notes':notes,'include_context':include_context,'text_count':text_count})
        self.require_chat(name)
        if details is None:
            raise UIError('Voice message identity could not be verified')
        if self.timezone_id:
            zone=self.timezone_id
        else:
            zone=None
        if 'timestamps' in details:
            details['timestamps']=[verified_sent_fields(stamp,zone) for stamp in details['timestamps']]
        for entry in details.get('messages',[])+details.get('context',[]):
            entry.update(verified_sent_fields(entry.pop('sent_at',None),zone))
        return details

    def settled_text_tail(self,name,count):
        """Wait for the latest rendered rows and their text to stop changing."""
        start=time.monotonic()
        stable_since=start
        window=None
        # A non-empty pane is not proof that the latest history has hydrated.
        for attempt in range(11):
            self.move_pilot_history(name,False)
            current=self.voice_selection_details(name,[],text_count=count)
            now=time.monotonic()
            if current!=window:
                stable_since=now
            window=current
            if window['ids'] and now-start>=1.8 and now-stable_since>=1.05 and now-start<=4.5:
                return window,True
            if now-start>=4.5 or attempt==10:
                break
            self.page.wait_for_timeout(225)
        return window,False

    def latest_text_messages(self,name,count):
        if type(count) is not int or not 1<=count<=50:
            raise UIError('Invalid message count')
        self.open_voice_chat(name)
        window, settled=self.settled_text_tail(name,count)
        if not settled:
            return {'messages':window['messages'],'truncated':True}
        until=time.monotonic()+7
        for _ in range(9):
            if not window['ids'] or len(window['messages'])>=count or window['truncated'] or time.monotonic()>=until:
                break
            if not self.load_older_pilot_rows(name):
                break
            candidate=self.voice_selection_details(name,[],text_count=count)
            if candidate['ids'][-len(window['ids']):]!=window['ids']:
                break
            # Scrolling can unrender the contents of a newer row while
            # leaving its ID mounted. Keep text already verified in place.
            by_id=dict(zip(candidate['message_ids'],candidate['messages']))
            by_id.update(zip(window['message_ids'],window['messages']))
            message_ids=[]; messages=[]; used=0
            truncated=window['truncated'] or candidate['truncated']
            for ident in reversed(candidate['ids']):
                if ident not in by_id:
                    continue
                message=by_id[ident]
                size=len(json.dumps(message,ensure_ascii=False,separators=(',',':')).encode('utf-8'))
                if used+size>50000:
                    truncated=True
                    break
                message_ids.append(ident)
                messages.append(message)
                used+=size
                if len(messages)>=count:
                    break
            window={'ids':candidate['ids'],'message_ids':message_ids[::-1],
                    'messages':messages[::-1],'truncated':truncated}
        self.require_chat(name)
        return {k:window[k] for k in ('messages','truncated')}

    def latest_voice_target(self,name,canonical):
        _,notes=self.latest_voice_selection(name,1,canonical)
        source=notes[0]
        self.message(source)
        details=self.voice_selection_details(name,notes)
        return {'source_id':source,'message_id':'walter-msg:'+hashlib.sha256((canonical+'\0'+source).encode()).hexdigest(),
                **details['timestamps'][0]}

    def latest_voice_batch(self,name,count,where,canonical):
        rows,notes=self.latest_voice_selection(name,count,canonical)
        details=self.voice_selection_details(name,notes,include_context=True)
        slots=self.download_pilot_slots(name,canonical,notes,where,deadline=time.monotonic()+72)
        for slot,fields in zip(slots,details['timestamps']):
            slot.update(fields)
        return {'slots':slots,'context':details['context'],'context_truncated':details['context_truncated']}

    def voice_pair(self, name, anchor, where, canonical=None):
        canonical=canonical or name
        def normalized(s):
            return ''.join(c for c in unicodedata.normalize('NFD',s.casefold()) if not unicodedata.combining(c))
        if normalized(name)!=normalized(canonical):
            raise UIError('Voice message identity could not be verified')
        if anchor is not None and not re.fullmatch(r'[a-f0-9]{64}',anchor):
            raise UIError('Invalid voice anchor')
        self.open_voice_chat(name)
        if anchor is None:
            rows=self.latest_pilot_window(name)
        else:
            rows=self.pilot_window(name)
        initial_ids=[r['id'] for r in rows]
        if anchor is None:
            notes=[r['id'] for r in rows if r.get('voice')]
            if initial_ids and len(notes)<2:
                deadline=time.monotonic()+4
                for _ in range(5):
                    if time.monotonic()>=deadline or not self.load_older_pilot_rows(name):
                        break
                    candidate=self.pilot_window(name)
                    ids=[r['id'] for r in candidate]
                    if ids[-len(initial_ids):]!=initial_ids:
                        break
                    rows=candidate
                    notes=[r['id'] for r in rows if r.get('voice')]
                    if len(notes)>=2:
                        break
            if len(notes)<2:
                raise UIError('No incoming voice notes loaded' if not notes else 'Only one incoming voice note loaded')
            return self.download_pilot_pair(name, canonical, rows, notes[-2:], where)
        def anchor_hits(window):
            # The supplied digest identifies an already verified voice note, even
            # if that older row no longer renders its voice controls.
            return [i for i,r in enumerate(window) if
                    hashlib.sha256((canonical+'\0'+r['id']).encode()).hexdigest()==anchor]
        hits=anchor_hits(rows)
        if initial_ids and not hits:
            deadline=time.monotonic()+4
            for _ in range(5):
                if time.monotonic()>=deadline or not self.load_older_pilot_rows(name):
                    break
                candidate=self.pilot_window(name)
                ids=[r['id'] for r in candidate]
                # Require the original latest window intact, in order. Never
                # assume two notes are the full set across a virtualization gap.
                if ids[-len(initial_ids):]!=initial_ids:
                    break
                rows=candidate
                hits=anchor_hits(rows)
                if hits:
                    break
        if len(hits)!=1:
            raise UIError('Previous voice note is not uniquely visible')
        notes=[r['id'] for r in rows[hits[0]+1:] if r.get('voice')]
        return self.download_pilot_pair(name, canonical, rows, notes, where)

    def wait_for_frozen_voice(self,name,source):
        rows=self.latest_pilot_window(name)
        for attempt in range(4):
            hits=[r for r in rows if r.get('id')==source]
            if len(hits)==1 and hits[0].get('voice'):
                return
            if len(hits)>1 or attempt==3:
                break
            if not self.load_older_pilot_rows(name):
                break
            rows=self.pilot_window(name)
        raise UIError('Original message is not visible')

    def download_pilot_pair(self, name, canonical, rows, notes, where):
        if len(notes)!=2 or len(set(notes))!=2 or any(
                sum(r.get('id')==source for r in rows)!=1 for source in notes):
            raise UIError('Exactly two new incoming voice notes were not verified')
        return self.download_pilot_slots(name, canonical, notes, where)

    def download_pilot_slots(self,name,canonical,notes,where,deadline=None):
        result=[]
        for i,source in enumerate(notes):
            item={'message_id':'walter-msg:'+hashlib.sha256((canonical+'\0'+source).encode()).hexdigest(), 'ext':None,'source_id':source}
            if deadline is not None and time.monotonic()>=deadline:
                item['failure_reason']='download_unknown'
                result.append(item)
                continue
            self.require_chat(name)
            try:
                slot=where.with_name(where.name+'-'+str(i))
                try:
                    path=self.voice(name,source,slot)
                except UIError as exc:
                    if str(exc)!='A previous download menu is still open':
                        raise
                    # After an earlier successful download leaves a sticky
                    # menu, reopen only the verified chat and exact frozen
                    # message. Never reuse the old Download item.
                    self.park()
                    self.prepare_action()
                    self.select_chat(name)
                    self.require_chat(name)
                    self.wait_for_frozen_voice(name,source)
                    path=self.voice(name,source,slot)
                item['ext']=path.suffix
            except Exception as exc:
                stages={'Original message is not visible':'message_not_visible',
                        'Voice readiness control was unavailable':'readiness_control',
                        'Message menu could not be opened':'menu_open_failed',
                        'WhatsApp did not offer Download for this message':'download_not_offered',
                        'A previous download menu is still open':'menu_stale',
                        'Download menu was ambiguous':'menu_ambiguous',
                        'WhatsApp did not start the download':'download_not_started',
                        'Unsupported downloaded file type':'download_type',
                        'Browser could not save the downloaded file':'download_save_failed',
                        'Downloaded file is empty or exceeds 25 MiB':'download_size'}
                item['failure_reason']=stages.get(str(exc),'download_unknown')
            result.append(item)
        self.require_chat(name)
        return result

    def send(self,name,body,reply_id):
        stage = 'select_chat'

        def mark(value):
            nonlocal stage
            stage = value

        try:
            self._send(name,body,reply_id,mark)
        except Exception as exc:
            detail = str(exc) if isinstance(exc, UIError) else 'WhatsApp send could not be verified'
            raise SendUIError(stage,detail) from exc

    def open_reply_preview(self,name,reply_id,mark,observe=None):
        mark('reply_target')
        row=self.message(reply_id)
        mark('reply_menu')
        visible_menu=self.page.get_by_role('menu').filter(visible=True)
        if visible_menu.count()!=0:
            raise UIError('Existing menu prevents a verified reply')
        if observe is not None:
            observe['trigger_attempted']=True
        self.open_download_menu(row)
        reply=visible_menu.get_by_text('Reply',exact=True).filter(visible=True)
        try:
            reply.wait_for(state='visible',timeout=2500)
            if reply.count()!=1:
                raise UIError('Could not verify one reply menu action')
            if visible_menu.count()!=1:
                # WhatsApp may expose two menu containers for one bubble menu.
                # In that case require one actual Reply menuitem, never a label
                # elsewhere on the page or a guess among multiple controls.
                action=visible_menu.get_by_role('menuitem',name='Reply',exact=True).filter(visible=True)
                if action.count()!=1 or self.page.get_by_role('menuitem',name='Reply',exact=True).filter(visible=True).count()!=1:
                    raise UIError('Could not verify one reply menu action')
                reply=action
        finally:
            if observe is not None:
                observe['semantic_menu_count']=visible_menu.count()
                observe['semantic_reply_count']=reply.count()
                dropdown=self.page.locator('[data-testid*="dropdown" i]').filter(visible=True)
                observe['dropdown_reply_count']=dropdown.get_by_text('Reply',exact=True).filter(visible=True).count()
                observe['reply_menuitem_count']=self.page.get_by_role('menuitem',name='Reply',exact=True).filter(visible=True).count()
        self.require_chat(name)
        mark('quote_preview')
        if observe is not None:
            observe['reply_click_started']=True
        try:
            reply.click(timeout=1600)
            if observe is not None:
                observe['reply_click_returned']=True
            preview=self.reply_cancel_button()
            preview.wait_for(state='visible',timeout=2500)
        finally:
            if observe is not None:
                observe['quote_controls']=self.quote_control_diagnostic()
        if preview.count()!=1:
            raise UIError('Quoted reply preview is not confirmed')
        return preview

    def quote_control_diagnostic(self):
        try:
            return self.page.locator('#main').evaluate(r'''root=>{
              const e=root.querySelector('footer [contenteditable="true"]');
              const f=root.querySelector('footer');
              const all=[...root.querySelectorAll('[data-testid],[data-icon],[aria-label],[title]')];
              const isVisible=n=>n.getClientRects().length && getComputedStyle(n).visibility==='visible';
              const small=/^[a-z0-9_-]{1,45}$/i;
              const keys=/reply|quot|cancel|close|^x$|^x-alt$/i;
              return {menu_items:[...root.querySelectorAll('[role="menuitem"]')].filter(isVisible).length,
                footer:!!f, editor:!!e, controls:all.filter(n=>isVisible(n) && !n.closest('[data-id]') &&
                  ((f && f.contains(n)) || n.matches('[data-testid*="reply" i],[data-testid*="quot" i]')))
                  .map(n=>({in_footer:!!f?.contains(n),role:n.getAttribute('role') ==='button' || n.tagName==='BUTTON',
                    testid:[n.getAttribute('data-testid')].filter(x=>x&&small.test(x)&&keys.test(x))[0]||null,
                    icon:[n.getAttribute('data-icon')].filter(x=>x&&small.test(x)&&keys.test(x))[0]||null,
                    label:[n.getAttribute('aria-label'),n.getAttribute('title')].find(x=>x&&/^(?:cancel|close)(?: (?:reply|quote))?$/i.test(x))||null}))
                  .filter(x=>x.testid||x.icon||x.label).slice(0,20)};
            }''',timeout=1200)
        except Exception:
            return {'unavailable':True}

    def reply_cancel_button(self):
        footer=self.page.locator('#main footer')
        legacy=footer.get_by_role('button',name=re.compile(r'^Cancel reply$',re.I))
        # Current WhatsApp labels the button only "Cancel". Treat that as
        # quote-specific only when the same footer visibly contains a quote.
        quote=footer.filter(has=self.page.locator('[data-testid="quoted-message"]').filter(visible=True))
        modern=quote.get_by_role('button',name='Cancel',exact=True)
        return legacy.or_(modern).filter(visible=True)

    def probe_reply_preview(self,name,reply_id):
        # Local maintenance only. Never type, enqueue, or send anything.
        result={'stage':'select_chat','preview':False,'cancelled':False}
        own_preview_attempt=False
        def mark(stage):
            nonlocal own_preview_attempt
            result['stage']=stage
            own_preview_attempt=stage=='quote_preview'
        try:
            self.select_chat(name)
            self.require_chat(name)
            mark('composer_check')
            editor=self.page.locator('#main footer [contenteditable="true"]')
            if editor.count()!=1 or editor.inner_text(timeout=1200).strip() or self.reply_cancel_button().count():
                return result
            self.open_reply_preview(name,reply_id,mark,result)
            result['preview']=True
        except Exception:
            # Only safe stage names and counts leave the browser.
            pass
        finally:
            if own_preview_attempt:
                try:
                    self.require_chat(name)
                    cancel=self.reply_cancel_button()
                    if cancel.count()==1:
                        cancel.click(timeout=1200)
                        cancel.wait_for(state='hidden',timeout=1200)
                        result['cancelled']=True
                except Exception:
                    pass
        return result

    def _send(self,name,body,reply_id,mark):
        self.select_chat(name)
        self.require_chat(name)
        mark('composer_check')
        editor=self.page.locator('#main footer [contenteditable="true"]')
        if editor.count()!=1 or editor.inner_text().strip():
            raise UIError('Composer unavailable or contains a draft')
        if reply_id:
            preview=self.open_reply_preview(name,reply_id,mark)
        editor=self.page.locator('#main footer [contenteditable="true"]')
        if editor.count()!=1 or editor.inner_text().strip():
            raise UIError('Composer unavailable or contains a draft')
        mark('prepare_text')
        editor.fill(body)
        # Snapshot message identities, not DOM counts, which can stay constant
        # when WhatsApp virtualizes older bubbles as a new one appears.
        read_rows = r"""root => [...root.querySelectorAll('[data-id]')].filter(row =>
          !row.parentElement.closest('[data-id]') &&
          /^[A-Za-z0-9_@.:+\-]{1,300}$/.test(row.getAttribute('data-id') || '') &&
          row.getClientRects().length)
        """
        before = self.page.locator('#main').evaluate(
            f'root => ({read_rows})(root).map(row => row.getAttribute("data-id"))')
        self.require_chat(name)
        if editor.inner_text().replace('\r\n','\n')!=body.replace('\r\n','\n'):
            raise UIError('Composer does not contain the exact approved text')
        if reply_id and preview.count()!=1:
            raise UIError('Quoted reply preview disappeared before sending')
        mark('send_pressed')
        editor.press('Enter')
        mark('verify_delivery')
        # A cleared composer alone is not proof. Require a new outgoing row
        # with the exact body. Never click or send a second time on timeout.
        self.page.wait_for_function(f"""({{before,body}}) => {{
          const root=document.querySelector('#main');
          const editor=root?.querySelector('footer [contenteditable="true"]');
          if (!editor || editor.innerText.trim()) return false;
          const rows=({read_rows})(root);
          const lastOld=rows.findLastIndex(row=>before.includes(row.getAttribute('data-id')));
          if (before.length && lastOld<0) return false;
          const row=rows.at(-1);
          if (!row || rows.length-1<=lastOld) return false;
          const id=row.getAttribute('data-id');
          // Current WhatsApp builds can use opaque IDs with no direction
          // prefix and test IDs rather than the old bubble/text classes.
          const chromeOnly = e => !e.closest('[data-testid*="quoted" i], [data-testid*="reply-preview" i], [data-pre-plain-text]');
          const marker = selector => [...row.querySelectorAll(selector)].some(chromeOnly);
          const incoming = id.startsWith('false_') || row.matches('.message-in') ||
              row.querySelector('.message-in') || marker('[data-icon="tail-in"]');
          const meta = [...row.querySelectorAll('[data-testid="msg-meta"] [aria-label], [data-testid="msg-meta"][aria-label]')];
          const sentState = meta.some(e=>chromeOnly(e) &&
              /^(?:sent|delivered|read)$/i.test((e.getAttribute('aria-label') || '').trim()));
          const outgoing = id.startsWith('true_') || row.matches('.message-out') ||
              row.querySelector('.message-out') || sentState ||
              marker('[data-testid="msg-meta"] [data-icon="msg-check"], [data-testid="msg-meta"] [data-icon="msg-dblcheck"]');
          if (before.includes(id) || incoming || !outgoing) return false;
          const textSelector='.selectable-text,[data-testid="selectable-text"]';
          const parts=[...row.querySelectorAll(textSelector)].filter(e=>
            e.getClientRects().length &&
            !e.closest('[data-testid*="quoted" i], [data-testid*="reply-preview" i]') &&
            !e.parentElement.closest(textSelector));
          return parts.map(e=>e.innerText).join('\\n').replace(/\\r\\n/g,'\\n')===body.replace(/\\r\\n/g,'\\n');
        }}""",arg={'before':before,'body':body},timeout=9000)
        self.require_chat(name)
