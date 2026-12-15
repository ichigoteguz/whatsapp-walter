import assert from 'node:assert/strict';
import {test} from 'node:test';
import {DatabaseSync} from 'node:sqlite';
import {createHash,createHmac} from 'node:crypto';
import {readFileSync,readdirSync} from 'node:fs';
import {writeCall,writeRoute,writeTools} from './write.js';

function fixture(){
  const db=new DatabaseSync(':memory:');
  const migrations=new URL('../../drizzle/',import.meta.url);
  for(const file of readdirSync(migrations).filter(x=>x.endsWith('.sql')).sort()){
    db.exec(readFileSync(new URL(file,migrations),'utf8'));
  }
  const wrap={prepare(sql){const stmt=db.prepare(sql); return {bind(...params){return {
    async first(){return stmt.get(...params)}, async run(){return stmt.run(...params)}
  }}}}};
  const worker='9'.repeat(64), hash=createHash('sha256').update(worker).digest('hex');
  const env={WALTER_DAILY:'1',WALTER_AGENT_SCOPE:'1',WALTER_CHATGPT_SEND:'1',WALTER_CHATGPT_REPLY:'1',
    WALTER_CHATGPT_REVIEW:'1',WALTER_CONNECTOR_POLICY_V2:'1',WALTER_OWNER_EMAIL:'owner@example.test',
    WALTER_LIVE_HASH:hash,WALTER_REVIEW_KEY:'a'.repeat(64),PILOT_SEAL:'b'.repeat(64),WALTER_QUEUE:wrap};
  const request=(route,payload={},auth=worker)=>new Request('https://review.example.test/relay/write/'+route,
    {method:'POST',headers:{'X-Walter-Live':auth},body:JSON.stringify(payload)});
  const owner=new Request('https://review.example.test/mcp',{headers:{'oai-authenticated-user-id':'fixture-owner','oai-authenticated-user-email':'owner@example.test'}});
  const mac=(op,chat)=>createHmac('sha256',Buffer.from(hash,'hex')).update(JSON.stringify(['walter-scope-v2',op,chat])).digest('hex');
  db.prepare('INSERT INTO walter_live_presence VALUES (?,?,?)').run(hash,'online',Math.floor(Date.now()/1000));
  return {db,env,request,owner,mac};
}

test('new policy expires closed; a draft never becomes direct even when opt-in is set',async()=>{
  const {db,env,request,owner,mac}=fixture();
  const payload={chat:'Fixture café',text:'Exact synthetic body'};
  assert.equal((await writeCall(owner,env,'send_walter_now',payload)).structuredContent.state,'offline');
  const policy={send:{mode:'selected',hashes:[mac('send',payload.chat)],legacy:false},reply:{mode:'off',hashes:[],legacy:false},approval_required:false,epoch:1};
  assert.equal((await writeRoute(request('policy',policy,'0'.repeat(64)),env)).status,403);
  assert.equal((await writeRoute(request('policy',policy),env)).status,200);
  const draft=(await writeCall(owner,env,'request_walter_send',payload)).structuredContent;
  assert.equal(draft.state,'review_required');
  assert.match(draft.review_url,/^https:\/\/review\.example\.test\/review-message\//);
  assert.equal((await writeCall(owner,env,'send_walter_now',{...payload,chat:'Other'})).structuredContent.state,'denied');
  const direct=(await writeCall(owner,env,'send_walter_now',payload)).structuredContent;
  assert.equal(direct.state,'queued');
  assert.notEqual(direct.request_id,draft.request_id);
  const claim=await (await writeRoute(request('claim'),env)).json();
  assert.equal(claim.kind,'automatic');
  assert.equal(claim.request_id,direct.request_id);
  assert.equal(db.prepare('select approved from walter_write_jobs where id=?').get(draft.request_id).approved,null);
});
test('a stale automatic job cannot dispatch after the owner switches approval on',async()=>{
  const {db,env,request,owner}=fixture();
  const allowed={send:{mode:'all',hashes:[],legacy:false},reply:{mode:'off',hashes:[],legacy:false},approval_required:false,epoch:1};
  await writeRoute(request('policy',allowed),env);
  const args={chat:'Synthetic chat',text:'Unique fake message'};
  const direct=(await writeCall(owner,env,'send_walter_now',args)).structuredContent;
  assert.equal(direct.state,'queued');
  await writeRoute(request('policy',{...allowed,approval_required:true,epoch:2}),env);
  assert.equal((await writeCall(owner,env,'send_walter_now',args)).structuredContent.state,'denied');
  const claim=await (await writeRoute(request('claim'),env)).json();
  assert.deepEqual(claim,{idle:true});
  assert.equal(db.prepare('select state from walter_write_jobs where id=?').get(direct.request_id).state,'denied');
  assert.equal(writeTools({...env,WALTER_CONNECTOR_POLICY_V2:'0'}).some(x=>x.name==='send_walter_now'),false);
});


test('legacy rules do not widen the deployed hosted allowlist',async()=>{
 const {env,request,owner}=fixture();
 env.WALTER_CHATGPT_WRITE_CHATS=JSON.stringify({send:['Old fixture'],reply:[]});
 const p={send:{mode:'all',hashes:[],legacy:true},reply:{mode:'off',hashes:[],legacy:true},approval_required:true,epoch:2};
 assert.equal((await writeRoute(request('policy',p),env)).status,200);
 assert.equal((await writeCall(owner,env,'request_walter_send',{chat:'New fixture',text:'Test'})).structuredContent.state,'denied');
 assert.equal((await writeCall(owner,env,'request_walter_send',{chat:'Old fixture',text:'Test'})).structuredContent.state,'review_required');
});
