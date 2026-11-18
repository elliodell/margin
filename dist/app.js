const $ = id => document.getElementById(id);
const audio = $('audio');
let book = null, chapter = 0, timing = null, selected = null, poll = null, generation = 0, clipEnd = null, lastWord = -1;
let playOnReady=false, clipPlayback=false, playRequest=0;
let playbackVoice='am_michael';
let playbackWanted=false, audioRecoveryTimer=null, audioRetries=0, audioNeedsReload=false, audioResume=0, audioLoad=0;
function readStored(key,fallback=null) {try{return JSON.parse(localStorage.getItem(key))??fallback;}catch{return fallback;}}
function writeStored(key,value) {try{localStorage.setItem(key,JSON.stringify(value));}catch{}}
const SPEED_MIN=.5,SPEED_MAX=3;
// The speed dial moves in tenths; anything outside the player range is ignored.
function validSpeed(value){const speed=Number(value);return Number.isFinite(speed)&&speed>=SPEED_MIN&&speed<=SPEED_MAX?Math.round(speed*10)/10:null;}
function showSpeed(){$('speed-label').textContent=`${Number($('speed').value).toFixed(1).replace(/\.0$/,'')}×`;}
$('speed').value=String(validSpeed(readStored('margin:playback-speed',1))??1);showSpeed();
let followAudio=readStored('margin:follow-audio',true)!==false, followSuspended=false, lastFollowScroll=0, lastFollowCheck=0;
let headphoneMode=readStored('margin:headphone-mode','highlight')==='standard'?'standard':'highlight';
let bookLengths=[], bookOffsets=[], bookLength=0;
let readingSections=[],viewedSection=0,readerDirty=false,readerScrollTimer=null;
const renderedSections=new Map(), sectionElements=new Map();
const emptyWords=[];
let previewHighlights=[], currentWordElements=[];
function measureBook(b) {
  const lengths=b.chapters.map(c=>Array.from(c.text).length), offsets=[];
  let total=0;for(const length of lengths){offsets.push(total);total+=length;}
  return {lengths,offsets,total};
}
function readingPercent(ch,time,map,lengths=bookLengths,offsets=bookOffsets,total=bookLength) {
  if(!total||ch<0||ch>=lengths.length)return 0;
  let position=0;
  if(map?.duration>0&&time>=map.duration)position=lengths[ch];
  else if(map?.words?.length){
    let lo=0,hi=map.words.length-1,index=-1;
    while(lo<=hi){const mid=(lo+hi)>>1;if(map.words[mid].start<=time){index=mid;lo=mid+1;}else hi=mid-1;}
    if(index>=0){const w=map.words[index],fraction=Math.max(0,Math.min(1,(time-w.start)/Math.max(.001,w.end-w.start)));position=w.charStart+fraction*(w.charEnd-w.charStart);}
  } else if(map?.duration>0)position=lengths[ch]*Math.max(0,Math.min(1,time/map.duration));
  return Math.max(0,Math.min(100,100*((offsets[ch]||0)+position)/total));
}
function positionFor(id) {return readStored(`position:${id}`,{});}
async function flushCurrentPosition() {
  if(!book)return;
  const saved=positionFor(book.id);
  if(!saved.updatedAt||!Number.isInteger(saved.chapter)||!Number.isFinite(saved.percent))return;
  try{await fetch(`/api/books/${book.id}/reading-state`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(saved),keepalive:true,signal:AbortSignal.timeout(5000)});}catch{}
}
let positionSyncPromise=null,lastPositionSync=0;
function syncPositions(force=false) {
  if(positionSyncPromise)return positionSyncPromise;
  if(!force&&Date.now()-lastPositionSync<15000)return Promise.resolve();
  lastPositionSync=Date.now();
  positionSyncPromise=performPositionSync().finally(()=>{positionSyncPromise=null;});
  return positionSyncPromise;
}
async function performPositionSync() {
  try{
    const response=await fetch('/api/reading-state',{signal:AbortSignal.timeout(5000)});
    if(!response.ok)return;
    const remote=await response.json(),ids=new Set(Object.keys(remote));
    for(let i=0;i<localStorage.length;i++){const key=localStorage.key(i);if(/^position:[a-f0-9]{32}$/.test(key))ids.add(key.slice(9));}
    for(const id of ids){
      let local=positionFor(id),saved=remote[id];
      if(saved?.updatedAt>(local.updatedAt||local.lastPlayed||0)){
        // Never move a reader while it is open. Adopt a remote position on the next open.
        if(book?.id!==id)writeStored(`position:${id}`,saved);
        continue;
      }
      const updatedAt=local.updatedAt||local.lastPlayed;
      if(!updatedAt||!Number.isInteger(local.chapter)||!Number.isFinite(local.percent)||updatedAt<=(saved?.updatedAt||0))continue;
      const body={chapter:local.chapter,time:local.time||0,voice:local.voice||'am_michael',percent:local.percent,lastPlayed:local.lastPlayed||0,updatedAt,speed:local.speed||Number($('speed').value)};
      await fetch(`/api/books/${id}/reading-state`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),keepalive:true,signal:AbortSignal.timeout(5000)});
    }
  }catch{}
}
function orderByLastPlayed(books) {return [...books].sort((a,b)=>(positionFor(b.id).lastPlayed||0)-(positionFor(a.id).lastPlayed||0));}
const fmt = s => `${Math.floor(s/60)}:${String(Math.floor(s%60)).padStart(2,'0')}`;
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path, options = {}, timeout=0) {
  const offline=window.MarginOffline;
  if(offline?.handles(path,options))return offline.mutate(path,options);
  const controller=timeout?new AbortController():null;
  const timer=controller?setTimeout(()=>controller.abort(),timeout):null;
  try{
    const res = await fetch(path, controller?{...options,signal:controller.signal}:options);
    if (!res.ok) { let message; try { message = (await res.json()).detail; } catch {} throw new Error(message || `Request failed (${res.status})`); }
    offline?.connection(path,res);
    const value=await res.json();
    return offline?await offline.decorate(path,value):value;
  }finally{if(timer!==null)clearTimeout(timer);}
}
const post = (path, body) => api(path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
function notify(message) { $('toast').textContent=message; $('toast').style.display='block'; clearTimeout(notify.timer); notify.timer=setTimeout(()=>$('toast').style.display='none',5000); }
function guard(fn) { return (...args) => Promise.resolve().then(()=>fn(...args)).catch(e=>notify(e.message)); }
function base() {return `/api/books/${book.id}/audio/${chapter}/${playbackVoice}`;}
let highlightRevision=0,highlightMutations=0;
function rememberHighlight(h) {
  highlightRevision++;
  const previous=book.highlights.find(item=>item.id===h.id);
  const {mergedIds=[],...highlight}=h;
  const merged=mergedIds.length>0||(previous&&(previous.charStart!==h.charStart||previous.charEnd!==h.charEnd));
  book.highlights=book.highlights.filter(item=>item.id!==h.id&&!mergedIds.includes(item.id));
  book.highlights.push(highlight);selected=h.id;
  return merged?'merged':previous?'existing':'new';
}
function controls(enabled) {
  for (const id of ['snip','back','forward','seek','previous-section','next-section']) $(id).disabled=!enabled;
  $('play').disabled=!enabled&&!playOnReady;
  updatePlayButton();
}
function updatePlayButton() {
  const playing=playOnReady||(!audio.paused&&!audio.ended);
  $('play').textContent=playing?'Ⅱ':'▶';
  $('play').setAttribute('aria-label',playing?'Pause':'Play');
  $('play').title=playOnReady&&!timing?'Waiting for audio · Pause to cancel':'Play or pause';
  $('playback-status').textContent=playOnReady?(!timing?'Waiting for section audio. Playback will continue automatically.':audioRetries?'Reconnecting audio. Playback will continue automatically.':'Loading audio…'):audioNeedsReload?'Audio interrupted. Tap Play to retry.':'';
  updateMediaState();
}
function pausePlayback() {
  ++playRequest;playbackWanted=false;playOnReady=false;clearAudioRecovery();audio.pause();controls(!!timing);
}
function clearAudioRecovery(){clearTimeout(audioRecoveryTimer);audioRecoveryTimer=null;}
function loadChapterAudio(url,epoch,resume=0){
  const load=++audioLoad;++playRequest;clearAudioRecovery();
  audioResume=resume;audioNeedsReload=false;
  const current=()=>epoch===generation&&load===audioLoad&&!!timing;
  audio.onloadedmetadata=()=>{
    if(!current())return;
    audio.currentTime=Math.max(0,Math.min(audioResume,timing.duration));
  };
  audio.onwaiting=audio.onstalled=()=>{
    if(!current()||!playbackWanted)return;
    playOnReady=true;updatePlayButton();scheduleAudioRecovery();
  };
  audio.onerror=()=>{
    // An error queued for the previous source must not stop the new section.
    if(!current()||!audio.error)return;
    audioNeedsReload=true;
    if(playbackWanted){playOnReady=true;clearAudioRecovery();scheduleAudioRecovery(1000);}
    updatePlayButton();
  };
  audio.src=url;audio.playbackRate=Number($('speed').value);
}
function scheduleAudioRecovery(delay=15000){
  if(audioRecoveryTimer!==null||!playbackWanted||!timing)return;
  const epoch=generation,load=audioLoad,position=audio.currentTime;
  audioRecoveryTimer=setTimeout(()=>{
    audioRecoveryTimer=null;
    if(epoch!==generation||load!==audioLoad||!playbackWanted||!timing||audio.ended)return;
    // Background tabs may deliver timeupdate less often. Actual progress wins.
    if(!audio.paused&&audio.currentTime>position+.1){audioRetries=0;scheduleAudioRecovery();return;}
    if(audioRetries>=3){
      audioNeedsReload=true;pausePlayback();notify('Audio could not reconnect. Tap Play to retry.');return;
    }
    const resume=audio.readyState>0?audio.currentTime:audioResume;
    audioRetries++;playOnReady=true;
    loadChapterAudio(base()+'/file',epoch,resume);
    void startPlayback(epoch,true);
  },delay);
}
async function startPlayback(epoch=generation,recovering=false) {
  if(epoch!==generation||!timing)return;
  if(!recovering)audioRetries=0;
  playbackWanted=true;playOnReady=true;
  if(audioNeedsReload||audio.error)loadChapterAudio(base()+'/file',epoch,audio.readyState>0?audio.currentTime:audioResume);
  const request=++playRequest,load=audioLoad;controls(true);scheduleAudioRecovery();
  try {await audio.play();}
  catch(error) {
    if(epoch!==generation||request!==playRequest||load!==audioLoad||!playbackWanted)return;
    if(error.name==='NotAllowedError'){
      pausePlayback();notify('Audio is ready. Tap Play to continue listening.');
    }else{
      audioNeedsReload=true;playOnReady=true;clearAudioRecovery();scheduleAudioRecovery(1000);updatePlayButton();
    }
  }
}
let navigation=0, preparationPoll=null;
history.scrollRestoration='manual';
let lastPositionWrite=0;
function savePosition(played=false,throttled=false) {
  if(throttled&&Date.now()-lastPositionWrite<2000)return;
  lastPositionWrite=Date.now();
  if(!book||!timing)return;
  const previous=positionFor(book.id),time=audio.readyState>0?audio.currentTime:audioResume;
  const speed=Number($('speed').value);
  if(!played&&previous.chapter===chapter&&Math.abs((previous.time||0)-time)<.1&&previous.speed===speed)return;
  writeStored(`position:${book.id}`,{chapter,time,voice:playbackVoice,speed,updatedAt:Date.now(),
    percent:readingPercent(chapter,time,timing),lastPlayed:played?Date.now():previous.lastPlayed||0});
  void syncPositions();
}
function showPage(reading) {
  document.body.dataset.page=reading?'book':'library';
  $('library-page').hidden=reading;
  $('reader-page').hidden=$('highlights-page').hidden=!reading;
  $('player').hidden=!book;
  document.body.dataset.hasPlayer=String(!!book);
  $('return-to-book').hidden=reading;
  $('follow-audio').hidden=!reading;
  $('back-library').hidden=!reading;
  $(reading?'reader-voice':'library-voice').append($('voice-settings'));
  $('voice').disabled=reading;
  if(!reading){$('preparation').hidden=true;$('voice').value=newImportVoice;}
  else if(book){$('voice').value=playbackVoice;}
}
async function navigateToBook(id,knownBook=null,autoplay=false) {
  const fromLibrary=document.body.dataset.page==='library';
  if(fromLibrary)history.replaceState({...history.state,libraryScroll:window.scrollY},'',location.href);
  const route=`#/book/${id}`;
  if(location.hash!==route)history.pushState({fromLibrary},'',route);
  await renderRoute(knownBook,autoplay);
}
function playBookFromLibrary(id) {
  if(book?.id===id)return navigateToBook(id);
  const opening=navigateToBook(id,null,true);
  // Start the same media element during the tap, before fetching the book.
  // Safari grants playback permission per element; this brief silent lead-in
  // keeps that user-initiated playback available when the section is ready.
  audio.onloadedmetadata=null;
  audio.src='/start-listening.wav';
  audio.play().catch(()=>{});
  return opening;
}
async function backToLibrary() {
  if(document.body.dataset.page==='book'&&history.state?.fromLibrary){history.back();return;}
  history.replaceState({},'','#/library');
  await renderRoute();
}
async function renderRoute(knownBook=null,autoplay=false) {
  const request=++navigation,previousBook=book?.id;
  clearTimeout(preparationPoll);preparationPoll=null;
  savePosition();clearTextSelection();
  window.getSelection()?.removeAllRanges();
  if(editor.open)editor.close();
  if(contentsDialog.open)contentsDialog.close();
  if(highlightsDialog.open)closeHighlights();
  const id=location.hash.match(/^#\/book\/([a-f0-9]{32})$/)?.[1];
  if(!id){
    showPage(false);document.title='Library — Margin';
    await library();
    if(request!==navigation)return;
    window.scrollTo(0,history.state?.libraryScroll||0);
    (document.querySelector(`.book-row[data-id="${previousBook}"] .book`)||$('library-title')).focus({preventScroll:true});
    return;
  }
  if(book?.id===id){
    showPage(true);document.title=`${book.title} — Margin`;
    $('title').focus({preventScroll:true});
    const word=sectionElement(chapter)?.querySelector(`[data-word="${lastWord}"]`);
    if(word)word.scrollIntoView({block:'center'});else scrollToSection(chapter);
    return;
  }
  pausePlayback();clipPlayback=false;clipEnd=null;timing=null;book=null;
  configureMediaSession();
  ++generation;clearTimeout(poll);controls(false);
  showPage(true);$('player').hidden=true;
  $('title').textContent='Opening book…';$('author').textContent='';
  $('text').innerHTML='';delete $('text').dataset.book;renderedSections.clear();$('highlights').innerHTML='';$('highlight-count').textContent='0';$('exports').hidden=true;
  $('reading').hidden=true;window.scrollTo(0,0);
  let b;
  try{b=knownBook||await api(`/api/books/${id}`);}
  catch(error){
    if(request!==navigation)return;
    history.replaceState({},'','#/library');await renderRoute();notify(error.message);return;
  }
  if(request!==navigation)return;
  await displayBook(b,request,autoplay);
}
async function openBook(b) {await navigateToBook(b.id,b);}
$('back-library').onclick=guard(backToLibrary);
$('preparation-library').onclick=guard(backToLibrary);
$('return-to-book').onclick=guard(()=>book&&navigateToBook(book.id));
$('home').onclick=e=>{e.preventDefault();guard(backToLibrary)();};
window.addEventListener('popstate',()=>guard(renderRoute)());
window.addEventListener('pagehide',()=>{savePosition();void flushCurrentPosition();});
document.addEventListener('visibilitychange',()=>{if(document.hidden)savePosition();else if(document.body.dataset.page==='library')void library().catch(()=>{});});
let libraryTimer=null, libraryRequest=0;
function publicationLabel(p,audio) {
  if(!p)return progressLabel(audio);
  if(p.state==='ready')return 'Narrated EPUB ready · 100%';
  if(p.state==='packaging')return `Assembling narrated EPUB · ${p.percent}%`;
  if(p.state==='queued')return 'Audio complete · Waiting to assemble EPUB';
  if(p.state==='retrying')return 'EPUB assembly interrupted · Retrying automatically';
  return progressLabel(audio)+' · Preparing book';
}
function progressLabel(p) {
  const voice=p.voice.replace('am_','');
  const state=p.state==='ready'?'Audio ready':p.state==='working'?'Generating audio':p.state==='queued'?'Audio queued':p.state==='retrying'?'Retrying automatically':p.state==='error'?'Generation failed':p.percent?'Partly generated':'No audio yet';
  const retry=p.retrying&&p.state!=='retrying'?' · Auto-retry pending':'';
  return `${state} · ${p.percent}% · ${voice[0].toUpperCase()+voice.slice(1)}${retry}`;
}
async function library() {
  clearTimeout(libraryTimer);
  const request=++libraryRequest;
  try {
    const query=book?`?active_book=${book.id}&voice=${playbackVoice}`:'';
    const books=await api('/api/books'+query);
    void syncPositions();
    if(book&&!document.hidden)void refreshHighlights();
    // Upgrade positions saved before the library displayed reading progress.
    await Promise.all(books.map(async b=>{
      const saved=positionFor(b.id);
      if(!Number.isInteger(saved.chapter)||Number.isFinite(saved.percent))return;
      try{
        const detail=await api(`/api/books/${b.id}`),m=measureBook(detail);
        const map=saved.time?await api(`/api/books/${b.id}/audio/${saved.chapter}/${saved.voice||'am_michael'}/timing`).catch(()=>null):null;
        // Do not overwrite a newer playback update while these reads were running.
        if(Number.isFinite(positionFor(b.id).percent))return;
        writeStored(`position:${b.id}`,{...saved,percent:readingPercent(saved.chapter,saved.time||0,map,m.lengths,m.offsets,m.total)});
      }catch{}
    }));
    if(request!==libraryRequest)return;
    const sorted=orderByLastPlayed(books),active=sorted.filter(b=>!b.archived),archived=sorted.filter(b=>b.archived);
    $('intro').hidden=books.length>0;
    $('book-count').textContent=active.length;
    $('archive-count').textContent=archived.length;
    $('archive-section').hidden=!archived.length;
    renderBookGroup($('books'),active);
    renderBookGroup($('archived-books'),archived);
  } finally {
    if(request===libraryRequest)libraryTimer=setTimeout(()=>library().catch(()=>{}),document.hidden?60000:document.body.dataset.page==='library'?5000:30000);
  }
}
function renderBookGroup(container, books) {
  const ids=books.map(b=>b.id).join(',');
  // Keep open menus and keyboard focus intact during progress refreshes.
  if(container.dataset.ids!==ids){
    container.innerHTML=books.map(b=>`<div class="book-row" data-id="${b.id}"><button class="book"><strong>${esc(b.title)}</strong><span class="reading-progress"><progress max="100" value="0" aria-label="Reading progress for ${esc(b.title)}"></progress><span class="reading-progress-label"></span></span><span class="audio-progress"><span class="audio-progress-label"></span></span><span class="offline-status"></span><small>${esc(b.author)}</small></button><details class="book-menu"><summary aria-label="Options for ${esc(b.title)}" title="Book options"><span aria-hidden="true">☰</span></summary><div class="book-menu-items"><a class="download-epub" download>Download narrated EPUB</a><button class="download-book">Download for offline listening</button><button class="remove-download" hidden>Remove downloaded copy</button><button class="archive-book" aria-label="${b.archived?'Move to library':'Archive book'}">${b.archived?'Move to library':'Archive book'}</button><button class="delete-book" aria-label="Delete book">Delete book…</button></div></details></div>`).join('');
    container.dataset.ids=ids;
    for(const el of container.children){
      const target=books.find(b=>b.id===el.dataset.id),menu=el.querySelector('.book-menu');
      el.querySelector('.download-book').onclick=guard(async()=>{menu.open=false;await window.MarginOffline.download(target.id,positionFor(target.id).voice||target.audioProgress.voice);});
      el.querySelector('.remove-download').onclick=guard(async()=>{menu.open=false;await window.MarginOffline.remove(target.id);notify('Downloaded copy removed from this device. Your Mac library is unchanged.');});
      el.querySelector('.book').onclick=()=>playBookFromLibrary(el.dataset.id).catch(e=>notify(e.message));
      menu.ontoggle=()=>{if(menu.open)document.querySelectorAll('.book-menu[open]').forEach(other=>{if(other!==menu)other.open=false;});};
      el.querySelector('.archive-book').onclick=guard(async()=>{
        menu.open=false;
        await archiveBook(target);
      });
      el.querySelector('.delete-book').onclick=guard(async()=>{
        menu.open=false;
        el.querySelector('summary').focus();
        await deleteBook(target);
      });
    }
  }
  books.forEach((b,i)=>{
    const el=container.children[i],p=b.audioProgress;
    el.querySelector('.book').classList.toggle('active',b.id===book?.id);
    el.dataset.publicationReady=String(!b.publication||b.publication.state==='ready');
    const epubLink=el.querySelector('.download-epub');
    epubLink.href=`/api/books/${b.id}/narrated.epub`;epubLink.hidden=b.publication?.state!=='ready';
    const saved=positionFor(b.id),percent=Math.max(0,Math.min(100,Number(saved.percent)||0));
    const readingLabel=percent>=100?'Finished':percent>0?`${percent<1?'<1':Math.floor(percent)}% read`:'Not started';
    el.querySelector('progress').value=percent;
    el.querySelector('progress').setAttribute('aria-valuetext',readingLabel);
    el.querySelector('.reading-progress-label').textContent=readingLabel;
    el.querySelector('.audio-progress').dataset.state=p.state;
    el.querySelector('.audio-progress-label').textContent=publicationLabel(b.publication,p);
    updateDownloadCard(el,b.id);
    el.querySelector('.audio-progress').title=`${p.complete} of ${p.total} chapters ready${p.retrying?`; ${p.retrying} will retry automatically`:''}. Percentage is estimated from text length, including the chapter being generated.`;
  });
}
function updateDownloadCard(el,id){
  const offline=window.MarginOffline,info=offline?.state(id);
  const button=el.querySelector('.download-book'),label=el.querySelector('.offline-status');
  button.textContent=info?.action||'Download for offline listening';
  button.disabled=!offline?.supported||el.dataset.publicationReady==='false'||(info?.record?.state==='complete'&&info.record.publicationVersion===1);
  label.textContent=info?.label||'';label.hidden=!info?.label;
  el.querySelector('.remove-download').hidden=!info?.record;
}
function updateOfflineUI(){
  const offline=window.MarginOffline;if(!offline)return;
  document.querySelectorAll('.book-row').forEach(el=>updateDownloadCard(el,el.dataset.id));
  const downloading=[...offline.records.keys()].some(id=>offline.state(id).running);
  $('offline-help').hidden=!downloading&&navigator.onLine!==false&&offline.connected;
  $('offline-help').textContent=downloading?'Keep Margin open while downloading. On iPhone, add Margin to your Home Screen, then download in that app.':
    'You’re offline. Downloaded books play on this device. New highlights sync when you reconnect to your Mac.';
}
window.addEventListener('margin-offline-change',event=>{
  updateOfflineUI();
  if(event.detail?.type==='synced'&&book&&!editor.open&&!window.getSelection()?.toString().trim()){
    void refreshHighlights();
  }
});
window.addEventListener('online',updateOfflineUI);window.addEventListener('offline',updateOfflineUI);
updateOfflineUI();
async function archiveBook(target) {
  const archived=!target.archived;
  await api(`/api/books/${target.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({archived})});
  if(book?.id===target.id)book.archived=archived;
  await library();
  document.querySelector(`.book-row[data-id="${target.id}"] summary`)?.focus();
  notify(archived?'Book moved to Archived':'Book moved to Library');
}
document.addEventListener('click',e=>{
  document.querySelectorAll('.book-menu[open]').forEach(menu=>{if(!menu.contains(e.target))menu.open=false;});
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape')document.querySelectorAll('.book-menu[open]').forEach(menu=>{menu.open=false;menu.querySelector('summary').focus();});
});
async function deleteBook(target) {
  if(!window.confirm(`Delete “${target.title}”?\n\nThis removes the book, generated audio, highlights, and notes from Margin and stops its remaining audio generation. Your original file is not affected. This cannot be undone.`))return;
  await api(`/api/books/${target.id}`,{method:'DELETE'});
  await window.MarginOffline?.remove(target.id);
  try{localStorage.removeItem(`position:${target.id}`);}catch{}
  if(book?.id===target.id){
    ++generation;clearTimeout(poll);pausePlayback();clipPlayback=false;audio.removeAttribute('src');audio.load();
    book=null;timing=null;selected=null;clipEnd=null;lastWord=-1;controls(false);configureMediaSession();
    $('reading').hidden=true;$('text').innerHTML='';showPage(false);
    history.replaceState({},'','#/library');
    $('chapter-label').textContent='YOUR LISTENING SPACE';$('ready-label').textContent='Books → audio → ideas';
    $('now-title').textContent='Your next good listen';$('now-chapter').textContent='Import an EPUB or PDF to begin';
    $('elapsed').textContent='0:00';$('duration').textContent='0:00';$('seek').value=0;
    $('highlight-count').textContent='0';$('highlights').innerHTML='<div class="empty"><h3>Keep a thought</h3><p>Open a book to see its highlights.</p></div>';$('exports').hidden=true;
  }
  await library();notify('Book deleted');
}
async function displayBook(b,request,autoplay=false) {
  if(b.publication&&b.publication.state!=='ready'){
    $('reader-page').setAttribute('aria-labelledby','preparation-title');
    book=null;$('reading').hidden=true;$('preparation').hidden=false;
    $('player').hidden=$('highlights-page').hidden=true;
    $('preparation-title').textContent=b.title;
    $('preparation-status').textContent=publicationLabel(b.publication,b.audioProgress);
    document.title=`Preparing ${b.title} — Margin`;
    preparationPoll=setTimeout(async()=>{
      try{const refreshed=await api(`/api/books/${b.id}`);if(request===navigation)await displayBook(refreshed,request,false);}
      catch{if(request===navigation)preparationPoll=setTimeout(()=>displayBook(b,request,false),5000);}
    },3000);
    await library();return;
  }
  $('reader-page').setAttribute('aria-labelledby','title');
  $('preparation').hidden=true;$('highlights-page').hidden=false;
  await syncPositions(true);
  if(request!==navigation)return;
  book=b; chapter=0; selected=null;previewHighlights=[];
  ({lengths:bookLengths,offsets:bookOffsets,total:bookLength}=measureBook(b));
  followSuspended=false;updateFollowButton();
  if(b.voice) $('voice').value=b.voice;
  $('reading').hidden=false;$('player').hidden=false;$('title').textContent=b.title; $('author').textContent=b.author;
  document.title=`${b.title} — Margin`;
  $('source-note').hidden=b.sourceFormat!=='pdf';
  $('source-note').textContent=b.sourceFormat==='pdf'?[`PDF · ${b.pageCount} pages · Extracted text`,...(b.importWarnings||[])].join(' — '):'';
  buildContents();
  let saved=null; try {saved=JSON.parse(localStorage.getItem(`position:${b.id}`)||'null');} catch {}
  if(saved?.updatedAt>readStored('margin:playback-speed-updated',0)&&validSpeed(saved.speed)!==null){$('speed').value=String(validSpeed(saved.speed));showSpeed();writeStored('margin:playback-speed',Number($('speed').value));writeStored('margin:playback-speed-updated',saved.updatedAt);}
  if(saved && Number.isInteger(saved.chapter)&&saved.chapter>=0&&saved.chapter<b.chapters.length) {chapter=saved.chapter; if(['am_michael','am_fenrir','am_puck'].includes(saved.voice)) $('voice').value=saved.voice;}
  if(b.offlineVoice)$('voice').value=b.offlineVoice;
  if(b.publication?.voice)$('voice').value=b.publication.voice;
  playbackVoice=$('voice').value;document.body.dataset.hasPlayer='true';
  $('title').focus({preventScroll:true});
  await changeChapter(saved?.time||0,autoplay);
  if(request!==navigation)return;
  if(saved?.chapter||saved?.time){
    const index=timing?.words.findIndex(w=>w.end>saved.time)??-1;
    const word=sectionElement(chapter)?.querySelector(`[data-word="${index}"]`);
    if(word)word.scrollIntoView({block:'center'});else scrollToSection(chapter);
  }
  updateSectionNavigation(chapter);renderHighlights();await library();
}
async function moveToChapter(index,keepPlaying=!audio.paused||playOnReady,scroll=true,resume=0) {
  if(!book||index<0||index>=book.chapters.length)return;
  chapter=index;selected=null;
  if(scroll){window.getSelection()?.removeAllRanges();clearTextSelection();followSuspended=false;updateFollowButton();}
  // Remember the new section even while its audio is still being created.
  writeStored(`position:${book.id}`,{...positionFor(book.id),chapter,time:0,voice:playbackVoice,percent:readingPercent(chapter,0,null)});
  const loading=changeChapter(resume,keepPlaying);
  if(scroll)scrollToSection(index);
  await loading;
}
async function changeChapter(resume=0,keepPlaying=false) {
  if(document.body.dataset.page==='book')playbackVoice=$('voice').value;
  if(!window.getSelection()?.toString().trim())clearTextSelection();lastSelectionHighlight=null;
  const epoch=++generation; clearTimeout(poll);pausePlayback();
  // Keep the same media element and replace its source only once the next
  // section is ready. Loading an empty source here can abort the handoff.
  ++audioLoad;audio.onloadedmetadata=audio.onerror=audio.onwaiting=audio.onstalled=null;
  audioRetries=0;audioNeedsReload=false;audioResume=typeof resume==='number'?resume:0;
  timing=null;clipEnd=null;clipPlayback=false;lastWord=-1;playbackWanted=playOnReady=keepPlaying;controls(false);
  configureMediaSession();
  $('now-title').textContent=book.title; $('now-chapter').textContent=book.chapters[chapter].title;
  updateSectionNavigation(chapter);
  $('ready-label').textContent='Select text to highlight · Click a word to listen'; $('elapsed').textContent='0:00';$('duration').textContent='0:00';$('seek').value=0;
  renderText(); $('generate').hidden=!!book.publication; $('generate').disabled=false;$('generate').textContent='Create chapter audio';$('job').textContent='Generate this chapter once. Its audio stays in your library.';
  await refreshStatus(epoch,resume);
}
async function refreshStatus(epoch,resume=0) {
  try{await checkStatus(epoch,resume);}
  catch(error){
    if(epoch!==generation)return;
    $('job').textContent='Connection interrupted. Reconnecting…';
    scheduleStatusCheck(epoch,resume,5000);
  }
}
const timingCache=new Map();let timingPrefetch=null;
function getTiming(url) {
  if(timingCache.has(url)){const value=timingCache.get(url);timingCache.delete(url);timingCache.set(url,value);return value;}
  const request=api(url,{},20000).catch(error=>{timingCache.delete(url);throw error;});
  timingCache.set(url,request);
  while(timingCache.size>3)timingCache.delete(timingCache.keys().next().value);
  return request;
}
function prefetchNextTiming(){
  clearTimeout(timingPrefetch);
  if(book?.publication?.state!=='ready'||chapter+1>=book.chapters.length)return;
  const epoch=generation,url=`/api/books/${book.id}/audio/${chapter+1}/${playbackVoice}/timing`;
  timingPrefetch=setTimeout(()=>{if(epoch===generation&&!audio.paused)void getTiming(url).catch(()=>{});},1500);
}
async function checkStatus(epoch=generation,resume=0) {
  if(epoch!==generation||!book)return;
  const url=base(); const s=book.publication?.state==='ready'?{state:'ready'}:await api(url+'/status',{},15000); if(epoch!==generation)return;
  if(s.state==='ready') {
    const t=book.publication?.state==='ready'?await getTiming(url+'/timing'):await api(url+'/timing',{},20000);if(epoch!==generation)return;
    timing=t;
    const position=typeof resume==='object'?window.MarginReader.timeForCharacter(t,resume.character):resume;
    loadChapterAudio(url+'/file',epoch,position);
    $('duration').textContent=fmt(t.duration);$('seek').max=t.duration;controls(true);renderText();
    $('generate').textContent='Audio ready';$('generate').disabled=true;$('job').textContent='Highlights include 15 seconds before and after, extended to whole paragraphs.';
    if(playOnReady)void startPlayback(epoch);
    // A small annotations response replaces the former whole-book reload.
    void refreshHighlights(epoch);
  } else if(['queued','working','retrying'].includes(s.state)) {
    $('generate').disabled=true;$('generate').textContent=s.state==='retrying'?'Retrying automatically…':'Creating audio…';
    const seconds=Math.max(0,Math.ceil(s.retryAt-Date.now()/1000));
    $('job').textContent=s.state==='retrying'?`Audio was interrupted. ${seconds?`Retrying automatically in ${seconds<60?seconds+' seconds':Math.ceil(seconds/60)+' minutes'}.`:'Waiting to retry automatically…'}`:`${s.message} ${s.progress? s.progress+'%':''}`;
    scheduleStatusCheck(epoch,resume);
  } else if(playOnReady) {
    // Alternate voices or sections with no existing job need to be queued first.
    $('generate').disabled=true;$('generate').textContent='Creating audio…';
    await post(`/api/books/${book.id}/generate`,{chapter,voice:playbackVoice});
    if(epoch!==generation)return;
    scheduleStatusCheck(epoch,resume);
  } else if(s.state==='error') {$('job').textContent=s.message;$('generate').disabled=false;$('generate').textContent='Retry audio';}
}
async function refreshHighlights(epoch=generation) {
  if(!book||captureSaving||selectionSaving||editSaving||highlightMutations)return;
  const id=book.id,revision=highlightRevision;
  try{
    let value=await api(`/api/books/${id}/highlights`,{},10000);
    if(epoch!==generation||book?.id!==id||revision!==highlightRevision||captureSaving||selectionSaving||editSaving||highlightMutations)return;
    if(window.MarginOffline?.decorateHighlights)value=await window.MarginOffline.decorateHighlights(book,value);
    if(epoch!==generation||revision!==highlightRevision)return;
    if(JSON.stringify(book.highlights)===JSON.stringify(value.highlights))return;
    book.highlights=value.highlights;renderHighlights();renderText();
  }catch{}
}
function scheduleStatusCheck(epoch,resume,delay=1800) {
  clearTimeout(poll);
  poll=setTimeout(()=>refreshStatus(epoch,resume),delay);
}
function sectionElement(index) {return sectionElements.get(index)||$('text').querySelector(`[data-chapter="${index}"]`);}
function sectionGroup(index) {return readingSections.findIndex(s=>index>=s.start&&index<=s.end);}
function updateSectionNavigation(index=chapter) {
  const group=sectionGroup(index);if(group<0)return;
  viewedSection=group;
  $('chapter-label').textContent=`SECTION ${group+1} OF ${readingSections.length}`;
  for(const button of $('contents-list').querySelectorAll('[data-jump]')){
    if(Number(button.dataset.jump)===readingSections[group].start)button.setAttribute('aria-current','location');
    else button.removeAttribute('aria-current');
  }
}
function updateReadingLocation() {
  if(!book||document.body.dataset.page!=='book'||contentsDialog.open)return;
  const elements=$('text').querySelectorAll('.book-section');if(!elements.length)return;
  const top=document.querySelector('header').getBoundingClientRect().bottom+100;
  let index=readingSections[0]?.start;
  for(const el of elements){
    if(el.getBoundingClientRect().top>top)break;
    index=Number(el.dataset.section);
  }
  if(index!==undefined)updateSectionNavigation(index);
}
function scrollToSection(index) {
  const group=readingSections[sectionGroup(index)];
  const target=index===group?.start?$(`section-title-${index}`):sectionElement(index);
  target?.scrollIntoView({block:'start'});target?.focus({preventScroll:true});
}
function buildContents() {
  readingSections=window.MarginReader.sections(book);
  $('contents-list').innerHTML=readingSections.map((s,i)=>`<button type="button" data-jump="${s.start}"><span class="contents-number">${i+1}</span><span>${esc(s.title)}${s.pageStart?`<small>PDF ${s.pageStart===s.pageEnd?'page '+s.pageStart:'pages '+s.pageStart+'–'+s.pageEnd}</small>`:''}</span></button>`).join('');
  updateSectionNavigation();
}
const contentsDialog=$('contents-dialog');
const highlightsDialog=$('highlights-dialog');
function closeHighlights(){
  highlightsDialog.close();$('reader-page').parentElement.append($('highlights-page'));
}
$('show-highlights').onclick=()=>{$('highlights-dialog-content').append($('highlights-page'));highlightsDialog.showModal();};
$('highlights-close').onclick=closeHighlights;
highlightsDialog.addEventListener('close',()=>{$('reader-page').parentElement.append($('highlights-page'));});
$('contents').onclick=()=>{updateReadingLocation();contentsDialog.showModal();$('contents-list').querySelector('[aria-current]')?.focus();};
$('contents-close').onclick=()=>contentsDialog.close();
$('contents-list').onclick=guard(async e=>{
  const button=e.target.closest('[data-jump]');if(!button)return;
  contentsDialog.close();await moveToChapter(Number(button.dataset.jump));
});
function renderText() {
  if(!book)return;
  const article=$('text'),selection=window.getSelection();
  // Preserve a native selection until the reader explicitly saves it.
  if(article.dataset.book===book.id&&(selectionDragging||selection?.toString().trim()&&article.contains(selection.anchorNode))){readerDirty=true;return;}
  readerDirty=false;
  const view=previewHighlights.length?{...book,highlights:[...book.highlights,...previewHighlights]}:book;
  const markup=index=>{
    const words=index===chapter?timing?.words||emptyWords:emptyWords;
    const previous=renderedSections.get(index);
    const signature=JSON.stringify(view.highlights.filter(h=>h.chapter===index).map(h=>[h.id,h.charStart,h.charEnd,h.id===selected]));
    if(previous?.sectionWords===words&&previous.sectionSignature===signature)return {previous,paragraphs:previous};
    const paragraphs=window.MarginReader.sectionParagraphs(view,index,words,selected,previous);
    paragraphs.sectionWords=words;paragraphs.sectionSignature=signature;
    renderedSections.set(index,paragraphs);
    return {previous,paragraphs};
  };
  if(article.dataset.book!==book.id){
    renderedSections.clear();sectionElements.clear();
    article.innerHTML=readingSections.map(group=>{
      let html=`<section class="book-section" data-section="${group.start}" aria-labelledby="section-title-${group.start}"><div class="section-heading"><h2 id="section-title-${group.start}" tabindex="-1">${esc(group.title)}</h2><button type="button" data-listen="${group.start}">▶ Listen from here</button></div>`;
      for(let i=group.start;i<=group.end;i++)html+=`<div class="section-text" data-chapter="${i}" tabindex="-1">${markup(i).paragraphs.map(p=>p.html).join('')}</div>`;
      return html+'</section>';
    }).join('');
    article.dataset.book=book.id;
    for(const el of article.querySelectorAll('.section-text'))sectionElements.set(Number(el.dataset.chapter),el);
  }else{
    for(let i=0;i<book.chapters.length;i++){
      const {previous,paragraphs}=markup(i);if(previous===paragraphs)continue;
      const el=sectionElement(i);if(!el)continue;
      // Only replace changed paragraphs. Unrelated text, selections, and layout
      // stay intact even in a book containing hundreds of thousands of words.
      if(!previous||previous.length!==paragraphs.length)el.innerHTML=paragraphs.map(p=>p.html).join('');
      else for(let j=0;j<paragraphs.length;j++)if(previous[j]!==paragraphs[j]&&previous[j].html!==paragraphs[j].html)el.children[j].outerHTML=paragraphs[j].html;
    }
  }
  currentWordElements.forEach(el=>el.classList.remove('current'));currentWordElements=[];lastWord=-1;
}
function listenFromText(index,resume=0){
  const wasPlaying=!audio.paused;
  followSuspended=false;updateFollowButton();
  const loading=moveToChapter(index,true,false,resume);
  if(!wasPlaying){
    // Preserve the tap's playback permission while a different section loads.
    audio.onloadedmetadata=null;audio.src='/start-listening.wav';audio.play().catch(()=>{});
  }
  return loading;
}
$('text').onclick=guard(async e=>{
  const listen=e.target.closest('[data-listen]');
  if(listen){await listenFromText(Number(listen.dataset.listen));return;}
});
$('text').ondblclick=guard(async e=>{
  if(selectionDragging||selectionMoved||e.target.closest('[data-listen]'))return;
  const container=e.target.closest('.section-text'),mapped=e.target.closest('[data-char-start]');
  if(!container||!mapped)return;
  const index=Number(container.dataset.chapter),word=e.target.closest('[data-word]');
  let offset=Number(mapped.dataset.charStart);
  const caret=document.caretPositionFromPoint?.(e.clientX,e.clientY);
  const range=caret?null:document.caretRangeFromPoint?.(e.clientX,e.clientY);
  const point=caret?selectionOffset(caret.offsetNode,caret.offset):range?selectionOffset(range.startContainer,range.startOffset):null;
  if(point?.chapter===index)offset=point.offset;
  e.preventDefault();window.getSelection()?.removeAllRanges();clearTextSelection();
  followSuspended=false;updateFollowButton();
  clipEnd=null;clipPlayback=false;
  if(index===chapter&&timing){
    audioResume=word?timing.words[Number(word.dataset.word)].start:window.MarginReader.timeForCharacter(timing,offset);
    if(audio.readyState>0)audio.currentTime=audioResume;
    await startPlayback();savePosition();updateMediaState();
  }else await listenFromText(index,{character:offset});
});
let textSelection=null,selectionSaving=false,selectionDragging=false,selectionMoved=false,selectionOrigin=null,selectionTimer=null,lastSelectionHighlight=null,captureSaving=false;
const selectionMenu=$('selection-menu');
function clearTextSelection(){
  textSelection=null;selectionMenu.hidden=true;clearTimeout(selectionTimer);
}
function selectionOffset(node,offset){
  const article=$('text');
  if(node===article){
    const section=article.childNodes[offset];
    return section?{chapter:Number(section.dataset.section),offset:0}:{chapter:book.chapters.length-1,offset:Array.from(book.chapters.at(-1).text).length};
  }
  const element=node.nodeType===Node.TEXT_NODE?node.parentElement:node;
  if(!element||!article.contains(element))return null;
  const container=element.closest('.section-text');
  if(!container){
    const section=element.closest('.book-section');
    return section?{chapter:Number(section.dataset.section),offset:0}:null;
  }
  const index=Number(container.dataset.chapter);
  if(node===container){
    const child=container.childNodes[offset];
    return {chapter:index,offset:child?Number(child.dataset.charStart):Array.from(book.chapters[index].text).length};
  }
  const mapped=element.closest('[data-char-start]');
  if(!mapped)return null;
  const prefix=document.createRange();prefix.selectNodeContents(mapped);prefix.setEnd(node,offset);
  return {chapter:index,offset:Number(mapped.dataset.charStart)+Array.from(prefix.toString()).length};
}
function positionSelectionMenu(range){
  const rects=[...range.getClientRects()].filter(r=>r.width&&r.height&&r.bottom>0&&r.top<innerHeight);
  if(!rects.length){selectionMenu.hidden=true;return;}
  const rect=rects[0];selectionMenu.hidden=false;
  const width=selectionMenu.offsetWidth,height=selectionMenu.offsetHeight;
  selectionMenu.style.left=`${Math.max(10,Math.min(innerWidth-width-10,rect.left+rect.width/2-width/2))}px`;
  selectionMenu.style.top=`${Math.max(10,Math.min(innerHeight-height-10,rect.top>=height+12?rect.top-height-10:rect.bottom+10))}px`;
}
function inspectTextSelection(force=false){
  if(selectionSaving||(!force&&selectionDragging)||!book||editor.open)return;
  const selection=window.getSelection(),article=$('text');
  if(!selection||selection.isCollapsed||selection.rangeCount!==1){
    if(textSelection?.retry&&textSelection.bookId===book.id)return;
    if(!selectionMenu.contains(document.activeElement)){clearTextSelection();if(readerDirty)renderText();}return;
  }
  const range=selection.getRangeAt(0);
  if(!article.contains(range.startContainer)||!article.contains(range.endContainer)){clearTextSelection();return;}
  const first=selectionOffset(range.startContainer,range.startOffset),last=selectionOffset(range.endContainer,range.endOffset);
  const ranges=window.MarginReader.selectionRanges(book,first,last);
  if(!ranges.length){clearTextSelection();return;}
  textSelection={bookId:book.id,ranges,voice:playbackVoice,epoch:generation};
  positionSelectionMenu(range);
}
document.addEventListener('selectionchange',()=>{
  clearTimeout(selectionTimer);selectionTimer=setTimeout(inspectTextSelection,80);
});
$('text').addEventListener('pointerdown',e=>{selectionDragging=true;selectionMoved=false;selectionOrigin={x:e.clientX,y:e.clientY};});
document.addEventListener('pointermove',e=>{if(selectionDragging&&selectionOrigin&&Math.hypot(e.clientX-selectionOrigin.x,e.clientY-selectionOrigin.y)>4)selectionMoved=true;});
window.addEventListener('pointerup',()=>{selectionDragging=false;setTimeout(()=>inspectTextSelection(),0);},true);
window.addEventListener('pointercancel',()=>{selectionDragging=false;},true);
window.addEventListener('blur',()=>{selectionDragging=false;});
selectionMenu.addEventListener('pointerdown',e=>e.preventDefault());
document.addEventListener('pointerdown',e=>{lastSelectionHighlight=null;if(!$('text').contains(e.target)&&!selectionMenu.contains(e.target))clearTextSelection();});
window.addEventListener('resize',()=>inspectTextSelection());
window.addEventListener('scroll',()=>{if(textSelection)inspectTextSelection();clearTimeout(readerScrollTimer);readerScrollTimer=setTimeout(updateReadingLocation,120);},{passive:true});
$('selection-dismiss').onclick=()=>{window.getSelection()?.removeAllRanges();clearTextSelection();};
async function saveTextSelection(){
  if(!textSelection||selectionSaving)return;
  const draft={...textSelection};selectionSaving=true;$('selection-highlight').disabled=true;
  const saved=[];let result='new';
  const previews=draft.ranges.map((range,i)=>({id:'preview-'+i,chapter:range.chapter,charStart:range.first,charEnd:range.last}));
  previewHighlights=previews;selected=previews.at(-1)?.id;
  window.getSelection()?.removeAllRanges();clearTextSelection();renderText();notify('Saving highlight…');
  try{
    // Keep each range in its original audio file, including when a selection
    // crosses a boundary. Existing endpoints also preserve offline support.
    for(const range of draft.ranges){
      const h=await post(`/api/books/${draft.bookId}/highlights/selection`,{chapter:range.chapter,voice:draft.voice,char_start:range.first,char_end:range.last});
      saved.push(h);if(book?.id===draft.bookId)result=rememberHighlight(h);
    }
    if(book?.id===draft.bookId){previewHighlights=[];window.getSelection()?.removeAllRanges();clearTextSelection();renderHighlights();renderText();}
    lastSelectionHighlight={bookId:draft.bookId,epoch:generation,id:saved.at(-1)?.id};
    notify(saved.some(h=>h.pending)?'Saved on this device. Highlights sync when you reconnect.':saved.length>1?'Passage highlighted':result==='merged'?'Overlapping highlights combined':result==='existing'?'This passage is already highlighted':'Passage highlighted');
  }catch(e){
    if(book?.id===draft.bookId){textSelection={...draft,retry:true};selectionMenu.hidden=false;if(saved.length)renderHighlights();}
    notify(saved.length?'Part of this selection was saved. Try Highlight again to save the rest.':e.message);
  }finally{if(book?.id===draft.bookId){previewHighlights=[];renderText();}selectionSaving=false;$('selection-highlight').disabled=false;}
}
$('selection-highlight').onclick=saveTextSelection;
const highlightCards=new Map();let highlightCardBook=null;
function renderHighlights(){
  const hs=book.highlights,container=$('highlights');$('highlight-count').textContent=hs.length;$('exports').hidden=!hs.length;
  if(highlightCardBook!==book.id){highlightCards.clear();container.innerHTML='';highlightCardBook=book.id;}
  if(!hs.length){highlightCards.clear();container.innerHTML='<div class="empty"><span>⌑</span><h3>Keep a thought</h3><p>Tap Highlight while listening, or press H.</p></div>';return;}
  if(!highlightCards.size)container.innerHTML='';
  const ids=new Set(hs.map(h=>h.id));
  for(const [id,card] of highlightCards)if(!ids.has(id)){card.node.remove();highlightCards.delete(id);}
  [...hs].reverse().forEach((h,index)=>{
    const signature=JSON.stringify(h);let card=highlightCards.get(h.id);
    if(!card||card.signature!==signature){
      const template=document.createElement('template');template.innerHTML=`<section class="clip ${selected===h.id?'selected':''}" data-id="${h.id}"><small>${esc(book.chapters[h.chapter].title)}${h.pending?' · Saved on this device':''}<br>${h.start==null?'Text highlight · audio not ready':`${fmt(h.start)} — ${fmt(h.end)} · ${(h.end-h.start).toFixed(0)} seconds`}</small><p>${esc(h.text)}</p><textarea aria-label="Note for highlight" placeholder="Add a thought…">${esc(h.note)}</textarea><div><button data-action="edit" ${h.start==null?'disabled title="Audio must finish before adjusting timed edges"':''}>Edit</button><button data-action="show">In text</button><button data-action="listen" ${h.start==null?'disabled':''}>▶ Clip</button>${h.start==null||h.pending?'':`<a href="/api/books/${book.id}/highlights/${h.id}/clip" download>↓ Audio</a>`}<button data-action="delete" aria-label="Delete highlight">×</button></div></section>`;
      const node=template.content.firstElementChild;
      if(card)card.node.replaceWith(node);
      card={node,signature};highlightCards.set(h.id,card);
      node.querySelector('textarea').onchange=guard(async event=>{
        const id=book.id,value=event.target.value;++highlightRevision;highlightMutations++;
        try{const result=await api(`/api/books/${id}/highlights/${h.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({note:value})});
        if(book?.id===id){const current=book.highlights.find(item=>item.id===h.id);if(current)current.note=result.note;++highlightRevision;}
        notify('Note saved');}finally{highlightMutations--;}
      });
    }
    card.node.classList.toggle('selected',selected===h.id);
    const at=container.children[index];if(at!==card.node)container.insertBefore(card.node,at||null);
  });
}
$('highlights').onclick=guard(async e=>{
  const action=e.target.dataset.action;if(!action)return;
  const id=e.target.closest('.clip').dataset.id;const h=book.highlights.find(h=>h.id===id);
  if(action==='edit'){await openHighlightEditor(h);return;}
  if(action==='delete'){const bookId=book.id;++highlightRevision;highlightMutations++;try{await api(`/api/books/${bookId}/highlights/${id}`,{method:'DELETE'});if(book?.id===bookId){book.highlights=book.highlights.filter(h=>h.id!==id);++highlightRevision;renderHighlights();renderText();}}finally{highlightMutations--;}return;}
  selected=id;if(action==='show'){suspendFollowing();if(highlightsDialog.open)closeHighlights();}
  if(chapter!==h.chapter||playbackVoice!==h.voice){chapter=h.chapter;$('voice').value=h.voice;await changeChapter();}
  renderHighlights();renderText();
  $('text').querySelector('.start')?.scrollIntoView({behavior:'smooth',block:'center'});
  if(action==='listen'&&timing){audio.currentTime=h.start;clipEnd=h.end;clipPlayback=true;await startPlayback();}
});
let editing=null, editSaving=false;
const editor=$('highlight-editor'), editAudio=$('edit-audio');
const precise=s=>`${Math.floor(s/60)}:${(s%60).toFixed(1).padStart(4,'0')}`;
async function openHighlightEditor(h) {
  const bookId=book.id;
  const t=await api(`/api/books/${bookId}/audio/${h.chapter}/${h.voice}/timing`);
  if(book?.id!==bookId)return;
  const first=t.words.findIndex(w=>w.charEnd>h.charStart);
  let last=t.words.length-1;
  while(last>=0&&t.words[last].charStart>=h.charEnd)last--;
  if(first<0||last<first)throw new Error('This highlight has no matching spoken words.');
  pausePlayback();
  editing={bookId,id:h.id,t,text:book.chapters[h.chapter].text,first,last,originalFirst:first,originalLast:last};
  $('edit-chapter').textContent=book.chapters[h.chapter].title;
  $('edit-start').max=t.words.length-1;$('edit-end').max=t.words.length-1;
  $('edit-error').textContent='';
  editAudio.src=`/api/books/${bookId}/audio/${h.chapter}/${h.voice}/file`;
  editAudio.playbackRate=Number($('speed').value);
  updateEditor();editor.showModal();
}
function updateEditor() {
  if(!editing)return;
  editAudio.pause();$('edit-preview').textContent='▶ Preview clip';
  const {first,last,t,text}=editing,a=t.words[first],b=t.words[last];
  $('edit-start').value=first;$('edit-end').value=last;
  $('edit-start-label').textContent=`${precise(a.start)} · ${a.text||Array.from(text).slice(a.charStart,a.charEnd).join('')}`;
  $('edit-end-label').textContent=`${precise(b.end)} · ${b.text||Array.from(text).slice(b.charStart,b.charEnd).join('')}`;
  $('edit-start').setAttribute('aria-valuetext',$('edit-start-label').textContent);
  $('edit-end').setAttribute('aria-valuetext',$('edit-end-label').textContent);
  $('edit-passage').textContent=Array.from(text).slice(a.charStart,b.charEnd).join('');
  $('edit-duration').textContent=`${precise(a.start)}–${precise(Math.min(t.duration,b.end))} · ${(Math.min(t.duration,b.end)-a.start).toFixed(1)} seconds`;
  $('start-back').disabled=first===0;$('start-forward').disabled=first===last;
  $('end-back').disabled=last===first;$('end-forward').disabled=last===t.words.length-1;
  $('move-earlier').disabled=first===0;$('move-later').disabled=last===t.words.length-1;
  $('edit-save').disabled=first===editing.originalFirst&&last===editing.originalLast;
}
function adjustBoundary(which, value) {
  if(!editing||editSaving)return;
  if(which==='first')editing.first=Math.max(0,Math.min(value,editing.last));
  else editing.last=Math.max(editing.first,Math.min(value,editing.t.words.length-1));
  updateEditor();
}
$('edit-start').oninput=e=>adjustBoundary('first',Number(e.target.value));
$('edit-end').oninput=e=>adjustBoundary('last',Number(e.target.value));
$('start-back').onclick=()=>adjustBoundary('first',editing.first-1);
$('start-forward').onclick=()=>adjustBoundary('first',editing.first+1);
$('end-back').onclick=()=>adjustBoundary('last',editing.last-1);
$('end-forward').onclick=()=>adjustBoundary('last',editing.last+1);
function moveHighlight(delta){
  if(!editing||editSaving)return;
  const shift=Math.max(-editing.first,Math.min(delta,editing.t.words.length-1-editing.last));
  editing.first+=shift;editing.last+=shift;updateEditor();
}
$('move-earlier').onclick=()=>moveHighlight(-1);$('move-later').onclick=()=>moveHighlight(1);
$('edit-preview').onclick=async()=>{
  try{
    if(!editing)return;
    if(!editAudio.paused){editAudio.pause();return;}
    editAudio.currentTime=editing.t.words[editing.first].start;
    await editAudio.play();
  }catch(e){$('edit-error').textContent='Could not play this clip. Try again.';}
};
editAudio.onplay=()=>{$('edit-preview').textContent='Ⅱ Pause preview';};
editAudio.onpause=()=>{$('edit-preview').textContent='▶ Preview clip';};
editAudio.ontimeupdate=()=>{if(editing&&editAudio.currentTime>=editing.t.words[editing.last].end)editAudio.pause();};
$('edit-cancel').onclick=$('edit-close').onclick=()=>{if(!editSaving)editor.close();};
editor.addEventListener('cancel',e=>{if(editSaving)e.preventDefault();});
editor.addEventListener('close',()=>{editAudio.pause();editAudio.removeAttribute('src');editAudio.load();editing=null;});
$('edit-form').onsubmit=async e=>{
  e.preventDefault();if(!editing||editSaving)return;
  const draft={...editing};editSaving=true;editAudio.pause();
  $('edit-controls').disabled=true;$('edit-save').disabled=true;$('edit-cancel').disabled=true;$('edit-close').disabled=true;$('edit-preview').disabled=true;
  $('edit-error').textContent='';
  try{
    const h=await api(`/api/books/${draft.bookId}/highlights/${draft.id}`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({start_word:draft.first,end_word:draft.last})});
    if(book?.id===draft.bookId){rememberHighlight(h);renderHighlights();renderText();}
    editor.close();notify(h.mergedIds?.length?'Overlapping highlights combined':'Highlight updated');
  }catch(error){$('edit-error').textContent=error.message;}
  finally{
    editSaving=false;$('edit-controls').disabled=false;$('edit-save').disabled=false;$('edit-cancel').disabled=false;$('edit-close').disabled=false;$('edit-preview').disabled=false;
  }
};

