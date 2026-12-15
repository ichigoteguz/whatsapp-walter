'use strict';
const el=id=>document.getElementById(id);
const id=location.pathname.split('/').at(-1);
let enrolled=false;
async function api(path,data){
 const res=await fetch('/review-api/'+path,data===undefined?{cache:'no-store'}:
   {method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
 if(!res.ok)throw Error(res.status===401?'Sign in with your review passkey.':'Review unavailable or expired.');
 return res.json();
}
const status=t=>el('status').textContent=t;
async function show(){
 if(!/^[a-f0-9]{32}$/.test(id)){status('Review passkey is ready. Open the link for the exact draft from Open WebUI.');return}
 const r=await api('drafts/'+id);
 el('recipient').textContent=r.chat; el('body').textContent=r.text;
 el('quote').textContent=r.quote?'Quoted '+r.quote.kind+': '+(r.quote.excerpt||'(no text)'):'New message, not a quote.';
 el('draft').hidden=false; status('Check the recipient, quote, and text before approving.');
}
el('auth').onclick=async()=>{
 el('auth').disabled=true;
 try{
   if(enrolled){
     const c=await api('passkey/challenge',{});
     const k=await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(c.publicKey)});
     await api('passkey/signin',{id:c.id,credential:k.toJSON()});
   }else{
     const code=el('code').value; el('code').value='';
     const c=await api('passkey/enroll',{code});
     const k=await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(c.publicKey)});
     await api('passkey/register',{id:c.id,code,credential:k.toJSON()});
     enrolled=true;
   }
   el('signin').hidden=true; await show();
 }catch(e){status(e.message);el('signin').hidden=false}
 finally{el('auth').disabled=false}
};
el('approve').onclick=async()=>{
 el('approve').disabled=true;
 try{await api('drafts/'+id,{decision:'approve'});el('draft').hidden=true;status('Approved and queued. Check the same draft in Open WebUI for delivery.');}
 catch(e){status(e.message);el('approve').disabled=false}
};
(async()=>{try{
 enrolled=(await api('status')).enrolled;
 el('setup').hidden=enrolled;el('auth').textContent=enrolled?'Sign in with passkey':'Enroll a review passkey';
 el('signin').hidden=false;status(enrolled?'Sign in to review.':'Generate an enrollment code from the local Walter dashboard.');
}catch(e){status(e.message)}})();
