import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
const storeSource=readFileSync(new URL('../dist/offline-store.js',import.meta.url),'utf8');
const clientSource=readFileSync(new URL('../dist/offline.js',import.meta.url),'utf8');
const swSource=readFileSync(new URL('../dist/sw.js',import.meta.url),'utf8');
const origin='https://margin.test',id='a'.repeat(32),voice='am_michael';
const book={id,publication:{state:'ready',voice,version:1,format:'epub3'},title:'Offline test',author:'Margin',chapters:[{title:'One',text:'First paragraph.\n\nSecond paragraph.'},{title:'Two',text:'Last chapter.'}],highlights:[]};
const timing={duration:40,words:[{charStart:0,charEnd:5,start:0,end:5},{charStart:6,charEnd:16,start:5,end:18},{charStart:18,charEnd:24,start:20,end:24},{charStart:25,charEnd:35,start:24,end:40}]};
function environment(sourceBook=book){
  const buckets=new Map(),timers=new Map(),events={},calls=[],network={offline:false,failChunk:false,quota:false,ready:true};let serial=0,exportedBlob=null,exportedFilename='';
  const normalize=k=>new URL(typeof k==='string'?k:k.url,origin).href;
  const caches={async keys(){return [...buckets.keys()];},async delete(n){return buckets.delete(n);},async open(n){
    if(!buckets.has(n))buckets.set(n,new Map());const entries=buckets.get(n);
    return {async keys(){return [...entries.keys()].map(url=>new Request(url));},async match(k){return entries.get(normalize(k))?.clone();},async put(k,r){if(network.quota&&String(k).includes('__margin_audio'))throw Object.assign(new Error('quota'),{name:'QuotaExceededError'});entries.set(normalize(k),r.clone());},async delete(k){return entries.delete(normalize(k));},async addAll(){}};
  }};
  const bytes=new Uint8Array(2*1024*1024+73);for(let i=0;i<bytes.length;i++)bytes[i]=i%251;
  async function fetch(url,options={}){
    const path=new URL(typeof url==='string'?url:url.url,origin).pathname;calls.push({path,options});
    if(network.offline)throw new TypeError('Offline');
    if(path==='/api/books')return Response.json([{id:book.id}]);
    if(path==='/api/books/'+id)return Response.json(sourceBook);
    if(path.endsWith('/status'))return Response.json({state:network.ready?'ready':'working'});
    if(path.endsWith('/timing'))return Response.json(timing);
    if(path.endsWith('/file')){
      const range=(options.headers?.Range||'bytes=0-0').match(/bytes=(\d+)-(\d+)/),start=Number(range[1]),end=Number(range[2]);
      if(network.failChunk&&start>0)throw new TypeError('Connection interrupted');
      return new Response(bytes.slice(start,end+1),{status:206,headers:{'Content-Range':`bytes ${start}-${end}/${bytes.length}`,'ETag':'"fixed"','Content-Type':'audio/mp4'}});
    }
    if(path.endsWith('/selection')){
      const b=JSON.parse(options.body),h={id:'b'.repeat(32),chapter:b.chapter,voice:b.voice,charStart:b.char_start,charEnd:b.char_end,note:'',start:0,end:40};
      book.highlights=[h];return Response.json(h);
    }
    if(path.endsWith('/highlights')&&(!options.method||options.method==='GET'))return Response.json({highlights:book.highlights});
    if(path.includes('/highlights/')&&options.method==='PATCH'){book.highlights[0].note=JSON.parse(options.body).note;return Response.json(book.highlights[0]);}
    throw new Error('Unexpected URL '+path);
  }
  class TestURL extends URL {static createObjectURL(blob){exportedBlob=blob;return 'blob:test-export';}static revokeObjectURL(){}}
  const context={console,Response,Request,Headers,URL:TestURL,Blob,ReadableStream,Uint8Array,ArrayBuffer,AbortController,DOMException,structuredClone,crypto:webcrypto,caches,fetch,isSecureContext:true,
    location:{origin},navigator:{onLine:true,serviceWorker:{controller:{},ready:Promise.resolve({}),async register(){}},storage:{persist:async()=>true}},
    setTimeout(fn,delay){timers.set(++serial,{fn,delay});return serial;},clearTimeout(n){timers.delete(n);},setInterval(){},
    CustomEvent:class{constructor(type,init){this.type=type;this.detail=init.detail;}},
    addEventListener(name,fn){events[name]=fn;},dispatchEvent(){},document:{getElementById(){return null;},createElement(){return {click(){exportedFilename=this.download;}};}}};
  context.self=context;context.window=context;
  vm.createContext(context);vm.runInContext(storeSource,context);vm.runInContext(clientSource,context);
  const S=context.MarginOfflineStore,O=context.MarginOffline;
  return {context,S,O,network,caches,calls,bytes,timers,events,exported:()=>({blob:exportedBlob,filename:exportedFilename}),async sw(){context.importScripts=()=>{};vm.runInContext(swSource,context);return request=>vm.runInContext('handle',context)(request);}};
}
test('Full book download persists every audio chunk, timing and text; remove keeps the server book',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);
  const record=await p.S.read(id);assert.equal(record.state,'complete');assert.equal(record.percent,100);
  assert.equal(record.downloadedBytes,p.bytes.length*2);assert.equal(record.chapters[0].count,2);
  assert.equal((await p.S.savedBook(id)).title,book.title);
  const count=p.calls.length;await p.O.remove(id);assert.equal(await p.S.read(id),null);assert.equal(p.calls.length,count);
});
test('Interrupted download never claims completion and resumes without redownloading finished chunks',async()=>{
  const p=environment();await p.O.ready;p.network.failChunk=true;
  await assert.rejects(p.O.download(id,voice));assert.equal((await p.S.read(id)).state,'paused');
  assert.ok((await p.S.read(id)).percent<100);const first=p.calls.filter(c=>c.path.includes('/audio/0/')&&c.options.headers?.Range==='bytes=0-2097151').length;
  p.network.failChunk=false;await p.O.download(id,voice);
  assert.equal((await p.S.read(id)).state,'complete');assert.equal(p.calls.filter(c=>c.path.includes('/audio/0/')&&c.options.headers?.Range==='bytes=0-2097151').length,first);
});
test('Quota errors leave a resumable download and a clear storage message',async()=>{
  const p=environment();await p.O.ready;p.network.quota=true;
  await assert.rejects(p.O.download(id,voice),/Not enough device storage/);
  assert.equal((await p.S.read(id)).state,'paused');assert.equal((await p.S.read(id)).percent,0);
});
test('Cached media serves Safari byte ranges, suffixes, boundaries, HEAD and invalid ranges',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);const record=await p.S.read(id);
  for(const [range,start,end] of [['bytes=0-1',0,1],['bytes=2097148-2097162',2097148,2097162],['bytes=-10',p.bytes.length-10,p.bytes.length-1],['bytes=2097152-',2097152,p.bytes.length-1]]){
    const res=await p.S.audioResponse(new Request(origin+'/audio',{headers:{Range:range}}),record,0);
    assert.equal(res.status,206);assert.equal(res.headers.get('Content-Type'),'audio/mp4');assert.deepEqual(new Uint8Array(await res.arrayBuffer()),p.bytes.slice(start,end+1));
  }
  assert.equal((await p.S.audioResponse(new Request(origin+'/audio',{headers:{Range:'bytes=99999999-'}}),record,0)).status,416);
  assert.equal((await p.S.audioResponse(new Request(origin+'/audio',{method:'HEAD'}),record,0)).headers.get('Content-Length'),String(p.bytes.length));
});
test('Service worker serves the offline library, downloaded voice, timing, status and full audio',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);const handle=await p.sw();p.network.offline=true;
  const get=path=>handle(new Request(origin+path));
  assert.equal((await (await get('/api/books')).json())[0].title,book.title);
  assert.equal((await (await get('/api/books/'+id)).json()).offlineVoice,voice);
  assert.equal((await (await get(`/api/books/${id}/audio/0/${voice}/status`)).json()).state,'ready');
  assert.equal((await (await get(`/api/books/${id}/audio/0/${voice}/timing`)).json()).duration,40);
  assert.equal((await (await get(`/api/books/${id}/audio/0/${voice}/file`)).arrayBuffer()).byteLength,p.bytes.length);
  assert.equal((await get(`/api/books/${id}/audio/0/am_puck/timing`)).status,503);
});
test('Missing cached audio is detected instead of returning a falsely complete download',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);const record=await p.S.read(id);
  await (await p.S.bookCache(id)).delete(p.S.chunkKey(0,0));
  assert.equal(await p.S.audioResponse(new Request(origin+'/audio'),record,0),null);
  await p.O.download(id,voice);assert.equal((await p.S.read(id)).state,'complete');
  assert.ok(await (await p.S.bookCache(id)).match(p.S.chunkKey(0,0)));
});
test('Offline highlights use whole paragraphs, merge overlaps, survive reload and sync notes',async()=>{
  const p=environment();book.highlights=[];await p.O.ready;await p.O.download(id,voice);p.network.offline=true;
  const h=await p.O.mutate(`/api/books/${id}/highlights`,{method:'POST',body:JSON.stringify({chapter:0,voice,at:2})});
  assert.equal(h.pending,true);assert.equal(h.charStart,0);assert.equal(h.charEnd,16);
  const second=await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:6,char_end:24})});
  assert.equal((await p.S.drafts(id)).length,1);assert.equal(second.charStart,0);assert.equal(second.charEnd,24);
  await p.O.mutate(`/api/books/${id}/highlights/${second.id}`,{method:'PATCH',body:JSON.stringify({note:'Keep this thought'})});
  assert.equal((await p.O.decorate('/api/books/'+id,await p.S.savedBook(id))).highlights[0].note,'Keep this thought');
  p.network.offline=false;await p.O.sync();assert.equal((await p.S.drafts(id)).length,0);
  assert.equal((await p.S.savedBook(id)).highlights[0].note,'Keep this thought');
});
test('Removing audio retains unsynced highlights',async()=>{
  const p=environment();book.highlights=[];await p.O.ready;await p.O.download(id,voice);p.network.offline=true;
  await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:0,char_end:5})});
  await p.O.remove(id);assert.equal((await p.S.drafts(id)).length,1);
});
test('A book still generating waits, can be paused, and finishes when resumed after generation',async()=>{
  const p=environment();await p.O.ready;p.network.ready=false;
  const downloading=p.O.download(id,voice);
  for(const deadline=Date.now()+2000;Date.now()<deadline;){await new Promise(resolve=>setImmediate(resolve));if((await p.S.read(id))?.state==='waiting')break;}
  assert.equal((await p.S.read(id)).state,'waiting');assert.equal((await p.S.read(id)).percent,0);
  await p.O.download(id,voice);await downloading;
  assert.equal((await p.S.read(id)).state,'paused');p.network.ready=true;
  await p.O.download(id,voice);assert.equal((await p.S.read(id)).state,'complete');
});
test('Cached text highlights use Unicode character positions and preserve overlaps with synced notes',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);
  const b=structuredClone(book);b.chapters[0].text='😀 Some words and more';b.highlights=[{id:'c'.repeat(32),chapter:0,voice,charStart:2,charEnd:6,start:1,end:3,note:'Existing note',text:'Some'}];
  await (await p.S.bookCache(id)).put('/api/books/'+id,Response.json(b));await (await p.S.bookCache(id)).put('/api/books/'+id+'/highlights',Response.json({highlights:b.highlights}));p.network.offline=true;
  const h=await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:4,char_end:12})});
  assert.equal(h.charStart,2);assert.equal(h.text,'Some words');assert.equal(h.note,'Existing note');
  assert.ok(h.mergedIds.includes('c'.repeat(32)));
  assert.equal((await p.O.decorate('/api/books/'+id,b)).highlights.length,1);
});
test('Offline connection state makes capture immediate and pending notes reject oversized values',async()=>{
  const p=environment();await p.O.ready;await p.O.download(id,voice);
  p.O.connection('/api/books',new Response('[]',{headers:{'X-Margin-Offline':'true'}}));
  const calls=p.calls.length,h=await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:0,char_end:5})});
  assert.equal(p.calls.length,calls);assert.equal(p.O.connected,false);
  await assert.rejects(p.O.mutate(`/api/books/${id}/highlights/${h.id}`,{method:'PATCH',body:JSON.stringify({note:'x'.repeat(10001)})}),/10,000/);
});
test('Offline CSV and Reader exports include unsynced notes, audio times and safe literal text',async()=>{
  const p=environment();await p.O.ready;
  const b={...book,highlights:[{text:'A "thought", kept.',chapter:0,charStart:0,charEnd:12,start:1.2,end:4.5,note:'![picture](https://example.com)',created:'2026-09-18',pending:true}]};
  p.O.exportBook(b,'csv');let result=p.exported();assert.equal(result.filename,'readwise-highlights.csv');
  let text=await result.blob.text();assert.ok(text.includes('A ""thought"", kept.'));assert.ok(text.includes('1.2–4.5s'));assert.ok(text.includes('![picture]'));
  p.O.exportBook(b,'md');result=p.exported();assert.equal(result.filename,'reader-highlights.md');
  text=await result.blob.text();assert.ok(text.includes('\\!\\[picture\\]'));assert.ok(text.includes('A "thought", kept'));
});
test('PDF downloads preserve page references and offline exports include selected PDF pages',async()=>{
  const b=structuredClone(book);b.sourceFormat='pdf';b.pageCount=3;
  b.chapters[0].pages=[{number:1,charStart:0,charEnd:16},{number:2,charStart:18,charEnd:35}];
  const p=environment(b);await p.O.ready;await p.O.download(id,voice);
  const cached=await p.S.savedBook(id);assert.equal(cached.sourceFormat,'pdf');assert.equal(cached.pageCount,3);
  assert.equal(cached.chapters[0].pages[1].charStart,18);p.network.offline=true;
  const h=await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:6,char_end:24})});
  const selected=await p.O.decorate('/api/books/'+id,cached);
  assert.equal(h.text,'paragraph.\n\nSecond');
  for(const kind of ['csv','md']){
    p.O.exportBook(selected,kind);const text=await p.exported().blob.text();
    assert.ok(text.includes('PDF pages 1–2'));assert.ok(text.includes('Text characters 6–24'));
  }
  selected.highlights=[{...h,charStart:18,charEnd:24}];p.O.exportBook(selected,'csv');
  assert.ok((await p.exported().blob.text()).includes('PDF page 2 · Text'));
});

