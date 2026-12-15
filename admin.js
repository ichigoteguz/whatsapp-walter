'use strict';
const el=id=>document.getElementById(id);
let qrUrl='', pairExpiry, loginViewRequest=0, keyExpiry, defaultAgentChat='', chatLimit=5, chatNames=[], catalogBusy=false;
const issueStatus=t=>{el('issueStatus').textContent=t;el('keyDialogStatus').textContent=t};
function clearIssued(){
  clearTimeout(keyExpiry);el('issued').textContent='';el('copyKey').hidden=true;
}
const status=t=>el('status').textContent=t;
async function api(path,method='GET',body,key) {
  const headers={};
  if(key) headers.Authorization='Bearer '+key;
  if(body!==undefined) headers['Content-Type']='application/json';
  const r=await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body),cache:'no-store'});
  if(!r.ok) {
    const d=await r.json().catch(()=>({}));
    if(r.status===401) locked();
    throw Error(d.error||('Request failed ('+r.status+')'));
  }
  return r.json();
}
function button(name,fn) {
  const b=document.createElement('button'); b.type='button'; b.textContent=name; b.onclick=action(fn);return b;
}
function action(fn) {
  return async()=>{try{await fn()}catch(e){status(e.message)}};
}
function clearPair() {
  loginViewRequest++; clearTimeout(pairExpiry); el('loginView').hidden=true;
  el('qr').removeAttribute('src'); if(qrUrl){URL.revokeObjectURL(qrUrl);qrUrl=''}
}
async function refresh(load=false) {
  const s=await api('/admin/status');
  status(s.state.replaceAll('_',' ')+(s.capture_check?' · chat needs review':''));
  globalSend=s.send;globalReply=s.reply;effectiveZone=s.effective_timezone;
  defaultAgentChat=s.chat||'';
  el('agentChatHint').textContent=defaultAgentChat
    ? 'If left blank, the key will use your configured default chat.'
    : 'No default chat is set. Enter at least one exact chat name.';
  const dedicated=s.browser_mode==='dedicated_chrome';
  el('showqr').hidden=dedicated || s.state==='linked';
  el('chromeHelp').hidden=!dedicated || s.state==='linked';
  if(s.state==='linked' || dedicated) {
    clearPair();
    el('linkStatus').textContent=s.state==='linked'?'WhatsApp is linked.':'';
  }
  el('messageTimezone').disabled=!s.timezone_override_supported;
  el('timezoneHint').textContent=s.timezone_override_supported
    ? 'Host: '+s.host_timezone+'. In use: '+s.effective_timezone+'. Leave blank to follow the host.'
    : 'The dedicated desktop Chrome helper uses its computer’s timezone.';
  if(load) {
    for(const k of ['chat','asr','send','reply']) el(k).value=s[k];
    el('chat').readOnly=!!s.chat;
    el('messageTimezone').value=s.message_timezone||'';
    el('audioHours').value=s.audio_hours; el('itemDays').value=s.item_days;settingSnapshot=settingsValue();
  }
}
const dashFields=['dashConnection','dashDetected','dashTranscribed','dashWork','dashOutcome','dashElapsed','dashRetry','dashUpdated'];
const when=(t,zone)=>t?new Date(t*1000).toLocaleString(undefined,{timeZone:zone,timeZoneName:'short'}):'None yet';
try {
  el('timezoneChoices').replaceChildren(...Intl.supportedValuesOf('timeZone').map(zone=>Object.assign(document.createElement('option'),{value:zone})));
} catch {}
const elapsed=(a,b)=>{
  const s=Math.max(0,Math.floor(b-a));
  const h=Math.floor(s/3600), m=Math.floor(s/60)%60;
  return h?h+'h '+m+'m':m?m+'m '+(s%60)+'s':s+'s';
};
let dashboardBusy=false;
async function refreshDashboard(){
  if (el('app').hidden || dashboardBusy || activeView!=='overview') return;
  dashboardBusy=true;
  try {
    const d=await api('/admin/dashboard'), n=d.note, work=d.active_note;
    if (el('app').hidden) return;
    const show=setText;effectiveZone=d.effective_timezone;
    const labels={audio_pending:'Waiting for audio download',audio_failed:'Audio download failed',
      transcript_pending:'Waiting for Parakeet',transcript_failed:'Transcription failed',
      audio_expired:'Audio expired before transcription',ready:'Transcript completed',partial:'Some transcripts completed',
      hosted_download:'Fetching voice notes',hosted_transcribing:'Parakeet is transcribing',download_failed:'Audio download failed',
      hosted_interrupted:'Transcription was interrupted'};
    const waiting='Idle, waiting for an agent request';
    const linkLabel=d.connection==='linked'?'Linked':['unlinked','needs_link','link_required','pairing'].includes(d.connection)?'Link required':d.connection.replaceAll('_',' ');
    el('dashConnectionBadge').className='badge '+(d.connection==='linked'?'green':d.connection==='starting'?'neutral':'warn');
    show('dashConnectionBadge',linkLabel);
    show('dashConnection',d.since?'State since '+when(d.since,d.effective_timezone):'State time unavailable');
    show('overviewLink',linkLabel==='Link required'?'Link WhatsApp':'Manage connection');
    show('dashDetected',when(n?.created,d.effective_timezone));
    show('dashTranscribed',when(d.last_transcribed,d.effective_timezone));
    show('dashWork',work?(work.transcribing_since?'Parakeet is transcribing':labels[work.state]):waiting);
    const outcome=n&& !['audio_pending','transcript_pending','hosted_download','hosted_transcribing'].includes(n.state)?(labels[n.state]||'Unknown'):null;
    show('dashOutcome',outcome?outcome+' ('+(n.source==='chatgpt'?'ChatGPT':'local API')+')':'None yet');
    const workStart=work?(work.transcribing_since||work.audio_at||work.created):null;
    show('dashElapsed',workStart?elapsed(workStart,d.checked_at):'Not running');
    const failed=!work&&['audio_failed','transcript_failed','audio_expired','download_failed','hosted_interrupted','partial'].includes(n?.state);
    el('dashWork').className='badge '+(failed?'warn':'neutral');
    el('noteRecovery').hidden=!failed;
    show('noteRecovery',n?.source==='chatgpt'?'Check the result in the ChatGPT conversation before retrying.':n?.state==='transcript_failed'?'Check the Parakeet service before requesting the transcript again.':'Request the note again if you still need it.');
    show('serviceActivity',workStart?'Transcription request in progress':d.connection==='linked'?'Idle · ready for requests':'On demand');
    show('serviceHint',d.connection==='linked'?'Walter waits for agent requests.':'Status checks do not open your chats.');
    show('dashRetry',work?.retry_at?work.tries+' failed attempts; next try in '+elapsed(d.checked_at,work.retry_at):
         work?.tries?work.tries+' failed attempt'+(work.tries===1?'':'s'):'No retries');
    show('dashUpdated','Last checked '+when(d.checked_at,d.effective_timezone));
    el('dashUpdated').dataset.last=when(d.checked_at,d.effective_timezone);
  } catch(e) {
    if(!el('app').hidden) setText('dashUpdated','Status may be stale. Last successful check: '+(el('dashUpdated').dataset.last||'none yet')+'.');
  } finally {
    dashboardBusy=false;
  }
}
window.setInterval(()=>{if(!document.hidden) refreshDashboard()},5000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden) refreshDashboard()});
const chatValues=()=>el('agentChats').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
function renderChatOptions(){
  const selected=new Set(chatValues());
  el('chatOptions').replaceChildren(...chatNames.map(name=>{
    const picked=selected.has(name);
    const entry=button((picked?'Remove ':'Add ')+name,async()=>{
      const chats=chatValues();
      el('agentChats').value=(picked?chats.filter(x=>x!==name):[...chats,name]).join('\n');
      renderChatOptions();
    });
    entry.setAttribute('aria-pressed',String(picked)); return entry;
  }));
}
async function loadChatOptions(limit){
  if(catalogBusy||el('app').hidden) return;
  catalogBusy=true; el('moreChats').disabled=true;
  el('chatLoadStatus').textContent='Loading chat names…';
  try {
    const data=await api('/admin/chat-options?limit='+limit);
    if(el('app').hidden) return;
    chatNames=data.chats; chatLimit=limit; chatLimitLoaded=true; renderChatOptions();
    el('moreChats').hidden=!data.more||limit>=100;
    el('chatLoadStatus').textContent=chatNames.length?'':'No recent chat names found. You can still enter a name manually.';
    if(data.more&&limit>=100) el('chatLoadStatus').textContent='Showing up to 100 chats. You can enter additional names manually.';
  } catch {
    if(!el('app').hidden){
      el('chatLoadStatus').textContent='Could not load chat names. Enter a name manually or try again.';
      el('moreChats').hidden=false; el('moreChats').textContent='Retry chat list'; chatLimit=0;
    }
  } finally {
    catalogBusy=false; el('moreChats').disabled=false;
    if(chatLimit) el('moreChats').textContent='Load more chats';
  }
}
el('moreChats').onclick=()=>loadChatOptions(chatLimit?Math.min(100,chatLimit+10):5);
el('agentChats').addEventListener('input',renderChatOptions);
async function loadConnector(init=false) {
  const c=await api('/admin/chatgpt-access');
  if(el('app').hidden)return;
  el('connectorForm').hidden=true; // Managed by the per-operation panel.
  const active=Object.entries({Send:c.send,Reply:c.reply}).filter(([,value])=>['approve','auto'].includes(value)).map(([op,value])=>op+' ('+(c[op.toLowerCase()+'_all_chats']?'All chats':(c[op.toLowerCase()+'_chats']||[]).join(', '))+'): '+(value==='auto'?'allowed when explicitly requested':'approval required'));
  el('connectorWrites').textContent=active.length?active.join(' Â· '):'No enabled write scopes for ChatGPT';
  el('connectorScope').textContent=c.all_chats?'All chats':c.chats.length?c.chats.join(', '):
      c.mode==='scoped'?'No chats allowed':c.mode==='key_unavailable'?'Connector key unavailable':'No local connector reported';
  if(init){
    el('connectorAll').checked=c.all_chats;
    el('connectorChats').value=c.chats.join('\n');
    el('connectorChats').disabled=c.all_chats;
    el('connectorStatus').textContent=c.mode==='pilot'?'Fixed pilot chat. The hosted connector and local worker must be migrated before this can be edited here.':
      c.mode==='key_unavailable'?'Restore a dedicated Read messages + Audio key in the local worker.':'';
  }
}
el('connectorAll').onchange=()=>{el('connectorChats').disabled=el('connectorAll').checked};
el('connectorSave').onclick=action(async()=>{
  const all_chats=el('connectorAll').checked;
  const chats=all_chats?[]:el('connectorChats').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
  if(all_chats&&!confirm('Allow ChatGPT to read and transcribe any WhatsApp chat on request?'))return;
  await api('/admin/chatgpt-access','PUT',{chats,all_chats});
  await loadConnector(true);
  el('connectorStatus').textContent='ChatGPT chat access updated.';
});
const connectorOps={read:'Read messages',audio:'Transcribe audio',media:'Retrieve photos or video',send:'Send new messages',reply:'Reply to a message'};
const newCatalog=()=>({names:[],limit:0,more:true,busy:false,error:false});
let connectorCatalog=newCatalog(), connectorPickers=[];
const drawConnectorPickers=()=>connectorPickers.forEach(draw=>draw());
async function loadConnectorChats(){
  const c=connectorCatalog;
  if(c.busy||el('app').hidden)return;
  const limit=c.limit?Math.min(100,c.limit+10):5;
  c.busy=true;c.error=false;drawConnectorPickers();
  try{
    const data=await api('/admin/chat-options?limit='+limit);
    if(c!==connectorCatalog||el('app').hidden)return;
    c.names=[...new Set(data.chats)];c.limit=limit;c.more=data.more;
  }catch{
    c.error=true;
  }finally{
    if(c===connectorCatalog){c.busy=false;drawConnectorPickers()}
  }
}
function mountConnectorPicker(drawer,chats,drawers){
  const heading=node('p','Recent WhatsApp chats','help');
  const choices=node('div',undefined,'policy-chat-choices');
  choices.setAttribute('role','group');choices.setAttribute('aria-label','Recent WhatsApp chats');
  const info=node('p',undefined,'help');info.setAttribute('role','status');
  const more=button('Load more chats',loadConnectorChats);
  drawer.append(heading,choices,more,info);
  const values=()=>chats.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  const draw=()=>{
    const {names,limit,more:hasMore,busy,error}=connectorCatalog;
    const selected=new Set(values()), focused=document.activeElement?.dataset.chatChoice;
    const hadFocus=choices.contains(document.activeElement);
    choices.replaceChildren(...names.map(name=>{
      const picked=selected.has(name);
      const option=button((picked?'Remove ':'Add ')+name,async()=>{
        chats.value=(picked?values().filter(n=>n!==name):[...values(),name]).join('\n');
        chats.dispatchEvent(new Event('input',{bubbles:true}));
      });
      option.dataset.chatChoice=name;option.setAttribute('aria-pressed',String(picked));
      return option;
    }));
    if(hadFocus)[...choices.children].find(b=>b.dataset.chatChoice===focused)?.focus();
    more.hidden=!(error||hasMore&&limit<100);more.disabled=busy;
    more.textContent=error?'Retry chat list':limit?'Load more chats':'Load recent chats';
    info.textContent=busy?'Loading chats…':error?'Could not load chats. You can still enter an exact name above.':
      limit&&!names.length?'No recent chats found. You can still enter an exact name above.':
      hasMore&&limit===100?'Showing up to 100 chats. Enter other names above.':'';
  };
  drawers.push(draw);draw();
  chats.addEventListener('input',draw);
  drawer.addEventListener('toggle',()=>{
    if(drawer.open&&!drawer.hidden&&!connectorCatalog.limit&&!connectorCatalog.error)loadConnectorChats();
  });
}
async function connectorPolicies(){
  const drawers=[];
  const root=el('connectorPolicyPanels');
  const panels=await Promise.all(['chatgpt','open-webui'].map(async name=>{
    const route='/admin/connectors/'+name+'/policy';
    const p=await api(route);
    if(el('app').hidden)return document.createElement('fieldset');
    summaryOf(name,p);
    const part=document.createElement('fieldset');part.className='panel';part.dataset.connector=name;part.hidden=name!==activeConnection;
    const legend=document.createElement('legend'); legend.textContent=name==='chatgpt'?'ChatGPT':'Open WebUI'; part.append(legend);
    const note=document.createElement('p'); note.setAttribute('role','status');
    const mounts={}, effective={};
    if(!p.ready){
      note.textContent=name==='chatgpt'?'The linked worker has not reported its credentials.':'No managed connector key yet. Existing read-only connections are unchanged.';
      part.append(note);
      if(name==='open-webui')part.append(button('Create Open WebUI connector key',async()=>{
        const value=await api('/admin/connectors/open-webui/key','POST',{});
        clearIssued();
        el('issued').textContent=value.token; el('copyKey').hidden=false;
        issueStatus('Paste this one-time key into the private Open WebUI connector. All permissions start off.');
        keyExpiry=setTimeout(clearIssued,300000);
        await connectorPolicies(); await agents();
        dialogKey();
      }));
      return part;
    }
    for(const [op,label] of Object.entries(connectorOps)){
      const row=node('div',undefined,'policy-row');row.append(node('strong',label));
      const current=p.rules[op];
      if(!current){row.append(node('span','Unavailable on this connector','effective'));part.append(row);continue}
      const mode=node('select');mode.setAttribute('aria-label',label+' chat scope');
      for(const [value,text] of [['off','Off'],['selected','Selected chats'],['all','All chats']]) mode.append(new Option(text,value));
      mode.value=current.mode;
      const chats=node('textarea');chats.rows=2;chats.maxLength=12100;
      chats.setAttribute('aria-label',label+' selected chat names');chats.placeholder='One exact chat name per line';chats.value=current.chats.join('\n');
      const drawer=node('details',undefined,'policy-editor');drawer.hidden=mode.value!=='selected';
      drawer.append(node('summary','Choose chats'),chats);
      mountConnectorPicker(drawer,chats,drawers);
      const result=node('span',effectivePolicy(op,current,p.approval_required,p,p.rules.read),'effective');effective[op]=result;
      mode.onchange=()=>{drawer.hidden=mode.value!=='selected';if(!drawer.hidden)drawer.open=true};
      row.append(mode,result,drawer);part.append(row);mounts[op]={mode,chats};
    }
    if(name==='open-webui'){
      const advanced=node('details',undefined,'advanced');advanced.append(node('summary','Advanced: in-chat approval key'));part.append(advanced);
      advanced.append(button('Issue or rotate the in-chat approval key',async()=>{
        if(!confirm('Issue a server-only approval credential? This replaces any previous in-chat approval key.'))return;
        const v=await api('/admin/connectors/open-webui/native-approval-key','POST',{});
        clearIssued();el('issued').textContent=v.token;el('copyKey').hidden=false;
        issueStatus('Save this in the private Open WebUI confirmation Tool, not in chat or an OpenAPI header.');
        keyExpiry=setTimeout(clearIssued,300000);
        dialogKey();
      }),button('Revoke in-chat approval key',async()=>{
        if(!confirm('Revoke the in-chat approval credential? Read and draft permissions stay the same.'))return;
        await api('/admin/connectors/open-webui/native-approval-key','DELETE');note.textContent='Revoked.';
      }));
    }
    if(name==='open-webui'&&p.remote_review_configured){
      if(p.remote_review_enrolled){
        part.append(button('Revoke phone review passkey',async()=>{
          if(!confirm('Revoke only the remote review passkey? Your local dashboard passkey stays active.'))return;
          await api('/admin/connectors/open-webui/phone-enrollment','DELETE');await connectorPolicies();
        }));
      }else{
        part.append(button('Set up phone approval',async()=>{
          const v=await api('/admin/connectors/open-webui/phone-enrollment','POST',{});
          note.replaceChildren(document.createTextNode('Open '+v.url+' on your VPN-connected phone. Enter this one-time code and create its review passkey: '),
            Object.assign(document.createElement('code'),{textContent:v.code}));
          setTimeout(()=>{note.textContent='Enrollment code expired.'},v.expires_in*1000);
        }));
      }
    }
    const appr=document.createElement('label'), check=document.createElement('input');
    check.type='checkbox'; check.checked=p.approval_configurable?p.approval_required:p.approval_effective===true; check.disabled=!p.approval_configurable;
    appr.append(check,document.createTextNode(' Require owner approval for sends and replies'));part.append(appr);
    if(!p.approval_configurable)note.textContent='Approval is enforced until Walter can verify the relay policy.';
    else if(p.approval_required_globally?.length)note.textContent='Global settings require approval for: '+p.approval_required_globally.map(op=>op==='send'?'Send':'Reply').join(', ')+'.';
    const bottom=node('div',undefined,'between policy-bottom');
    const statusLine=node('p','No unsaved changes','help');
    const current=(x)=>({mode:x.mode.value,chats:x.mode.value==='selected'?x.chats.value.split(/\r?\n/).map(n=>n.trim()).filter(Boolean):[]});
    const snapshot=()=>JSON.stringify([Object.values(mounts).map(current),check.checked]);
    const original=snapshot();
    const chosenApproval=()=>check.disabled?p.approval_required:check.checked;
    const dirty=()=>snapshot()!==original;
    policySnapshots[name]={dirty};
    const renderEffective=()=>{
      statusLine.textContent=dirty()?'Unsaved changes · previewing effective access':'No unsaved changes';
      for(const [op,x] of Object.entries(mounts))effective[op].textContent=effectivePolicy(op,current(x),check.checked,p,mounts.read?current(mounts.read):p.rules.read);
    };
    part.addEventListener('input',renderEffective);
    const saveButton=button('Save '+legend.textContent+' permissions',async()=>{
      const rules={};
      for(const [op,x] of Object.entries(mounts)){
        rules[op]=current(x);
        if(rules[op].mode==='selected'&&!rules[op].chats.length){note.textContent='Enter a chat name or choose Off.';x.chats.closest('details').open=true;x.chats.focus();return}
      }
      const broad=Object.entries(rules).some(([op,rule])=>rule.mode==='all'&&p.rules[op].mode!=='all');
      const automatic=!chosenApproval()&&((p.approval_required)||['send','reply'].some(op=>JSON.stringify(rules[op])!==JSON.stringify(p.rules[op])));
      if((broad||automatic)&&!confirm(automatic?'Allow this connector to send or reply without asking in the chat scopes shown?':'Allow access to every WhatsApp chat for the selected actions?'))return;
      try {
        await api(route,'PUT',{rules,approval_required:chosenApproval()});
      } catch(e){note.textContent=e.message;return}
      await Promise.allSettled([loadConnector(false),agents(),outbox()]);
      await connectorPolicies();
      setText('connectorPolicyFeedback',legend.textContent+' permissions saved.');
    });
    saveButton.className='primary';bottom.append(statusLine,saveButton);part.append(bottom,note);
    return part;
  }));
  if(!el('app').hidden){connectorPickers=drawers;root.replaceChildren(...panels);drawConnectorPickers()}
}
async function agents() {
  const target=el('agents'); target.replaceChildren();
  for(const a of await api('/admin/agents')) {
    if(!a.enabled) continue;
    const d=document.createElement('div');d.className='row';d.textContent=a.label+' · '+a.scope.ops.join(', ')+' | '+(a.scope.all_chats?'All chats for reading '+(a.scope.chats.length?'(writes: '+a.scope.chats.join(', ')+')':'') : a.scope.chats.join(', '))+' ';
    d.append(button('Revoke',async()=>{if(confirm('Revoke this key?')){await api('/admin/agents/'+a.id,'DELETE');await agents()}}));
    target.append(d);
  }
}
async function outbox(append=false,quiet=false) {
  if(el('app').hidden)return;
  const serial=++outRequest;
  const data=await api('/admin/sends?dashboard=1&offset='+(append?rows.length:0));
  if(serial!==outRequest||el('app').hidden)return;
  rows=append?[...rows,...data.rows]:data.rows;remaining=data.more;outboxTouched=true;
  if(!quiet)setText('outboxStatus','');
  renderOutbox();
}
let interpretationGuides=Object.create(null);
const interpretationRoute='/admin/connectors/open-webui/interpretation';
function renderInterpretation(guides,selected=''){
  interpretationGuides=Object.assign(Object.create(null),guides);
  const select=el('interpretationKnown'); select.replaceChildren(new Option('New guide',''));
  for(const chat of Object.keys(interpretationGuides).sort())select.add(new Option(chat,chat));
  select.value=selected; el('interpretationChat').value=selected;
  el('interpretationText').value=interpretationGuides[selected]||'';rememberGuide();
}
el('interpretationKnown').onchange=()=>{
  const selected=el('interpretationKnown').value;
  if(guideSnapshot!==guideValue()&&!confirm('Discard the unsaved changes to this guide?')){
    el('interpretationKnown').value=JSON.parse(guideSnapshot)[0]||'';return;
  }
  el('interpretationChat').value=selected;
  el('interpretationText').value=interpretationGuides[selected]||'';
  el('interpretationStatus').textContent='';rememberGuide();
};
el('interpretationSave').onclick=action(async()=>{
  const chat=el('interpretationChat').value.trim(), instructions=el('interpretationText').value.trim();
  if(!chat||!instructions){setText('interpretationStatus','Enter the exact chat name and a guide.');el(chat?'interpretationText':'interpretationChat').focus();return}
  let data;try{data=await api(interpretationRoute,'PUT',{chat,instructions})}catch(e){setText('interpretationStatus',e.message);return}
  renderInterpretation(data.guides,chat);
  el('interpretationStatus').textContent='Private guide saved.';
});
el('interpretationRemove').onclick=action(async()=>{
  const chat=el('interpretationKnown').value;
  if(!chat||!confirm('Remove the selected interpretation guide?'))return;
  const data=await api(interpretationRoute,'PUT',{chat,instructions:''});
  renderInterpretation(data.guides);
  el('interpretationStatus').textContent='Private guide removed.';
});
function locked() {
  connectorCatalog=newCatalog();connectorPickers=[];setText('connectorPolicyFeedback','');
  renderInterpretation({}); el('interpretationStatus').textContent='';
  clearPair(); el('linkStatus').textContent=''; clearIssued(); issueStatus(''); el('agentChats').value=''; el('allChats').checked=false; el('connectorWriteKey').checked=false;
  for(const id of ['connectorScope','connectorWrites','connectorStatus'])el(id).textContent='';
  el('connectorChats').value=''; el('connectorAll').checked=false; el('connectorForm').hidden=true;
  chatNames=[]; chatLimit=5; renderChatOptions(); el('moreChats').hidden=true; el('chatLoadStatus').textContent='';
  for(const id of dashFields) el(id).textContent='';
  el('app').hidden=true; el('login').hidden=false; el('logout').hidden=true;document.body.classList.remove('signed-in');resetPresentation();
  for(const id of ['agents','sends','issued','connectorPolicyPanels']) el(id).replaceChildren();
  for(const id of ['chat','asr','label']) el(id).value='';
}
async function restore() {
  await refresh(true);
  el('app').hidden=false; el('login').hidden=true; el('logout').hidden=false;document.body.classList.add('signed-in');
  rememberGuide();renderRoute(false);refreshDashboard();
  await loadConnector(true).catch(()=>{});
  await connectorPolicies().catch(()=>{});
  await api(interpretationRoute).then(v=>renderInterpretation(v.guides)).catch(()=>{});
  await Promise.allSettled([agents(),outbox()]);
}
let enrolled=false;
async function loginMode() {
  const p=await api('/admin/passkey');
  enrolled=p.enrolled;
  el('login').hidden=false;
  el('bootstrap').hidden=enrolled;
  el('key').required=!enrolled;
  el('loginButton').textContent=enrolled?'Sign in with passkey':'Create passkey';
  el('loginButton').disabled=!p.same_site;
  status(!p.same_site?'Use the Walter address where you set up your passkey.':enrolled?'':'Set up your passkey.');
}
el('login').onsubmit=e=>{
  e.preventDefault();
  const key=el('key').value.trim(); el('key').value='';
  return action(async()=>{
    if(!window.PublicKeyCredential?.parseCreationOptionsFromJSON ||
       !window.PublicKeyCredential?.parseRequestOptionsFromJSON)
      throw Error('Use a current Chrome or Edge browser at http://localhost:8790 on CLX.');
    const remember=el('remember').checked;
    if(enrolled) {
      const c=await api('/admin/passkey/challenge','POST');
      const credential=await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(c.publicKey)});
      await api('/admin/passkey/signin','POST',{id:c.id,credential:credential.toJSON(),remember});
    } else {
      const c=await api('/admin/passkey/setup','POST',undefined,key);
      const credential=await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(c.publicKey)});
      await api('/admin/passkey/register','POST',{id:c.id,credential:credential.toJSON(),remember});
    }
    await restore();
  })();
};
el('logout').onclick=action(async()=>{
  if(isDirty()&&!confirm('Sign out and discard your unsaved edits?'))return;
  await api('/admin/session','DELETE');
  locked(); await loginMode();
  status('Signed out.');
});

