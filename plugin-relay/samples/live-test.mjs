import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {liveRoute,liveCall} from '../dist/server/live.js';
const sqlite=new DatabaseSync(':memory:');
sqlite.exec(readFileSync(new URL('../drizzle/0001_walter_live.sql',import.meta.url),'utf8'));
sqlite.exec(readFileSync(new URL('../drizzle/0002_walter_batch.sql',import.meta.url),'utf8'));
sqlite.exec(readFileSync(new URL('../drizzle/0003_walter_presence.sql',import.meta.url),'utf8'));
sqlite.exec(readFileSync(new URL('../drizzle/0004_walter_chat_scope.sql',import.meta.url),'utf8'));
const d={prepare(sql){const q=sqlite.prepare(sql);return {bind(...a){return {first:async()=>q.get(...a),run:async()=>q.run(...a)}}}}};
const worker='1'.repeat(64);
const digest=Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(worker))).toString('hex');
const e={WALTER_QUEUE:d,WALTER_LIVE_HASH:digest,PILOT_SEAL:'2'.repeat(64),WALTER_CHAT_NAME:'Synthetic fixture chat'};
const req=(id='owner-a')=>new Request('https://dummy.invalid/mcp',{headers:id?{'oai-authenticated-user-id':id}:{}});
const api=(route,body,key=worker)=>new Request('https://dummy.invalid/relay/live/'+route,{method:'POST',headers:{'X-Walter-Live':key},body:JSON.stringify(body)});
const ask=(args,id='owner-a')=>liveCall(req(id),e,'request_walter_voice_note',args);
const get=(id,who='owner-a')=>liveCall(req(who),e,'get_walter_live_note',{job_id:id});
assert((await ask({})).isError);
assert((await ask({allow_read_receipt:true},null)).isError);
assert.equal((await liveRoute(api('claim',{},'3'.repeat(64)),e)).status,403);
const a=(await ask({allow_read_receipt:true})).structuredContent;
assert.equal(a.state,'queued');
assert.equal((await ask({allow_read_receipt:true})).structuredContent.job_id,a.job_id);
assert.equal((await get(a.job_id,'other')).structuredContent.state,'not_found');
assert.equal((await liveRoute(api('check',{},'3'.repeat(64)),e)).status,403);
for(let pass=0;pass<5;pass++){
 const probe=await liveRoute(api('check',{}),e);
 assert.equal(probe.status,200);
 assert.deepEqual(await probe.json(),{worker_authenticated:true});
}
assert.deepEqual({...sqlite.prepare('SELECT stage,claim FROM walter_live_note_jobs WHERE id=?').get(a.job_id)},{stage:'queued',claim:null});
const j=await (await liveRoute(api('claim',{}),e)).json();
assert.equal(j.target,'approved-voice-read-only');
assert((await (await liveRoute(api('claim',{}),e)).json()).idle);
const v={...j,chat:'Synthetic fixture chat',verified:true,message_id:'walter-msg:'+'a'.repeat(64),transcript:'Synthetic test text that will never be stored in the clear.'};
assert.equal((await liveRoute(api('complete',{...v,chat:'Other'}),e)).status,400);
assert.equal((await liveRoute(api('complete',v),e)).status,200);
assert.equal((await liveRoute(api('complete',v),e)).status,409);
const encrypted=sqlite.prepare("SELECT sealed FROM walter_live_note_jobs WHERE id=?").get(a.job_id).sealed;
assert(!encrypted.includes(v.transcript));
const got=(await get(a.job_id)).structuredContent;
assert.equal(got.state,'ready');
assert.equal(got.transcript,v.transcript);
assert.equal(got.source.message_id,v.message_id);
assert.equal((await get(a.job_id)).structuredContent.state,'delivered');
assert.equal(sqlite.prepare("SELECT sealed FROM walter_live_note_jobs WHERE id=?").get(a.job_id).sealed,null);
const b=(await ask({allow_read_receipt:true})).structuredContent;
const j2=await (await liveRoute(api('claim',{}),e)).json();
assert.equal((await liveRoute(api('complete',{...j2,failure:'download_unavailable',failure_reason:'download_not_started',opened:true}),e)).status,200);
const fault=(await liveCall(req(),e,'get_walter_live_note',{job_id:b.job_id,debug:true})).structuredContent;
assert.equal(fault.failed_step,'download_unavailable');
assert.equal(fault.failure_reason,undefined);
assert.equal(fault.debug.failure_reason,'download_not_started');
console.log('Passed receipt consent, owner isolation, claim replay, exact provenance, encrypted storage, and failure handling.');

