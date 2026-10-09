"""Integration smoke: real independent narrators, in a disposable directory."""
import concurrent.futures,json,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import audio_process
import numpy as np
import soundfile as sf
text='Listen to a short passage. Keep the thought and its surrounding context. The next book can be prepared at the same time.'
with tempfile.TemporaryDirectory() as directory:
 def work(i):
  base=Path(directory)/str(i);progress=[]
  result=audio_process.render(text,'am_michael',0,base,progress.append,lambda:False)
  samples,rate=sf.read(str(base)+'.partial.wav')
  assert rate==24000 and np.isfinite(samples).all()
  assert abs(len(samples)/rate-result['duration'])<.001
  assert all(text[w['charStart']:w['charEnd']]==w['text'] for w in result['words'])
  assert progress and result['words'][-1]['charEnd']==len(text)
  return {'words':len(result['words']),'duration':result['duration']}
 try:
  begin=time.monotonic()
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(work,range(2)))
  pids=[w.process.pid for w in audio_process.workers]
  assert len(set(pids))==2
  print(json.dumps({'seconds':round(time.monotonic()-begin,2),'processes':len(pids),'results':results}))
 finally: audio_process.shutdown()
