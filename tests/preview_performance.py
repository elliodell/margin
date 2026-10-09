"""Use the existing isolated EPUB fixture; no TTS or live-library writes."""
import asyncio
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
server.DATA = server.ROOT/'tmp'/'epub3-preview'

@server.app.middleware('http')
async def simulated_network(request, call_next):
    controls = server.DATA/'test-network.json'
    if request.method == 'POST' and '/highlights' in request.url.path and controls.exists():
        delay = json.loads(controls.read_text()).get('delay', 0)
        await asyncio.sleep(min(10, delay))
    return await call_next(request)

if __name__ == '__main__':
    uvicorn.run(server.app, host='127.0.0.1', port=19484, lifespan='off', log_level='warning')
