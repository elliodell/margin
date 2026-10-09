"""Read-only source fixtures; all writes happen in a temporary library."""
import json, statistics, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from fastapi.testclient import TestClient
source = server.DATA
results = []
with tempfile.TemporaryDirectory() as root:
    server.DATA = Path(root)
    for p in source.glob('*/book.json'):
        b = json.loads(p.read_text())
        b['publicationRequired'] = False
        server.save(b)
    def bench(name, fn, n=20):
        fn()
        times = []
        for _ in range(n):
            start = time.perf_counter(); fn(); times.append((time.perf_counter()-start)*1000)
        results.append({'name': name, 'median_ms': round(statistics.median(times), 2), 'max_ms': round(max(times), 2)})
    books = [server.load(p.parent.name) for p in server.DATA.glob('*/book.json')]
    b = max(books, key=lambda b: sum(len(c['text']) for c in b['chapters']))
    bid = b['id']; client = TestClient(server.app)
    bench('large book load', lambda: server.load(bid))
    bench('library endpoint', lambda: client.get('/api/books'))
    bench('large book endpoint', lambda: client.get('/api/books/'+bid))
    bench('selected highlight endpoint', lambda: client.post('/api/books/'+bid+'/highlights/selection', json={'chapter':0,'char_start':0,'char_end':20}))
print(json.dumps(results, indent=2))
