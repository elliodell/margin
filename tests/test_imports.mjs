import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
const source=readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').split('// Book imports:')[1].split('// End book imports.')[0];
const code=source.slice(source.indexOf('\n'));
const epub=(name='Book.epub',size=100)=>({name,size,type:''});
function setup(upload=async()=>({id:'book'}),importVoice='am_fenrir'){
  const events={},nodes={},messages=[],requests=[],opened=[];
  const $=id=>nodes[id]??=({hidden:true,value:id==='voice'?'am_fenrir':'',disabled:false});
  const context={$,readStored:(key,fallback)=>importVoice??fallback,document:{body:{dataset:{}}},window:{addEventListener(type,fn){events[type]=fn;}},
    notify:m=>messages.push(m),async api(url,options){requests.push({url,...options});return upload();},async openBook(b){opened.push(b);},
    FormData:class{values=new Map();append(k,v){this.values.set(k,v);}get(k){return this.values.get(k);}}};
  vm.runInNewContext(code,context);
  function event(files=[],types=['Files']){return {prevented:false,stopped:false,preventDefault(){this.prevented=true;},stopPropagation(){this.stopped=true;},dataTransfer:{files,types,items:[],getData:()=>''}};}
  return {$,events,event,messages,requests,opened};
}
test('A Finder file drop uploads the file and selected voice, then opens the book',async()=>{
  const s=setup(),file=epub(),e=s.event([file]);await s.events.drop(e);
  assert.equal(e.prevented,true);assert.equal(e.stopped,true);assert.equal(s.requests.length,1);
  assert.equal(s.requests[0].body.get('file'),file);assert.equal(s.requests[0].body.get('voice'),'am_fenrir');assert.equal(s.opened[0].id,'book');
  assert.match(s.messages.at(-1),/Audio is generating automatically/);assert.equal(s.$('file-drop').hidden,true);
});
test('New imports default to Puck even if a completed book uses Michael',async()=>{
  const s=setup(undefined,null);
  assert.equal(s.$('voice').value,'am_puck');
  s.$('voice').value='am_michael';
  await s.events.drop(s.event([epub()]));
  assert.equal(s.requests[0].body.get('voice'),'am_puck');
});
test('Automatic splitting opens Part 1 and explains that every part was imported',async()=>{
  const first={id:'first',importedParts:[{id:'first',title:'Part 1'},{id:'second',title:'Part 2'}]};
  const s=setup(async()=>first);await s.events.drop(s.event([epub()]));
  assert.equal(s.opened[0],first);
  assert.match(s.messages.at(-1),/Imported as 2 parts/);
  assert.match(s.messages.at(-1),/each part/);
});
test('Firefox download files take precedence over their accompanying URL',async()=>{
  const s=setup(),file=epub('download.EPUB'),e=s.event([file],['application/x-moz-file','text/uri-list']);e.dataTransfer.getData=()=> 'file:///Downloads/download.EPUB';
  await s.events.drop(e);assert.equal(s.requests.length,1);assert.equal(s.requests[0].body.get('file'),file);
});
test('File items are read synchronously when the FileList is empty',async()=>{
  const s=setup(),file=epub(),e=s.event([]);let readable=true;
  e.dataTransfer.items=[{kind:'file',getAsFile:()=>readable?file:null}];
  const work=s.events.drop(e);readable=false;await work;assert.equal(s.requests[0].body.get('file'),file);
});
test('Nested drag enters keep the overlay until the drag leaves or is cancelled',()=>{
  const s=setup(),e=s.event();s.events.dragenter(e);s.events.dragenter(e);s.events.dragleave({});assert.equal(s.$('file-drop').hidden,false);
  s.events.dragleave({});assert.equal(s.$('file-drop').hidden,true);s.events.dragenter(e);s.events.keydown({key:'Escape'});assert.equal(s.$('file-drop').hidden,true);
});
test('Text selections are not captured as uploads or blocked from normal drop behavior',()=>{
  const s=setup(),e=s.event([],['text/plain']);e.dataTransfer.getData=()=> 'Selected book text';s.events.dragenter(e);s.events.dragover(e);s.events.drop(e);
  assert.equal(e.prevented,false);assert.equal(s.$('file-drop').hidden,true);assert.equal(s.requests.length,0);
});
test('Invalid types, empty files, oversize files, and multiple files fail before upload',async()=>{
  for(const [files,message] of [[[epub('notes.txt')],/EPUB or PDF file/],[[epub('book.epub',0)],/empty/],[[epub('large.epub',500_000_001)],/500 MB/],[[epub('large.pdf',50_000_001)],/PDF of 50 MB/],[[epub(),epub('Other.epub')],/one EPUB or PDF/]]){
    const s=setup(),e=s.event(files);await s.events.drop(e);assert.equal(s.requests.length,0);assert.match(s.messages.at(-1),message);assert.equal(e.prevented,true);
  }
});
test('Large EPUBs through 500 MB import from both the picker and drops',async()=>{
  for(const size of [50_000_001,250_000_000,500_000_000]){
    const s=setup(),file=epub('Large.EPUB',size);
    s.$('file').files=[file];await s.$('file').onchange();
    await s.events.drop(s.event([file]));
    assert.equal(s.requests.length,2);assert.equal(s.opened.length,2);
    assert.ok(s.requests.every(r=>r.body.get('file')===file));
  }
});
test('Concurrent drops are rejected, and a failed upload can be retried',async()=>{
  let reject;const s=setup(()=>new Promise((resolve,r)=>reject=r));const first=s.events.drop(s.event([epub()]));
  assert.equal(s.$('file').disabled,true);await s.events.drop(s.event([epub()]));assert.equal(s.requests.length,1);assert.match(s.messages.at(-1),/still importing/);
  reject(new Error('Invalid EPUB'));await first;assert.equal(s.$('file').disabled,false);assert.match(s.messages.at(-1),/Invalid EPUB/);
  const second=s.events.drop(s.event([epub()]));assert.equal(s.requests.length,2);reject(new Error('Try again'));await second;
});
test('The picker shares import validation and resets so the same file can be selected again',async()=>{
  const s=setup();s.$('file').files=[epub()];s.$('file').value='book.epub';await s.$('file').onchange();assert.equal(s.$('file').value,'');assert.equal(s.requests.length,1);
});
test('A local EPUB link without file data gives a useful fallback instead of navigating away',()=>{
  const s=setup(),e=s.event([],['text/uri-list']);e.dataTransfer.getData=()=> 'file:///Downloads/book.epub';s.events.drop(e);
  assert.equal(e.prevented,true);assert.equal(s.requests.length,0);assert.match(s.messages.at(-1),/link instead of the file/);
});
test('PDFs import through both the file picker and Firefox-style drops',async()=>{
  for(const file of [epub('Reading.PDF'),{name:'reading',size:100,type:'application/pdf'}]){
    const s=setup();s.$('file').files=[file];await s.$('file').onchange();
    assert.equal(s.requests[0].body.get('file'),file);assert.equal(s.opened.length,1);
    const e=s.event([file],['application/x-moz-file','text/uri-list']);e.dataTransfer.getData=()=> 'file:///Downloads/Reading.PDF';
    await s.events.drop(e);assert.equal(s.requests.length,2);assert.equal(e.prevented,true);
  }
});
test('A PDF download link without file bytes is blocked with the picker fallback',()=>{
  const s=setup(),e=s.event([],['text/uri-list']);e.dataTransfer.getData=()=> 'file:///Downloads/reading.pdf';s.events.drop(e);
  assert.equal(e.prevented,true);assert.equal(s.requests.length,0);assert.match(s.messages.at(-1),/Import book/);
});
