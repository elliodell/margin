// Exercise the shipped player's handlers with deterministic media/network events.
// Run: node --test tests/test_playback.mjs
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
const readerSource=readFileSync(new URL('../dist/reader.js',import.meta.url),'utf8');
const source=readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').split("if(!location.hash)history.replaceState")[0];
async function player(states=['ready','ready','ready'],options={}) {
  const duration=options.duration||3, windowEvents={};
  const elements=new Map(), timers=new Map(), storage=options.storage||new Map([['margin:playback-speed','1.5']]), requests=[];
  let serial=0;const handlers={},scrolls=[];let selection='',interceptor=null;
  function el(id){
    if(!elements.has(id))elements.set(id,{
      value:'',textContent:'',children:[],dataset:{},style:{},attrs:{},hidden:false,disabled:false,open:false,
      listeners:{},addEventListener(name,fn){this.listeners[name]=fn;},setAttribute(k,v){this.attrs[k]=v;},getAttribute(k){return this.attrs[k];},
      removeAttribute(k){delete this.attrs[k];if(k==='src')this.src='';},
      querySelector(){return null;},querySelectorAll(){return [];},append(){},focus(){},scrollIntoView(){},
    });
    return elements.get(id);
  }
  const audio=el('audio'),sources=[];
  Object.assign(audio,{paused:true,ended:false,currentTime:0,playbackRate:1,src:'',plays:0,readyState:0,error:null,
    pause(){this.paused=true;this.onpause?.();},
    load(){this.currentTime=0;this.ended=false;},
    async play(){
      if(this.failure)throw this.failure;
      this.paused=false;this.ended=false;this.plays++;this.onplay?.();
      this.readyState=4;this.onloadedmetadata?.();this.onplaying?.();
    },
  });
  Object.defineProperty(audio,'src',{get(){return this.attrs.src||'';},set(value){
    this.attrs.src=value;sources.push(value);this.currentTime=0;this.readyState=0;this.error=null;this.paused=true;this.ended=false;
  }});
  el('voice').value='am_michael';el('speed').value='1.5';
  const fixture={...(options.book||{}),id:'a'.repeat(32),title:'Three sections',author:'Test',highlights:[],chapters:options.book?.chapters||states.map((_,i)=>({title:`Section ${i+1}`,text:'Test passage.'}))};
  const context={console,AbortController,innerHeight:844,navigator:options.noMedia?{}:{mediaSession:{setActionHandler(action,handler){if(options.rejectAction===action)throw new Error('Unsupported action');handlers[action]=handler;},setPositionState(){}}},document:{getElementById:el,addEventListener(){},querySelector(){return {focus(){},getBoundingClientRect:()=>({bottom:64})};},querySelectorAll(){return [];},body:{dataset:{page:options.library?'library':'book'}}},
    window:{confirm:()=>true,addEventListener(name,handler){(windowEvents[name]??=[]).push(handler);},getSelection(){return {toString:()=>selection,removeAllRanges(){selection='';}};},scrollTo(){},scrollBy(value){scrolls.push(value);},matchMedia(){return {matches:false};}},history:{state:null,replaceState(state,unused,url){this.state=state;context.location.hash=url;},pushState(state,unused,url){this.state=state;context.location.hash=url;}},location:{hash:'#/library'},
    localStorage:{removeItem(k){storage.delete(k);},getItem(k){return storage.get(k)||null;},setItem(k,v){storage.set(k,v);}},
    setTimeout(fn,delay){timers.set(++serial,{fn,delay});return serial;},clearTimeout(id){timers.delete(id);},
    async fetch(url,options){
      requests.push({url,options});let result;
      if(interceptor){const response=interceptor(url,options);if(response)return response;}
      if(url.endsWith('/status')){result=states[Number(url.split('/audio/')[1].split('/')[0])];if(typeof result==='function')result=await result();if(result instanceof Error)throw result;result=typeof result==='string'?{state:result,message:'Generating…'}:result;}
      else if(url.endsWith('/timing'))result={duration,words:[]};
      else if(url.endsWith('/generate'))result={state:'queued'};
      else if(url.endsWith('/highlights')&&options?.method!=='POST')result={highlights:fixture.highlights};
      else if(url.endsWith('/highlights'))result={id:'new-highlight',chapter:0,charStart:0,charEnd:13,text:'Test passage.',start:0,end:3};
      else if(url.endsWith('/selection')){const b=JSON.parse(options.body);result={id:'selection-'+b.chapter,chapter:b.chapter,charStart:b.char_start,charEnd:b.char_end,text:'Selected passage',start:0,end:3};}
      else if(url==='/api/books'||url.startsWith('/api/books?'))result=[];
      else result=fixture;
      return {ok:true,json:async()=>result};
    }};
  const app=await vm.runInNewContext(`(async()=>{${readerSource}\n${source}\nrenderText=()=>{};renderHighlights=()=>{};book=initiallyOpen?fixture:null;$('voice').value=fixture.publication?.voice||fixture.voice||'am_michael';if(book){buildContents();({lengths:bookLengths,offsets:bookOffsets,total:bookLength}=measureBook(book));}
    return {deleteBook,archiveBook,changeChapter,moveToChapter,listenFromText,refreshStatus,renderRoute,playBookFromLibrary,readingPercent,orderByLastPlayed,savePosition,followCurrentWord,suspendFollowing,saveTextSelection,selectRanges:ranges=>{textSelection={bookId:book.id,ranges,voice:'am_michael',epoch:generation};},highlights:()=>book.highlights,pollTimer:()=>poll,recoveryTimer:()=>audioRecoveryTimer,state:()=>({bookId:book?.id,chapter,playOnReady,clipPlayback,generation,playbackVoice,followSuspended}),clip:()=>{clipPlayback=true;clipEnd=3;}};})()`,{...context,fixture,initiallyOpen:!options.library});
  if(!options.library)await app.changeChapter();
  async function runTimer(id){const timer=timers.get(id);assert.ok(timer,'Timer was scheduled');timers.delete(id);await timer.fn();}
  return {...app,el,audio,states,storage,requests,handlers,scrolls,sources,timers,runTimer,dispatchWindow(name,event={}){for(const handler of windowEvents[name]||[])handler(event);},intercept(fn){interceptor=fn;},async openRoute(id){context.location.hash=`#/book/${id}`;await app.renderRoute();},async showLibrary(){context.location.hash='#/library';await app.renderRoute();},select(text){selection=text;},async poll(){await runTimer(app.pollTimer());},async recover(){await runTimer(app.recoveryTimer());},async end(){audio.currentTime=3;audio.paused=true;audio.ended=true;await audio.onended();}};
}
test('Remaining time stays visible while playing and updates for speed, seeking, and chapters',async()=>{
  const book={chapters:[{title:'One',text:'One.',duration:120},{title:'Two',text:'Two.',duration:180}]};
  const p=await player(undefined,{duration:120,book});
  await p.el('play').onclick();p.audio.currentTime=30;p.audio.ontimeupdate();
  assert.equal(p.el('remaining-time').textContent,'1:00 left in section · 3:00 left in book');
  assert.equal(p.audio.paused,false);
  p.el('speed').value='2';p.el('speed').onchange();
  assert.equal(p.el('remaining-time').textContent,'0:45 left in section · 2:15 left in book');
  await p.el('forward').onclick();
  assert.equal(p.el('remaining-time').textContent,'0:38 left in section · 2:08 left in book');
  await p.el('play').onclick();
  assert.equal(p.el('remaining-time').textContent,'0:38 left in section · 2:08 left in book');
  await p.moveToChapter(1,false);p.audio.readyState=4;p.audio.currentTime=120;p.audio.ontimeupdate();
  assert.equal(p.el('remaining-time').textContent,'0:00 left in section · 0:00 left in book');
});
test('An older offline book shows section time without inventing its unknown total',async()=>{
  const p=await player(undefined,{duration:120});
  assert.equal(p.el('remaining-time').textContent,'1:20 left in section');
});
test('Scrolling and a single text tap never seek, pause, or start playback',async()=>{
  const p=await player(undefined,{duration:120});
  const target={closest(selector){return selector==='[data-listen]'?null:{dataset:{chapter:'1',charStart:'5'}};}};
  await p.el('text').onclick({target});assert.equal(p.audio.paused,true);assert.equal(p.state().chapter,0);
  await p.el('play').onclick();p.audio.currentTime=30;
  const sources=p.sources.length;
  for(const action of ['wheel','touchmove','scroll'])p.dispatchWindow(action);
  await p.el('text').onclick({target});
  assert.equal(p.audio.currentTime,30);assert.equal(p.state().chapter,0);assert.equal(p.audio.paused,false);
  assert.equal(p.sources.length,sources);assert.equal(p.el('follow-audio').textContent,'Resume following');
});
test('A double-tap starts at the tapped text, including from paused playback and another section',async()=>{
  const p=await player(undefined,{duration:120});
  p.intercept(url=>url.endsWith('/timing')?{ok:true,json:async()=>({duration:120,words:[
    {charStart:0,charEnd:4,start:0,end:60},{charStart:5,charEnd:13,start:60,end:120}]})}:null);
  await p.moveToChapter(0,false);
  function event(chapter){return {clientX:10,clientY:20,preventDefault(){},target:{closest(selector){
    if(selector==='.section-text')return {dataset:{chapter:String(chapter)}};
    if(selector==='[data-char-start]')return {dataset:{charStart:'5'}};
    if(selector==='[data-word]'&&chapter===0)return {dataset:{word:'1'}};
    return null;
  }}};}
  p.select('passage');await p.el('text').ondblclick(event(0));
  assert.equal(p.audio.currentTime,60);assert.equal(p.audio.paused,false);assert.equal(p.state().chapter,0);
  await p.el('play').onclick();await p.el('text').ondblclick(event(1));
  assert.equal(p.state().chapter,1);assert.equal(p.audio.currentTime,60);assert.equal(p.audio.paused,false);
});
test('All next/previous controls skip 15 seconds in either headphone mode and preserve playback state',async()=>{
  for(const mode of ['highlight','standard']){
    const p=await player(undefined,{duration:90});
    p.el('headphone-mode').value=mode;p.el('headphone-mode').onchange();
    p.audio.readyState=4;
    const pairs=[
      [()=>p.el('next-section').onclick(),()=>p.el('previous-section').onclick()],
      [()=>p.el('forward').onclick(),()=>p.el('back').onclick()],
      [()=>p.handlers.nexttrack({}),()=>p.handlers.previoustrack({})],
      [()=>p.handlers.seekforward({seekOffset:30}),()=>p.handlers.seekbackward({seekOffset:30})],
    ];
    for(const playing of [false,true]){
      if(playing)await p.el('play').onclick();
      for(const [forward,back] of pairs){
        p.audio.currentTime=30;p.clip();
        await forward();assert.equal(p.audio.currentTime,45);assert.equal(p.state().clipPlayback,false);
        await back();assert.equal(p.audio.currentTime,30);
        assert.equal(p.state().chapter,0);assert.equal(p.audio.paused,!playing);assert.equal(p.audio.playbackRate,1.5);
        assert.equal(JSON.parse(p.storage.get(`position:${'a'.repeat(32)}`)).time,30);
      }
    }
    assert.equal(p.requests.filter(r=>r.url.endsWith('/highlights')&&r.options?.method==='POST').length,0);
  }
});
test('Skip controls clamp at section edges and remain available in the first and last sections',async()=>{
  const p=await player(undefined,{duration:90});p.audio.readyState=4;
  assert.equal(p.el('previous-section').disabled,false);p.audio.currentTime=4;
  await p.el('previous-section').onclick();assert.equal(p.audio.currentTime,0);assert.equal(p.state().chapter,0);
  await p.moveToChapter(2,false);p.audio.readyState=4;p.audio.currentTime=86;
  assert.equal(p.el('next-section').disabled,false);
  await p.el('next-section').onclick();assert.equal(p.audio.currentTime,90);assert.equal(p.state().chapter,2);
});
test('Repeated skips during audio loading retain the requested position when metadata arrives',async()=>{
  const p=await player(undefined,{duration:90});
  await p.el('next-section').onclick();await p.handlers.nexttrack({});
  assert.equal(JSON.parse(p.storage.get(`position:${'a'.repeat(32)}`)).time,30);
  p.audio.onloadedmetadata();assert.equal(p.audio.currentTime,30);assert.equal(p.audio.paused,true);
});
test('Chapter selection and natural endings continue at the same voice/speed, then stop at book end',async()=>{
  const p=await player();await p.el('play').onclick();await p.moveToChapter(1);
  assert.equal(p.audio.paused,false);assert.equal(p.audio.playbackRate,1.5);
  await p.end();assert.equal(p.state().chapter,2);assert.equal(p.audio.paused,false);
  await p.end();assert.equal(p.state().chapter,2);assert.equal(p.audio.paused,true);assert.match(p.el('toast').textContent,/end of this book/);
});
test('Queued and retrying audio keeps playback intent and resumes when ready',async()=>{
  const p=await player(['ready','queued']);await p.el('play').onclick();await p.end();
  assert.equal(p.state().playOnReady,true);assert.equal(p.el('play').disabled,false);assert.match(p.el('playback-status').textContent,/continue automatically/);
  p.states[1]={state:'retrying',retryAt:Date.now()/1000+30};await p.poll();assert.equal(p.state().playOnReady,true);
  p.states[1]='ready';await p.poll();assert.equal(p.audio.paused,false);assert.equal(p.state().playOnReady,false);
});
test('Pause cancels waiting without stopping generation or starting unexpected playback',async()=>{
  const p=await player(['ready','working']);await p.el('play').onclick();await p.end();await p.el('play').onclick();
  assert.equal(p.state().playOnReady,false);assert.equal(p.el('playback-status').textContent,'');
  p.states[1]='ready';await p.poll();assert.equal(p.audio.paused,true);assert.equal(p.audio.plays,1);
});
test('An ungenerated section is queued and network interruptions reconnect',async()=>{
  const p=await player(['ready',new Error('offline')]);await p.el('play').onclick();await p.end();
  assert.match(p.el('job').textContent,/Reconnecting/);assert.equal(p.state().playOnReady,true);
  p.states[1]='idle';await p.poll();const request=p.requests.find(r=>r.url.endsWith('/generate'));
  assert.equal(JSON.parse(request.options.body).chapter,1);
  p.states[1]='ready';await p.poll();assert.equal(p.audio.paused,false);
});
test('A late response cannot replace the newer selected section',async()=>{
  const p=await player();let release;p.states[1]=()=>new Promise(resolve=>release=resolve);
  const pending=p.moveToChapter(1,true);await p.moveToChapter(2,false);release('ready');await pending;
  assert.equal(p.state().chapter,2);assert.match(p.audio.src,/audio\/2\//);assert.equal(p.audio.paused,true);
});
test('Returning to the library preserves a pending section transition',async()=>{
  const p=await player();let release;p.states[1]=()=>new Promise(resolve=>release=resolve);
  const pending=p.moveToChapter(1,true);await p.renderRoute();release('ready');await pending;
  assert.equal(p.state().playOnReady,false);assert.equal(p.audio.paused,false);assert.equal(p.el('reader-page').hidden,true);assert.equal(p.el('player').hidden,false);
});
test('A highlight ending at the section boundary never advances the book',async()=>{
  const p=await player();await p.el('play').onclick();p.clip();p.audio.currentTime=3;p.audio.ontimeupdate();await p.end();
  assert.equal(p.state().chapter,0);assert.equal(p.audio.paused,true);assert.equal(p.audio.plays,1);
});
test('A browser autoplay rejection leaves Play available with a clear message',async()=>{
  const p=await player();await p.el('play').onclick();p.audio.failure=Object.assign(new Error('gesture required'),{name:'NotAllowedError'});await p.end();
  assert.equal(p.state().playOnReady,false);assert.equal(p.el('play').disabled,false);assert.equal(p.el('play').attrs['aria-label'],'Play');assert.match(p.el('toast').textContent,/Tap Play/);
});

test('Speed persists through a fresh page load and invalid values fall back to 1×',async()=>{
  const p=await player();p.el('speed').value='2';p.el('speed').onchange();
  const reopened=await player(undefined,{storage:p.storage});assert.equal(reopened.el('speed').value,'2');assert.equal(reopened.audio.playbackRate,2);
  p.storage.set('margin:playback-speed','-10');const invalid=await player(undefined,{storage:p.storage});assert.equal(invalid.el('speed').value,'1');
});
test('The speed dial applies tenth steps with its label and clamps to the player range',async()=>{
  const p=await player();assert.equal(p.el('speed-label').textContent,'1.5×');
  p.el('speed').value='1.3';p.el('speed').oninput();
  assert.equal(p.audio.playbackRate,1.3);assert.equal(p.el('speed-label').textContent,'1.3×');assert.equal(p.storage.get('margin:playback-speed'),'1.3');
  p.el('speed-up').onclick();assert.equal(p.el('speed').value,'1.4');assert.equal(p.audio.playbackRate,1.4);
  p.el('speed-down').onclick();p.el('speed-down').onclick();assert.equal(p.el('speed').value,'1.2');assert.equal(p.el('speed-label').textContent,'1.2×');
  p.el('speed').value='2.96';p.el('speed').onchange();assert.equal(p.el('speed').value,'3');assert.equal(p.el('speed-label').textContent,'3×');
  for(let i=0;i<5;i++)p.el('speed-up').onclick();assert.equal(p.el('speed').value,'3');assert.equal(p.audio.playbackRate,3);
  p.el('speed').value='0.25';p.el('speed').onchange();assert.equal(p.audio.playbackRate,3);assert.equal(p.storage.get('margin:playback-speed'),'3');
  for(let i=0;i<40;i++)p.el('speed-down').onclick();assert.equal(p.el('speed').value,'0.5');assert.equal(p.audio.playbackRate,0.5);
});
test('Tenth speeds saved on another device are applied when a book opens',async()=>{
  const p=await player(undefined,{library:true}),id='a'.repeat(32);await p.showLibrary();
  p.storage.set(`position:${id}`,JSON.stringify({chapter:0,time:0,voice:'am_michael',percent:0,speed:1.7,updatedAt:Date.now()+1000}));
  await p.playBookFromLibrary(id);p.audio.onloadedmetadata();
  assert.equal(p.el('speed').value,'1.7');assert.equal(p.el('speed-label').textContent,'1.7×');assert.equal(p.audio.playbackRate,1.7);
  const reopened=await player(undefined,{storage:p.storage});assert.equal(reopened.el('speed').value,'1.7');assert.equal(reopened.el('speed-label').textContent,'1.7×');
});
test('Whole-book progress weights text length and aligns time with spoken characters',async()=>{
  const p=await player(),map={duration:10,words:[{start:0,end:10,charStart:0,charEnd:100}]};
  assert.equal(p.readingPercent(1,5,map,[100,100,800],[0,100,200],1000),15);
  assert.equal(p.readingPercent(2,10,map,[100,100,800],[0,100,200],1000),100);
  assert.equal(p.readingPercent(0,0,null,[100,100,800],[0,100,200],1000),0);
});
test('Only playback marks a book recently played; the order persists',async()=>{
  const p=await player();const current='a'.repeat(32);p.storage.set('position:older',JSON.stringify({lastPlayed:123}));
  p.savePosition();assert.equal(p.orderByLastPlayed([{id:current},{id:'older'}])[0].id,'older');
  await p.el('play').onclick();assert.equal(p.orderByLastPlayed([{id:'older'},{id:current}])[0].id,current);
  assert.ok(JSON.parse(p.storage.get(`position:${current}`)).lastPlayed>123);
});
test('Highlight mode captures on Pause commands and skips on Next without pausing',async()=>{
  const p=await player(undefined,{duration:90});await p.el('play').onclick();await p.handlers.pause({});
  assert.equal(p.audio.paused,false);assert.equal(p.requests.filter(r=>r.url.endsWith('/highlights')&&r.options?.method==='POST').length,1);
  await p.handlers.nexttrack({});assert.equal(p.audio.paused,false);assert.equal(p.audio.currentTime,15);assert.equal(p.state().chapter,0);
  await p.el('play').onclick();assert.equal(p.audio.paused,true);
  await p.handlers.play({});assert.equal(p.audio.paused,false);
});
test('Standard headphone mode restores Play/Pause and keeps 15-second skipping after reload',async()=>{
  const p=await player(undefined,{duration:90});p.el('headphone-mode').value='standard';p.el('headphone-mode').onchange();
  await p.el('play').onclick();await p.handlers.pause({});assert.equal(p.audio.paused,true);
  assert.equal(p.requests.filter(r=>r.url.endsWith('/highlights')&&r.options?.method==='POST').length,0);
  await p.handlers.nexttrack({});assert.equal(p.state().chapter,0);assert.equal(p.audio.currentTime,15);assert.equal(p.audio.paused,true);
  const reopened=await player(undefined,{storage:p.storage});assert.equal(reopened.el('headphone-mode').value,'standard');
});
test('Unsupported headphone remapping falls back and remote controls stay available in the library',async()=>{
  const p=await player(undefined,{rejectAction:'nexttrack'});assert.equal(p.el('headphone-mode').value,'standard');
  await p.el('play').onclick();await p.handlers.pause({});assert.equal(p.audio.paused,true);
  await p.renderRoute();await p.handlers.play({});assert.equal(p.audio.paused,false);await p.handlers.pause({});assert.equal(p.audio.paused,true);
  const unavailable=await player(undefined,{noMedia:true});assert.equal(unavailable.el('headphone-mode').disabled,true);
});
test('Following keeps the word above the player and respects manual scrolling and selection',async()=>{
  const p=await player();await p.el('play').onclick();
  p.el('text').querySelector=()=>({querySelector:()=>({getBoundingClientRect:()=>({top:900,bottom:924})})});
  p.el('player').getBoundingClientRect=()=>({top:680});
  p.followCurrentWord(0,true);assert.equal(p.scrolls.length,1);assert.ok(p.scrolls[0].top>500);
  p.suspendFollowing();p.followCurrentWord(0,true);assert.equal(p.scrolls.length,1);assert.equal(p.el('follow-audio').textContent,'Resume following');
  p.el('follow-audio').onclick();assert.equal(p.scrolls.length,2);
  p.select('selected passage');p.followCurrentWord(0,true);assert.equal(p.scrolls.length,2);
  p.select('');p.el('text').querySelector=()=>({querySelector:()=>({getBoundingClientRect:()=>({top:250,bottom:274})})});p.followCurrentWord(0,true);assert.equal(p.scrolls.length,2);
});

test('Tapping a library book starts its saved section, voice, position and speed',async()=>{
  const p=await player(undefined,{library:true}),id='a'.repeat(32);await p.showLibrary();
  p.storage.set(`position:${id}`,JSON.stringify({chapter:1,time:1.2,voice:'am_fenrir',percent:40}));
  const opening=p.playBookFromLibrary(id);
  assert.equal(p.audio.src,'/start-listening.wav'); // playback is requested before the book fetch resolves
  await opening;p.audio.onloadedmetadata();
  assert.equal(p.state().chapter,1);assert.equal(p.audio.paused,false);assert.equal(p.audio.currentTime,1.2);
  assert.equal(p.audio.playbackRate,1.5);assert.match(p.audio.src,/audio\/1\/am_fenrir\/file/);
});
test('A library tap waits for generation, then plays from the saved position',async()=>{
  const p=await player(['working'],{library:true}),id='a'.repeat(32);await p.showLibrary();
  p.storage.set(`position:${id}`,JSON.stringify({chapter:0,time:.7,voice:'am_michael',percent:20}));
  await p.playBookFromLibrary(id);assert.equal(p.state().playOnReady,true);assert.equal(p.el('play').disabled,false);
  p.states[0]='ready';await p.poll();p.audio.onloadedmetadata();
  assert.equal(p.audio.paused,false);assert.equal(p.audio.currentTime,.7);
});
test('A library-started book finishes loading audio after returning to the library',async()=>{
  const p=await player(undefined,{library:true}),id='a'.repeat(32);await p.showLibrary();
  let release,started;const requested=new Promise(resolve=>started=resolve);
  p.states[0]=()=>new Promise(resolve=>{release=resolve;started();});
  const opening=p.playBookFromLibrary(id);await requested;
  await p.showLibrary();release('ready');await opening;
  assert.equal(p.audio.paused,false);assert.equal(p.state().playOnReady,false);
});
test('A fresh book route opens paused instead of repeating library autoplay',async()=>{
  const p=await player(undefined,{library:true}),id='a'.repeat(32);
  await p.openRoute(id);assert.equal(p.audio.paused,true);assert.equal(p.state().bookId,id);
});

test('Library navigation and reopening the active book preserve its live source, time, speed and pause state',async()=>{
  for(const playing of [true,false]){
    const p=await player(undefined,{duration:90});
    if(playing)await p.el('play').onclick();else p.audio.onloadedmetadata();
    p.audio.currentTime=27;
    const sources=p.sources.length,epoch=p.state().generation;
    await p.showLibrary();
    assert.equal(p.audio.paused,!playing);assert.equal(p.audio.currentTime,27);
    assert.equal(p.el('player').hidden,false);assert.equal(p.el('return-to-book').hidden,false);
    assert.equal(p.el('reader-page').hidden,true);
    await p.playBookFromLibrary('a'.repeat(32));
    assert.equal(p.audio.paused,!playing);assert.equal(p.audio.currentTime,27);
    assert.equal(p.audio.playbackRate,1.5);assert.equal(p.sources.length,sources);
    assert.equal(p.state().generation,epoch);assert.equal(p.el('reader-page').hidden,false);
  }
});
test('Library import preferences cannot change narration, chapter advance, saved position or captures',async()=>{
  const p=await player();await p.el('play').onclick();await p.showLibrary();
  p.el('voice').value='am_fenrir';await p.el('voice').onchange();
  await p.end();assert.equal(p.audio.paused,false);assert.equal(p.state().chapter,1);
  assert.match(p.audio.src,/audio\/1\/am_michael\/file/);
  p.audio.currentTime=1;p.savePosition(true);
  assert.equal(JSON.parse(p.storage.get(`position:${'a'.repeat(32)}`)).voice,'am_michael');
  await p.handlers.pause({});
  const capture=p.requests.findLast(r=>r.url.endsWith('/highlights')&&r.options?.method==='POST');
  assert.equal(JSON.parse(capture.options.body).voice,'am_michael');assert.equal(p.audio.paused,false);
  await p.el('return-to-book').onclick();assert.equal(p.el('voice').value,'am_michael');
});
test('Library playback recovers from a media error and can be paused from its player',async()=>{
  const p=await player();await p.el('play').onclick();p.audio.currentTime=1.2;
  p.audio.error={code:2};p.audio.paused=true;p.audio.onerror();
  const recovery=p.recoveryTimer();await p.showLibrary();assert.equal(p.recoveryTimer(),recovery);
  await p.recover();assert.equal(p.audio.paused,false);assert.equal(p.audio.currentTime,1.2);
  await p.el('play').onclick();assert.equal(p.audio.paused,true);assert.equal(p.recoveryTimer(),null);
});
test('Browsing the library never follows hidden text or suspends the reader follow preference',async()=>{
  const p=await player();await p.el('play').onclick();await p.showLibrary();
  p.el('text').querySelector=()=>({querySelector:()=>({getBoundingClientRect:()=>({top:900,bottom:924})})});
  p.el('player').getBoundingClientRect=()=>({top:680});
  p.followCurrentWord(0,true);p.suspendFollowing();
  assert.equal(p.scrolls.length,0);assert.equal(p.state().followSuspended,false);
});
test('Choosing another book replaces the playing book once and ignores stale recovery callbacks',async()=>{
  const p=await player();await p.el('play').onclick();const stale=p.timers.get(p.recoveryTimer()).fn;
  await p.showLibrary();const id='b'.repeat(32);
  p.intercept(url=>url===`/api/books/${id}`?{ok:true,json:async()=>({id,title:'Another book',author:'Test',voice:'am_puck',highlights:[],chapters:[{title:'A new section',text:'New passage.'}]})}:null);
  await p.playBookFromLibrary(id);const sources=p.sources.length;await stale();
  assert.equal(p.state().bookId,id);assert.equal(p.sources.length,sources);
  assert.match(p.audio.src,/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\/audio\/0\/am_puck\/file/);
  assert.equal(p.audio.paused,false);
});
test('Archiving a playing book preserves audio; deleting it stops playback and clears controls',async()=>{
  const p=await player();await p.el('play').onclick();await p.showLibrary();
  const book={id:'a'.repeat(32),title:'Three sections'};
  await p.archiveBook(book);assert.equal(p.audio.paused,false);
  await p.deleteBook(book);
  assert.equal(p.audio.paused,true);assert.equal(p.state().bookId,undefined);
  assert.equal(p.el('player').hidden,true);assert.equal(p.handlers.play,null);
});

// Regression: a chapter can be generated while its media request still fails
// or stalls. Recovery must not require switching away and back to that chapter.
test('A next-section play request that never starts is reloaded automatically',async()=>{
  const p=await player();await p.el('play').onclick();
  const play=p.audio.play;let rejectOld;
  p.audio.play=function(){this.paused=false;this.onplay();return new Promise((resolve,reject)=>rejectOld=reject);};
  await p.end();assert.equal(p.state().chapter,1);assert.equal(p.state().playOnReady,true);
  assert.match(p.el('playback-status').textContent,/Loading audio/);
  p.audio.play=play;await p.recover();
  assert.equal(p.audio.paused,false);assert.equal(p.state().chapter,1);assert.equal(p.state().playOnReady,false);
  assert.equal(p.sources.filter(s=>s.includes('/audio/1/')).length,2);
  rejectOld(Object.assign(new Error('old load aborted'),{name:'AbortError'}));await Promise.resolve();
  assert.equal(p.audio.paused,false);assert.equal(p.state().playOnReady,false);
});
test('Media errors reload the same chapter at its current position and saved speed',async()=>{
  const p=await player();await p.el('play').onclick();await p.end();
  p.audio.currentTime=1.2;p.audio.error={code:2};p.audio.paused=true;p.audio.onerror();
  assert.equal(p.state().playOnReady,true);await p.recover();
  assert.equal(p.state().chapter,1);assert.equal(p.audio.currentTime,1.2);
  assert.equal(p.audio.playbackRate,1.5);assert.equal(p.audio.paused,false);
});
test('Stalled playback recovers; advancing playback is never unnecessarily reloaded',async()=>{
  const p=await player();await p.el('play').onclick();
  const initial=p.sources.length;p.audio.currentTime=1;await p.recover();
  assert.equal(p.sources.length,initial);
  p.audio.onwaiting();p.audio.onstalled();await p.recover();
  assert.equal(p.sources.length,initial+1);assert.equal(p.audio.currentTime,1);assert.equal(p.audio.paused,false);
});
test('Pause, changing sections, and OS interruptions cancel pending media recovery',async()=>{
  for(const action of ['pause','chapter','os']){
    const p=await player();await p.el('play').onclick();
    const stale=p.timers.get(p.recoveryTimer()).fn;
    if(action==='pause')await p.el('play').onclick();
    if(action==='chapter')await p.moveToChapter(2,false);
    if(action==='os'){p.audio.paused=true;p.audio.onpause();}
    const sources=p.sources.length;await stale();
    assert.equal(p.audio.paused,true,action);assert.equal(p.recoveryTimer(),null,action);
    assert.equal(p.sources.length,sources,action);
  }
});
test('Repeated media failures stop after three retries; Play can reload and retry',async()=>{
  const p=await player();await p.el('play').onclick();
  p.audio.failure=Object.assign(new Error('interrupted'),{name:'AbortError'});
  p.audio.error={code:2};p.audio.onerror();
  for(let i=0;i<4;i++)await p.recover();
  assert.equal(p.audio.paused,true);assert.equal(p.state().playOnReady,false);
  assert.equal(p.recoveryTimer(),null);assert.equal(p.el('play').disabled,false);
  assert.match(p.el('toast').textContent,/Tap Play to retry/);
  const attempts=p.sources.length;delete p.audio.failure;await p.el('play').onclick();
  assert.equal(p.sources.length,attempts+1);assert.equal(p.audio.paused,false);
});
test('An error while paused reloads on Play without automatically starting',async()=>{
  const p=await player();p.audio.error={code:2};p.audio.onerror();
  assert.equal(p.recoveryTimer(),null);assert.equal(p.audio.paused,true);
  const attempts=p.sources.length;await p.el('play').onclick();
  assert.equal(p.sources.length,attempts+1);assert.equal(p.audio.paused,false);
});
test('A stalled saved-position load preserves its position before metadata arrives',async()=>{
  const p=await player();const play=p.audio.play;
  p.audio.play=function(){this.paused=false;this.onplay();return new Promise(()=>{});};
  await p.changeChapter(1.8,true);assert.equal(p.audio.readyState,0);
  assert.equal(JSON.parse(p.storage.get(`position:${'a'.repeat(32)}`)).time,1.8);
  p.audio.play=play;await p.recover();
  assert.equal(p.audio.currentTime,1.8);assert.equal(p.audio.paused,false);
});
test('A hanging section status request times out, then reconnects and continues',async()=>{
  const p=await player();await p.el('play').onclick();let timeoutId;
  p.intercept((url,options)=>{
    if(url.includes('/audio/1/')&&url.endsWith('/status')){
      timeoutId=[...p.timers.entries()].find(([,t])=>t.delay===15000)[0];
      return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(Object.assign(new Error('timeout'),{name:'AbortError'}))));
    }
  });
  const next=p.end();await Promise.resolve();await Promise.resolve();await p.runTimer(timeoutId);await next;
  assert.match(p.el('job').textContent,/Reconnecting/);assert.equal(p.state().playOnReady,true);
  p.intercept(null);await p.poll();assert.equal(p.audio.paused,false);assert.equal(p.state().chapter,1);
});
test('Refreshing highlights cannot block the next chapter from starting',async()=>{
  const p=await player();await p.el('play').onclick();
  p.intercept(url=>url===`/api/books/${'a'.repeat(32)}`?new Promise(()=>{}):null);
  await p.end();assert.equal(p.state().chapter,1);assert.equal(p.audio.paused,false);
});
test('Recovery of a highlight clip preserves its end boundary and never advances',async()=>{
  const p=await player();await p.el('play').onclick();p.clip();
  p.audio.currentTime=1;p.audio.ontimeupdate();p.audio.onwaiting();await p.recover();
  assert.equal(p.state().clipPlayback,true);assert.equal(p.audio.currentTime,1);
  p.audio.currentTime=3;p.audio.ontimeupdate();await p.end();
  assert.equal(p.audio.paused,true);assert.equal(p.state().chapter,0);assert.equal(p.recoveryTimer(),null);
});
test('Seeking backward resets the stall check instead of reloading healthy playback',async()=>{
  const p=await player();await p.el('play').onclick();
  p.audio.currentTime=2;p.audio.ontimeupdate();
  p.audio.currentTime=.2;p.audio.listeners.seeking();
  const sources=p.sources.length;p.audio.currentTime=.8;await p.recover();
  assert.equal(p.sources.length,sources);assert.equal(p.audio.paused,false);
});

