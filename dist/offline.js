/* Device-local downloads. The Mac library is never changed by removing a copy. */
(function(){
  const S=window.MarginOfflineStore, records=new Map();
  const supported=!!(window.isSecureContext&&navigator.serviceWorker&&window.caches);
  let active=null,registrationError='',syncing=false,connected=navigator.onLine!==false;
  const emit=type=>window.dispatchEvent(new CustomEvent('margin-offline-change',{detail:{type}}));
  const message=text=>{const el=document.getElementById('toast');if(el){el.textContent=text;el.style.display='block';setTimeout(()=>el.style.display='none',6000);}};
  const ready=supported?(async()=>{
    for(const r of await S.list())records.set(r.id,r);
    emit('downloads');
    try{await navigator.serviceWorker.register('/sw.js',{updateViaCache:'none'});}catch(error){if(!navigator.serviceWorker.controller)throw error;}
    await Promise.race([navigator.serviceWorker.ready,new Promise((resolve,reject)=>setTimeout(()=>reject(new Error('Offline setup did not finish. Refresh Margin and try again.')),15000))]);
    if(!navigator.serviceWorker.controller)await new Promise((resolve,reject)=>{
      const changed=()=>{if(navigator.serviceWorker.controller){clearTimeout(timer);navigator.serviceWorker.removeEventListener('controllerchange',changed);resolve();}};
      const timer=setTimeout(()=>{navigator.serviceWorker.removeEventListener('controllerchange',changed);reject(new Error('Refresh Margin to finish enabling offline listening.'));},10000);
      navigator.serviceWorker.addEventListener('controllerchange',changed);changed();
    });
    emit('downloads');
  })().catch(error=>{registrationError=error.message;emit('downloads');}):Promise.resolve();
  async function save(record){await S.write(record);records.set(record.id,record);emit('downloads');}
  function bytes(n){return n>=1e9?(n/1e9).toFixed(1)+' GB':Math.max(1,Math.round(n/1e6))+' MB';}
  function state(id){
    const r=records.get(id),running=active?.id===id;
    return {record:r,running,label:running?(r?.state==='waiting'?`Waiting for remaining audio · ${r.percent}% downloaded`:`Downloading · ${r?.percent||0}%`):!r?'':r.publicationVersion!==1?'Downloaded copy needs updating':r.state==='complete'?`Downloaded · ${bytes(r.downloadedBytes)} · ${r.voice.replace('am_','').replace(/^./,c=>c.toUpperCase())}`:`Download paused · ${r.percent||0}%${r.error?' · '+r.error:''}`,
      action:running?'Pause download':r&&r.publicationVersion!==1?'Update downloaded book':r?.state==='complete'?'Downloaded for offline listening':r?'Resume download':'Download for offline listening'};
  }
  async function request(url,options={},kind='json',signal=null){
    const controller=new AbortController(),abort=()=>controller.abort();
    if(signal?.aborted)controller.abort();else signal?.addEventListener('abort',abort,{once:true});
    const timer=setTimeout(abort,options.method&&options.method!=='GET'?5000:30000);
    try{
      const res=await fetch(url,{...options,headers:{...options.headers,'X-Margin-Download':'1'},signal:controller.signal,cache:'no-store'});
      if(!res.ok){let detail;try{detail=(await res.json()).detail;}catch{}const error=new Error(detail||`Connection interrupted (${res.status}). Try Resume download.`);error.status=res.status;throw error;}
      return {data:kind==='bytes'?await res.arrayBuffer():await res.json(),headers:res.headers,status:res.status};
    }finally{clearTimeout(timer);signal?.removeEventListener('abort',abort);}
  }
  async function wait(ms,signal){return new Promise((resolve,reject)=>{
    const stop=()=>{clearTimeout(timer);reject(new DOMException('Paused','AbortError'));};
    const timer=setTimeout(()=>{signal.removeEventListener('abort',stop);resolve();},ms);
    signal.addEventListener('abort',stop,{once:true});if(signal.aborted)stop();
  });}
  function updateProgress(r,b){
    let total=0,done=0;r.downloadedBytes=0;
    b.chapters.forEach((c,i)=>{const weight=Array.from(c.text).length||1,p=r.chapters[i];total+=weight;if(p){r.downloadedBytes+=p.saved||0;done+=weight*(p.complete?1:(p.saved||0)/Math.max(1,p.bytes));}});
    r.percent=Math.min(99,Math.floor(done/Math.max(1,total)*100));
  }
  async function runDownload(id,voice,signal){
    await ready;if(registrationError)throw new Error(registrationError);
    if(!supported)throw new Error('Open Margin’s HTTPS address in Safari to download books.');
    navigator.storage?.persist?.().catch(()=>{});
    const b=(await request('/api/books/'+id,{},'json',signal)).data;
    if(b.publication?.state!=='ready')throw new Error('Your narrated EPUB is still being prepared. Download it when the book is ready.');
    const previous=await S.read(id);
    if(previous&&previous.publicationVersion!==1)await S.remove(id);
    const cache=await S.bookCache(id);await cache.put('/api/books/'+id,S.json(b));await cache.put('/api/books/'+id+'/highlights',S.json({highlights:b.highlights}));
    let r=await S.read(id)||{id,title:b.title,author:b.author,archived:b.archived||false,voice:b.publication.voice,publicationVersion:1,totalChapters:b.chapters.length,chapters:{},downloadedBytes:0,percent:0};
    voice=r.voice;r.state='downloading';r.error='';await save(r);
    let wake=null;try{wake=await navigator.wakeLock?.request('screen');}catch{}
    try{
      while(true){
        let missing=0;
        for(let ch=0;ch<b.chapters.length;ch++){
          if(signal.aborted)throw new DOMException('Paused','AbortError');
          const base=`/api/books/${id}/audio/${ch}/${voice}`;
          let part=r.chapters[ch];
          if(part?.complete){
            const keys=await cache.keys();const present=new Set(keys.map(k=>new URL(k.url).pathname));
            if(Array.from({length:part.count},(_,i)=>present.has(S.chunkKey(ch,i))).every(Boolean)&&await cache.match(base+'/timing'))continue;
            part.complete=false;
          }
          const status=(await request(base+'/status',{},'json',signal)).data;
          if(status.state!=='ready'){
            missing++;
            if(status.state==='idle')await request('/api/books/'+id+'/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chapter:ch,voice})},'json',signal);
            continue;
          }
          const probe=await request(base+'/file',{headers:{Range:'bytes=0-0'}},'bytes',signal);
          const size=Number(/^bytes 0-0\/(\d+)$/.exec(probe.headers.get('Content-Range')||'')?.[1]);
          if(probe.status!==206||!size)throw new Error('This connection cannot download audio in parts. Reconnect and try again.');
          const etag=probe.headers.get('ETag'),chunkSize=2*1024*1024;
          if(!part||part.bytes!==size||part.etag!==etag){
            if(part)for(let i=0;i<part.count;i++)await cache.delete(S.chunkKey(ch,i));
            part=r.chapters[ch]={bytes:size,chunkSize,count:Math.ceil(size/chunkSize),saved:0,complete:false,etag,mediaType:probe.headers.get('Content-Type')||'audio/mp4'};
          }
          const timing=(await request(base+'/timing',{},'json',signal)).data;
          await cache.put(base+'/timing',S.json(timing));r.state='downloading';part.saved=0;
          for(let i=0;i<part.count;i++){
            if(signal.aborted)throw new DOMException('Paused','AbortError');
            const start=i*part.chunkSize,end=Math.min(part.bytes-1,start+part.chunkSize-1),key=S.chunkKey(ch,i);
            const cached=await cache.match(key);
            if(!cached||Number(cached.headers.get('Content-Length'))!==end-start+1){
              const piece=await request(base+'/file',{headers:{Range:`bytes=${start}-${end}`}},'bytes',signal);
              if(piece.status!==206||piece.headers.get('Content-Range')!==`bytes ${start}-${end}/${size}`||piece.data.byteLength!==end-start+1||piece.headers.get('ETag')!==etag)throw new Error('Audio changed during download. Choose Resume download to try again.');
              await cache.put(key,new Response(piece.data,{headers:{'Content-Type':'application/octet-stream','Content-Length':String(piece.data.byteLength)}}));
            }
            part.saved+=end-start+1;updateProgress(r,b);await save(r);
          }
          part.complete=true;updateProgress(r,b);await save(r);
        }
        if(!missing){r.state='complete';r.percent=100;r.error='';await save(r);message('Book downloaded. You can listen without a connection.');break;}
        r.state='waiting';r.error='';await save(r);await wait(15000,signal);
      }
    }catch(error){
      r.state='paused';r.error=signal.aborted?'':error.name==='QuotaExceededError'?'Not enough device storage':error.message;
      try{await save(r);}catch{records.set(id,r);emit('downloads');}
      if(!signal.aborted)throw error.name==='QuotaExceededError'?new Error('Not enough device storage. Remove a downloaded copy and resume.'):error;
    }finally{try{await wake?.release();}catch{}}
  }
  async function download(id,voice){
    if(active){if(active.id===id){active.controller.abort();return;}throw new Error('Please pause the current download before starting another.');}
    const job={id,controller:new AbortController()};active=job;emit('downloads');
    job.promise=(async()=>{
      if(navigator.locks)return navigator.locks.request('margin-book-download',{ifAvailable:true},lock=>{if(!lock)throw new Error('A download is open in another Margin tab.');return runDownload(id,voice,job.controller.signal);});
      return runDownload(id,voice,job.controller.signal);
    })();
    try{await job.promise;}finally{if(active===job)active=null;emit('downloads');}
  }
  async function remove(id){
    if(active?.id===id){active.controller.abort();await active.promise.catch(()=>{});}
    const clear=async()=>{await S.remove(id);records.delete(id);emit('downloads');};
    if(navigator.locks)await navigator.locks.request('margin-book-download',{ifAvailable:true},lock=>{if(!lock)throw new Error('Pause the download in your other Margin tab first.');return clear();});else await clear();
  }
  function withDrafts(b,items){
    const result={...b,highlights:[...b.highlights,...items].map(h=>({...h}))};
    // Present overlaps as one passage, preferring the pending local identifier.
    for(const draft of items){
      let changed=true;const h=result.highlights.find(h=>h.id===draft.id);if(!h)continue;
      while(changed){changed=false;for(const other of [...result.highlights]){
        if(other.id===h.id||other.chapter!==h.chapter||other.charEnd<=h.charStart||other.charStart>=h.charEnd)continue;
        h.charStart=Math.min(h.charStart,other.charStart);h.charEnd=Math.max(h.charEnd,other.charEnd);
        if(other.start!=null)h.start=h.start==null?other.start:Math.min(h.start,other.start);
        if(other.end!=null)h.end=h.end==null?other.end:Math.max(h.end,other.end);
        if(other.note&&!h.note.includes(other.note))h.note=[h.note,other.note].filter(Boolean).join('\n\n');
        result.highlights=result.highlights.filter(v=>v.id!==other.id);changed=true;
      }}
      h.text=Array.from(b.chapters[h.chapter].text).slice(h.charStart,h.charEnd).join('');
    }
    return result;
  }
  async function decorate(path,b){
    if(!supported||!/^\/api\/books\/[a-f0-9]{32}$/.test(path)||!b.chapters||b.publication?.state!=='ready')return b;
    if(records.has(b.id)){
      const cache=await S.bookCache(b.id);
      await cache.put(path,S.json(b)).catch(()=>{});
      await cache.put(path+'/highlights',S.json({highlights:b.highlights})).catch(()=>{});
    }
    return withDrafts(b,await S.drafts(b.id));
  }
  async function decorateHighlights(book,value){
    if(!supported)return value;
    if(records.has(book.id))await (await S.bookCache(book.id)).put('/api/books/'+book.id+'/highlights',S.json(value)).catch(()=>{});
    return {highlights:withDrafts({...book,highlights:value.highlights},await S.drafts(book.id)).highlights};
  }
  async function localCapture(id,body,selection){
    const b=await S.savedBook(id);if(!b)throw new Error('Download this book before saving highlights offline.');
    const cache=await S.bookCache(id),map=await (await cache.match(`/api/books/${id}/audio/${body.chapter}/${body.voice}/timing`))?.json();
    const chars=Array.from(b.chapters[body.chapter].text);
    let first=body.char_start,last=body.char_end,start=null,end=null;
    if(!selection){
      if(!map)throw new Error('Download this section before capturing audio highlights offline.');
      start=Math.max(0,body.at-15);end=Math.min(map.duration,body.at+15);
      const words=map.words.filter(w=>w.end>start&&w.start<end);if(!words.length)throw new Error('No spoken words in this interval.');
      first=words[0].charStart;last=words.at(-1).charEnd;
      while(first>0&&!(chars[first-1]==='\n'&&chars[first-2]==='\n'))first--;
      while(last<chars.length&&!(chars[last]==='\n'&&chars[last+1]==='\n'))last++;
    }
    if(!(first>=0&&last>first&&last<=chars.length))throw new Error('Select a passage within this chapter.');
    const spoken=map?.words.filter(w=>w.charEnd>first&&w.charStart<last)||[];
    if(spoken.length){start=start===null?spoken[0].start:Math.min(start,spoken[0].start);end=end===null?spoken.at(-1).end:Math.max(end,spoken.at(-1).end);}
    const h={id:crypto.randomUUID().replaceAll('-',''),bookId:id,chapter:body.chapter,voice:body.voice,charStart:first,charEnd:last,start,end,text:chars.slice(first,last).join(''),note:'',created:new Date().toISOString(),pending:true};
    const previous=await S.drafts(id),merged=withDrafts(b,[...previous,h]);
    const result=merged.highlights.find(item=>item.id===h.id);
    // withDrafts processes the newest draft last, which may have merged it into
    // an earlier pending highlight. Return the surviving local record.
    const survivor=result||merged.highlights.find(item=>item.pending&&item.chapter===h.chapter&&item.charStart<=h.charStart&&item.charEnd>=h.charEnd);
    const mergedIds=[...b.highlights,...previous].filter(item=>item.id!==survivor.id&&!merged.highlights.some(kept=>kept.id===item.id)).map(item=>item.id);
    await S.saveDraft(survivor);
    for(const item of previous)if(mergedIds.includes(item.id))await S.removeDraft(item.id);
    emit('pending');return {...survivor,mergedIds};
  }
  function handles(path,options){return supported&&options.method&&/^\/api\/books\/[a-f0-9]{32}\/highlights(?:\/selection|\/[a-f0-9]{32})?$/.test(path);}
  async function mutate(path,options){
    const [,id,suffix='']=/^\/api\/books\/([a-f0-9]{32})\/highlights(?:\/(.*))?$/.exec(path),body=options.body?JSON.parse(options.body):{};
    const pending=options.method==='POST'?null:(await S.drafts(id)).find(h=>h.id===suffix);
    if(pending){
      if(options.method==='DELETE'){await S.removeDraft(pending.id);emit('pending');return {ok:true};}
      if(options.method==='PATCH'){
        if('note' in body){if(typeof body.note!=='string'||body.note.length>10000)throw new Error('Keep notes under 10,000 characters.');pending.note=body.note;}
        if('start_word' in body){const map=await (await (await S.bookCache(id)).match(`/api/books/${id}/audio/${pending.chapter}/${pending.voice}/timing`)).json(),first=map.words[body.start_word],last=map.words[body.end_word];if(!first||!last||body.end_word<body.start_word)throw new Error('Choose a valid highlight range.');Object.assign(pending,{start:first.start,end:last.end,charStart:first.charStart,charEnd:last.charEnd});const b=await S.savedBook(id);pending.text=Array.from(b.chapters[pending.chapter].text).slice(pending.charStart,pending.charEnd).join('');}
        await S.saveDraft(pending);emit('pending');return pending;
      }
    }
    if(connected&&navigator.onLine!==false){try{return (await request(path,options)).data;}catch(error){if(error.status&&error.status<500)throw error;}}
    if(options.method==='POST')return localCapture(id,body,suffix==='selection');
    throw new Error('Reconnect to your Mac to change previously synced highlights. New offline highlights stay saved on this device.');
  }
  async function sync(){
    if(!supported||syncing||navigator.onLine===false)return;
    syncing=true;let changed=false;
    try{for(const draft of await S.drafts()){
      const path=`/api/books/${draft.bookId}/highlights`;
      const remote=(await request(path+'/selection',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chapter:draft.chapter,voice:draft.voice,char_start:draft.charStart,char_end:draft.charEnd})})).data;
      if(draft.note&&!remote.note.includes(draft.note))await request(path+'/'+remote.id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({note:[remote.note,draft.note].filter(Boolean).join('\n\n')})});
      const current=(await S.drafts(draft.bookId)).find(h=>h.id===draft.id);
      if(JSON.stringify(current)===JSON.stringify(draft)){
        // Refresh the durable book before removing its draft, so offline reloads
        // still show the highlight if the connection drops immediately afterward.
        const annotations=(await request(path)).data;
        if(records.has(draft.bookId))await (await S.bookCache(draft.bookId)).put(path,S.json(annotations));
        await S.removeDraft(draft.id);changed=true;
      }
    }}catch{}finally{syncing=false;if(changed)emit('synced');}
  }
  function connection(path,response){
    if(!/^\/api\/books(?:\?|$|\/[a-f0-9]{32}$)/.test(path))return;
    const value=response.headers.get('X-Margin-Offline')!=='true';
    if(value!==connected){connected=value;emit('connection');}
  }
  function exportBook(b,kind){
    const location=h=>{
      const chapter=b.chapters[h.chapter],pages=(chapter.pages||[]).filter(p=>p.charEnd>h.charStart&&p.charStart<h.charEnd).map(p=>p.number);
      const source=pages.length?(pages[0]===pages.at(-1)?`PDF page ${pages[0]}`:`PDF pages ${pages[0]}–${pages.at(-1)}`)+' · Text':'EPUB';
      return `${chapter.title} · ${h.start!=null&&h.end!=null?h.start.toFixed(1)+'–'+h.end.toFixed(1)+'s':'Audio not ready'} · ${source} characters ${h.charStart}–${h.charEnd}`;
    };
    let data,type,filename;
    if(kind==='csv'||kind==='csv-spreadsheet'){
      const cell=v=>{const text=String(v??'');return kind==='csv-spreadsheet'&&/^[\s]*[=+@-]/u.test(text)?"'"+text:text;};
      const row=values=>values.map(v=>'"'+cell(v).replaceAll('"','""')+'"').join(',');
      data='\ufeff'+[['Highlight','Title','Author','Note','Location','Date'],...b.highlights.map(h=>[h.text,b.title,b.author,[h.note,location(h)].filter(Boolean).join('\n'),h.charStart,h.created])].map(row).join('\r\n');
      type='text/csv';filename=kind==='csv-spreadsheet'?'spreadsheet-highlights.csv':'readwise-highlights.csv';
    }else{
      const escape=s=>String(s||'').replace(/[\\`*_{}\[\]()<>#+.!|~-]/g,'\\$&');
      data=[`# ${escape(b.title)} — Highlights`,escape(b.author),...b.highlights.flatMap(h=>[`## ${escape(location(h))}`,'> '+escape(h.text).replaceAll('\n','\n> '),escape(h.note)])].join('\n\n');
      type='text/markdown';filename='reader-highlights.md';
    }
    const url=URL.createObjectURL(new Blob([data],{type})),a=document.createElement('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),60000);
  }
  window.MarginOffline={ready,supported,records,state,download,remove,decorate,decorateHighlights,handles,mutate,sync,connection,exportBook,get connected(){return connected;}};
  ready.then(()=>sync());window.addEventListener('online',()=>sync());
  setInterval(()=>sync(),30000);
})();

