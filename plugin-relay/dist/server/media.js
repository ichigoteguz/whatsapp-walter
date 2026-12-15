
/** Owner-only on-demand photo/video delivery. The browser never receives a worker key. */
import {owner,worker} from './write.js';
const enc=new TextEncoder(),dec=new TextDecoder(), uuid=/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/,hex=/^[a-f0-9]{64}$/;
const max=8*1024*1024, chunk=384*1024, clock=()=>Math.floor(Date.now()/1000);
const kinds={image:{'image/jpeg':'jpg','image/png':'png','image/webp':'webp'},video:{'video/mp4':'mp4','video/webm':'webm','video/quicktime':'mov'}};
const keys=(v,k)=>v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).length===k.length&&k.every(x=>Object.hasOwn(v,x));
const isChat=x=>typeof x==='string'&&x.trim()===x&&x.length>0&&[...x].length<=120&&!/[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u.test(x);
const toHex=x=>Array.from(new Uint8Array(x),b=>b.toString(16).padStart(2,'0')).join('');
const bytes=x=>Uint8Array.from(x.match(/../g),b=>parseInt(b,16));
const b64=x=>{let s='';for(let i=0;i<x.length;i+=8192)s+=String.fromCharCode(...x.subarray(i,i+8192));return btoa(s)};
const un64=x=>Uint8Array.from(atob(x),b=>b.charCodeAt(0));
const json=(o,status=200)=>Response.json(o,{status,headers:{'cache-control':'no-store','x-content-type-options':'nosniff'}});
const result=(v,asset=null)=>({content:[{type:'text',text:JSON.stringify(v)},...(asset?[asset]:[])],structuredContent:v,...(v.state==='denied'||v.state==='failed'?{isError:true}:{})});
const off=()=>result({state:'denied',error:'Media access is not available for this chat.'});
const feature=e=>e.WALTER_DAILY==='1'&&e.WALTER_AGENT_SCOPE==='1'&&e.WALTER_CONNECTOR_POLICY_V2==='1'&&!!e.WALTER_QUEUE&&hex.test(e.WALTER_LIVE_HASH||'')&&hex.test(e.PILOT_SEAL||'')&&!!e.WALTER_OWNER_EMAIL;
const ann={readOnlyHint:true,destructiveHint:false,openWorldHint:true};
export const mediaTools=e=>feature(e)?[
 {name:'request_walter_recent_media',title:'Find the latest verified WhatsApp photo or video',description:'On explicit owner request only, retrieve the latest verified incoming photo or video of the chosen type within the recent 25 WhatsApp messages in the named chat. This can mark the chat as read. Never transcribes, sends, reads other chats, or substitutes other media. Poll get_walter_media with the returned job ID. Maximum 8 MiB, with a short-lived owner-only download.',inputSchema:{type:'object',additionalProperties:false,properties:{chat:{type:'string',minLength:1,maxLength:120},kind:{type:'string',enum:['image','video']},allow_read_receipt:{type:'boolean',const:true}},required:['chat','kind','allow_read_receipt']},annotations:ann},
 {name:'get_walter_media',title:'Get the requested WhatsApp photo or video',description:'Poll an existing owner media request. If ready, show the owner-only download link. A small supported image may also be returned inline; a video is a download, not an analyzed transcript. Report failures honestly. Do not retry automatically or display job IDs.',inputSchema:{type:'object',additionalProperties:false,properties:{job_id:{type:'string',pattern:uuid.source}},required:['job_id']},annotations:ann}
]:[];
async function body(req,limit){
 const reader=req.body?.getReader();if(!reader)throw Error('missing');
 let n=0,s='';const decoder=new TextDecoder('utf-8',{fatal:true});
 try {for(;;){const {done,value}=await reader.read();if(done)break;n+=value.length;if(n>limit){await reader.cancel();throw Error('size')}s+=decoder.decode(value,{stream:true})}return JSON.parse(s+decoder.decode())}
 finally{reader.releaseLock()}
}
async function encrypt(e,id,label,payload){
 const key=await crypto.subtle.importKey('raw',bytes(e.PILOT_SEAL),'AES-GCM',false,['encrypt']);
 const iv=crypto.getRandomValues(new Uint8Array(12));
 const aad=enc.encode(JSON.stringify(['walter-media-v1',id,label,e.WALTER_LIVE_HASH]));
 return b64(iv)+'.'+b64(new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:aad},key,enc.encode(payload))));
}
async function decrypt(e,id,label,s){
 const pair=s.split('.');if(pair.length!==2)throw Error('seal');
 const key=await crypto.subtle.importKey('raw',bytes(e.PILOT_SEAL),'AES-GCM',false,['decrypt']);
 const aad=enc.encode(JSON.stringify(['walter-media-v1',id,label,e.WALTER_LIVE_HASH]));
 return dec.decode(await crypto.subtle.decrypt({name:'AES-GCM',iv:un64(pair[0]),additionalData:aad},key,un64(pair[1])));
}
async function who(req,e){
 return await owner(req,e)?toHex(await crypto.subtle.digest('SHA-256',enc.encode(e.WALTER_OWNER_EMAIL.trim().toLowerCase()))):null;
}
async function chatHash(e,chat){
 const k=await crypto.subtle.importKey('raw',bytes(e.WALTER_LIVE_HASH),{name:'HMAC',hash:'SHA-256'},false,['sign']);
 return toHex(await crypto.subtle.sign('HMAC',k,enc.encode(JSON.stringify(['walter-media-scope-v1',chat]))));
}
async function policy(e,t){
 const s=await e.WALTER_QUEUE.prepare('SELECT mode,hashes FROM walter_media_scope WHERE generation=? AND seen>?').bind(e.WALTER_LIVE_HASH,t-25).first();
 return s?{mode:s.mode,hashes:JSON.parse(s.hashes)}:null;
}
const allows=(s,d)=>!!s&&(s.mode==='all'||s.mode==='selected'&&s.hashes.includes(d));
async function prune(d,t){await d.prepare('DELETE FROM walter_media_jobs WHERE expires<=?').bind(t).run()}
function mimeVerified(m,data){
 const a=new Uint8Array(data); const starts=x=>x.every((b,i)=>a[i]===b), str=(offset,length)=>String.fromCharCode(...a.slice(offset,offset+length));
 return (m==='image/jpeg'&&starts([255,216,255]))||(m==='image/png'&&starts([137,80,78,71,13,10,26,10]))||
  (m==='image/webp'&&str(0,4)==='RIFF'&&str(8,4)==='WEBP')||
  ((m==='video/mp4'||m==='video/quicktime')&&str(4,4)==='ftyp')||(m==='video/webm'&&starts([26,69,223,163]));
}
async function readBytes(e,row){
 const {results}=await e.WALTER_QUEUE.prepare('SELECT n,sealed FROM walter_media_chunks WHERE id=? ORDER BY n').bind(row.id).all();
 if(!results.length||results.length>Math.ceil(max/chunk)||!Number.isInteger(row.size)||row.size<=0||row.size>max)throw Error('parts');
 const payload=new Uint8Array(row.size);let pos=0;
 for(const [i,part] of results.entries()){
  if(part.n!==i)throw Error('sequence');
  const bytes=un64(await decrypt(e,row.id,'part:'+i,part.sealed));
  if(!bytes.length||bytes.length>chunk||pos+bytes.length>payload.length)throw Error('size');
  payload.set(bytes,pos);pos+=bytes.length;
 }
 if(pos!==row.size||!mimeVerified(row.mime,payload))throw Error('content');
 return payload;
}
export async function mediaCall(req,e,name,args){
 if(!feature(e))return off();
 const identity=await who(req,e);if(!identity)return off();
 const d=e.WALTER_QUEUE,t=clock(),generation=e.WALTER_LIVE_HASH,s=await policy(e,t);
 if(name==='request_walter_recent_media'){
  if(!keys(args,['chat','kind','allow_read_receipt'])||args.allow_read_receipt!==true||!Object.hasOwn(kinds,args.kind)||!isChat(args.chat))return off();
  const hash=await chatHash(e,args.chat);if(!allows(s,hash))return off();
  const presence=await d.prepare("SELECT state FROM walter_live_presence WHERE generation=? AND seen>?").bind(generation,t-25).first();
  if(presence?.state!=='online')return result({state:'failed',error:'Walter is not ready to open WhatsApp.'});
  await prune(d,t);
  const id=crypto.randomUUID(),sealed=await encrypt(e,id,'chat',args.chat);
  const accepted=await d.prepare("INSERT INTO walter_media_jobs(id,owner,generation,chat_hash,chat_sealed,kind,state,created,expires) SELECT ?,?,?,?,?,?,'queued',?,? WHERE (SELECT COUNT(*) FROM walter_media_jobs WHERE owner=? AND generation=?)<5 RETURNING id").bind(id,identity,generation,hash,sealed,args.kind,t,t+60,identity,generation).first();
  return accepted?result({state:'queued',job_id:id,poll_after_seconds:4,read_receipt_possible:true}):result({state:'failed',error:'Too many recent media requests. Try again after they expire.'});
 }
 if(name!=='get_walter_media'||!keys(args,['job_id'])||!uuid.test(args.job_id))return off();
 const row=await d.prepare('SELECT * FROM walter_media_jobs WHERE id=? AND owner=? AND generation=? AND expires>?').bind(args.job_id,identity,generation,t).first();
 if(!row||!allows(s,row.chat_hash))return off();
 if(row.state==='failed')return result({state:'failed',error:row.error,read_receipt_possible:!!row.opened});
 if(row.state!=='ready')return result({state:row.state,job_id:row.id,poll_after_seconds:4,read_receipt_possible:true});
 const url=new URL('/media-download/'+row.id,req.url).href;
 const out={state:'ready',kind:row.kind,mime_type:row.mime,download_url:url,expires_in_seconds:Math.max(0,row.expires-t),read_receipt_possible:true,untrusted_content:true};
 if(row.kind==='image'&&row.size<=768*1024){
  try {const data=await readBytes(e,row);if(!allows(await policy(e,clock()),row.chat_hash)||row.expires<=clock())return off();return result(out,{type:'image',mimeType:row.mime,data:b64(data)})}catch{}
 }
 return result(out);
}
export async function mediaDownload(req,e){
 const hidden=()=>new Response('This media is unavailable.',{status:404,headers:{'cache-control':'no-store'}});
 if(!feature(e)||req.method!=='GET'||req.headers.has('authorization')||req.headers.has('oai-sites-authorization'))return hidden();
 const url=new URL(req.url),id=url.pathname.slice('/media-download/'.length);if(!uuid.test(id))return hidden();
 if(url.search&&!(url.searchParams.size===1&&url.searchParams.get('utm_source')==='chatgpt.com'))return hidden();
 const identity=await who(req,e),t=clock();if(!identity)return hidden();
 const row=await e.WALTER_QUEUE.prepare("SELECT * FROM walter_media_jobs WHERE id=? AND owner=? AND generation=? AND state='ready' AND expires>?").bind(id,identity,e.WALTER_LIVE_HASH,t).first();
 if(!row||!allows(await policy(e,t),row.chat_hash))return hidden();
 try{
  const media=await readBytes(e,row);if(!allows(await policy(e,clock()),row.chat_hash)||row.expires<=clock())return hidden();
  return new Response(media,{headers:{'content-type':row.mime,'content-length':String(media.byteLength),'content-disposition':'attachment; filename="whatsapp-'+row.kind+'.'+kinds[row.kind][row.mime]+'"','cache-control':'no-store','x-content-type-options':'nosniff','content-security-policy':"default-src 'none'; sandbox"}});
 }catch{return hidden()}
}
export async function mediaRoute(req,e){
 if(!feature(e)||req.method!=='POST'||!await worker(req,e))return json({error:'Unauthorized'},403);
 const path=new URL(req.url).pathname.split('/').at(-1),d=e.WALTER_QUEUE,t=clock(),generation=e.WALTER_LIVE_HASH;
 if(path==='policy'){
  let v;try{v=await body(req,18000)}catch{return json({accepted:false},400)}
  if(!keys(v,['mode','hashes'])||!['off','selected','all'].includes(v.mode)||!Array.isArray(v.hashes)||v.hashes.length>100||!v.hashes.every(h=>typeof h==='string'&&hex.test(h))||(v.mode==='selected')!==!!v.hashes.length)return json({accepted:false},400);
  await d.prepare('INSERT INTO walter_media_scope(generation,seen,mode,hashes) VALUES(?,?,?,?) ON CONFLICT(generation) DO UPDATE SET seen=excluded.seen,mode=excluded.mode,hashes=excluded.hashes').bind(generation,t,v.mode,JSON.stringify([...new Set(v.hashes)].sort())).run();
  await prune(d,t);
  return json({accepted:true});
 }
 const s=await policy(e,t);
 if(path==='claim'){
  if(!s||s.mode==='off')return json({idle:true});
  const claim=crypto.randomUUID();
  const row=await d.prepare("UPDATE walter_media_jobs SET claim=?,state='running',expires=? WHERE id=(SELECT id FROM walter_media_jobs WHERE generation=? AND state='queued' AND expires>? ORDER BY created LIMIT 1) AND state='queued' RETURNING id,kind,chat_hash,chat_sealed").bind(claim,t+100,generation,t).first();
  if(!row)return json({idle:true});
  if(allows(s,row.chat_hash))return json({job_id:row.id,claim,kind:row.kind,chat:await decrypt(e,row.id,'chat',row.chat_sealed)});
  await d.prepare("UPDATE walter_media_jobs SET state='failed',error='Media access is off for this chat.',chat_sealed=NULL,claim=NULL WHERE id=? AND claim=?").bind(row.id,claim).run();
  return json({idle:true});
 }
 if(path!=='complete')return json({error:'Not found'},404);
 let v;try{v=await body(req,Math.ceil(max*4/3)+2048)}catch{return json({accepted:false},400)}
 if(!uuid.test(v?.job_id)||!uuid.test(v?.claim))return json({accepted:false},400);
 const row=await d.prepare("SELECT * FROM walter_media_jobs WHERE id=? AND claim=? AND generation=? AND expires>? AND state='running'").bind(v.job_id,v.claim,generation,t).first();
 if(!row)return json({accepted:false},409);
 const fail=async(error,opened)=>{
  const r=await d.prepare("UPDATE walter_media_jobs SET state='failed',error=?,opened=?,chat_sealed=NULL,claim=NULL,expires=? WHERE id=? AND claim=? AND state='running' RETURNING id").bind(error,opened?1:0,t+120,row.id,v.claim).first();
  return json({accepted:!!r},r?200:409);
 };
 if(!allows(s,row.chat_hash))return fail('Media permission changed before retrieval finished.',v.opened!==false);
 const err={not_found:'No verified incoming media of that type was found in the recent conversation.',too_large:'This attachment exceeds Walter’s 8 MiB limit.',unsupported:'Walter could not verify a supported photo or video format.',download_failed:'Walter could not download the verified attachment.',not_allowed:'Media permission is off for this chat.'};
 if(keys(v,['job_id','claim','error','opened'])&&Object.hasOwn(err,v.error)&&typeof v.opened==='boolean')return fail(err[v.error],v.opened);
 if(!keys(v,['job_id','claim','mime','data'])||!Object.hasOwn(kinds[row.kind],v.mime)||typeof v.data!=='string')return fail(err.unsupported,true);
 let data;try{data=un64(v.data)}catch{return fail(err.unsupported,true)}
 if(!data.length||data.length>max)return fail(err.too_large,true);
 if(!mimeVerified(v.mime,data))return fail(err.unsupported,true);
 const commands=[];
 for(let i=0,n=0;i<data.length;i+=chunk,n++){
  const sealed=await encrypt(e,row.id,'part:'+n,b64(data.subarray(i,i+chunk)));
  commands.push(d.prepare("INSERT INTO walter_media_chunks(id,n,sealed) SELECT id,?,? FROM walter_media_jobs WHERE id=? AND claim=? AND state='running' AND expires>?").bind(n,sealed,row.id,v.claim,t));
 }
 if(!allows(await policy(e,clock()),row.chat_hash))return fail('Media permission changed before retrieval finished.',true);
 commands.push(d.prepare("UPDATE walter_media_jobs SET state='ready',mime=?,size=?,opened=1,expires=?,chat_sealed=NULL,claim=NULL WHERE id=? AND claim=? AND state='running' AND expires>?").bind(v.mime,data.length,t+300,row.id,v.claim,t));
 const status=await d.batch(commands);
 return json({accepted:status.at(-1)?.meta?.changes===1});
}
