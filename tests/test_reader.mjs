import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
const context={window:{}};
vm.runInNewContext(readFileSync(new URL('../dist/reader.js',import.meta.url),'utf8'),context);
const R=context.window.MarginReader;
const pdf={sourceFormat:'pdf',highlights:[],chapters:[
  {title:'Introduction · Pages 2–6',text:'First paragraph.\n\nSecond paragraph.',pageStart:2,pageEnd:6,pages:[{number:2,charStart:0,charEnd:16},{number:3,charStart:18,charEnd:35}]},
  {title:'Introduction · Pages 7–10',text:'More introduction.',pageStart:7,pageEnd:10},
  {title:'A new chapter · Page 11',text:'The next chapter.',pageStart:11,pageEnd:11},
]};
test('Repeated PDF page groups form one contents entry per chapter; EPUB chapters stay separate',()=>{
  const groups=R.sections(pdf);assert.equal(groups.length,2);
  assert.equal(groups[0].title,'Introduction');assert.equal(groups[0].end,1);assert.equal(groups[0].pageEnd,10);
  assert.equal(groups[1].start,2);
  assert.equal(R.sections({...pdf,sourceFormat:'epub'}).length,3);
  const unnamed=R.sections({...pdf,chapters:[{title:'Pages 1–5'},{title:'Pages 6–10'}]});
  assert.equal(unnamed.length,2);assert.equal(unnamed[0].title,'Pages 1–5');
});
test('All plain text and PDF page labels render before any audio is available',()=>{
  const html=R.sectionHTML(pdf,0);
  assert.ok(html.includes('First paragraph.'));assert.ok(html.includes('Second paragraph.'));
  assert.ok(html.includes('data-page-label="PDF page 3"'));assert.ok(html.includes('data-char-start="18"'));
  assert.ok(!html.includes('data-word='));
});
test('Inactive sections still display saved highlights with their exact Unicode offsets',()=>{
  const b={chapters:[{text:'😀 Keep <this> thought.'}],highlights:[{chapter:0,id:'h',charStart:2,charEnd:13}]};
  const html=R.sectionHTML(b,0,[],'h');
  assert.ok(html.includes('saved selected start end'));assert.ok(html.includes('Keep &lt;this&gt;'));
  assert.ok(html.includes('data-char-start="2"'));assert.ok(!html.includes('<this>'));
});
test('The active audio section renders word positions without changing text offsets',()=>{
  const html=R.sectionHTML(pdf,0,[{charStart:0,charEnd:5},{charStart:6,charEnd:16}]);
  assert.ok(html.includes('data-word="0"'));assert.ok(html.includes('data-word="1"'));
  assert.ok(html.includes('data-char-start="18"'));assert.ok(html.includes('Second paragraph.'));
});
test('Selections spanning audio boundaries preserve all text and trim only the outer whitespace',()=>{
  const ranges=R.selectionRanges(pdf,{chapter:0,offset:6},{chapter:2,offset:8});
  assert.deepEqual(JSON.parse(JSON.stringify(ranges)),[
    {chapter:0,first:6,last:35},{chapter:1,first:0,last:18},{chapter:2,first:0,last:8}
  ]);
  assert.equal(R.selectionRanges(pdf,{chapter:1,offset:4},{chapter:1,offset:4}).length,0);
  assert.equal(R.selectionRanges(pdf,{chapter:2,offset:4},{chapter:0,offset:4}).length,0);
});
test('Tapping text finds the matching spoken word even between tokens or at the end',()=>{
  const map={words:[{charStart:0,charEnd:5,start:0},{charStart:6,charEnd:10,start:3}]};
  assert.equal(R.timeForCharacter(map,3),0);assert.equal(R.timeForCharacter(map,5),3);
  assert.equal(R.timeForCharacter(map,100),3);
});

test('Changing a highlight keeps every unaffected paragraph object and its markup',()=>{
  const text=Array.from({length:600},(_,i)=>`Paragraph ${i}: 😀 Words worth keeping.`).join('\n\n');
  const b={chapters:[{text}],highlights:[]},words=[];let offset=0;
  for(const para of text.split('\n\n')){for(const word of para.split(' ')){words.push({charStart:offset,charEnd:offset+[...word].length});offset+=[...word].length+1;}offset++;}
  const before=R.sectionParagraphs(b,0,words,null);
  const first=before[350].paragraph.start+4,last=before[350].paragraph.end-3;
  b.highlights=[{id:'h',chapter:0,charStart:first,charEnd:last}];
  const after=R.sectionParagraphs(b,0,words,'h',before);
  assert.equal(after.filter((p,i)=>p!==before[i]).length,1);
  assert.match(after[350].html,/saved selected/);
  const deselected=R.sectionParagraphs(b,0,words,null,after);
  assert.equal(deselected.filter((p,i)=>p!==after[i]).length,1);
  assert.ok(!deselected[350].html.includes('saved selected'));
});
test('Highlights spanning paragraphs, gaps and astral characters retain exact boundaries',()=>{
  const b={chapters:[{text:'😀 Keep these words.\n\nNext thought.'}],highlights:[{id:'h',chapter:0,charStart:7,charEnd:25}]};
  const paragraphs=R.sectionParagraphs(b,0,[],'h');
  assert.match(paragraphs[0].html,/data-char-start="7" class="saved selected start"/);
  assert.match(paragraphs[1].html,/class="saved selected end"/);
  assert.equal(paragraphs.map(p=>p.html.replace(/<[^>]*>/g,'')).join('\n\n'),b.chapters[0].text);
});
test('Instant audio-highlight preview expands the same whole paragraphs as the server',()=>{
  const text='First paragraph.\n\nSecond paragraph!\n\nThird paragraph?';
  const words=[...text.matchAll(/\S+/g)].map((m,i)=>({charStart:m.index,charEnd:m.index+m[0].length,start:i*20,end:(i+1)*20}));
  const map={words,duration:120};
  for(const [at,start,end,passage] of [[0,0,40,'First paragraph.'],[60,40,80,'Second paragraph!'],[120,80,120,'Third paragraph?']]){
    const range=R.captureRange(map,at,text);assert.equal(range.start,start);assert.equal(range.end,end);assert.equal(range.text,passage);
  }
});
