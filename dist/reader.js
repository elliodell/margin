/* Continuous reading uses the existing audio sections and character offsets. */
(() => {
  const escape = value => String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function sections(book) {
    const groups=[];
    book.chapters.forEach((c,index)=>{
      const pdf=book.sourceFormat==='pdf';
      const heading=pdf?c.title.replace(/(?: · )?Pages? \d+(?:–\d+)?$/,'').trim():c.title;
      const title=heading||c.title;
      const previous=groups.at(-1);
      if(pdf&&heading&&previous&&previous.title===title){
        previous.end=index;previous.pageEnd=c.pageEnd;
      }else groups.push({title:title||`Section ${index+1}`,start:index,end:index,pageStart:c.pageStart,pageEnd:c.pageEnd});
    });
    return groups;
  }
  const layouts=new WeakMap();
  function layout(chapter) {
    let cached=layouts.get(chapter);
    if(cached?.text===chapter.text)return cached.paragraphs;
    let offset=0;
    const pages=new Map((chapter.pages||[]).map(p=>[p.charStart,p.number]));
    const paragraphs=chapter.text.split('\n\n').map(text=>{
      const start=offset,end=start+Array.from(text).length;offset=end+2;
      return {text,start,end,page:pages.get(start)};
    });
    layouts.set(chapter,{text:chapter.text,paragraphs});return paragraphs;
  }
  // All mapping offsets use Unicode code points, including partial words.
  function lowerBound(items,value,key) {
    let lo=0,hi=items.length;
    while(lo<hi){const mid=(lo+hi)>>>1;if(items[mid][key]<=value)lo=mid+1;else hi=mid;}
    return lo;
  }
  function sectionParagraphs(book,index,words=[],selected=null,previous=null) {
    const hs=book.highlights.filter(h=>h.chapter===index).sort((a,b)=>a.charStart-b.charStart);
    let hi=0;
    return layout(book.chapters[index]).map((p,pi)=>{
      while(hi<hs.length&&hs[hi].charEnd<=p.start)hi++;
      const overlaps=[];
      for(let i=hi;i<hs.length&&hs[i].charStart<p.end;i++)if(hs[i].charEnd>p.start)overlaps.push(hs[i]);
      const signature=JSON.stringify(overlaps.map(h=>[h.id,h.charStart,h.charEnd,h.id===selected]));
      const before=previous?.[pi];
      if(before?.words===words&&before.signature===signature&&before.paragraph===p)return before;
      const first=lowerBound(words,p.start,'charEnd');
      let last=first;while(last<words.length&&words[last].charStart<p.end)last++;
      const breaks=new Set([p.start,p.end]);
      for(let wi=first;wi<last;wi++)for(const v of [words[wi].charStart,words[wi].charEnd])if(v>p.start&&v<p.end)breaks.add(v);
      for(const h of overlaps)for(const v of [h.charStart,h.charEnd])if(v>p.start&&v<p.end)breaks.add(v);
      const boundaries=[...breaks].sort((a,b)=>a-b),chars=Array.from(p.text);
      let wi=first,html=`<p data-char-start="${p.start}"${p.page?` class="pdf-page" data-page-label="PDF page ${p.page}"`:''}>`;
      for(let bi=0;bi<boundaries.length-1;bi++){
        const start=boundaries[bi],end=boundaries[bi+1];
        while(wi<last&&words[wi].charEnd<=start)wi++;
        const w=words[wi],spoken=wi<last&&w.charStart<end&&w.charEnd>start;
        const highlights=overlaps.filter(h=>h.charEnd>start&&h.charStart<end),h=highlights.find(h=>h.id===selected);
        const classes=[spoken?'word':'',highlights.length?'saved':'',h?'selected':'',h&&h.charStart===start?'start':'',h&&h.charEnd===end?'end':''].filter(Boolean).join(' ');
        html+=`<span data-char-start="${start}" class="${classes}"${spoken?` data-word="${wi}" title="Double-tap to listen from here"`:''}>${escape(chars.slice(start-p.start,end-p.start).join(''))}</span>`;
      }
      return {html:html+'</p>',signature,words,paragraph:p};
    });
  }
  function sectionHTML(book,index,words=[],selected=null) {
    return sectionParagraphs(book,index,words,selected).map(p=>p.html).join('');
  }
  function captureRange(map,at,text) {
    if(!map?.words?.length||at>map.duration+.1)return null;
    let start=Math.max(0,at-15),end=Math.min(map.duration,at+15);
    const firstWord=lowerBound(map.words,start,'end');
    let lastWord=lowerBound(map.words,end-Number.EPSILON,'start')-1;
    // end is exclusive even when floating-point subtraction rounds back to end.
    while(lastWord>=0&&map.words[lastWord].start>=end)lastWord--;
    if(lastWord<firstWord)return null;
    const chars=Array.from(text);
    let first=map.words[firstWord].charStart,last=map.words[lastWord].charEnd;
    while(first>0&&!(chars[first-1]==='\n'&&chars[first-2]==='\n'))first--;
    while(last<chars.length&&!(chars[last]==='\n'&&chars[last+1]==='\n'))last++;
    const a=lowerBound(map.words,first,'charEnd'),b=lowerBound(map.words,last-1,'charStart')-1;
    start=Math.max(0,Math.min(start,map.words[a].start));end=Math.min(map.duration,Math.max(end,map.words[b].end));
    return {charStart:first,charEnd:last,start,end,text:chars.slice(first,last).join('')};
  }
  function selectionRanges(book,first,last) {
    if(!first||!last||first.chapter>last.chapter||first.chapter===last.chapter&&first.offset>=last.offset)return [];
    if(first.chapter<0||last.chapter>=book.chapters.length)return [];
    const ranges=[];
    for(let chapter=first.chapter;chapter<=last.chapter;chapter++){
      const chars=Array.from(book.chapters[chapter].text);
      let start=chapter===first.chapter?first.offset:0,end=chapter===last.chapter?last.offset:chars.length;
      if(start<0||end>chars.length)return [];
      while(start<end&&/\s/.test(chars[start]))start++;
      while(end>start&&/\s/.test(chars[end-1]))end--;
      if(start<end)ranges.push({chapter,first:start,last:end});
    }
    return ranges;
  }
  function timeForCharacter(map,offset) {
    const words=map.words||[];
    return (words[lowerBound(words,offset,'charEnd')]||words.at(-1))?.start||0;
  }
  window.MarginReader={sections,sectionHTML,sectionParagraphs,selectionRanges,timeForCharacter,captureRange};
})();
