"""Keep Torch/G2P state out of the API process and out of other narrators."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
local=threading.local()
workers=[]
lock=threading.RLock()

class Worker:
    def __init__(self):
        self.process=None;self.events=None;self.busy=False;self.last_used=time.monotonic()
    def start(self):
        if self.process and self.process.poll() is None: return
        if self.process is not None:
            # A crashed worker's pipes stay open until release_idle drops
            # it; close them now so a revived worker does not leak them.
            self.stop()
        self.events=queue.Queue()
        log=ROOT/'data'/'logs'/'narrators.log';log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('a') as errors:
            self.process=subprocess.Popen([sys.executable,'-u',str(ROOT/'audio_worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,text=True,env={**os.environ,'TOKENIZERS_PARALLELISM':'false'})
        process,events=self.process,self.events
        def read():
            for line in process.stdout:
                if line.startswith('MARGIN_EVENT '):
                    try: events.put(json.loads(line[13:]))
                    except ValueError: pass
            events.put({'error':'The narration worker stopped unexpectedly.'})
        threading.Thread(target=read,name='narrator-events',daemon=True).start()
    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try: self.process.wait(timeout=3)
            except subprocess.TimeoutExpired: self.process.kill();self.process.wait(timeout=3)
        if self.process:
            self.process.stdin.close();self.process.stdout.close()
        self.process=None

def render(text, voice, chapter, base, progress, cancelled):
    with lock:
        worker=getattr(local,'worker',None)
        if worker is None or worker not in workers:
            worker=local.worker=Worker();workers.append(worker)
        worker.busy=True
    try:
        with lock: worker.start()
        worker.process.stdin.write(json.dumps({'text':text,'voice':voice,'chapter':chapter,'base':str(base)},ensure_ascii=False)+'\n')
        worker.process.stdin.flush()
        while True:
            if cancelled():
                with lock: worker.stop()
                raise InterruptedError('Narration cancelled')
            try: result=worker.events.get(timeout=.5)
            except queue.Empty: continue
            if 'error' in result: raise RuntimeError(result['error'])
            if 'progress' in result: progress(result['progress'])
            if result.get('done'): return json.loads(Path(str(base)+'.partial.json').read_text())
    finally:
        with lock: worker.busy=False;worker.last_used=time.monotonic()

def release_idle(seconds=300):
    with lock:
        now=time.monotonic()
        for worker in workers:
            if not worker.busy and now-worker.last_used>seconds: worker.stop()
        # Drop fully stopped workers so the registry doesn't grow without
        # bound in a long-running server; render() re-registers a revived one.
        workers[:] = [worker for worker in workers if worker.busy or worker.process is not None]

def shutdown():
    with lock:
        for worker in workers: worker.stop()
