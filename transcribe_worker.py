"""One isolated faster-whisper process: a WAV file in, timed words out."""
import json
import os
import sys
from pathlib import Path


def event(**value):
    print('MARGIN_EVENT ' + json.dumps(value), flush=True)


def main(source, target, model_name):
    from faster_whisper import WhisperModel
    model = WhisperModel(model_name, device='cpu', compute_type='int8',
                         cpu_threads=max(1, min(4, os.cpu_count() or 2)))
    segments, info = model.transcribe(source, word_timestamps=True, vad_filter=True)
    duration = max(1e-6, float(info.duration or 0))
    result = []
    for segment in segments:
        result.append({'start': segment.start, 'end': segment.end,
                       'words': [{'text': w.word, 'start': w.start, 'end': w.end} for w in segment.words or []]})
        event(progress=min(99, round(segment.end / duration * 100)))
    Path(target).write_text(json.dumps({'language': info.language, 'segments': result}))
    event(done=True)


if __name__ == '__main__':
    try:
        main(*sys.argv[1:4])
    except Exception as exc:
        import traceback
        traceback.print_exc(file=sys.stderr)
        event(error=str(exc)[:2000])
        sys.exit(1)
