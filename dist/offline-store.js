/* Shared by the page and service worker. Audio is stored in small chunks so
   seeking on a phone never needs to load a whole chapter into memory. */
(function(root){
  const META='margin-offline-meta-v1', PREFIX='margin-offline-book-v1-', DRAFTS='margin-offline-highlights-v1';
  const key=id=>'/__margin_offline/'+id;
  const json=value=>new Response(JSON.stringify(value),{headers:{'Content-Type':'application/json'}});
  const chunkKey=(chapter,index)=>`/__margin_audio/${chapter}/${index}`;
  async function read(id){return (await (await caches.open(META)).match(key(id)))?.json()||null;}
  async function write(record){await (await caches.open(META)).put(key(record.id),json(record));return record;}
  async function list(){const c=await caches.open(META);return Promise.all((await c.keys()).map(async k=>(await c.match(k)).json()));}
  async function bookCache(id){return caches.open(PREFIX+id);}
  async function remove(id){await caches.delete(PREFIX+id);await (await caches.open(META)).delete(key(id));}
  async function savedBook(id){
    const cache=await bookCache(id),b=await (await cache.match('/api/books/'+id))?.json();
    if(!b)return null;
    const annotations=await (await cache.match('/api/books/'+id+'/highlights'))?.json();
    return annotations?{...b,highlights:annotations.highlights}:b;
  }
  async function savedHighlights(id){
    const cache=await bookCache(id),annotations=await (await cache.match('/api/books/'+id+'/highlights'))?.json();
    if(annotations)return annotations;
    const book=await savedBook(id);return book?{highlights:book.highlights}:null;
  }
  async function drafts(id){const c=await caches.open(DRAFTS),values=await Promise.all((await c.keys()).map(async k=>(await c.match(k)).json()));return values.filter(h=>!id||h.bookId===id);}
  async function saveDraft(h){await (await caches.open(DRAFTS)).put(key(h.id),json(h));return h;}
  async function removeDraft(id){await (await caches.open(DRAFTS)).delete(key(id));}
  function parseRange(header,size){
    if(!header)return {start:0,end:size-1,partial:false};
    const match=/^bytes=(\d*)-(\d*)$/.exec(header.trim());
    if(!match||(!match[1]&&!match[2]))return null;
    let start=match[1]?Number(match[1]):Math.max(0,size-Number(match[2]));
    let end=match[1]?(match[2]?Math.min(Number(match[2]),size-1):size-1):size-1;
    return Number.isSafeInteger(start)&&Number.isSafeInteger(end)&&start>=0&&start<size&&end>=start?{start,end,partial:true}:null;
  }
  async function audioResponse(request,record,chapter){
    const part=record.chapters[chapter];if(!part?.complete)return null;
    const cache=await bookCache(record.id),range=parseRange(request.headers.get('Range'),part.bytes);
    if(!range)return new Response(null,{status:416,headers:{'Content-Range':`bytes */${part.bytes}`}});
    const first=Math.floor(range.start/part.chunkSize),last=Math.floor(range.end/part.chunkSize);
    // Check the first and final chunks before sending headers; normal eviction
    // removes the entire origin. Each pull also checks its individual chunk.
    if(!await cache.match(chunkKey(chapter,first))||!await cache.match(chunkKey(chapter,last)))return null;
    const headers={'Content-Type':part.mediaType||'audio/wav','Accept-Ranges':'bytes','Content-Length':String(range.end-range.start+1)};
    if(range.partial)headers['Content-Range']=`bytes ${range.start}-${range.end}/${part.bytes}`;
    let index=first;
    const stream=new ReadableStream({async pull(controller){
      try{
        if(index>last){controller.close();return;}
        const response=await cache.match(chunkKey(chapter,index));if(!response)throw new Error('Downloaded audio is missing. Download the book again.');
        const bytes=new Uint8Array(await response.arrayBuffer());
        const offset=index*part.chunkSize;
        controller.enqueue(bytes.subarray(Math.max(0,range.start-offset),Math.min(bytes.length,range.end-offset+1)));
        index++;
      }catch(error){controller.error(error);}
    }});
    return new Response(request.method==='HEAD'?null:stream,{status:range.partial?206:200,headers});
  }
  function summary(record){return {id:record.id,title:record.title,author:record.author,archived:record.archived,
    publication:{state:record.publicationVersion===1?'ready':'preparing',voice:record.voice,format:'epub3',version:record.publicationVersion},
    audioProgress:{state:record.state==='complete'?'ready':'idle',percent:record.percent||0,complete:Object.values(record.chapters).filter(c=>c.complete).length,total:record.totalChapters,voice:record.voice}};}
  root.MarginOfflineStore={META,PREFIX,DRAFTS,key,json,chunkKey,read,write,list,bookCache,remove,savedBook,savedHighlights,drafts,saveDraft,removeDraft,parseRange,audioResponse,summary};
})(typeof self==='undefined'?globalThis:self);
