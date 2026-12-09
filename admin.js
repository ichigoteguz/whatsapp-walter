'use strict';
const el=id=>document.getElementById(id);
let qrUrl='', pairExpiry, loginViewRequest=0, keyExpiry, defaultAgentChat='', chatLimit=5, chatNames=[], catalogBusy=false;
const issueStatus=t=>el('issueStatus').textContent=t;
function clearIssued(){
  clearTimeout(keyExpiry); el('issued').textContent=''; el('copyKey').hidden=true;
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
  const b=document.createElement('button'); b.textContent=name; b.onclick=action(fn);return b;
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
    el('audioHours').value=s.audio_hours; el('itemDays').value=s.item_days;
  }
}
const dashFields=['dashConnection','dashDetected','dashTranscribed','dashWork','dashElapsed','dashRetry','dashUpdated'];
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
  if (el('app').hidden || dashboardBusy) return;
  dashboardBusy=true;
  try {
    const d=await api('/admin/dashboard'), n=d.note;
    if (el('app').hidden) return;
    const show=(id,value)=>el(id).textContent=value;
    const labels={audio_pending:'Waiting for audio download',audio_failed:'Audio download failed',
      transcript_pending:'Waiting for Parakeet',transcript_failed:'Transcription failed',
      audio_expired:'Audio expired before transcription',ready:'Transcript ready'};
    const waiting='Idle, waiting for an agent request';
    show('dashConnection',d.connection.replaceAll('_',' ')+' since '+when(d.since,d.effective_timezone));
    show('dashDetected',when(n?.created,d.effective_timezone));
    show('dashTranscribed',when(d.last_transcribed,d.effective_timezone));
    show('dashWork',n?.transcribing_since?'Parakeet is transcribing':(n?(labels[n.state]||n.state.replaceAll('_',' ')):waiting));
    const workStart=n?.state==='audio_pending'?n.created:n?.state==='transcript_pending'?(n.transcribing_since||n.audio_at||n.created):null;
    show('dashElapsed',workStart?elapsed(workStart,d.checked_at):'Not running');
    show('dashRetry',n?.retry_at?n.tries+' failed attempts; next try in '+elapsed(d.checked_at,n.retry_at):
         n?.tries?n.tries+' failed attempt'+(n.tries===1?'':'s'):'No retries');
    show('dashUpdated','Updated '+when(d.checked_at,d.effective_timezone));
    await loadConnector(false).catch(()=>{});
  } catch(e) {
    if(!el('app').hidden) el('dashUpdated').textContent='Status refresh failed. Will retry.';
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
    chatNames=data.chats; chatLimit=limit; renderChatOptions();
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
  el('connectorForm').hidden=c.mode!=='scoped';
  const active=Object.entries({Send:c.send,Reply:c.reply}).filter(([,value])=>value==='approve').map(([op])=>op+' ('+(c[op.toLowerCase()+'_chats']||[]).join(', ')+')');
  el('connectorWrites').textContent=active.length?active.join(' and ')+' require approval in the Walter Outbox':'Not available through ChatGPT';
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
async function agents() {
  const target=el('agents'); target.replaceChildren();
  for(const a of await api('/admin/agents')) {
    if(!a.enabled) continue;
    const d=document.createElement('div');d.className='row';d.textContent=a.label+' · '+a.scope.ops.join(', ')+' | '+(a.scope.all_chats?'All chats for reading '+(a.scope.chats.length?'(writes: '+a.scope.chats.join(', ')+')':'') : a.scope.chats.join(', '))+' ';
    d.append(button('Revoke',async()=>{if(confirm('Revoke this key?')){await api('/admin/agents/'+a.id,'DELETE');await agents()}}));
    target.append(d);
  }
}
async function outbox() {
  const target=el('sends');target.replaceChildren();
  for(const a of await api('/admin/sends')) {
    const d=document.createElement('div'); d.className='row';
    const header=document.createElement('div');
    header.textContent=(a.connector_draft?'ChatGPT draft · ':'')+a.op+' to '+a.chat+' · '+a.state;
    d.append(header);
    const quote=a.op==='reply'?'Reply to '+(a.reply_kind||'unavailable item')+' ['+(a.reply_item||'')+']'+(a.reply_excerpt?'\n'+a.reply_excerpt:''):'';
    if(quote){ const q=document.createElement('div');q.textContent=quote;d.append(q); }
    const body=document.createElement('pre');
    body.style.whiteSpace='pre-wrap';body.textContent=a.body;d.append(body);
    if(a.state==='pending'&&(a.op!=='reply'||a.reply_kind)) d.append(button('Approve',async()=>{
      if(confirm(a.op+' to '+a.chat+'?\n'+(quote?quote+'\n\n':'\n')+a.body)){
        await api('/admin/sends/'+a.id+'/approve','POST');await outbox();
      }
    }));
    if(['pending','queued'].includes(a.state)) d.append(button('Cancel',async()=>{await api('/admin/sends/'+a.id+'/cancel','POST');await outbox()}));
    target.append(d);
  }
}
function locked() {
  clearPair(); el('linkStatus').textContent=''; clearIssued(); issueStatus(''); el('agentChats').value=''; el('allChats').checked=false; el('connectorWriteKey').checked=false;
  for(const id of ['connectorScope','connectorWrites','connectorStatus'])el(id).textContent='';
  el('connectorChats').value=''; el('connectorAll').checked=false; el('connectorForm').hidden=true;
  chatNames=[]; chatLimit=5; renderChatOptions(); el('moreChats').hidden=true; el('chatLoadStatus').textContent='';
  for(const id of dashFields) el(id).textContent='';
  el('app').hidden=true; el('login').hidden=false; el('logout').hidden=true;
  for(const id of ['agents','sends','issued']) el(id).replaceChildren();
  for(const id of ['chat','asr','label']) el(id).value='';
}
async function restore() {
  await refresh(true);
  el('app').hidden=false; el('login').hidden=true; el('logout').hidden=false;
  refreshDashboard(); loadChatOptions(5);
  await loadConnector(true).catch(()=>{});
  await agents(); await outbox();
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
  status(!p.same_site?'Use the Walter address where you set up your passkey.':enrolled?'Sign in with your passkey.':'Set up your passkey.');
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
  await api('/admin/session','DELETE');
  locked(); await loginMode();
  status('Signed out.');
});
action(async()=>{try{await restore()}catch{await loginMode()}})();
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
  await api('/admin/settings','POST',{chat:el('chat').value.trim(),
    asr:el('asr').value.trim(),audio_hours:Number(el('audioHours').value),item_days:Number(el('itemDays').value),
    send:el('send').value,reply:el('reply').value,
    ...(!el('messageTimezone').disabled?{message_timezone:el('messageTimezone').value.trim()}:{})});
  await refresh(true);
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
    keyExpiry=setTimeout(()=>{clearIssued();issueStatus('The key is no longer displayed. Revoke it if you did not save it.');},300000);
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
el('outbox').onclick=action(outbox);
