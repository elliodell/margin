"""One isolated, reusable Kokoro process. Only writes temporary audio artifacts."""
import json
import os
import sys
from pathlib import Path
from audio_alignment import align_token

pipeline = None

def event(**value): print('MARGIN_EVENT '+json.dumps(value), flush=True)

def generate(request):
    global pipeline
    import numpy as np
    import soundfile as sf
    import torch
    from kokoro import KPipeline
    torch.set_num_threads(2)
    if pipeline is None:
        torch.set_num_interop_threads(1)
        pipeline = KPipeline(lang_code='a', device='cpu', repo_id='hexgrad/Kokoro-82M')
    text, voice, base = request['text'], request['voice'], request['base']
    # Hoist the progress denominator: it was recomputed as
    # max(1, len(text)) for every pipeline chunk, and the text does
    # not change while generating this chapter.
    text_len = max(1, len(text))
    words=[];cursor=0;frames=0
    with sf.SoundFile(base+'.partial.wav',mode='w',samplerate=24000,channels=1,subtype='PCM_16') as wav:
        for result in pipeline(text,voice=voice,speed=1,split_pattern=r'\n+'):
            if result.audio is None: continue
            audio=result.audio.cpu().numpy()
            if not np.isfinite(audio).all(): raise RuntimeError('Speech contained invalid samples')
            offset=frames/24000
            for token in result.tokens or []:
                start,end=align_token(text,token.text,cursor)
                if token.start_ts is not None and token.end_ts is not None:
                    words.append({'text':text[start:end],'charStart':start,'charEnd':end,'start':offset+float(token.start_ts),'end':offset+float(token.end_ts)})
                cursor=end
            wav.write(audio);frames+=len(audio)
            event(progress=round(cursor/text_len*100))
    if not words or not frames: raise RuntimeError('No timed speech was produced for this chapter.')
    value={'duration':frames/24000,'words':words,'voice':voice,'chapter':request['chapter']}
    Path(base+'.partial.json').write_text(json.dumps(value))
    event(done=True)

if __name__=='__main__':
    os.environ.setdefault('TOKENIZERS_PARALLELISM','false')
    for line in sys.stdin:
        try: generate(json.loads(line))
        except Exception as exc:
            import traceback
            traceback.print_exc(file=sys.stderr)
            event(error=str(exc)[:2000])
