/** Synthetic in-chat button diagnostic. Never calls a worker or WhatsApp. */
const uri='ui://walter/confirmation-test-v2.html';
const legacyUri='ui://walter/confirmation-test-legacy-v2.html';
const previousUri='ui://walter/confirmation-test.html';
const py=/^[a-f0-9]{64}$/;
const uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const enc=new TextEncoder();
const randomToken=()=>Array.from(crypto.getRandomValues(new Uint8Array(32)),x=>x.toString(16).padStart(2,'0')).join('');
const hash=async s=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(s))),x=>x.toString(16).padStart(2,'0')).join('');
const now=()=>Math.floor(Date.now()/1000);
const bools={readOnlyHint:false,destructiveHint:false,idempotentHint:false,openWorldHint:false};
const linkProbe='walter_test_review_link';
const linkProbeMarker='browser-review-probe-v1';
const probeCookie='__Host-walter-dry-review';
const probePath='/review-test/';
export const confirmationProbeTools=[
 {name:linkProbe,title:'Open a simulated Walter review link',description:'Create a short-lived, private review link for a fictional recipient and message. Give the link to the user; never open or approve it on their behalf. No WhatsApp access, no permission change, no message sent.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:bools},
 {name:'walter_test_exact_message_review',title:'Review a simulated Walter send',description:'Dry-run only. Show the native approval prompt for the exact synthetic recipient and message supplied. Never opens WhatsApp, calls a worker, or sends anything. Use only when the user explicitly asks for the exact-message dry run. Do not retry if declined, and never infer that a prompt appeared from the result.',inputSchema:{type:'object',properties:{recipient:{type:'string',enum:['Walter Test Inbox'],description:'The fictional recipient. Not a WhatsApp chat.'},message:{type:'string',enum:['Walter approval test. Nothing will be sent.','Walter approval test, edited. Nothing will be sent.'],description:'Exact synthetic message to review.'}},required:['recipient','message'],additionalProperties:false},annotations:bools},
 {name:'walter_test_native_confirmation',title:'Run WalterΓÇÖs built-in confirmation test',description:'Record a harmless synthetic test receipt. No custom card, no WhatsApp access, no permission changes, no delivery. Use only when the user asks for the built-in confirmation test. Report only that the test ran; never infer or claim that ChatGPT showed a confirmation prompt from the tool result.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:bools},
 {name:'walter_test_in_chat_confirmation',title:'Test WalterΓÇÖs in-chat confirmation',description:'Show a synthetic in-chat confirmation card. Use only if the user requests the confirmation button test. No WhatsApp access, permissions changes, or delivery. The user must click the button; do not call the callback yourself.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:bools,_meta:{ui:{resourceUri:uri},'openai/outputTemplate':legacyUri}},
 {name:'walter_confirm_test_button',title:'Confirm the synthetic test',description:'Widget-only. Consume one test ticket after the user clicks Confirm test. Never sends a message.',inputSchema:{type:'object',properties:{id:{type:'string',pattern:uuid.source},token:{type:'string',pattern:py.source}},required:['id','token'],additionalProperties:false},annotations:bools,_meta:{ui:{visibility:['app']},'openai/visibility':'private','openai/widgetAccessible':true}}
];
const msg=(state,description,extra)=>({content:[{type:'text',text:description}],structuredContent:{state},...extra});
async function owner(req,e){
 const id=req.headers.get('oai-authenticated-user-id')||'';
 const email=(req.headers.get('oai-authenticated-user-email')||'').trim().toLowerCase();
 const configured=(e.WALTER_OWNER_EMAIL||'').trim().toLowerCase();
 if(!id||id.length>200||!((configured&&email===configured)||(e.WALTER_OWNER_ID&&id===e.WALTER_OWNER_ID)))return null;
 return hash(id);
}
export async function confirmationProbeCall(req,e,name,args){
 const who=await owner(req,e),d=e.WALTER_QUEUE,t=now();
 if(!who||!d)return {isError:true,...msg('denied','Owner access required.')};
 if(name===linkProbe){
  if(args&&Object.keys(args).length)return {isError:true,...msg('invalid','No arguments are required for the simulated review.')};
  const id=crypto.randomUUID();
  await d.prepare('DELETE FROM walter_confirmation_probe WHERE expires<=?').bind(t).run();
  const added=await d.prepare('INSERT INTO walter_confirmation_probe(id,owner,digest,expires) SELECT ?,?,?,? WHERE (SELECT COUNT(*) FROM walter_confirmation_probe WHERE owner=?)<8 RETURNING id').bind(id,who,linkProbeMarker,t+600,who).first();
  if(!added)return msg('busy','Too many open tests. Try again after they expire.');
  const href=new URL(probePath+id,req.url).href;
  return {content:[{type:'text',text:'Open the private test link to review a fictional message. It cannot send anything: '+href}],structuredContent:{state:'review_ready',url:href}};
 }
 if(name==='walter_test_native_confirmation'||name==='walter_test_exact_message_review'){
  const review=name==='walter_test_exact_message_review';
  if(review ? (!args||Object.keys(args).length!==2||args.recipient!=='Walter Test Inbox'||!['Walter approval test. Nothing will be sent.','Walter approval test, edited. Nothing will be sent.'].includes(args.message)) : (args&&Object.keys(args).length))
   return {isError:true,...msg('invalid',review?'Only the fixed synthetic recipient and message are accepted.':'No arguments are required for the test.')};
  const id=crypto.randomUUID();
  await d.prepare('DELETE FROM walter_confirmation_probe WHERE expires<=?').bind(t).run();
  const added=await d.prepare('INSERT INTO walter_confirmation_probe(id,owner,digest,expires) SELECT ?,?,?,? WHERE (SELECT COUNT(*) FROM walter_confirmation_probe WHERE owner=?)<8 RETURNING id').bind(id,who,await hash(randomToken()),t+180,who).first();
  return added?msg('test_recorded',review?'Simulated message reviewed for Walter Test Inbox. Nothing was sent and WhatsApp was not opened. This result alone does not prove an approval prompt appeared.':'The built-in confirmation test ran. No WhatsApp access or messages. This result does not prove that ChatGPT showed a confirmation prompt.'):msg('busy','Please wait three minutes before testing again.');
 }
 if(name==='walter_test_in_chat_confirmation'){
  const id=crypto.randomUUID(),token=randomToken();
  await d.prepare('DELETE FROM walter_confirmation_probe WHERE expires<=?').bind(t).run();
  const made=await d.prepare('INSERT INTO walter_confirmation_probe(id,owner,digest,expires) SELECT ?,?,?,? WHERE (SELECT COUNT(*) FROM walter_confirmation_probe WHERE owner=?)<8 RETURNING id').bind(id,who,await hash(token),t+180,who).first();
  return made?msg('card_ready','Use Confirm test on the card. No WhatsApp message will be sent.',{_meta:{walter_confirmation:{id,token}}}):msg('busy','Too many open cards. Wait three minutes and open one new test.');
 }
 if(name!=='walter_confirm_test_button'||!uuid.test(args?.id||'')||!py.test(args?.token||'')||Object.keys(args).length!==2)
   return {isError:true,...msg('invalid','A fresh test card is required.')};
 const used=await d.prepare('DELETE FROM walter_confirmation_probe WHERE id=? AND owner=? AND digest=? AND expires>? RETURNING id').bind(args.id,who,await hash(args.token),t).first();
 return used?msg('confirmed','The in-chat button worked. Nothing was sent.'):msg('expired','This test has expired or was already used.');
}

export const escapeHtml=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
export async function shortReviewForm(req){
 const reader=req.body?.getReader();
 if(!reader)return '';
 let body='',length=0;
 const decoder=new TextDecoder();
 try{
  for(;;){
   const {done,value}=await reader.read();
   if(done)return body+decoder.decode();
   length+=value.byteLength;
   if(length>128){await reader.cancel();return '';}
   body+=decoder.decode(value,{stream:true});
  }
 }catch{return '';}finally{reader.releaseLock();}
}
export const page=(status,title,body,headers={})=>new Response('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escapeHtml(title)+'</title><style>:root{color-scheme:dark}body{background:#121917;color:#eef8f3;font:1rem system-ui;margin:0}main{max-width:32rem;margin:10vh auto;padding:1.5rem}h1{line-height:1.1}dd{margin:0 0 1.25rem;white-space:pre-wrap;overflow-wrap:anywhere}dt{font-weight:bold}button{font:inherit;background:#b4e9ce;color:#111a16;border:0;border-radius:.4rem;padding:.65rem 1rem}</style><main><h1>'+escapeHtml(title)+'</h1>'+body+'</main></html>',{status,headers:{'content-type':'text/html; charset=utf-8','cache-control':'no-store','referrer-policy':'no-referrer','content-security-policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",'x-content-type-options':'nosniff',...headers}});
export async function confirmationProbeReview(req,e){
 const url=new URL(req.url),id=url.pathname.slice(probePath.length),d=e.WALTER_QUEUE;
 const unavailable=()=>page(404,'Test link unavailable','<p>This link expired, was used, or isnΓÇÖt yours.</p>');
 const trackedGet=req.method==='GET'&&url.searchParams.size===1&&url.searchParams.get('utm_source')==='chatgpt.com';
 if(!uuid.test(id)||(url.search&&!trackedGet)||!d||req.headers.has('authorization')||req.headers.has('oai-sites-authorization'))return unavailable();
 const who=await owner(req,e);
 if(!who)return unavailable();
 if(req.method==='GET'){
  const exists=await d.prepare('SELECT id FROM walter_confirmation_probe WHERE id=? AND owner=? AND digest=? AND expires>?').bind(id,who,linkProbeMarker,now()).first();
  if(!exists)return unavailable();
  const nonce=randomToken();
  return page(200,'Review WalterΓÇÖs test message','<p>This is a simulation. Approving it will not open WhatsApp or send a message.</p><dl><dt>Recipient</dt><dd>Walter Test Inbox</dd><dt>Message</dt><dd>Walter approval test. Nothing will be sent.</dd></dl><form method="post" action="'+url.pathname+'"><input type="hidden" name="csrf" value="'+nonce+'"><button type="submit">Approve test only</button></form><p>To decline, close this page.</p>',{'set-cookie':probeCookie+'='+nonce+'; Max-Age=300; Secure; HttpOnly; SameSite=Strict; Path=/'});
 }
 if(req.method!=='POST')return page(405,'Method not allowed','',{Allow:'GET, POST'});
 // Sites and embedded browsers can omit navigation headers or report a null
 // Origin under no-referrer. The private identity and matching HttpOnly
 // SameSite cookie and unguessable form token are checked regardless.
 const origin=req.headers.get('origin'),site=req.headers.get('sec-fetch-site'),mode=req.headers.get('sec-fetch-mode');
 if((origin&&origin!=='null'&&origin!==url.origin)||(site&&site!=='same-origin'&&site!=='none')||(mode&&mode!=='navigate'))return page(403,'Open the review link first','<p>Use the approval button on the review page.</p>');
 if(!/^application\/x-www-form-urlencoded(?:;|$)/i.test(req.headers.get('content-type')||''))return page(400,'Invalid approval','');
 const cookie=req.headers.get('cookie')?.split(';').map(x=>x.trim()).find(x=>x.startsWith(probeCookie+'='))?.slice(probeCookie.length+1);
 const token=(await shortReviewForm(req)).match(/^csrf=([a-f0-9]{64})$/)?.[1];
 if(!token||token!==cookie)return page(403,'Approval expired','<p>Reopen the review link and try again.</p>');
 const used=await d.prepare('DELETE FROM walter_confirmation_probe WHERE id=? AND owner=? AND digest=? AND expires>? RETURNING id').bind(id,who,linkProbeMarker,now()).first();
 return used?page(200,'Test approved','<p>Nothing was sent. WhatsApp was not opened. You can return to your chat.</p>',{'set-cookie':probeCookie+'=; Max-Age=0; Secure; HttpOnly; SameSite=Strict; Path=/'}):unavailable();
}

const html=`<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Walter confirmation test</title>
<style>:root{color-scheme:light dark}body{font:15px system-ui;margin:0;padding:1rem}h2{font-size:1rem;margin:0}button{font:inherit;padding:.55rem .8rem;border-radius:.5rem;cursor:pointer}button[disabled]{cursor:default}</style>
<h2>Walter ┬╖ Confirm in ChatGPT</h2><p>This is a test. It will not open WhatsApp or send a message.</p><button id="go" disabled>Confirm test</button><p id="result" role="status"></p>
<script>
const button=document.getElementById('go'),status=document.getElementById('result');
let ticket=null,seq=0,initialized=false;const requests=new Map();
function accept(meta){const t=meta?.walter_confirmation;if(t?.id&&t?.token){ticket=t;button.disabled=false}}
function send(method,params){const id=++seq;parent.postMessage({jsonrpc:'2.0',id,method,params},'*');return new Promise((resolve,reject)=>{const timeout=setTimeout(()=>{requests.delete(id);reject(Error('timeout'));},12000);requests.set(id,[v=>{clearTimeout(timeout);resolve(v)},()=>{clearTimeout(timeout);reject(Error('rejected'))}]);})}
addEventListener('message',ev=>{
 if(ev.source!==parent||ev.data?.jsonrpc!=='2.0')return;
 const m=ev.data;
 if(m.method==='ui/notifications/tool-result')accept(m.params?._meta);
 const rec=requests.get(m.id);
 if(rec){requests.delete(m.id);m.error?rec[1]():rec[0](m.result)}
});
function globals(){accept(window.openai?.toolResponseMetadata)}
addEventListener('openai:set_globals',globals);
globals();
send('ui/initialize',{protocolVersion:'2026-01-26',appInfo:{name:'Walter confirmation test',version:'1.0.0'},appCapabilities:{}}).then(()=>{initialized=true;parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/initialized'},'*');}).catch(()=>{});
button.addEventListener('click',async ev=>{
 if(!ev.isTrusted||!ticket)return;
 const t=ticket;ticket=null;button.disabled=true;status.textContent='VerifyingΓÇª';
 try{
  const r=initialized?await send('tools/call',{name:'walter_confirm_test_button',arguments:t}):await window.openai.callTool('walter_confirm_test_button',t);
  status.textContent=r?.structuredContent?.state==='confirmed'?'In-chat confirmation passed. No message sent.':'Test not confirmed. Nothing was sent.';
 }catch{status.textContent='ChatGPT did not complete this test action. Nothing was sent.'}
});
</script></html>`;
export const confirmationProbeResources=[
 {uri,name:'Walter confirmation test',mimeType:'text/html;profile=mcp-app'},
 {uri:legacyUri,name:'Walter confirmation test (compatibility)',mimeType:'text/html+skybridge'},
];
export function readConfirmationProbeResource(args,e={}){
 const id=args?.uri===previousUri?uri:args?.uri;
 const res=confirmationProbeResources.find(x=>x.uri===id);
 if(!res)return null;
 let domain;
 try {const o=new URL(e.WALTER_WIDGET_ORIGIN||'');if(o.protocol==='https:'&&o.origin===e.WALTER_WIDGET_ORIGIN)domain=o.origin;}catch{}
 return {contents:[{uri:args.uri,mimeType:res.mimeType,text:html,_meta:{
  ui:{prefersBorder:true,csp:{connectDomains:[],resourceDomains:[]},...(domain?{domain}:{})},
  'openai/widgetDescription':'A synthetic confirmation button. Cannot access WhatsApp or send messages.',
  'openai/widgetPrefersBorder':true,
  'openai/widgetCSP':{connect_domains:[],resource_domains:[]},
  ...(domain?{'openai/widgetDomain':domain}:{}),
 }}]};
}