test('Preparing EPUBs cannot be downloaded and do not create partial records',async()=>{
  const b={...book,publication:{state:'preparing',percent:45},chapters:[]};
  const p=environment(b);await p.O.ready;
  await assert.rejects(p.O.download(id,voice),/still being prepared/);
  assert.equal(await p.S.read(id),null);
  assert.equal(p.calls.some(c=>c.path.endsWith('/file')),false);
});
test('Legacy WAV downloads are replaced with EPUB audio without losing pending highlights',async()=>{
  const p=environment();await p.O.ready;
  await p.S.write({id,voice,title:book.title,state:'complete',chapters:{0:{complete:true}},percent:100});
  await p.S.saveDraft({id:'d'.repeat(32),bookId:id,note:'Keep this'});
  await p.O.download(id,'am_puck');
  const r=await p.S.read(id);assert.equal(r.publicationVersion,1);assert.equal(r.voice,voice);
  assert.equal(r.chapters[0].mediaType,'audio/mp4');assert.equal((await p.S.drafts(id))[0].note,'Keep this');
});

test('Annotation-only sync retains downloaded text and serves new notes offline',async()=>{
  const p=environment();book.highlights=[];await p.O.ready;await p.O.download(id,voice);
  const cache=await p.S.bookCache(id),original=await (await cache.match('/api/books/'+id)).text();
  p.network.offline=true;
  await p.O.mutate(`/api/books/${id}/highlights/selection`,{method:'POST',body:JSON.stringify({chapter:0,voice,char_start:0,char_end:5})});
  p.calls.length=0;p.network.offline=false;await p.O.sync();
  assert.ok(!p.calls.some(c=>c.path==='/api/books/'+id),'Sync does not download the whole book');
  assert.equal(await (await cache.match('/api/books/'+id)).text(),original,'No rewrite of cached book text');
  const handle=await p.sw();p.network.offline=true;
  const response=await handle(new Request(origin+'/api/books/'+id+'/highlights'));
  assert.equal(response.headers.get('X-Margin-Offline'),'true');
  assert.equal((await response.json()).highlights.length,1);
  assert.equal((await p.S.savedBook(id)).highlights.length,1);
});


test('Spreadsheet CSV neutralizes formulas while Readwise CSV preserves source text',async()=>{
  const p=environment();await p.O.ready;
  for(const value of ['=1+1','+1+1','-1+1','@SUM(1)','\t=1+1','\r\n=1+1','  =1+1']){
    const b={...book,title:value,author:value,highlights:[{text:value,note:value,chapter:0,charStart:0,charEnd:4,created:'2026-11-17'}]};
    p.O.exportBook(b,'csv-spreadsheet');let result=p.exported();
    assert.equal(result.filename,'spreadsheet-highlights.csv');
    assert.ok((await result.blob.text()).includes(`"'${value}","'${value}","'${value}"`));
    p.O.exportBook(b,'csv');result=p.exported();
    assert.equal(result.filename,'readwise-highlights.csv');
    assert.ok((await result.blob.text()).includes(`"${value}","${value}","${value}"`));
  }
});
