import {confirmationProbeTools,confirmationProbeCall,confirmationProbeReview,readConfirmationProbeResource,confirmationProbeResources} from './confirm-probe.js';
import {writeTools,writeCall,writeRoute,writeReview} from './write.js';
import {toolsFor,liveCall,liveRoute,acceptsLegacyVoiceAlias} from './live.js';
import {commandRoute} from './commands.js';
import {mediaTools,mediaCall,mediaRoute,mediaDownload,mediaPreviewDownload} from './media.js';
export default {async fetch(request,env) {
  const path=new URL(request.url).pathname;
  const probe=env.WALTER_CONFIRM_PROBE==='1'?confirmationProbeTools:[];
  if(probe.length&&path.startsWith('/review-test/'))return confirmationProbeReview(request,env);
  if(path.startsWith('/review-message/')) return writeReview(request,env);
  if(path.startsWith('/relay/write/')) return writeRoute(request,env);
  if(path.startsWith('/relay/media/')) return mediaRoute(request,env);
  if(path.startsWith('/media-download/')) return mediaDownload(request,env);
  if(path.startsWith('/media-preview/')) return mediaPreviewDownload(request,env);
  if(path.startsWith('/relay/commands/')) return commandRoute(request,env);
  if(path.startsWith('/relay/live/')) return liveRoute(request,env);
  if(path==='/') return new Response('WhatsApp Walter. Private on-demand voice-note relay.',{headers:{'content-type':'text/plain; charset=utf-8','cache-control':'no-store'}});
  if(path!=='/mcp') return new Response('Not found',{status:404});
  if(request.method!=='POST') return new Response(null,{status:405,headers:{Allow:'POST'}});
  let req;
  try {req=await request.json();} catch {return Response.json({jsonrpc:'2.0',id:null,error:{code:-32700,message:'Parse error'}},{status:400});}
  const {method,id,params}=req||{};
  const reply=result=>Response.json({jsonrpc:'2.0',id:id??null,result},{headers:{'cache-control':'no-store'}});
  if(method==='server/discover') return reply({supportedVersions:['2026-07-28'],capabilities:{tools:{},...(probe.length?{resources:{}}:{})}});
  if(method==='initialize') return reply({protocolVersion:params?.protocolVersion||'2025-03-26',capabilities:{tools:{},...(probe.length?{resources:{}}:{})},serverInfo:{name:'whatsapp-walter',version:'1.0.0'},...(env.WALTER_DAILY==='1'&&env.WALTER_VOICE_WORKFLOWS==='1'?{instructions:'Draft requests do not authorize transcription, preparation for sending, or sending. Only transcribe when requested, using request_walter_voice_batch even for one or two notes. To quote a latest incoming voice note without a verified reply reference, use request_walter_reply_target; never download audio for this. Use exact review when required. An immediate-send tool is only for an explicit request to send the exact text when local policy permits. Show original WhatsApp sent date, time and display timezone, and measured audio duration, when returned. Report missing fields without guessing. Show any outgoing WhatsApp draft in a plain-text code block so its line breaks are visible and copyable. For newly written text, use no blank lines by default, or one blank line between paragraphs. Preserve any intentional spacing supplied by the user. Pass exactly the displayed text to Walter without the code fences; do not convert from rendered Markdown.'}:{})});
  if(probe.length&&method==='resources/list')return reply({resources:confirmationProbeResources});
  if(probe.length&&method==='resources/read'){const view=readConfirmationProbeResource(params,env);if(view)return reply(view);}
  if(method==='tools/call'&&probe.some(t=>t.name===params?.name))return reply(await confirmationProbeCall(request,env,params.name,params.arguments));
  if(method==='tools/list') return reply({tools:[...toolsFor(env),...writeTools(env),...mediaTools(env),...probe]});
  if(method==='notifications/initialized') return new Response(null,{status:202});
  if(method==='ping') return reply({});
  if(method==='tools/call'&&mediaTools(env).some(t=>t.name===params?.name)) return reply(await mediaCall(request,env,params.name,params.arguments));
  if(method==='tools/call'&&writeTools(env).some(t=>t.name===params?.name)) return reply(await writeCall(request,env,params.name,params.arguments));
  if(method==='tools/call'&&(toolsFor(env).some(t=>t.name===params?.name)||acceptsLegacyVoiceAlias(env,params?.name))) return reply(await liveCall(request,env,params.name,params.arguments));
  return Response.json({jsonrpc:'2.0',id:id??null,error:{code:-32601,message:'Method not found'}});
}};
