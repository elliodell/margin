// Runs the shipped renderer without a browser; it never changes library data.
import {readFileSync,readdirSync} from 'node:fs';
import vm from 'node:vm';
const root=new URL('../',import.meta.url);
const source=process.argv[2]||'dist/reader.js',context={window:{}};
vm.runInNewContext(readFileSync(new URL(source,root),'utf8'),context);
const R=context.window.MarginReader;
const books=readdirSync(new URL('data/',root)).filter(n=>/^[a-f0-9]{32}$/.test(n)).map(n=>JSON.parse(readFileSync(new URL(`data/${n}/book.json`,root))));
const book=books.sort((a,b)=>b.chapters.reduce((s,c)=>s+c.text.length,0)-a.chapters.reduce((s,c)=>s+c.text.length,0))[0];
const index=book.chapters.reduce((best,c,i)=>c.text.length>book.chapters[best].text.length?i:best,0);
const text=book.chapters[index].text;let offset=0,cursor=0;
const words=[...text.matchAll(/\S+/gu)].map(m=>{offset+=[...text.slice(cursor,m.index)].length;const charStart=offset;offset+=[...m[0]].length;cursor=m.index+m[0].length;return {charStart,charEnd:offset};});
book.highlights=words.filter((_,i)=>i%100===0).map((w,i)=>({id:'h'+i,chapter:index,charStart:w.charStart,charEnd:w.charEnd}));
let previous=R.sectionParagraphs?.(book,index,words,null);
const times=[],changed=[];
for(let n=0;n<15;n++){
 const start=performance.now(),selected=book.highlights[n].id;
 if(previous){const next=R.sectionParagraphs(book,index,words,selected,previous);changed.push(next.filter((p,i)=>p!==previous[i]).length);previous=next;}
 else R.sectionHTML(book,index,words,selected);
 times.push(performance.now()-start);
}
times.sort((a,b)=>a-b);
console.log(JSON.stringify({words:words.length,highlights:book.highlights.length,median_ms:+times[7].toFixed(2),changedParagraphs:changed.length?Math.max(...changed):'whole chapter'},null,2));
