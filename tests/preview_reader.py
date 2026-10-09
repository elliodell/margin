"""Continuous-reader browser check, with silent audio and an isolated library."""
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
from preview_playback import write_audio

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='margin-reader-check-') as data:
        server.DATA=Path(data)
        server.executor.submit=lambda *args,**kwargs: None
        book={'id':'c'*32,'demo':True,'title':'A Continuous Book','author':'Reader check',
              'sourceFormat':'pdf','pageCount':3,'voice':'am_michael','highlights':[],'testDuration':16,
              'chapters':[
                  {'title':'Introduction · Page 1','pageStart':1,'pageEnd':1,'text':'First we begin. Then we keep listening.\n\nWe can read the whole book without opening a menu.'},
                  {'title':'Introduction · Page 2','pageStart':2,'pageEnd':2,'text':'The next page continues the same introduction.\n\nA passage can begin on one page and finish on another.'},
                  {'title':'A new chapter · Page 3','pageStart':3,'pageEnd':3,'text':'A new chapter begins here.\n\nScroll, listen, and keep the words that matter.'},
              ]}
        for c in book['chapters']:
            c['pages']=[{'number':c['pageStart'],'charStart':0,'charEnd':len(c['text'])}]
        server.save(book)
        for chapter in range(3):write_audio(book,chapter,'am_michael')
        large={'id':'d'*32,'demo':True,'title':'A 220-page reading check','author':'Reader check','sourceFormat':'pdf','pageCount':220,'highlights':[],'chapters':[]}
        for chunk in range(44):
            pages=[];text=''
            for page in range(chunk*5+1,chunk*5+6):
                paragraph=f'Page {page}. '+('This is readable book text, ready to scroll through and highlight. '*45)
                pages.append({'number':page,'charStart':len(text),'charEnd':len(text)+len(paragraph)})
                text+=paragraph+'\n\n'
            large['chapters'].append({'title':f'Chapter {chunk//4+1} · Pages {chunk*5+1}–{chunk*5+5}','pageStart':chunk*5+1,'pageEnd':chunk*5+5,'pages':pages,'text':text.rstrip()})
        server.save(large)
        print('Isolated reader check: http://127.0.0.1:19484',flush=True)
        uvicorn.run(server.app,host='127.0.0.1',port=19484,log_level='warning')
