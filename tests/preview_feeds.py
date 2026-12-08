"""Feeds browser check: an isolated library following one synthetic local feed."""
from pathlib import Path
import sys
import tempfile
import threading
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feeds
import server
import uvicorn
from http.server import ThreadingHTTPServer
from test_feeds import Handler

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='margin-feeds-check-') as data:
        server.DATA = Path(data)
        server.executor.submit = lambda *args, **kwargs: None
        feeds.ALLOW_PRIVATE_HOSTS = True  # The synthetic feed is served from loopback.
        source = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=source.serve_forever, daemon=True).start()
        url, parsed = feeds.subscribe(f'http://127.0.0.1:{source.server_port}/')
        feed = {'id': 'f' * 32, 'url': url, 'imported': {}}
        server.store_feed_items(feed, parsed)
        feeds.save_store(server.DATA, {'feeds': [feed]})
        print('Open http://127.0.0.1:19484 and look for Feeds below the library.')
        uvicorn.run(server.app, host='127.0.0.1', port=19484, access_log=False)