const mid=n=>'walter-msg:'+n.repeat(64);
const pair=args=>liveCall(req(),e,'request_walter_voice_pair',args);
assert((await pair({allow_read_receipt:true,after_message_id:'invalid'})).isError);
assert((await pair({allow_read_receipt:false,after_message_id:mid('a')})).isError);
const q=(await pair({allow_read_receipt:true,after_message_id:mid('a')})).structuredContent;
assert.equal(q.note_count,2);
assert.equal((await ask({allow_read_receipt:true})).structuredContent.state,'busy');
assert.equal((await pair({allow_read_receipt:true,after_message_id:mid('a')})).structuredContent.job_id,q.job_id);
const j3=await (await liveRoute(api('claim',{}),e)).json();
const two={...j3,chat:'Synthetic fixture chat',verified:true,notes:[
  {message_id:mid('c'),position:1,state:'download_failed',transcript:'must not leak'},
  {message_id:mid('b'),position:2,state:'transcribed',transcript:'Synthetic newer slot'}]};
assert.equal((await liveRoute(api('complete',{...two,notes:[...two.notes].reverse()}),e)).status,400);
assert.equal((await liveRoute(api('complete',two),e)).status,200);
const gotPair=(await get(q.job_id)).structuredContent;
assert.equal(gotPair.source.after_message_id,mid('a'));
assert.deepEqual(gotPair.notes.map(n=>n.position),[1,2]);
assert.equal(gotPair.notes[0].transcript,undefined);
assert.equal(gotPair.notes[1].transcript,'Synthetic newer slot');
assert.equal(gotPair.partial,true);
assert.equal((await get(q.job_id)).structuredContent.state,'delivered');
console.log('Passed pair consent, anchor validation, distinct queue mode, chat order, partial slot, and one-shot delivery.');

const daily={...e,WALTER_DAILY:'1',WALTER_OWNER_EMAIL:'owner@example.invalid'};
const origin='https://dummy.invalid/mcp';
const realReq=(id='owner-daily',email='owner@example.invalid')=>new Request(origin,{headers:{'oai-authenticated-user-id':id,'oai-authenticated-user-email':email}});
const dailyAsk=(r=realReq())=>liveCall(r,daily,'request_walter_voice_note',{allow_read_receipt:true});
const conn=async()=> (await liveCall(realReq(),daily,'get_walter_connection',{})).structuredContent.state;
const presence=(state,extras)=>liveRoute(api('presence',{state,...extras}),daily);
const jobs=()=>sqlite.prepare("SELECT COUNT(*) AS n FROM walter_live_note_jobs").get().n;
const count=jobs();
assert.equal((await dailyAsk(realReq('owner','wrong@example.invalid'))).isError,true);
assert.equal((await dailyAsk(req())).isError,true);
assert.equal((await liveCall(realReq(),{...daily,WALTER_OWNER_EMAIL:''},'request_walter_voice_note',{allow_read_receipt:true})).structuredContent.state,'setup_pending');
assert.equal((await (await liveRoute(api('check',{}),daily)).json()).worker_authenticated,true);
assert.equal(await conn(),'offline','connection check alone cannot announce readiness');
assert.equal((await dailyAsk()).structuredContent.state,'worker_offline');
assert.equal(jobs(),count,'no jobs queued while offline');
assert.equal((await liveRoute(api('presence',{state:'online'},'3'.repeat(64)),daily)).status,403);
assert.equal((await presence('not a state')).status,400);
assert.equal((await presence('online',{userdata:'reject extra keys'})).status,400);
assert.equal((await presence('z'.repeat(1024))).status,400);
assert.equal((await presence('link_required')).status,200);
assert.equal(await conn(),'link_required');
assert.equal((await dailyAsk()).structuredContent.state,'link_required');
assert.equal(jobs(),count);
assert.equal((await presence('online')).status,200);
assert.equal(await conn(),'online');
const oldPilot=(await ask({allow_read_receipt:true},'different-pilot')).structuredContent;
const dailyJob=(await dailyAsk()).structuredContent;
assert.equal(dailyJob.state,'queued');
assert.equal((await (await liveRoute(api('claim',{}),daily)).json()).job_id,dailyJob.job_id,'pilot job cannot be claimed by daily worker');
const jobRow=sqlite.prepare('SELECT claim FROM walter_live_note_jobs WHERE id=?').get(dailyJob.job_id);
const dailyDone={...v,job_id:dailyJob.job_id,claim:jobRow.claim};
assert.equal((await liveRoute(api('complete',dailyDone),e)).status,409,'pilot key mode cannot complete daily work');
assert.equal((await liveRoute(api('complete',dailyDone),daily)).status,200);
assert.equal((await liveCall(realReq(),daily,'get_walter_live_note',{job_id:dailyJob.job_id})).structuredContent.state,'ready');
assert.equal((await get(oldPilot.job_id,'other')).structuredContent.state,'not_found');

