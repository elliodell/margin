"""Isolated real-browser playback fixture. No user library or TTS is touched.
Run .venv/bin/python tests/preview_playback.py, then open localhost:19484.
The third section takes eight seconds to generate on demand.
Set MARGIN_TEST_FAIL_NEXT_AUDIO=1 to fail the first next-section audio request.
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import wave
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
from fastapi.responses import Response


def write_audio(book, chapter, voice):
    duration = book.get('testDuration', book.get('testDurations', [4, 4, 24])[chapter])
    text = book['chapters'][chapter]['text']
    tokens = list(re.finditer(r'\S+', text))
    words = [{'text':m[0], 'charStart':m.start(), 'charEnd':m.end(),
              'start':i*duration/len(tokens), 'end':(i+1)*duration/len(tokens)}
             for i,m in enumerate(tokens)]
    base = server.folder(book['id']) / f'{chapter}-{voice}'
    with wave.open(str(base)+'.wav', 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(b'\0\0' * (24000 * duration))
    Path(str(base)+'.json').write_text(json.dumps({'duration':duration, 'words':words}))


def synthesize(book_id, chapter, voice, key):
    server.jobs[key] = {'state':'working','progress':25,'message':'Preparing the next section…'}
    time.sleep(8)
    write_audio(server.load(book_id), chapter, voice)
    server.jobs.pop(key, None)
    server.save_audio_plan(book_id, {})


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='margin-playback-') as data:
        server.DATA = Path(data)
        book = {'id':'a'*32, 'title':'A Journey in Three Sections', 'author':'Playback check',
                'demo':True, 'voice':'am_michael', 'chapters':[
                    {'title':'1. The beginning', 'text':'First we begin. Then we keep listening.'},
                    {'title':'2. Moving onward', 'text':'The story continues into a new section.'},
                    {'title':'3. Arriving', 'text':'The last section starts after its audio is ready. We can pause, return to the library, or finish listening here.'}],
                'highlights':[{'id':'clip-check','chapter':0,'voice':'am_michael','charStart':0,
                    'charEnd':38,'start':0,'end':4,'text':'First we begin. Then we keep listening.','note':''}]}
        server.save(book)
        if os.environ.get('MARGIN_TEST_FAIL_NEXT_AUDIO') == '1':
            book['testDurations'] = [4, 30, 24]
            server.save(book)
            failed = set()

            @server.app.middleware('http')
            async def interrupt_next_audio(request, call_next):
                target = f"/api/books/{book['id']}/audio/1/am_michael/file"
                if request.url.path == target and target not in failed:
                    failed.add(target)
                    print('Simulated next-section audio connection failure', flush=True)
                    return Response('Temporary test connection failure', status_code=503)
                return await call_next(request)

        for chapter in (0, 1):
            write_audio(book, chapter, 'am_michael')
        long_book = {'id':'b'*32, 'title':'Following the Story', 'author':'Reading check',
                     'demo':True, 'voice':'am_michael', 'testDuration':60, 'highlights':[],
                     'chapters':[{'title':'A longer section', 'text':'\n\n'.join(
                         f'Paragraph {i+1}. Keep listening as the story moves along. The reading window follows the words so the current sentence stays in view. We can look away, return, and find our place again.'
                         for i in range(16))}]}
        server.save(long_book)
        write_audio(long_book, 0, 'am_michael')
        server.synthesize = synthesize
        uvicorn.run(server.app, host='127.0.0.1', port=19484, log_level='warning')
