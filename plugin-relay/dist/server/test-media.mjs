
import assert from "node:assert/strict";
import {readFileSync,readdirSync} from "node:fs";
import {DatabaseSync} from "node:sqlite";
import {mediaRoute,mediaCall,mediaDownload,mediaPreviewDownload} from "./media.js";
const raw=new DatabaseSync(":memory:");
raw.exec("PRAGMA foreign_keys=ON");
const migrations=new URL("../../drizzle/",import.meta.url);
for(const f of readdirSync(migrations).filter(x=>x.endsWith(".sql")).sort())raw.exec(readFileSync(new URL(f,migrations),"utf8"));
class D1 {
  prepare(sql){const s=raw.prepare(sql);return{bind:(...v)=>({first:async()=>s.get(...v),all:async()=>({results:s.all(...v)}),run:async()=>({meta:s.run(...v)})})}}
  async batch(sts){raw.exec("BEGIN");try{const out=[];for(const s of sts)out.push(await s.run());raw.exec("COMMIT");return out}catch(e){raw.exec("ROLLBACK");throw e}}
}
const token="c".repeat(64);
const digest=async s=>Buffer.from(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(s))).toString("hex");
const generation=await digest(token);
const e={WALTER_DAILY:"1",WALTER_MEDIA:"1",WALTER_AGENT_SCOPE:"1",WALTER_CONNECTOR_POLICY_V2:"1",WALTER_LIVE_HASH:generation,PILOT_SEAL:"e".repeat(64),WALTER_OWNER_EMAIL:"owner@example.test",WALTER_QUEUE:new D1()};
raw.prepare("INSERT INTO walter_live_presence VALUES(?,'online',?)").run(generation,Math.floor(Date.now()/1000));
const base="https://walter.example.test";
const signed=(path,email=e.WALTER_OWNER_EMAIL)=>new Request(base+path,{headers:{"oai-authenticated-user-id":"test-owner","oai-authenticated-user-email":email}});
const post=(route,body,withToken=true)=>mediaRoute(new Request(base+"/relay/media/"+route,{method:"POST",headers:withToken?{"X-Walter-Live":token}:{},body:JSON.stringify(body)}),e);
const panel=async (name,args,email)=>mediaCall(signed("/mcp",email),e,name,args);
const selection={chat:"Workshop Demo",kind:"image",allow_read_receipt:true};
assert.equal((await post("policy",{mode:"all",hashes:[]},false)).status,403);
assert.equal((await panel("request_walter_recent_media",selection)).structuredContent.state,"denied");
assert.equal((await post("policy",{mode:"all",hashes:[]})).status,200);
assert.equal((await panel("request_walter_recent_media",{...selection,allow_read_receipt:false})).structuredContent.state,"denied");
assert.equal((await panel("request_walter_recent_media",selection,"wrong@example.test")).structuredContent.state,"denied");
const q=(await panel("request_walter_recent_media",selection)).structuredContent;
assert.equal(q.state,"queued");
const claim=await (await post("claim",{})).json();assert.equal(claim.job_id,q.job_id);
const img=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aA9sAAAAASUVORK5CYII=","base64");
assert.equal((await post("complete",{job_id:claim.job_id,claim:claim.claim,mime:"image/png",data:img.toString("base64")})).status,200);
const ready=await panel("get_walter_media",{job_id:claim.job_id});
assert.equal(ready.structuredContent.state,"ready");assert.equal(ready.content[1].data,img.toString("base64"));
assert.ok(!raw.prepare("SELECT sealed FROM walter_media_chunks").get().sealed.includes(img.toString("base64")));
const path=new URL(ready.structuredContent.download_url).pathname;
assert.equal((await mediaDownload(new Request(base+path),e)).status,404);
const download=await mediaDownload(signed(path),e);
assert.deepEqual(Buffer.from(await download.arrayBuffer()),img);
assert.match(download.headers.get("content-disposition"),/attachment/);
const qv=(await panel("request_walter_recent_media",{...selection,kind:"video"})).structuredContent;
const cv=await (await post("claim",{})).json();assert.equal(cv.job_id,qv.job_id);
const video=Buffer.alloc(1000000);video.write("ftyp",4);
await post("complete",{job_id:cv.job_id,claim:cv.claim,mime:"video/mp4",data:video.toString("base64")});
const vr=await panel("get_walter_media",{job_id:cv.job_id});assert.equal(vr.structuredContent.state,"ready");assert.equal(vr.content.length,1);
assert.deepEqual(Buffer.from(await (await mediaDownload(signed(new URL(vr.structuredContent.download_url).pathname),e)).arrayBuffer()),video);