const key2='3'.repeat(64);
const digest2=Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(key2))).toString('hex');
const rotated={...daily,WALTER_LIVE_HASH:digest2};
const staleKeyJob=(await dailyAsk()).structuredContent;
assert.equal((await liveRoute(api('claim',{}),rotated)).status,403);
assert.equal((await liveCall(realReq(),rotated,'get_walter_connection',{})).structuredContent.state,'offline','rotation invalidates previous presence');
assert.equal((await liveRoute(api('presence',{state:'online'},key2),rotated)).status,200);
assert((await (await liveRoute(api('claim',{},key2),rotated)).json()).idle,'rotation prevents stale claim');
sqlite.prepare('UPDATE walter_live_note_jobs SET created=0 WHERE id=?').run(staleKeyJob.job_id);
assert((await (await liveRoute(api('claim',{}),daily)).json()).idle,'old jobs are not claimed when worker returns');
const timedOut=(await liveCall(realReq(),daily,'get_walter_live_note',{job_id:staleKeyJob.job_id})).structuredContent;
assert.equal(timedOut.failed_step,'worker_claim_timeout');
assert.equal(timedOut.read_receipt_possible,false);
sqlite.prepare('UPDATE walter_live_presence SET seen=0').run();
assert.equal(await conn(),'offline');
assert.equal((await dailyAsk()).structuredContent.read_receipt_possible,false);
assert.equal((await presence('online')).status,200);
assert.equal((await presence('offline')).status,200);
assert.equal(await conn(),'offline');
console.log('Passed owner-only daily mode, no-WhatsApp status, bounded presence input, TTL, key rotation, pilot isolation, and stale queue protection.');


assert.equal((await presence('online')).status,200);
const latest=(await liveCall(realReq(),daily,'request_walter_voice_pair',{allow_read_receipt:true})).structuredContent;
assert.equal(latest.note_count,2);
const claimLatest=await (await liveRoute(api('claim',{}),daily)).json();
assert.equal(claimLatest.selection,'latest_two');
assert.equal(claimLatest.after_message_id,undefined);
const batch={...claimLatest,chat:e.WALTER_CHAT_NAME,verified:true,notes:[
 {message_id:mid('d'),position:1,state:'transcribed',transcript:'Synthetic first'},
 {message_id:mid('e'),position:2,state:'transcribed',transcript:'Synthetic second'}]};