el('refresh').onclick=action(async()=>{await refresh(); await refreshDashboard()});
el('showqr').onclick=async()=>{
  clearPair();
  const request=loginViewRequest;
  el('showqr').disabled=true;
  const linkStatus=message=>el('linkStatus').textContent=message;
  linkStatus('Loading the WhatsApp Web login page.');
  try {
    const r=await api('/admin/login-image','POST');
    if (request!==loginViewRequest || el('app').hidden) return;
    const bytes=Uint8Array.from(atob(r.value),c=>c.charCodeAt(0));
    qrUrl=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
    el('qr').src=qrUrl; el('loginView').hidden=false;
    linkStatus('Scan the code in WhatsApp, then refresh connection status.');
    const ttl=Number(r.expires_in_seconds)||20;
    pairExpiry=setTimeout(()=>{clearPair();linkStatus('Login snapshot expired. Show the login page again.')},Math.max(1,Math.min(20,ttl))*1000);
  } catch(e) {
    if (request===loginViewRequest) linkStatus(e.message);
  } finally {
    el('showqr').disabled=false;
  }
};
el('save').onclick=action(async()=>{
  for(const id of ['asr','audioHours','itemDays'])if(!el(id).reportValidity())return;
  if((el('send').value==='auto'&&globalSend!=='auto'||el('reply').value==='auto'&&globalReply!=='auto')&&!confirm('Allow the scoped agents shown in Permissions to send or reply without global approval? Connector approval requirements can still apply.'))return;
  try {await api('/admin/settings','POST',{chat:el('chat').value.trim(),
    asr:el('asr').value.trim(),audio_hours:Number(el('audioHours').value),item_days:Number(el('itemDays').value),
    send:el('send').value,reply:el('reply').value,
    ...(!el('messageTimezone').disabled?{message_timezone:el('messageTimezone').value.trim()}:{})});
  await refresh(true);
  setText('settingsStatus','Settings saved.');
  if(!Object.values(policySnapshots).some(p=>p.dirty()))await connectorPolicies().catch(()=>{});
  }catch(e){setText('settingsStatus',e.message)}
});
el('issue').onclick=async()=>{
  const label=el('label').value.trim();
  const ops=[...document.querySelectorAll('[name=ops]:checked')].map(x=>x.value);
  const chats=chatValues(), all_chats=el('allChats').checked;
  const connector_write_only=el('connectorWriteKey').checked;
  if(connector_write_only&&(all_chats||!chats.length||!ops.length||ops.some(x=>!['send','reply'].includes(x)))){
    issueStatus('Choose named chats and only Send or Reply for a ChatGPT write key.');return
  }
  if(!label){issueStatus('Enter an agent name.');el('label').focus();return}
  if(!chats.length&&!defaultAgentChat&&!all_chats){
    issueStatus('Enter at least one exact WhatsApp chat name.');el('agentChats').focus();return
  }
  if(!ops.length){issueStatus('Select at least one permission.');return}
  if(chats.length>100||chats.some(s=>s.length>120)){
    issueStatus('Use up to 100 chat names, no more than 120 characters each.');return
  }
  if(all_chats&&!ops.includes('read')){issueStatus('All chats requires Read messages.');return}
  if(all_chats&&!chats.length&&ops.some(x=>x==='send'||x==='reply')){
    issueStatus('Choose specific chats to grant Send or Reply.');return
  }
  if(all_chats&&!confirm('Give this agent read access to all WhatsApp chats, including new chats?')) return;
  el('issue').disabled=true; issueStatus('Issuing key…');
  try {
    const r=await api('/admin/agents','POST',{label,ops,all_chats,connector_write_only,...(chats.length?{chats}:{})});
    clearIssued();
    el('issued').textContent=r.token; el('copyKey').hidden=false;
    issueStatus('Key issued. Copy it now; Walter won’t show it again after you leave this page.');
    keyExpiry=setTimeout(()=>{clearIssued();issueStatus('The key is no longer displayed. Revoke it if you did not save it.');},300000);dialogKey();
    try {await agents()} catch {if(!el('app').hidden) issueStatus('Key issued. Copy it now; refresh to reload the key list.')}
  } catch(e) {
    issueStatus(e.message==='Request failed (401)'?'Sign back in to issue a key.':e.message);
    if(el('app').hidden) status('Your session ended. Sign in with your passkey.');
  } finally {el('issue').disabled=false}
};
el('copyKey').onclick=async()=>{
  try {await navigator.clipboard.writeText(el('issued').textContent);issueStatus('Key copied. Keep it private.');}
  catch {issueStatus('Clipboard unavailable. Select and copy the displayed key manually.');}
};
el('outbox').onclick=action(()=>outbox());


