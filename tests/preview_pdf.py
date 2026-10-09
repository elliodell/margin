"""Isolated PDF upload check with real Kokoro audio, at localhost:19484.

Only the shared, already-downloaded model cache is used; no user books change.
"""
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
from pdf_fixtures import listening_pdf, make_pdf

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='margin-pdf-check-') as data:
        server.DATA = Path(data)
        sample = server.DATA / 'PDF Listening Check.pdf'
        sample.write_bytes(listening_pdf())
        (server.DATA / 'Image-only Scan.pdf').write_bytes(make_pdf(['scan']))
        print(f'Test PDF: {sample}', flush=True)
        uvicorn.run(server.app, host='127.0.0.1', port=19484, log_level='warning')