assert.equal((await liveRoute(api('complete',{...batch,selection:undefined}),daily)).status,400);
assert.equal((await liveRoute(api('complete',{...batch,notes:[batch.notes[0],{...batch.notes[0],position:2}]}),daily)).status,400);
assert.equal((await liveRoute(api('complete',batch),daily)).status,200);
const newest=(await liveCall(realReq(),daily,'get_walter_live_note',{job_id:latest.job_id})).structuredContent;
assert.equal(newest.source.selection,'latest two incoming voice notes');
assert.deepEqual(newest.notes.map(n=>n.transcript),['Synthetic first','Synthetic second']);
console.log('Passed daily no-anchor request, duplicate note rejection, and ordered delivery.');

const scoped={...daily,WALTER_AGENT_SCOPE:'1',WALTER_CHAT_NAME:undefined};
const scopedReq=realReq('scoped-owner');
const scopeAsk=args=>liveCall(scopedReq,scoped,'request_walter_voice_note',args);
const scopeGet=id=>liveCall(scopedReq,scoped,'get_walter_live_note',{job_id:id});
const scopeRoute=(route,body={})=>liveRoute(api(route,body),scoped);
assert.equal((await scopeRoute('presence',{state:'online'})).status,200);
assert((await scopeAsk({allow_read_receipt:true})).isError);
assert((await scopeAsk({chat:'Fixture A'})).isError);
const sa=(await scopeAsk({chat:'Fixture A',allow_read_receipt:true})).structuredContent;
assert.equal(sa.state,'queued');
assert.equal((await scopeAsk({chat:'Fixture A',allow_read_receipt:true})).structuredContent.job_id,sa.job_id);
assert.equal((await scopeAsk({chat:'Fixture B',allow_read_receipt:true})).structuredContent.state,'busy');
const scopeStored=sqlite.prepare('SELECT sealed_chat FROM walter_live_note_jobs WHERE id=?').get(sa.job_id);
assert(scopeStored.sealed_chat&&!scopeStored.sealed_chat.includes('Fixture A'));
assert((await (await liveRoute(api('claim',{}),daily)).json()).idle);
const claimScope=await (await scopeRoute('claim')).json();
assert.equal(claimScope.chat,'Fixture A');
assert.equal(claimScope.target,'agent-scoped-voice-read-only');
const proof={...claimScope,verified:true,message_id:mid('a'),transcript:'Synthetic first chat'};
assert.equal((await scopeRoute('complete',{...proof,chat:'Fixture B'})).status,400);
assert.equal((await scopeRoute('complete',proof)).status,200);
assert.equal((await scopeGet(sa.job_id)).structuredContent.source.chat,'Fixture A');
const sb=(await scopeAsk({chat:'Fixture B',allow_read_receipt:true})).structuredContent;
const rejected=await (await scopeRoute('claim')).json();
assert.equal(rejected.chat,'Fixture B');
assert.equal((await scopeRoute('complete',{...rejected,failure:'chat_not_allowed',opened:false})).status,200);
const denial=(await scopeGet(sb.job_id)).structuredContent;
assert.equal(denial.debug,undefined);
assert.equal(denial.failure_reason,undefined);
assert.equal(denial.failed_step,'chat_not_allowed');
assert.equal(denial.read_receipt_possible,false);
console.log('Passed separate target routing, encrypted chat selection, cross-chat binding, and denied-scope reporting.');

