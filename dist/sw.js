const VERSION='20261210-readwise';
const SHELL='margin-shell-'+VERSION;
importScripts('/offline-store.js?v='+VERSION);
const Store=self.MarginOfflineStore;
const ASSETS=['/','/app.js?v='+VERSION,'/feeds.js?v='+VERSION,'/readwise.js?v='+VERSION,'/reader.js?v='+VERSION,'/style.css?v='+VERSION,'/offline-store.js?v='+VERSION,'/offline.js?v='+VERSION,'/manifest.webmanifest','/icon.svg','/start-listening.wav'];
self.addEventListener('install',event=>event.waitUntil((async()=>{await (await caches.open(SHELL)).addAll(ASSETS);await self.skipWaiting();})()));
self.addEventListener('activate',event=>event.waitUntil((async()=>{
  for(const name of await caches.keys())if(name.startsWith('margin-shell-')&&name!==SHELL)await caches.delete(name);
  await self.clients.claim();
})()));
async function network(request,ms=2500){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),ms);
  try{return await fetch(request,{signal:controller.signal});}finally{clearTimeout(timer);}
}
const unavailable=()=>Store.json({detail:'This section is not downloaded. Reconnect to your Mac to download it.'});
function offlineJSON(value){const response=Store.json(value);response.headers.set('X-Margin-Offline','true');return response;}
async function handle(request){
  const url=new URL(request.url),path=url.pathname;
  if(request.mode==='navigate'){
    try{const res=await network(request);if(res.ok)return res;}catch{}
    return await (await caches.open(SHELL)).match('/')||Response.error();
  }
  if(ASSETS.includes(path+url.search)||ASSETS.includes(path))return await (await caches.open(SHELL)).match(path+url.search)||fetch(request);
  const audio=path.match(/^\/api\/books\/([a-f0-9]{32})\/audio\/(\d+)\/(am_michael|am_fenrir|am_puck)\/(file|timing|status)$/);
  if(audio){
    const [,id,chapter,voice,kind]=audio,record=await Store.read(id);
    if(record?.publicationVersion===1&&record.voice===voice&&record.chapters[chapter]?.complete){
      if(kind==='file'){const response=await Store.audioResponse(request,record,chapter);if(response)return response;}
      else if(kind==='timing'){const response=await (await Store.bookCache(id)).match(path);if(response)return response;}
      else return Store.json({state:'ready',offline:true});
    }
    try{return await network(request,kind==='file'?20000:2500);}catch{return new Response(await unavailable().text(),{status:503,headers:{'Content-Type':'application/json'}});}
  }
  const highlights=path.match(/^\/api\/books\/([a-f0-9]{32})\/highlights$/);
  if(highlights){
    try{const res=await network(request);if(res.ok||res.status<500)return res;}catch{}
    const saved=await Store.savedHighlights(highlights[1]);if(saved)return offlineJSON(saved);
    return new Response(JSON.stringify({detail:'Reconnect to load highlights.'}),{status:503,headers:{'Content-Type':'application/json'}});
  }
  if(path==='/api/books'||/^\/api\/books\/[a-f0-9]{32}$/.test(path)){
    try{const res=await network(request);if(res.ok)return res;if(res.status<500)return res;}catch{}
    if(path==='/api/books')return offlineJSON((await Store.list()).map(Store.summary));
    const b=await Store.savedBook(path.split('/').pop());
    if(b?.publication?.state==='ready')return offlineJSON({...b,offlineVoice:(await Store.read(b.id))?.voice});
    return new Response(JSON.stringify({detail:'This book is not downloaded on this device.'}),{status:503,headers:{'Content-Type':'application/json'}});
  }
  return fetch(request);
}
self.addEventListener('fetch',event=>{
  const request=event.request,url=new URL(request.url);
  if(url.origin!==self.location.origin||!['GET','HEAD'].includes(request.method)||request.headers.has('X-Margin-Download'))return;
  event.respondWith(handle(request));
});