test('Contents navigation can still select PDF chapters while automatic playback visits every audio segment',async()=>{
  const book={sourceFormat:'pdf',chapters:[{title:'Introduction · Pages 1–5',text:'One.'},{title:'Introduction · Pages 6–10',text:'Two.'},{title:'Next chapter · Page 11',text:'Three.'}]};
  const p=await player(undefined,{book});
  await p.moveToChapter(2);assert.equal(p.state().chapter,2);
  assert.equal(p.el('chapter-label').textContent,'SECTION 2 OF 2');
  await p.moveToChapter(0);assert.equal(p.state().chapter,0);
  await p.el('play').onclick();p.suspendFollowing();await p.end();
  assert.equal(p.state().chapter,1);assert.equal(p.audio.paused,false);
  assert.equal(p.el('chapter-label').textContent,'SECTION 1 OF 2');
  assert.equal(p.el('follow-audio').textContent,'Resume following');
});
test('A word selected in another audio segment starts at its matching time after loading',async()=>{
  const p=await player();p.intercept(url=>url.endsWith('/timing')?{ok:true,json:async()=>({duration:5,words:[{charStart:0,charEnd:4,start:0,end:1},{charStart:5,charEnd:13,start:2,end:5}]})}:null);
  await p.moveToChapter(1,true,false,{character:8});
  assert.equal(p.audio.paused,false);assert.equal(p.audio.currentTime,2);
});
test('Text selection spanning audio files saves every range without changing playback',async()=>{
  const p=await player();await p.el('play').onclick();
  p.selectRanges([{chapter:0,first:5,last:13},{chapter:1,first:0,last:4}]);
  await p.saveTextSelection();
  const requests=p.requests.filter(r=>r.url.endsWith('/selection')).map(r=>JSON.parse(r.options.body));
  assert.deepEqual(requests.map(r=>r.chapter),[0,1]);assert.deepEqual(requests.map(r=>[r.char_start,r.char_end]),[[5,13],[0,4]]);
  assert.equal(p.highlights().length,2);assert.equal(p.audio.paused,false);assert.equal(p.state().chapter,0);
});
test('A partial multi-section highlight failure remains retryable with the full selection',async()=>{
  const p=await player();let failed=true;
  p.intercept((url,options)=>url.endsWith('/selection')&&JSON.parse(options.body).chapter===1&&failed?{ok:false,json:async()=>({detail:'Interrupted'})}:null);
  p.selectRanges([{chapter:0,first:5,last:13},{chapter:1,first:0,last:4}]);await p.saveTextSelection();
  assert.equal(p.highlights().length,1);assert.match(p.el('toast').textContent,/Part of this selection/);
  failed=false;await p.saveTextSelection();assert.equal(p.highlights().length,2);
});