const extended={...scoped,WALTER_VOICE_WORKFLOWS:'1'};
const voiceAsk=(name,args)=>liveCall(scopedReq,extended,'request_walter_'+name,{chat:'Fixture A',allow_read_receipt:true,...args});
const exRoute=(route,body={})=>liveRoute(api(route,body),extended);
const exGet=id=>liveCall(scopedReq,extended,'get_walter_live_note',{job_id:id});
for(const n of [0,21,2.5,'3',undefined])assert((await voiceAsk('voice_batch',{note_count:n})).isError);
assert((await voiceAsk('reply_target',{allow_read_receipt:false})).isError);
const lookup=(await voiceAsk('reply_target',{})).structuredContent;
const targetClaim=await (await exRoute('claim')).json();
assert.equal(targetClaim.selection,'latest_voice_target');
assert.equal((await voiceAsk('voice_batch',{note_count:4})).structuredContent.state,'busy');
const targetProof={...targetClaim,verified:true,message_id:mid('a'),sent_at:'9:47 PM',reply_reference_available:true};
assert.equal((await exRoute('complete',{...targetProof,transcript:'Unexpected transcript'})).status,400);
assert.equal((await exRoute('complete',targetProof)).status,200);
const ref=(await exGet(lookup.job_id)).structuredContent;
assert.equal(ref.source.message_id,mid('a'));
assert.equal(ref.source.sent_at,'9:47 PM');
assert.equal(ref.source.reply_reference_available,true);
assert.equal(ref.transcript,undefined);
const countJob=(await voiceAsk('voice_batch',{note_count:4})).structuredContent;
const countClaim=await (await exRoute('claim')).json();
assert.equal(countClaim.selection,'latest_voice_batch');
assert.equal(countClaim.note_count,4);
const fixture={
 ...countClaim,verified:true,notes:[
  {position:1,message_id:mid('a'),state:'transcribed',transcript:'Fixture one',sent_at:'9:00 AM'},
  {position:2,message_id:mid('b'),state:'download_failed',transcript:'Must not leak'},
  {position:3,message_id:mid('c'),state:'transcribed',transcript:'Fixture three',sent_at:'10:00 AM'}
 ],context:[
  {after_note_position:1,direction:'outgoing',text:'Fixture outbound',sent_at:'9:15 AM'},
  {after_note_position:2,direction:'unknown',text:'Fixture text with no direction marker',sent_at:'9:45 AM'}
 ]};
assert.equal((await exRoute('complete',{...fixture,context:fixture.context.slice().reverse()})).status,400);
assert.equal((await exRoute('complete',{...fixture,context:[{...fixture.context[0],after_note_position:3}]})).status,400);
assert.equal((await exRoute('complete',fixture)).status,200);
const batchResult=(await exGet(countJob.job_id)).structuredContent;
assert.equal(batchResult.requested_count,4);
assert.equal(batchResult.found_count,3);
assert.equal(batchResult.partial,true);
assert.equal(batchResult.notes[1].transcript,undefined);
assert.deepEqual(batchResult.context,fixture.context);
assert.equal(batchResult.notes[0].sent_at,'9:00 AM');
assert.equal(batchResult.debug,undefined);
console.log('Passed metadata-only reply targeting, bounded batch size, sent times, chronological context, and partial batches.');

const textEnv={...scoped,WALTER_TEXT_IMPORT:'1'};
const textAsk=(args)=>liveCall(scopedReq,textEnv,'request_walter_text_messages',{chat:'Fixture A',allow_read_receipt:true,...args});
const textRoute=(route,body={})=>liveRoute(api(route,body),textEnv);
assert((await textAsk({allow_read_receipt:false})).isError);
for(const n of [0,51,2.5,'3',null])assert((await textAsk({message_count:n})).isError);
const textJob=(await textAsk({message_count:25})).structuredContent;
assert.equal(textJob.message_count,25);
assert.equal(textJob.note_count,undefined);
const textClaim=await (await textRoute('claim')).json();
assert.equal(textClaim.selection,'latest_text_messages');
assert.equal(textClaim.message_count,25);
const textPayload={...textClaim,verified:true,truncated:false,messages:[
 {text:'First fixture',direction:'incoming',sent_at:'9:03 AM'},
 {text:'Second fixture',direction:'unknown'}
]};
assert.equal((await textRoute('complete',{...textPayload,chat:'Other'})).status,400);
assert.equal((await textRoute('complete',{...textPayload,transcript:'Rejected'})).status,400);
assert.equal((await textRoute('complete',textPayload)).status,200);
const textGot=(await liveCall(scopedReq,textEnv,'get_walter_live_note',{job_id:textJob.job_id})).structuredContent;
assert.equal(textGot.source.kind,'whatsapp_text_messages');
assert.equal(textGot.partial,true);
assert.deepEqual(textGot.messages,textPayload.messages);
assert.equal(textGot.transcript,undefined);
console.log('Passed explicit text-only scope, count, timestamps, and chronological result.');