/* Dashboard navigation and presentation. Admin APIs retain enforcement. */
const views=['overview','outbox','connections','keys','instructions','settings'];
const connectionViews=['whatsapp','chatgpt','open-webui'];
let activeView='', activeConnection='', lastRoute='', globalSend='off',globalReply='off';
let policySnapshots={}, settingSnapshot='',guideSnapshot='';
const setText=(id,value)=>{if(el(id).textContent!==value)el(id).textContent=value};
const navRoute=()=>{const [v,c]=location.hash.slice(1).split('/');return [views.includes(v)?v:'overview',connectionViews.includes(c)?c:'whatsapp']};
const settingIds=['chat','asr','messageTimezone','audioHours','itemDays','send','reply'];
const settingsValue=()=>JSON.stringify(settingIds.map(id=>el(id).value));
const guideValue=()=>JSON.stringify(['interpretationChat','interpretationText'].map(id=>el(id).value));
const rememberGuide=()=>{guideSnapshot=guideValue();guideMeta()};
function guideMeta(){
  setText('guideCount',el('interpretationText').value.length+' / 4,000 characters'+(guideSnapshot!==guideValue()?' · Unsaved changes':''));
  el('interpretationRemove').disabled=!el('interpretationKnown').value;
}
function isDirty(){
  if(activeView==='settings')return !!settingSnapshot&&settingSnapshot!==settingsValue();
  if(activeView==='instructions')return guideSnapshot!==guideValue();
  if(activeView==='connections'&&activeConnection!=='whatsapp')return policySnapshots[activeConnection]?.dirty();
  if(activeView==='keys')return el('keyForm').open&&(!!el('label').value||!!el('agentChats').value||el('allChats').checked||el('connectorWriteKey').checked||
    [...document.querySelectorAll('[name=ops]')].some(x=>x.checked!==(x.value==='read')));
  return false;
}
function dismissMenu(){
  el('workspaceNav').classList.remove('menu-open');el('mobileMenu').setAttribute('aria-expanded','false');
}
function renderRoute(focus=true){
  if(el('app').hidden)return;
  const [v,c]=navRoute(),same=v===activeView&&(v!=='connections'||c===activeConnection);
  if(!same&&lastRoute&&isDirty()&&!confirm('Leave this screen with unsaved changes? Your edits will still be here until you refresh or sign out.')){
    history.replaceState(null,'',lastRoute);return;
  }
  lastRoute='#'+v+(v==='connections'?'/'+c:'');activeView=v;activeConnection=c;
  for(const id of views) el('view-'+id).hidden=id!==v;
  const mark=(selector,key,value)=>document.querySelectorAll(selector).forEach(a=>{if(a.dataset[key]===value)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});
  mark('[data-view]','view',v);mark('[data-connection]','connection',c);
  el('deviceConnection').hidden=c!=='whatsapp';
  el('chatGPTConnection').hidden=c!=='chatgpt';
  el('policyConnection').hidden=c==='whatsapp';
  for(const part of el('connectorPolicyPanels').children)part.hidden=part.dataset.connector!==c;
  if(c!=='whatsapp'||v!=='connections')clearPair();
  dismissMenu();
  if(focus)el('view-'+v).focus();
  if(!same&&v==='connections'&&c==='whatsapp')refresh().catch(e=>setText('linkStatus',e.message));
  if(!same&&v==='outbox')outbox().catch(e=>setText('outboxStatus',e.message));
  if(!same&&v==='keys'&&!chatLimitLoaded)loadChatOptions(5);
}
window.addEventListener('hashchange',renderRoute);
el('mobileMenu').onclick=()=>{
  const open=el('workspaceNav').classList.toggle('menu-open');
  el('mobileMenu').setAttribute('aria-expanded',String(open));
  if(open)el('workspaceNav').querySelector('a')?.focus();
};
el('workspaceNav').addEventListener('keydown',e=>{if(e.key==='Escape'&&el('workspaceNav').classList.contains('menu-open')){dismissMenu();el('mobileMenu').focus()}});
document.querySelector('.skip').addEventListener('click',e=>{e.preventDefault();el('view-'+(activeView||'overview')).focus()});
el('newGuide').onclick=()=>{
  const sel=el('interpretationKnown'),previous=sel.value;sel.value='';
  sel.onchange();if(!sel.value)el('interpretationChat').focus();
};
for(const id of ['interpretationChat','interpretationText'])el(id).addEventListener('input',guideMeta);
for(const id of settingIds)el(id).addEventListener('input',()=>setText('settingsStatus',settingsValue()===settingSnapshot?'No unsaved changes.':'Unsaved changes.'));
let chatLimitLoaded=false;
el('keyForm').addEventListener('toggle',()=>{if(el('keyForm').open&&!chatLimitLoaded)loadChatOptions(5)});
function dialogKey(){
  if(el('issued').textContent&&!el('keyDialog').open)el('keyDialog').showModal();
}
el('keyDialogClose').onclick=()=>el('keyDialog').close();
el('keyDialog').addEventListener('close',clearIssued);
function summaryOf(name,p){
  if(!p.ready){setText('summary-'+name,'Not configured');return}
  const labels={read:'Read',audio:'Transcribe',media:'Retrieve media',send:'Send',reply:'Reply'};
  const ops=Object.entries(p.rules).filter(([op,r])=>r.mode!=='off'&&!(p.actions_off_globally||[]).includes(op));
  const scopes=new Set(ops.map(([,r])=>r.mode));
  setText('summary-'+name,ops.length?ops.map(([op])=>labels[op]).join(', ')+' · '+(scopes.size===2?'Mixed chat scopes':scopes.has('all')?'All chats':'Selected chats'):'No active permissions');
}
function effectivePolicy(op,rule,check,p,read){
  if(!rule)return 'Unavailable on this connector';
  if(['send','reply'].includes(op)&&(p.actions_off_globally||[]).includes(op))return 'Blocked by global '+(op==='send'?'Send':'Reply')+' setting';
  if(rule.mode==='off')return 'No access';
  if(['audio','media'].includes(op)){
    if(!read||read.mode==='off')return 'Blocked by Read messages setting';
    if(read.mode==='selected'){
      const allowed=rule.mode==='all'?read.chats:rule.chats.filter(chat=>read.chats.includes(chat));
      return allowed.length?allowed.join(', ')+' · Read scope also applies':'No chats overlap with Read messages';
    }
  }
  const scope=rule.mode==='all'?'All chats, including new chats':rule.chats.join(', ')||'No chats selected';
  const pref=op==='send'?globalSend:globalReply;
  return scope+(['send','reply'].includes(op)&&pref!=='off'&&(check||pref==='approve'||p.approval_required_globally?.includes(op)||!p.approval_configurable)?' · Approval required':'');
}
const recordState={
  pending:['Awaiting approval','attention','warn'],queued:['Queued','attention','neutral'],
  dispatching:['Sending','attention','neutral'],sent:['Sent confirmed','history','green'],
  unknown:['Delivery uncertain','issues','warn'],expired:['Expired','history','neutral'],
  cancelled:['Cancelled','history','neutral'],failed:['Failed','issues','warn'],denied:['Denied','issues','warn']
};
const sourceLabels={chatgpt:'ChatGPT','open-webui':'Open WebUI',agent:'Agent key'};
const sourceOf=a=>a.source|| (a.connector_draft?'chatgpt':'agent');
const getState=a=>recordState[a.state]||['State unavailable','issues','warn'];
const msgKind=a=>a.op==='reply'?'Quoted reply':'New message';
const canApprove=a=>a.state==='pending'&&(a.op!=='reply'||(a.reply_kind&&a.reply_item));
let rows=[], remaining=false, decisionBusy=false, focusedRecord=null, outRequest=0, outboxTouched=false, effectiveZone=undefined;
function resetPresentation(){
  activeView='';activeConnection='';lastRoute='';settingSnapshot='';policySnapshots={};chatLimitLoaded=false;
  rows=[];remaining=false;outboxTouched=false;outRequest++;
  if(el('outReview').open)el('outReview').close();
  if(el('keyDialog').open)el('keyDialog').close();
  focusedRecord=null;
  el('outboxCount').hidden=true;el('overviewAttention').hidden=true;
  setText('summary-chatgpt','');setText('summary-open-webui','');setText('outboxStatus','');setText('settingsStatus','');
  setText('reviewRecipient','');setText('reviewBody','');setText('reviewQuote','');setText('reviewState','');setText('reviewError','');setText('keyDialogStatus','');dismissMenu();
}
function statAttention(){
  const pending=rows.filter(r=>canApprove(r)).length;
  setText('outboxCount',String(pending));el('outboxCount').hidden=!pending;
  el('overviewAttention').hidden=!pending;
  if(pending){setText('attentionTitle',pending+' draft'+(pending===1?' needs':'s need')+' approval');setText('attentionMessage','These drafts will not send until the exact message is approved.')}
}
function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n}
function renderOutbox(){
  statAttention();
  const f=el('outboxFilter').value,s=el('outboxSource').value, target=el('sends');
  const filtered=rows.filter(a=>(f==='all'||getState(a)[1]===f)&&(s==='all'||sourceOf(a)===s));
  if(!filtered.length){target.replaceChildren(node('p',!outboxTouched?'Checking drafts…':remaining?'No matching drafts in the loaded records. Load more to search earlier records.':'No drafts match these filters.','muted'))}
  else target.replaceChildren(...filtered.map(a=>{
    const [state,,kind]=getState(a), d=node('article',undefined,'out-row'), head=node('div',undefined,'between');
    head.append(node('h3',msgKind(a)+' to '+a.chat,'out-title'),node('span',state,'badge '+kind));d.append(head);
    d.append(node('p',(sourceLabels[sourceOf(a)]||'Agent key')+' · '+when(a.created,effectiveZone),'muted'));
    const review=button(canApprove(a)?'Review draft':'View details',async()=>openReview(a));
    review.dataset.record=a.id;d.append(review);return d;
  }));
  el('outboxMore').hidden=!remaining;
}
function openReview(a){
  focusedRecord=a;
  setText('reviewTitle',a.op==='reply'?'Review reply':'Review message');
  setText('reviewRecipient',a.chat);
  el('reviewQuoteLabel').hidden=a.op!=='reply';el('reviewQuote').hidden=a.op!=='reply';
  setText('reviewQuote',a.op==='reply'?(a.reply_kind==='voice'?'Voice note':a.reply_kind==='text'?'Text message':a.reply_kind||'Quoted item no longer available')+(a.reply_created?' · '+when(a.reply_created,effectiveZone):'')+(a.reply_excerpt?'\n'+a.reply_excerpt:''):'');
  el('reviewQuote').style.whiteSpace='pre-wrap';
  setText('reviewBody',a.body);
  setText('reviewState',getState(a)[0]+' · '+(sourceLabels[sourceOf(a)]||'Agent key')+' · '+when(a.created,effectiveZone));
  setText('reviewHint',a.state==='unknown'?'Check WhatsApp before retrying; Walter could not confirm whether this was sent.':
    canApprove(a)?'Approval queues this exact message. Need a change? Edit the draft in the originating AI chat.':
    a.state==='pending'?'The quoted target is no longer available. This draft cannot be approved.':'');
  setText('reviewError','');
  el('reviewApprove').hidden=!canApprove(a);
  el('reviewCancel').hidden=!['pending','queued'].includes(a.state);
  if(!el('outReview').open)el('outReview').showModal();
}
el('reviewBack').onclick=()=>el('outReview').close();
el('outReview').addEventListener('close',()=>{
  const back=focusedRecord&&[...el('sends').querySelectorAll('button')].find(b=>b.dataset.record===focusedRecord.id);
  focusedRecord=null;setText('reviewRecipient','');setText('reviewQuote','');setText('reviewBody','');
  if(!el('app').hidden&&activeView==='outbox')(back||el('outbox')).focus();
});
async function decideReview(decision){
  const a=focusedRecord;
  if(!a||decisionBusy||decision==='approve'&&!canApprove(a))return;
  if(decision==='cancel'&&!confirm('Cancel the selected draft? If already sending, Walter may not be able to cancel it.'))return;
  decisionBusy=true;el('reviewApprove').disabled=true;el('reviewCancel').disabled=true;
  try {
    await api('/admin/sends/'+encodeURIComponent(a.id)+'/'+decision,'POST');
    el('outReview').close();
    // Keep write success distinct from a subsequent list-refresh failure.
    const result=decision==='approve'?'Approved and queued. Delivery has not been confirmed.':'Draft cancelled.';
    setText('outboxStatus',result);
    await outbox(false,true).catch(()=>setText('outboxStatus',result+' Refresh the Outbox to check its status.'));
  } catch(e){
    if(!el('app').hidden)setText('reviewError',e.message.includes('(409)')?'This draft changed, expired, or its quoted target is gone. Close this review and refresh the Outbox.':e.message);
  } finally {decisionBusy=false;el('reviewApprove').disabled=false;el('reviewCancel').disabled=false}
}
el('reviewApprove').onclick=()=>decideReview('approve');
el('reviewCancel').onclick=()=>decideReview('cancel');
for(const id of ['outboxFilter','outboxSource'])el(id).onchange=renderOutbox;
el('outboxMore').onclick=action(()=>outbox(true));
el('overviewRefresh').onclick=action(async()=>{
  await refreshDashboard();await loadConnector(false).catch(()=>{});
  if(!Object.values(policySnapshots).some(p=>p.dirty()))await connectorPolicies().catch(()=>{});
  await outbox();
});

action(async()=>{try{await restore()}catch{await loginMode()}})();