// Independent soundtrack permissions and saved encrypted result.
const sa={chat:"Workshop Demo",allow_read_receipt:true};
assert.equal((await panel("request_walter_video_audio",sa)).structuredContent.state,"denied");
assert.equal((await post("audio-policy",{mode:"all",hashes:[]})).status,200);
const qa=(await panel("request_walter_video_audio",sa)).structuredContent;
assert.equal(qa.state,"queued");
const ca=await(await post("claim",{})).json();assert.equal(ca.kind,"video_audio");
raw.prepare("UPDATE walter_media_scope SET seen=0").run();
assert.equal((await panel("get_walter_media",{job_id:qa.job_id})).structuredContent.state,"running");
await post("policy",{mode:"all",hashes:[]});await post("audio-policy",{mode:"all",hashes:[]});
assert.equal((await post("complete",{job_id:ca.job_id,claim:ca.claim,transcript:"Synthetic soundtrack only."})).status,200);
const va=await panel("get_walter_media",{job_id:qa.job_id});assert.equal(va.structuredContent.transcript,"Synthetic soundtrack only.");
assert.equal(raw.prepare("SELECT chat_sealed FROM walter_media_jobs WHERE id=?").get(qa.job_id).chat_sealed.includes("Synthetic soundtrack only."),false);
assert.equal((await mediaDownload(signed("/media-download/"+qa.job_id),e)).status,404);
await post("audio-policy",{mode:"off",hashes:[]});
assert.equal((await panel("get_walter_media",{job_id:qa.job_id})).structuredContent.state,"denied");
// Upgraded transfer retains the original, and delivers an independent inline JPEG contact sheet.
const ql=(await panel("request_walter_recent_media",{...selection,kind:"video"})).structuredContent;
const cl=await(await post("claim",{})).json();assert.equal(cl.job_id,ql.job_id);
const large=Buffer.alloc(9*1024*1024);large.write("ftyp",4);
const jpg=Buffer.from([255,216,255,217]);
assert.equal((await post("complete",{job_id:cl.job_id,claim:cl.claim,mime:"video/mp4",data:large.toString("base64"),preview:jpg.toString("base64"),item_id:'1'.repeat(32)})).status,200);
const vl=await panel("get_walter_media",{job_id:ql.job_id});
assert.equal(vl.content[1].mimeType,"image/jpeg");assert.equal(vl.content[1].data,jpg.toString("base64"));
assert.deepEqual(Buffer.from(await(await mediaDownload(signed(new URL(vl.structuredContent.download_url).pathname),e)).arrayBuffer()),large);

// Reuse the selected visual video identity even if a more recent message appears.
assert.equal(vl.structuredContent.video_reference,ql.job_id);
raw.prepare("DELETE FROM walter_media_jobs WHERE kind='image' OR kind='video_audio'").run();
await post("audio-policy",{mode:"all",hashes:[]});
const qr=(await panel("request_walter_video_audio",{...sa,source_media_job_id:ql.job_id})).structuredContent;
const cr=await(await post("claim",{})).json();assert.equal(cr.job_id,qr.job_id);assert.equal(cr.item_id,'1'.repeat(32));
assert.equal((await post("complete",{job_id:cr.job_id,claim:cr.claim,error:"no_audio",opened:true})).status,200);
assert.equal((await panel("get_walter_media",{job_id:qr.job_id})).structuredContent.error,"This video has no usable audio track.");
const qf=(await panel("request_walter_recent_media",{...selection,kind:"video"})).structuredContent;
const cf=await(await post("claim",{})).json();assert.equal(cf.job_id,qf.job_id);
assert.equal((await post("complete",{job_id:cf.job_id,claim:cf.claim,error:"download_failed",opened:true,item_id:'2'.repeat(32)})).status,200);
const vf=(await panel("get_walter_media",{job_id:qf.job_id})).structuredContent;assert.equal(vf.video_reference,qf.job_id);
raw.prepare("DELETE FROM walter_media_jobs WHERE kind='video_audio'").run();
const qfa=(await panel("request_walter_video_audio",{...sa,source_media_job_id:vf.video_reference})).structuredContent;
const cfa=await(await post("claim",{})).json();assert.equal(cfa.job_id,qfa.job_id);assert.equal(cfa.item_id,'2'.repeat(32));
assert.equal((await post('complete',{job_id:cfa.job_id,claim:cfa.claim,transcript:''})).status,200);
assert.equal((await panel('get_walter_media',{job_id:cfa.job_id})).structuredContent.transcript_status,'no_speech');

