import assert from 'node:assert/strict';
import {test} from 'node:test';
import {DatabaseSync} from 'node:sqlite';
import {createHash} from 'node:crypto';
import {readFileSync,readdirSync} from 'node:fs';
import {mediaCall,mediaRoute,mediaTools} from './media.js';
import {liveCall,liveRoute,toolsFor} from './live.js';
import {commandRoute} from './commands.js';
import handler from './index.js';

function fixture(operations){
 const raw=new DatabaseSync(':memory:');raw.exec('PRAGMA foreign_keys=ON');
 const migrations=new URL('../../drizzle/',import.meta.url);
 for(const file of readdirSync(migrations).filter(f=>f.endsWith('.sql')).sort())raw.exec(readFileSync(new URL(file,migrations),'utf8'));
 const d={prepare(sql){const q=raw.prepare(sql);return{bind(...a){return{first:async()=>q.get(...a),all:async()=>({results:q.all(...a)}),run:async()=>({meta:q.run(...a)})}}}},async batch(sts){raw.exec('BEGIN');try{const rows=[];for(const s of sts)rows.push(await s.run());raw.exec('COMMIT');return rows}catch(e){raw.exec('ROLLBACK');throw e}}};
 const worker='1'.repeat(64),token='2'.repeat(64),hash=x=>createHash('sha256').update(x).digest('hex'),generation=hash(worker);
 const policy={before:['prepare-worker'],alongside:['note-start'],after:['arm-idle'],defaults:{before:'prepare-worker',alongside:'note-start',after:'arm-idle'},offline_wait_seconds:180,...(operations?{operations}:{})};
 const e={WALTER_QUEUE:d,WALTER_DAILY:'1',WALTER_AGENT_SCOPE:'1',WALTER_VOICE_WORKFLOWS:'1',WALTER_TEXT_IMPORT:'1',WALTER_CONNECTOR_POLICY_V2:'1',WALTER_MEDIA:'1',WALTER_OWNER_EMAIL:'owner@example.test',WALTER_LIVE_HASH:generation,WALTER_COMMAND_HASH:hash(token),WALTER_COMMAND_POLICY:JSON.stringify(policy),PILOT_SEAL:'9'.repeat(64)};
 const owner=new Request('https://fixture.example.test/mcp',{headers:{'oai-authenticated-user-id':'owner-fixture','oai-authenticated-user-email':'owner@example.test'}});
 const signed=(path,body,key=worker)=>new Request('https://fixture.example.test/relay/'+path,{method:'POST',headers:{'X-Walter-Live':key,'X-Walter-Scope-Version':'1','X-Walter-Command':key},body:JSON.stringify(body||{})});
 const media=(path,body={})=>mediaRoute(signed('media/'+path,body),e);
 const ctrl=(path,body={})=>commandRoute(signed('commands/'+path,body,token),e);
 const live=(path,body={})=>liveRoute(signed('live/'+path,body),e);
 const panel=(name,args={},req=owner)=>mediaCall(req,e,name,args);
 const ask=(extra={})=>panel('request_walter_video_audio',{chat:'Synthetic Fixture',allow_read_receipt:true,...extra});
 const get=id=>panel('get_walter_media',{job_id:id});
 const complete=(j,state='succeeded')=>ctrl('complete',{job_id:j.job_id,phase:j.phase,claim:j.claim,state});
 const status=async()=> (await (await ctrl('status')).json());
 const claim=async()=> (await (await ctrl('claim')).json());
 const workerClaim=async()=> (await (await media('claim')).json());
 const online=()=>live('presence',{state:'online'});
 const scopes=async(mode='all')=>{assert.equal((await media('policy',{mode,hashes:[]})).status,200);assert.equal((await media('audio-policy',{mode,hashes:[]})).status,200)};
 const rows=()=>raw.prepare('SELECT parent_kind,operation,job_id,phase,state FROM walter_command_runs ORDER BY parent_kind,job_id,phase').all();
 return {raw,e,owner,worker,token,generation,hash,media,ctrl,live,panel,ask,get,complete,status,claim,workerClaim,online,scopes,rows};
}
test('default voice-only and unauthorised media request never schedule lifecycle hooks',async()=>{
 const f=fixture();
 assert.equal((await f.ctrl('presence')).status,200);
 assert.equal((await f.ask()).structuredContent.state,'failed');
 assert.equal((await f.ask({allow_commands:true,command_hooks:{before:'prepare-worker'}})).isError,true);
 assert.equal((await f.ask({allow_read_receipt:false})).isError,true);
 assert.deepEqual(f.rows(),[]);
 assert.equal(mediaTools(f.e).find(t=>t.name==='request_walter_video_audio').inputSchema.properties.command_hooks,undefined);
 assert.equal(toolsFor(f.e).find(t=>t.name==='request_walter_text_messages').inputSchema.properties.command_hooks,undefined);
 await f.online();await f.scopes();
 const q=(await f.ask()).structuredContent;assert.equal(q.state,'queued');assert.deepEqual(f.rows(),[]);
 const j=await f.workerClaim();assert.equal(j.kind,'video_audio');assert.equal((await f.media('complete',{job_id:j.job_id,claim:j.claim,transcript:'Synthetic soundtrack'})).status,200);
 assert.equal((await f.get(q.job_id)).structuredContent.transcript,'Synthetic soundtrack');
});
test('offline soundtrack waits for before hook, current base/audio scopes and exact selected video',async()=>{
 const f=fixture(['voice_note','video_audio']);
 await f.ctrl('presence');await f.online();await f.scopes();
 const v=(await f.panel('request_walter_recent_media',{chat:'Synthetic Fixture',kind:'video',allow_read_receipt:true})).structuredContent;
 const vid=await f.workerClaim();
 const video=Buffer.alloc(12);video.write('ftyp',4);
 assert.equal((await f.media('complete',{job_id:vid.job_id,claim:vid.claim,mime:'video/mp4',data:video.toString('base64'),item_id:'a'.repeat(32)})).status,200);
 const visual=(await f.get(v.job_id)).structuredContent;assert.equal(visual.video_reference,v.job_id);
 f.raw.prepare('UPDATE walter_live_presence SET seen=0').run();f.raw.prepare('UPDATE walter_media_scope SET seen=0').run();
 const off=(await f.ask({source_media_job_id:'00000000-0000-0000-0000-000000000009'})).structuredContent;assert.equal(off.state,'failed');assert.deepEqual(f.rows(),[]);
 const q=(await f.ask({source_media_job_id:visual.video_reference})).structuredContent;assert.equal(q.state,'queued');
 assert.equal((await f.ask({source_media_job_id:visual.video_reference})).structuredContent.job_id,q.job_id);
 assert.equal((await f.ask({source_media_job_id:visual.video_reference,allow_commands:true,command_hooks:{after:null}})).isError,true);
 assert.equal(f.rows().length,3);assert.ok(f.rows().every(r=>r.parent_kind==='media'&&r.operation==='video_audio'));
 const pre=await f.claim();assert.equal(pre.phase,'before');assert.equal(pre.worker_state,'offline');
 assert.equal((await f.workerClaim()).idle,true);
 await f.online();await f.scopes();assert.equal((await f.workerClaim()).idle,true);
 assert.equal((await f.complete(pre)).status,200);
 f.raw.prepare('UPDATE walter_media_scope SET seen=0').run();
 assert.equal((await f.workerClaim()).idle,true);
 await f.scopes();
 const job=await f.workerClaim();assert.equal(job.job_id,q.job_id);assert.equal(job.item_id,'a'.repeat(32));assert.equal(job.kind,'video_audio');
 const along=await f.claim();assert.equal(along.phase,'alongside');await f.complete(along);
 assert.equal((await f.media('complete',{job_id:job.job_id,claim:job.claim,transcript:'Synthetic soundtrack'})).status,200);
 assert.equal((await f.get(q.job_id)).structuredContent.transcript,'Synthetic soundtrack');
 const post=await f.claim();assert.equal(post.phase,'after');await f.complete(post);
 assert.equal((await f.status()).active_media,0);
 assert.equal((await f.status()).active_commands,0);
 const hs=await liveCall(f.owner,f.e,'get_walter_command_status',{job_id:q.job_id,parent_kind:'media'});
 assert.equal(hs.structuredContent.command_hooks.after.state,'succeeded');
 assert.equal((await liveCall(f.owner,f.e,'get_walter_command_status',{job_id:q.job_id})).structuredContent.state,'not_found');
 assert.equal(mediaTools(f.e).find(t=>t.name==='request_walter_video_audio').annotations.readOnlyHint,false);
 assert.doesNotMatch(JSON.stringify(f.rows()),/Synthetic|soundtrack|aaaaaaaa/);
});
test('before failure, startup timeout, and fresh scope denial fail closed without chat access',async()=>{
 const f=fixture(['video_audio']);await f.ctrl('presence');
 const q=(await f.ask()).structuredContent;
 const pre=await f.claim();assert.equal((await f.complete(pre,'failed')).status,200);
 const error=(await f.get(q.job_id)).structuredContent;
 assert.equal(error.state,'failed');assert.equal(error.read_receipt_possible,false);assert.match(error.error,/Before/);
 const after=await f.claim();assert.equal(after.phase,'after');await f.complete(after);
 const n=(await f.ask()).structuredContent;
 f.raw.prepare('UPDATE walter_media_jobs SET claim_deadline=0 WHERE id=?').run(n.job_id);
 const terminal=await f.claim();assert.equal(terminal.phase,'after');await f.complete(terminal);
 assert.equal((await f.get(n.job_id)).structuredContent.read_receipt_possible,false);
 assert.equal((await f.get(n.job_id)).structuredContent.error,'Worker startup timed out.');
 await f.scopes('off');
 assert.equal((await f.ask()).structuredContent.state,'denied');
 assert.equal((await f.workerClaim()).idle,true);
});
test('fresh policy revoked after waking means no media is claimed, and after cleanup remains eligible',async()=>{
 const f=fixture(['video_audio']);await f.ctrl('presence');
 const q=(await f.ask()).structuredContent;const pre=await f.claim();await f.complete(pre);
 await f.online();await f.scopes('off');
 assert.equal((await f.workerClaim()).idle,true);
 const row=f.raw.prepare('SELECT state,opened FROM walter_media_jobs WHERE id=?').get(q.job_id);
 assert.equal(row.state,'failed');assert.equal(row.opened,0);
 const post=await f.claim();assert.equal(post.phase,'after');await f.complete(post);
 assert.equal((await f.get(q.job_id)).structuredContent.state,'denied');
});
test('optional text and media scopes remain owner-controlled, status and lookup never trigger hooks',async()=>{
 const f=fixture(['text','media']);await f.ctrl('presence');
 const status=await liveCall(f.owner,f.e,'get_walter_connection',{});
 assert.deepEqual(status.structuredContent.hook_operations,['text','media']);
 assert.equal(status.structuredContent.before_hook_available,true);assert.deepEqual(f.rows(),[]);
 assert.equal((await liveCall(f.owner,f.e,'request_walter_reply_target',{chat:'Synthetic Fixture',allow_read_receipt:true,command_hooks:{before:'prepare-worker'},allow_commands:true})).isError,true);
 assert.equal((await liveCall(f.owner,f.e,'request_walter_reply_target',{chat:'Synthetic Fixture',allow_read_receipt:true})).structuredContent.state,'worker_offline');
 assert.deepEqual(f.rows(),[]);
 const txt=(await liveCall(f.owner,f.e,'request_walter_text_messages',{chat:'Synthetic Fixture',allow_read_receipt:true,message_count:3})).structuredContent;
 assert.equal(txt.state,'queued');
 const med=(await f.panel('request_walter_recent_media',{chat:'Synthetic Fixture',kind:'image',allow_read_receipt:true})).structuredContent;
 assert.equal(med.state,'queued');assert.equal(f.rows().length,6);
 assert.ok(f.rows().some(r=>r.parent_kind==='note'&&r.operation==='text'));
 assert.ok(f.rows().some(r=>r.parent_kind==='media'&&r.operation==='media'));
 assert.equal((await f.ask()).structuredContent.state,'failed'); // video_audio not opted in
 assert.equal(mediaTools(f.e).find(t=>t.name==='request_walter_recent_media').annotations.readOnlyHint,false);
});
test('parent kind isolates identical opaque job IDs and claim replay',async()=>{
 const f=fixture(['voice_note','video_audio']);await f.ctrl('presence');
 const t=Math.floor(Date.now()/1000),id='00000000-0000-0000-0000-000000000007';
 const notePlan=JSON.stringify({generation:f.e.WALTER_COMMAND_HASH,operation:'voice_note',before:'prepare-worker',alongside:null,after:null});
 const mediaPlan=JSON.stringify({generation:f.e.WALTER_COMMAND_HASH,operation:'video_audio',before:'prepare-worker',alongside:null,after:null});
 f.raw.prepare("INSERT INTO walter_live_note_jobs(id,owner,created,expires,stage,worker_generation,command_plan,claim_deadline)VALUES(?,?,?,?,'queued',?,?,?)").run(id,f.hash('owner-fixture'),t,t+300,f.generation,notePlan,t+180);
 f.raw.prepare("INSERT INTO walter_media_jobs(id,owner,generation,chat_hash,kind,state,created,expires,command_plan,claim_deadline)VALUES(?,?,?,?,'video_audio','queued',?,?,?,?)").run(id,f.hash('owner@example.test'),f.generation,'fixture',t,t+300,mediaPlan,t+180);
 assert.equal(f.rows().length,2);
 const first=await f.claim();assert.equal(first.job_id,id);await f.complete(first);
 const b=f.rows();assert.equal(b.filter(r=>r.state==='succeeded').length,1);assert.equal(b.filter(r=>r.state==='queued').length,1);
 assert.equal((await f.complete(first)).status,409);
 const second=await f.claim();assert.equal(second.job_id,id);assert.notEqual(first.claim,second.claim);await f.complete(second);
 assert.ok(f.rows().every(r=>r.state==='succeeded'));
});