test('Listen from here primes playback during the tap and then loads the requested section',async()=>{
  const p=await player();let release;p.states[1]=()=>new Promise(resolve=>release=resolve);
  const opening=p.listenFromText(1);assert.equal(p.audio.src,'/start-listening.wav');assert.equal(p.audio.paused,false);
  release('ready');await opening;assert.match(p.audio.src,/audio\/1\/am_michael\/file/);assert.equal(p.audio.paused,false);
});
test('Returning to the library preserves a pending Listen from here request',async()=>{
  const p=await player();let release;p.states[1]=()=>new Promise(resolve=>release=resolve);
  const opening=p.listenFromText(1);await p.showLibrary();release('ready');await opening;
  assert.equal(p.audio.paused,false);assert.equal(p.state().playOnReady,false);
});

test('An unfinished narrated EPUB shows preparation and cannot open the reader or player',async()=>{
  const p=await player(['ready'],{library:true,book:{publication:{state:'preparing',percent:42},audioProgress:{voice:'am_michael',state:'working',percent:42}}});
  await p.playBookFromLibrary('a'.repeat(32));
  assert.equal(p.el('preparation').hidden,false);assert.equal(p.el('reading').hidden,true);
  assert.equal(p.el('player').hidden,true);assert.match(p.el('preparation-status').textContent,/42%/);
  assert.equal(p.el('highlights-page').hidden,true);
});
test('Completed EPUBs use their packaged voice even when an older listening position chose another voice',async()=>{
  const storage=new Map([[`position:${'a'.repeat(32)}`,JSON.stringify({chapter:0,time:1,voice:'am_puck'})]]);
  const p=await player(['ready'],{library:true,storage,book:{publication:{state:'ready',voice:'am_michael'}}});
  await p.playBookFromLibrary('a'.repeat(32));
  assert.equal(p.el('voice').value,'am_michael');assert.equal(p.el('voice').disabled,true);
  assert.match(p.audio.src,/am_michael\/file/);assert.equal(p.el('preparation').hidden,true);
});
test('The import voice stays separate from the narration of completed books',async()=>{
  const p=await player(['ready'],{library:true,book:{voice:'am_michael',publication:{state:'ready',voice:'am_michael'}}});
  await p.playBookFromLibrary('a'.repeat(32));
  assert.equal(p.el('voice').value,'am_michael');
  await p.showLibrary();assert.equal(p.el('voice').value,'am_puck');
  p.el('voice').value='am_fenrir';await p.el('voice').onchange();
  assert.equal(JSON.parse(p.storage.get('margin:import-voice')),'am_fenrir');
  await p.playBookFromLibrary('a'.repeat(32));
  assert.equal(p.el('voice').value,'am_michael');
  await p.showLibrary();assert.equal(p.el('voice').value,'am_fenrir');
});

