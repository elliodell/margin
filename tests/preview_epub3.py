"""Isolated EPUB 3 player check; never writes to the user's library."""
from pathlib import Path
import json
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
from preview_playback import write_audio

if __name__ == '__main__':
    server.DATA = server.ROOT / 'tmp' / 'epub3-preview'
    server.DATA.mkdir(exist_ok=True)
    server.executor.submit = lambda *a, **k: None
    server.publication_executor.submit = lambda *a, **k: None
    book={'id':'c'*32, 'title':'A Narrated EPUB', 'author':'Margin reader check', 'voice':'am_michael',
          'publicationRequired':True, 'highlights':[], 'testDuration':8, 'chapters':[
              {'title':'First section','text':'Hello and welcome. This is a narrated EPUB.\n\nKeep a thought while you listen.'},
              {'title':'Second section','text':'The next section plays automatically.\n\nEvery word comes from the completed book.'}]}
    server.save(book)
    for chapter in range(2): write_audio(book,chapter,'am_michael')
    server.build_publication(book['id'])
    # Demonstrate the actual reader does not depend on loose audio or timing.
    for p in server.folder(book['id']).glob('[0-9]*-am_michael.*'): p.unlink()
    pending={**book,'id':'b'*32,'title':'A Book Being Prepared'}
    server.save(pending)
    print('EPUB 3 preview: http://127.0.0.1:19484',flush=True)
    uvicorn.run(server.app,host='127.0.0.1',port=19484,log_level='warning')
