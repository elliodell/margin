"""Isolated drag/drop test library; /sample.epub supplies a tiny test download.
Run .venv/bin/python tests/preview_imports.py and open localhost:19484.
"""
from pathlib import Path
import sys
import tempfile
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import uvicorn
from starlette.routing import Route
from fastapi.responses import FileResponse, HTMLResponse

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='margin-import-check-') as data:
        server.DATA=Path(data)
        # Keep real upload/queue logic, without invoking TTS for test content.
        server.executor.submit=lambda *args, **kwargs: None
        sample=server.DATA/'Margin Import Check.epub'
        with zipfile.ZipFile(sample,'w') as z:
            z.writestr('mimetype','application/epub+zip')
            z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
            z.writestr('book.opf','<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Drag and Drop Check</dc:title><dc:creator>Margin test</dc:creator></metadata><manifest><item id="one" href="one.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="one"/></spine></package>')
            z.writestr('one.xhtml','<html><body><h1>A dropped book</h1><p>This test book arrived by dragging a completed download into Margin.</p></body></html>')
        async def download(request):
            return FileResponse(sample,media_type='application/epub+zip',filename=sample.name)
        async def drag_check(request):
            return HTMLResponse("""<!doctype html><meta charset="utf-8"><title>EPUB drop check</title>
<style>body{margin:0;font:16px system-ui}.tools{padding:16px;height:140px;box-sizing:border-box;background:#edf2e4}#drag-source{display:inline-block;background:white;border:2px dashed #839c4c;padding:12px;margin:12px 0;cursor:grab}iframe{width:100%;height:calc(100vh - 140px);border:0}</style>
<div class="tools"><label>Test EPUB <input id="drag-file" type="file" accept=".epub"></label><br><div id="drag-source" draggable="true">Drag the test EPUB into Margin below</div></div><iframe src="/" title="Margin test library"></iframe>
<script>document.getElementById('drag-source').addEventListener('dragstart',event=>{const file=document.getElementById('drag-file').files[0];if(!file){event.preventDefault();return;}event.dataTransfer.items.add(file);event.dataTransfer.setData('text/uri-list','file:///test.epub');event.dataTransfer.effectAllowed='copy';});</script>""")
        server.app.router.routes.insert(0,Route('/sample.epub',download))
        server.app.router.routes.insert(0,Route('/drag-check',drag_check))
        print(f'Test EPUB: {sample}',flush=True)
        uvicorn.run(server.app,host='127.0.0.1',port=19484,log_level='warning')
