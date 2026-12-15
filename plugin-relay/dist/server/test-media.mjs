
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {DatabaseSync} from "node:sqlite";
import {mediaRoute,mediaCall,mediaDownload} from "./media.js";
const raw=new DatabaseSync(":memory:");
raw.exec("PRAGMA foreign_keys=ON");
raw.exec(readFileSync(new URL("../../drizzle/0009_walter_media.sql",import.meta.url),"utf8"));
raw.exec("CREATE TABLE walter_live_presence(generation TEXT, state TEXT, seen INTEGER)");
class D1 {
  prepare(sql){const s=raw.prepare(sql);return{bind:(...v)=>({first:async()=>s.get(...v),all:async()=>({results:s.all(...v)}),run:async()=>({meta:s.run(...v)})})}}
  async batch(sts){raw.exec("BEGIN");try{const out=[];for(const s of sts)out.push(await s.run());raw.exec("COMMIT");return out}catch(e){raw.exec("ROLLBACK");throw e}}
}
const token="c".repeat(64);
const digest=async s=>Buffer.from(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(s))).toString("hex");
const generation=await digest(token);
const e={WALTER_DAILY:"1",WALTER_AGENT_SCOPE:"1",WALTER_CONNECTOR_POLICY_V2:"1",WALTER_LIVE_HASH:generation,PILOT_SEAL:"e".repeat(64),WALTER_OWNER_EMAIL:"owner@example.test",WALTER_QUEUE:new D1()};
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
await post("policy",{mode:"off",hashes:[]});
assert.equal((await panel("get_walter_media",{job_id:claim.job_id})).structuredContent.state,"denied");
assert.equal((await mediaDownload(signed(path),e)).status,404);
raw.prepare("UPDATE walter_media_jobs SET expires=0").run();
await post("policy",{mode:"off",hashes:[]});
assert.equal(raw.prepare("SELECT COUNT(*) n FROM walter_media_chunks").get().n,0);
console.log("Media tests passed: explicit read, ACL, encrypted chunks, photos, video, expiry, no credential in links.");