// Book imports: the picker and file drops share validation and upload behavior.
let importingBook=false, fileDragDepth=0;
let newImportVoice=readStored('margin:import-voice','am_puck');
if(!['am_puck','am_michael','am_fenrir'].includes(newImportVoice))newImportVoice='am_puck';
$('voice').value=newImportVoice;
async function importBookFiles(files){
  if(importingBook)throw new Error('A book is still importing. Please wait a moment.');
  if(files.length!==1)throw new Error('Please import one EPUB or PDF at a time.');
  const file=files[0];
  if(!/\.(epub|pdf)$/i.test(file.name)&&!['application/epub+zip','application/pdf'].includes(file.type))throw new Error('Please choose an EPUB or PDF file.');
  if(!file.size)throw new Error('This file is empty. Wait for the download to finish, then try again.');
  const pdf=/\.pdf$/i.test(file.name)||file.type==='application/pdf';
  if(file.size>(pdf?50_000_000:500_000_000))throw new Error(`Please choose ${pdf?'a PDF of 50 MB':'an EPUB of 500 MB'} or smaller.`);
  importingBook=true;$('file').disabled=true;document.body.dataset.importing='true';
  const voice=newImportVoice;
  notify(`Importing ${file.name}…`);
  try{
    const form=new FormData();form.append('file',file);form.append('voice',voice);
    const imported=await api('/api/books',{method:'POST',body:form});
    await openBook(imported);
    notify(imported.importedParts?.length>1?`Imported as ${imported.importedParts.length} parts. Audio is generating automatically for each part.`:'Book imported. Audio is generating automatically, chapter by chapter.');
  }finally{importingBook=false;$('file').disabled=false;document.body.dataset.importing='false';}
}
$('file').onchange=()=>{
  const files=Array.from($('file').files||[]);$('file').value='';
  if(files.length)return importBookFiles(files).catch(e=>notify(e.message));
};
function isFileDrag(transfer){
  if(!transfer)return false;
  const types=Array.from(transfer.types||[]);
  return types.includes('Files')||types.includes('application/x-moz-file')||Array.from(transfer.items||[]).some(item=>item.kind==='file');
}
function hideFileDrop(){fileDragDepth=0;$('file-drop').hidden=true;}
function showFileDrop(){
  $('file-drop-title').textContent=importingBook?'A book is importing…':'Drop your EPUB or PDF here';
  $('file-drop-help').textContent=importingBook?'Wait for this import to finish, then drop your next book.':'Add it to your library and generate audio automatically.';
  $('file-drop').hidden=false;
}
window.addEventListener('dragenter',event=>{
  if(!isFileDrag(event.dataTransfer))return;
  event.preventDefault();fileDragDepth++;showFileDrop();
},true);
window.addEventListener('dragover',event=>{
  if(!isFileDrag(event.dataTransfer))return;
  event.preventDefault();event.dataTransfer.dropEffect=importingBook?'none':'copy';showFileDrop();
},true);
window.addEventListener('dragleave',()=>{
  if(!fileDragDepth)return;
  if(--fileDragDepth===0)hideFileDrop();
},true);
window.addEventListener('drop',event=>{
  const transfer=event.dataTransfer;
  // Read file objects synchronously: browsers protect the drag data once this
  // event returns. Firefox downloads also include URLs; prefer the real file.
  let files=Array.from(transfer?.files||[]);
  if(!files.length)files=Array.from(transfer?.items||[]).filter(item=>item.kind==='file').map(item=>item.getAsFile()).filter(Boolean);
  const link=transfer?.getData('text/uri-list')||transfer?.getData('text/plain')||'';
  const localBookLink=/(?:^|\n)file:\/\/[^\r\n]*\.(?:epub|pdf)(?:[?#\r\n]|$)/i.test(link);
  const fileDrop=files.length||isFileDrag(transfer)||localBookLink;
  hideFileDrop();
  if(!fileDrop)return;
  event.preventDefault();event.stopPropagation();
  if(!files.length){notify('The browser shared a link instead of the file. Drag the downloaded EPUB or PDF from Finder or Files, or use Import book.');return;}
  return importBookFiles(files).catch(e=>notify(e.message));
},true);
window.addEventListener('dragend',hideFileDrop,true);
window.addEventListener('blur',hideFileDrop);
window.addEventListener('pagehide',hideFileDrop);
window.addEventListener('keydown',event=>{if(event.key==='Escape')hideFileDrop();},true);
// End book imports.
$('demo').onclick=guard(async()=>openBook(await post('/api/demo',{})));
$('previous-section').onclick=()=>skipAudio(-15);
$('next-section').onclick=()=>skipAudio(15);
$('voice').onchange=guard(async()=>{
  if(document.body.dataset.page==='library'){
    newImportVoice=$('voice').value;writeStored('margin:import-voice',newImportVoice);
  }else if(book&&!book.publication){await changeChapter();await library();}
});
$('generate').onclick=guard(async()=>{const epoch=generation;$('generate').disabled=true;try{await post(`/api/books/${book.id}/generate`,{chapter,voice:playbackVoice});if(epoch===generation)await checkStatus(epoch);}catch(e){$('generate').disabled=false;throw e;}});
$('play').onclick=guard(async()=>{if(playOnReady||!audio.paused)pausePlayback();else{clipEnd=null;clipPlayback=false;followSuspended=false;updateFollowButton();await startPlayback();}});
function skipAudio(seconds){
  if(!timing)return;
  clipEnd=null;clipPlayback=false;
  const position=audio.readyState>0?audio.currentTime:audioResume;
  audioResume=Math.max(0,Math.min(timing.duration,position+seconds));
  if(audio.readyState>0)audio.currentTime=audioResume;
  $('elapsed').textContent=fmt(audioResume);$('seek').value=audioResume;
  savePosition();updateMediaState();
}
$('back').onclick=()=>skipAudio(-15);
$('forward').onclick=()=>skipAudio(15);
$('seek').oninput=()=>{clipEnd=null;clipPlayback=false;audio.currentTime=Number($('seek').value);};
function applySpeed(){
  const speed=validSpeed($('speed').value);if(speed===null)return;
  $('speed').value=String(speed);showSpeed();
  audio.playbackRate=editAudio.playbackRate=speed;writeStored('margin:playback-speed',speed);writeStored('margin:playback-speed-updated',Date.now());updateMediaState();
  savePosition();
}
function stepSpeed(delta){
  const current=validSpeed($('speed').value)??1;
  $('speed').value=String(Math.min(SPEED_MAX,Math.max(SPEED_MIN,Math.round((current+delta)*10)/10)));applySpeed();
}
$('speed').oninput=$('speed').onchange=applySpeed;
$('speed-down').onclick=()=>stepSpeed(-.1);
$('speed-up').onclick=()=>stepSpeed(.1);
async function captureAudioHighlight(){
  if(captureSaving||selectionSaving||!book||!timing)return;
  const id=book.id, at=audio.currentTime, ch=chapter,voice=playbackVoice,epoch=generation;
  captureSaving=true;$('snip').disabled=true;
  const range=window.MarginReader.captureRange(timing,at,book.chapters[ch].text);
  if(range){previewHighlights=[{...range,id:'preview-audio',chapter:ch}];selected='preview-audio';renderText();notify('Saving highlight…');}
  try{
    const h=await post(`/api/books/${id}/highlights`,{chapter:ch,voice,at});if(book?.id!==id)return;
    previewHighlights=[];const result=rememberHighlight(h);renderHighlights();
    if(epoch===generation)renderText();
    notify(h.pending?'Saved on this device. Highlights sync when you reconnect.':result==='merged'?'Overlapping highlights combined':result==='existing'?'This passage is already highlighted':`Saved ${fmt(h.start)}–${fmt(h.end)} · whole paragraphs`);
  }finally{if(book?.id===id){previewHighlights=[];renderText();}captureSaving=false;$('snip').disabled=!timing;}
}
$('snip').onclick=guard(captureAudioHighlight);
audio.onplay=()=>{
  if(!book||!timing||audio.paused)return;
  lastSelectionHighlight=null;playbackWanted=true;savePosition(true);updateFollowButton();configureMediaSession();updatePlayButton();
  scheduleAudioRecovery();
};
audio.onplaying=()=>{
  if(!book||!timing||audio.paused||!playbackWanted)return;
  playOnReady=false;audioNeedsReload=false;updatePlayButton();prefetchNextTiming();
};
audio.addEventListener('seeking',()=>{
  lastSelectionHighlight=null;
  if(timing){audioResume=audio.currentTime;clearAudioRecovery();scheduleAudioRecovery();}
});
audio.onpause=()=>{
  // Respect pauses from the OS (calls, another app taking audio, etc.).
  if(audio.paused&&!audio.ended&&!audio.error&&!playOnReady){playbackWanted=false;clearAudioRecovery();}
  updatePlayButton();
  if(audio.paused&&!audio.ended&&!playOnReady){savePosition();void flushCurrentPosition();}
};
audio.ontimeupdate=()=>{
  if(!timing)return;
  const t=audio.currentTime;$('elapsed').textContent=fmt(t);$('seek').value=t;
  if(playbackWanted&&!audio.paused&&t>audioResume+.1){
    audioResume=t;audioRetries=0;playOnReady=false;clearAudioRecovery();scheduleAudioRecovery();updatePlayButton();
  }
  if(clipEnd!==null&&t>=clipEnd){pausePlayback();audio.currentTime=clipEnd;clipEnd=null;}
  let lo=0,hi=timing.words.length-1,index=-1;
  while(lo<=hi){const mid=(lo+hi)>>1;if(timing.words[mid].start<=t){index=mid;lo=mid+1;}else hi=mid-1;}
  if(index!==lastWord){currentWordElements.forEach(el=>el.classList.remove('current'));currentWordElements=[...(sectionElement(chapter)?.querySelectorAll(`[data-word="${index}"]`)||[])];currentWordElements.forEach(el=>el.classList.add('current'));lastWord=index;}
  followCurrentWord(index);
  savePosition(!audio.paused,!audio.paused);updateMediaState();
};
audio.onended=guard(async()=>{
  if(!book||!timing||!audio.ended)return;
  if(clipPlayback){pausePlayback();clipEnd=null;return;}
  if(chapter+1<book.chapters.length)await moveToChapter(chapter+1,true,false);
  else{pausePlayback();notify('You’ve reached the end of this book.');}
});
$('csv-spreadsheet').onclick=()=>{if(window.MarginOffline)return window.MarginOffline.exportBook(book,'csv-spreadsheet');window.location.href=`/api/books/${book.id}/export/csv-spreadsheet`;};
$('csv').onclick=()=>{if(window.MarginOffline)return window.MarginOffline.exportBook(book,'csv');window.location.href=`/api/books/${book.id}/export/csv`;};
$('html').onclick=()=>{if(window.MarginOffline)return window.MarginOffline.exportBook(book,'md');window.location.href=`/api/books/${book.id}/export/md`;};
document.addEventListener('keydown',e=>{
  if(editor.open||contentsDialog.open||highlightsDialog.open||e.target.closest('input,textarea,select,[contenteditable="true"]')||e.metaKey||e.ctrlKey||e.altKey||e.isComposing)return;
  if(e.key==='Escape'){window.getSelection()?.removeAllRanges();clearTextSelection();lastSelectionHighlight=null;return;}
  if(e.key.toLowerCase()==='h'){
    e.preventDefault();
    if(e.repeat||selectionSaving||captureSaving)return;
    // Resolve the live selection even if a pointer-up was lost outside the window.
    // Never silently substitute the audio position for selected text.
    const hasSelection=!!window.getSelection()?.toString().trim();
    inspectTextSelection(true);
    if(textSelection){saveTextSelection();return;}
    if(hasSelection){notify('Select a passage inside the book to highlight it.');return;}
    if(lastSelectionHighlight?.bookId===book?.id&&lastSelectionHighlight?.epoch===generation){notify('This passage is already highlighted');return;}
    if(!$('snip').disabled)$('snip').click();
    return;
  }
  if(e.code==='Space'&&!e.repeat&&!e.target.closest('button,summary')&&!$('play').disabled){e.preventDefault();$('play').click();}
});
function updateFollowButton(){
  $('follow-audio').textContent=!followAudio?'Follow audio':followSuspended?'Resume following':'Following audio';
  $('follow-audio').setAttribute('aria-pressed',String(followAudio&&!followSuspended));
}
function suspendFollowing(){
  if(document.body.dataset.page!=='book'||!followAudio||audio.paused)return;
  followSuspended=true;updateFollowButton();
}
function followCurrentWord(index=lastWord,force=false){
  if(document.body.dataset.page!=='book'||!followAudio||followSuspended||audio.paused||document.hidden||editor.open||$('listening-options').open||contentsDialog.open||highlightsDialog.open||selectionDragging||window.getSelection()?.toString().trim())return;
  if(!force&&Date.now()-Math.max(lastFollowScroll,lastFollowCheck)<700)return;
  lastFollowCheck=Date.now();
  const word=index===lastWord&&currentWordElements.length?currentWordElements[0]:sectionElement(chapter)?.querySelector(`[data-word="${index}"]`);if(!word)return;
  const rect=word.getBoundingClientRect(),header=document.querySelector('header').getBoundingClientRect();
  const top=header.bottom+24,bottom=Math.min(window.visualViewport?.height||innerHeight,$('player').getBoundingClientRect().top)-48;
  if(bottom<=top)return;
  if(rect.top<top||rect.bottom>bottom){
    lastFollowScroll=Date.now();
    window.scrollBy({top:rect.top-(top+(bottom-top)*.35),behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
  }
}
$('follow-audio').onclick=()=>{
  if(followSuspended||!followAudio){followAudio=true;followSuspended=false;lastFollowScroll=0;followCurrentWord(lastWord,true);}
  else followAudio=false;
  writeStored('margin:follow-audio',followAudio);updateFollowButton();
};
window.addEventListener('wheel',suspendFollowing,{passive:true});
window.addEventListener('touchmove',suspendFollowing,{passive:true});
document.addEventListener('keydown',e=>{
  if(['ArrowUp','ArrowDown','PageUp','PageDown','Home','End'].includes(e.key)&&!e.target.closest('input,textarea,select,button,[contenteditable="true"]'))suspendFollowing();
});
function mediaSession(){return typeof navigator==='undefined'?null:navigator.mediaSession;}
function updateRemainingTime(){
  const label=$('remaining-time');
  if(!book||!timing){label.textContent=book?'Loading remaining time…':'';return;}
  const rate=Number($('speed').value)||1;
  const time=audio.readyState>0?audio.currentTime:audioResume;
  const remaining=duration=>Math.ceil(Math.max(0,duration-Math.max(0,time))/rate);
  const clock=seconds=>seconds>=3600?`${Math.floor(seconds/3600)}:${String(Math.floor(seconds/60)%60).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`:fmt(seconds);
  const parts=[`${clock(remaining(timing.duration))} left in section`];
  const later=book.chapters.slice(chapter+1).map(c=>c.duration);
  if(later.every(d=>Number.isFinite(d)&&d>=0))parts.push(`${clock(remaining(timing.duration+later.reduce((a,b)=>a+b,0)))} left in book`);
  label.textContent=parts.join(' · ');
}
function updateMediaState(){
  updateRemainingTime();
  const session=mediaSession();if(!session)return;
  try{
    session.playbackState=!book?'none':playOnReady||(!audio.paused&&!audio.ended)?'playing':'paused';
    if(timing?.duration>0)session.setPositionState?.({duration:timing.duration,playbackRate:Number($('speed').value),position:Math.max(0,Math.min(timing.duration,audio.currentTime))});
    else session.setPositionState?.();
  }catch{}
}
function configureMediaSession(){
  const session=mediaSession();
  $('headphone-mode').disabled=!session;
  $('headphone-mode').value=headphoneMode;
  $('headphone-help').textContent=!session?'This browser cannot customize headphone controls. Use the player’s Highlight button.':headphoneMode==='highlight'?
    'While listening, Play/Pause saves a highlight; when paused, Play resumes. Lock-screen Pause also highlights; use Margin’s Pause button to pause. Next and Previous skip forward or back 15 seconds.':
    'Play/Pause controls playback. Next and Previous skip forward or back 15 seconds.';
  if(!session)return;
  const custom=headphoneMode==='highlight';
  const handle=fn=>guard(async details=>{if(!book)return;if(editor.open){editAudio.pause();return;}await fn(details);});
  const actions={
    play:handle(async()=>{if(timing&&audio.paused){clipEnd=null;clipPlayback=false;await startPlayback();}}),
    pause:handle(async()=>{if(custom&&timing&&!audio.paused)await captureAudioHighlight();else pausePlayback();}),
    nexttrack:handle(()=>skipAudio(15)),
    previoustrack:handle(()=>skipAudio(-15)),
    stop:handle(()=>pausePlayback()),
    seekto:handle(details=>{if(timing&&Number.isFinite(details.seekTime)){clipEnd=null;clipPlayback=false;audio.currentTime=Math.max(0,Math.min(timing.duration,details.seekTime));}}),
    seekbackward:handle(()=>skipAudio(-15)),seekforward:handle(()=>skipAudio(15)),
  };
  let remapSupported=true;
  for(const [action,handler] of Object.entries(actions)){
    try{session.setActionHandler(action,book?handler:null);}catch{if(['play','pause','nexttrack'].includes(action))remapSupported=false;}
  }
  if(custom&&!remapSupported){
    headphoneMode='standard';configureMediaSession();
    $('headphone-help').textContent='This browser cannot customize all the required controls. Standard controls are active.';
    return;
  }
  try{session.metadata=book&&typeof MediaMetadata!=='undefined'?new MediaMetadata({title:book.chapters[chapter].title,artist:book.author,album:book.title}):null;}catch{}
  updateMediaState();
}
$('headphone-mode').onchange=()=>{headphoneMode=$('headphone-mode').value;configureMediaSession();writeStored('margin:headphone-mode',headphoneMode);};
updateFollowButton();configureMediaSession();
if(!location.hash)history.replaceState({},'','#/library');
await renderRoute().catch(e=>notify(e.message));

if(document.modelContext?.registerTool){
  const lifetime=new AbortController();
  Promise.resolve(document.modelContext.registerTool({
    name:'get_reading_state',title:'Get reading state',
    description:'Read the currently selected book, chapter, audio position and saved highlight count.',
    inputSchema:{type:'object',properties:{},additionalProperties:false},
    annotations:{readOnlyHint:true,untrustedContentHint:true},
    execute(input){if(input&&Object.keys(input).length)throw new Error('No arguments expected');return {title:book?.title??null,chapter:book?book.chapters[chapter].title:null,position:audio.currentTime,ready:!!timing,highlights:book?.highlights.length??0};}
  },{signal:lifetime.signal})).catch(()=>{});
  window.addEventListener('pagehide',()=>lifetime.abort(),{once:true});
}