test('A highlight paints a preview before a delayed save, then removes it on failure',async()=>{
  const p=await player();let release;
  p.intercept((url,options)=>url.endsWith('/selection')?{ok:false,json:()=>new Promise(resolve=>release=()=>resolve({detail:'Connection lost'}))}:null);
  p.selectRanges([{chapter:0,first:0,last:4}]);
  const pending=p.saveTextSelection();
  assert.match(p.el('toast').textContent,/Saving highlight/);
  assert.equal(p.el('selection-highlight').disabled,true);
  assert.equal(p.highlights().length,0,'A preview is not presented as a saved annotation');
  await new Promise(resolve=>setImmediate(resolve));release();await pending;
  assert.match(p.el('toast').textContent,/Connection lost/);
  assert.equal(p.el('selection-highlight').disabled,false);
  assert.equal(p.el('selection-menu').hidden,false,'Failed selections can be retried');
});
test('Ready EPUB transitions reuse timing maps and never reload the whole book for highlights',async()=>{
  const p=await player(undefined,{book:{publication:{state:'ready',voice:'am_michael'}}});
  await p.moveToChapter(1);await p.moveToChapter(0);
  assert.equal(p.requests.filter(r=>r.url.endsWith('/audio/0/am_michael/timing')).length,1);
  assert.equal(p.requests.filter(r=>r.url.endsWith('/status')).length,0);
  assert.equal(p.requests.filter(r=>r.url==='/api/books/'+ 'a'.repeat(32)).length,0);
  assert.ok(p.requests.some(r=>r.url.endsWith('/highlights')));
});
test('A stale annotation response cannot erase a highlight saved while it was in flight',async()=>{
  const p=await player();let release;
  p.intercept((url,options)=>url.endsWith('/highlights')&&!options?.method?{ok:true,json:()=>new Promise(resolve=>release=()=>resolve({highlights:[]}))}:null);
  await p.moveToChapter(1);
  p.selectRanges([{chapter:1,first:0,last:4}]);await p.saveTextSelection();
  release();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(p.highlights().length,1);
});
