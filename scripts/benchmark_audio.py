"""Measure Kokoro throughput in isolated processes without touching book audio."""
import argparse, concurrent.futures, json, multiprocessing, os, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('HF_HOME',str(ROOT/'data/models'))
os.environ['TOKENIZERS_PARALLELISM']='false'
TEXT='''When we listen to a book, the words unfold at a steady pace. A thought can arrive quietly and become important only after the next sentence. Keeping the surrounding paragraph lets us return to that thought with its meaning intact. The reader should be quick enough to disappear into the background, while the voice remains clear and easy to follow. There is time to pause, to look back, and to begin again. A small collection of passages can preserve the shape of a much larger conversation.'''
pipe=None

def init(threads,device):
 global pipe
 import torch
 from kokoro import KPipeline
 torch.set_num_threads(threads);torch.set_num_interop_threads(1)
 pipe=KPipeline(lang_code='a',repo_id='hexgrad/Kokoro-82M',device=device)
 for _ in pipe('Ready to listen.',voice='am_michael'):pass

def run(index):
 import numpy as np, psutil
 started=time.monotonic();duration=0;words=0
 for result in pipe(TEXT,voice='am_michael'):
  a=result.audio.numpy();assert np.isfinite(a).all()
  duration+=len(a)/24000;words+=len(result.tokens)
 return {'wall':time.monotonic()-started,'audio':duration,'words':words,'rss':psutil.Process().memory_info().rss}

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--workers',type=int,default=1);parser.add_argument('--threads',type=int,default=4);parser.add_argument('--device',default='cpu');parser.add_argument('--tasks',type=int,default=6);args=parser.parse_args()
 started=time.monotonic()
 with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('spawn'),initializer=init,initargs=(args.threads,args.device)) as pool:
  # One warm-up task per worker before timing a steady stream of work.
  list(pool.map(run,range(args.workers)))
  warm=time.monotonic();results=list(pool.map(run,range(args.tasks)));elapsed=time.monotonic()-warm
 print(json.dumps({'workers':args.workers,'threads':args.threads,'device':args.device,'tasks':args.tasks,'seconds':round(elapsed,2),'audio_seconds':round(sum(r['audio'] for r in results),2),'audio_per_wall':round(sum(r['audio'] for r in results)/elapsed,2),'peak_worker_gib':round(max(r['rss'] for r in results)/2**30,2),'load_and_warmup_seconds':round(warm-started,2)}),flush=True)