test('additive migration preserves outstanding legacy command records and parent identity',()=>{
 const raw=new DatabaseSync(':memory:');const dir=new URL('../../drizzle/',import.meta.url);
 const legacy=readdirSync(dir).filter(x=>x.endsWith('.sql')&&!x.startsWith('0111')).sort();
 for(const f of legacy)raw.exec(readFileSync(new URL(f,dir),'utf8'));
 const id='00000000-0000-0000-0000-000000000008',t=Math.floor(Date.now()/1000),key='a'.repeat(64),plan=JSON.stringify({generation:'b'.repeat(64),before:'prepare-worker',alongside:null,after:'arm-idle'});
 raw.prepare("INSERT INTO walter_live_note_jobs(id,owner,created,expires,stage,worker_generation,command_plan,claim_deadline)VALUES(?,?,?,?,'queued',?,?,?)").run(id,'owner-fixture',t,t+300,key,plan,t+100);
 raw.prepare("UPDATE walter_command_runs SET state='succeeded' WHERE phase='before'").run();
 raw.exec(readFileSync(new URL('0111_walter_command_media.sql',dir),'utf8'));
 const rows=raw.prepare("SELECT parent_kind,operation,phase,state FROM walter_command_runs ORDER BY phase").all();
 assert.equal(rows.length,2);assert.ok(rows.every(r=>r.parent_kind==='note'&&r.operation==='voice_note'));
 assert.equal(rows.find(r=>r.phase==='before').state,'succeeded');assert.equal(rows.find(r=>r.phase==='after').state,'queued');
 raw.prepare("UPDATE walter_live_note_jobs SET stage='running' WHERE id=?").run(id);
 assert.ok(raw.prepare("SELECT parent_started FROM walter_command_runs").all().every(r=>r.parent_started===1));
});


test('public media capability is independent of write permission and explicitly opt-in',async()=>{
 const f=fixture();
 const cap=new Request('https://fixture.example.test/relay/write/capabilities',{method:'POST',headers:{'X-Walter-Live':f.worker},body:'{}'});
 const out=await handler.fetch(cap,f.e);assert.equal(out.status,200);
 const value=await out.json();assert.equal(value.media,true);assert.equal(value.send,false);assert.equal(value.reply,false);
 const disabled={...f.e,WALTER_MEDIA:'0'};assert.equal(mediaTools(disabled).length,0);
 const bad=new Request(cap.url,{method:'POST',headers:{'X-Walter-Live':f.token},body:'{}'});
 assert.equal((await handler.fetch(bad,f.e)).status,403);
});