// Analysis returns usable text even when no MCP image or original is available.
raw.prepare("DELETE FROM walter_media_jobs").run();
const qan=(await panel("request_walter_video_analysis",sa)).structuredContent;
assert.equal(qan.state,"queued");
const can=await(await post("claim",{})).json();assert.equal(can.kind,"video_analysis");
assert.equal((await post("complete",{job_id:can.job_id,claim:can.claim,item_id:'3'.repeat(32),visual_summary:"Synthetic observation: a red square appears.",media_error:"too_large"})).status,200);
const van=await panel("get_walter_media",{job_id:qan.job_id});
assert.equal(van.structuredContent.visual_status,"ready");
assert.equal(van.structuredContent.visual_summary,"Synthetic observation: a red square appears.");
assert.equal(van.structuredContent.media_status,"failed");
assert.equal(van.structuredContent.download_url,undefined);
assert.equal(van.structuredContent.video_reference,qan.job_id);
assert.equal(van.content.length,1);
assert.equal(raw.prepare("SELECT chat_sealed FROM walter_media_jobs WHERE id=?").get(qan.job_id).chat_sealed.includes("Synthetic observation"),false);
assert.equal((await mediaDownload(signed("/media-download/"+qan.job_id),e)).status,404);
const qaa=(await panel("request_walter_video_audio",{...sa,source_media_job_id:van.structuredContent.video_reference})).structuredContent;
const caa=await(await post("claim",{})).json();assert.equal(caa.job_id,qaa.job_id);assert.equal(caa.item_id,'3'.repeat(32));
assert.equal((await post("complete",{job_id:caa.job_id,claim:caa.claim,transcript:"Synthetic audio."})).status,200);
const qar=(await panel("request_walter_video_analysis",{...sa,source_media_job_id:van.structuredContent.video_reference})).structuredContent;
const car=await(await post("claim",{})).json();assert.equal(car.item_id,'3'.repeat(32));
assert.equal((await post("complete",{job_id:car.job_id,claim:car.claim,item_id:car.item_id,visual_error:"vision_timeout",mime:"video/mp4",data:video.toString("base64")})).status,200);
const varied=await panel("get_walter_media",{job_id:qar.job_id});assert.equal(varied.structuredContent.visual_status,"failed");
assert.equal(varied.structuredContent.media_status,"ready");
assert.deepEqual(Buffer.from(await(await mediaDownload(signed(new URL(varied.structuredContent.download_url).pathname),e)).arrayBuffer()),video);

// The generic public relay retains the private JPEG fallback (no widget dependency).
raw.prepare("DELETE FROM walter_media_jobs").run();
const qp=(await panel("request_walter_recent_media",{...selection,kind:"video"})).structuredContent;
const cp=await(await post("claim",{})).json();
await post("complete",{job_id:cp.job_id,claim:cp.claim,mime:"video/mp4",data:video.toString("base64"),preview:jpg.toString("base64"),item_id:'4'.repeat(32)});
const vp=await panel("get_walter_media",{job_id:qp.job_id});
const pp=new URL(vp.structuredContent.preview_download_url).pathname;
assert.equal((await mediaPreviewDownload(new Request(base+pp),e)).status,404);
assert.equal((await mediaPreviewDownload(signed(pp,"wrong@example.test"),e)).status,404);
assert.deepEqual(Buffer.from(await(await mediaPreviewDownload(signed(pp),e)).arrayBuffer()),jpg);
await post("policy",{mode:"off",hashes:[]});
assert.equal((await mediaPreviewDownload(signed(pp),e)).status,404);
assert.equal((await panel("get_walter_media",{job_id:qp.job_id})).structuredContent.state,"denied");
raw.prepare("UPDATE walter_media_jobs SET expires=0").run();
await post("policy",{mode:"off",hashes:[]});
assert.equal(raw.prepare("SELECT COUNT(*) n FROM walter_media_chunks").get().n,0);
console.log("Media tests passed: read scope, encrypted chunks, photos/video, soundtrack, expiry, owner-only JPEG fallback.");
