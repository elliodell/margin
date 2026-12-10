"""Margin: local EPUB/PDF audio and aligned highlights."""
import csv
import copy
from collections import OrderedDict
from bisect import bisect_left, bisect_right
import io
import gzip
import json
import logging
import os
import posixpath
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import time
import uuid
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.header import decode_header, make_header
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
DATA.mkdir(exist_ok=True)
os.environ.setdefault('HF_HOME', str(DATA / 'models'))
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, Response, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
import narrated_epub
import epub_parts
from audio_scheduler import FairAudioExecutor
import audio_process
import feeds
from readwise_sync import ReadwiseSync, ReadwiseError

lock = threading.RLock()
executor = FairAudioExecutor()
publication_executor = ThreadPoolExecutor(max_workers=1)
publication_jobs = {}
# One feed entry at a time: an article fetch or a podcast transcription.
feed_executor = ThreadPoolExecutor(max_workers=1)
feed_jobs = {}
jobs = {}
pipeline = None
parallel_audio = False
VOICES = {'am_michael', 'am_fenrir', 'am_puck'}
DEFAULT_IMPORT_VOICE = 'am_puck'
MAX_EPUB_UPLOAD_BYTES = 500_000_000
MAX_PDF_UPLOAD_BYTES = 50_000_000
MAX_EPUB_DOCUMENT_BYTES = 20_000_000
MAX_EPUB_TEXT_BYTES = 200_000_000
# Markdown-special characters escaped by export()'s md(), which runs for
# every highlight field on every Markdown export; hoisted so the per-field
# path reuses one compiled pattern instead of an re.sub cache lookup.
MARKDOWN_ESCAPE = re.compile(r'([\\`*_{}\[\]()<>#+.!|~-])')
# Heading tags searched by parse_epub() for every chapter of every EPUB
# import; hoisted so the per-chapter path reuses one compiled pattern
# instead of recompiling (or cache-looking-up) the same regex each time.
HEADING_TAG = re.compile(r'^h[1-6]$')
# Characters stripped from a book title to build the download filename in
# download_publication(); hoisted so that path reuses one compiled pattern
# instead of an re.sub cache lookup on every download.
UNSAFE_FILENAME_CHARS = re.compile(r'[^\w .-]')
# Book IDs validated by folder(), which runs on every book load, save,
# and artifact lookup; hoisted so that path reuses one compiled pattern
# instead of an re.fullmatch cache lookup on every call.
BOOK_ID = re.compile(r'[a-f0-9]{32}')
# Byte-range headers parsed by audio_file(), which runs on every audio
# range request during playback; hoisted so that path reuses one compiled
# pattern instead of an re.fullmatch cache lookup on every request.
BYTE_RANGE = re.compile(r'bytes=(\d*)-(\d*)')
# Tailscale host validated by phone_access(), which runs on every
# forwarded request through the local_only middleware; hoisted so that
# path reuses one compiled pattern instead of an re.fullmatch cache
# lookup on every request.
TAILSCALE_HOST = re.compile(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net')
stopping = threading.Event()
logger = logging.getLogger('margin.audio')

@asynccontextmanager
async def lifespan(app):
    global parallel_audio
    stopping.clear()
    parallel_audio = True
    recover_audio_jobs()
    migrate_publications()
    worker = threading.Thread(target=retry_loop, name='audio-retries', daemon=True)
    worker.start()
    readwise.start()
    try:
        yield
    finally:
        stopping.set()
        readwise.stop()
        audio_process.shutdown()
        worker.join(timeout=2)
        executor.shutdown(wait=False, cancel_futures=True)
        publication_executor.shutdown(wait=False, cancel_futures=True)
        feed_executor.shutdown(wait=False, cancel_futures=True)

app = FastAPI(lifespan=lifespan)

class CompressedJSON(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        # Narration must retain byte-range semantics; compress JSON transfers only.
        if path.startswith('/api/') and not path.endswith(('/file', '/clip', '.epub')) and '/export/' not in path:
            await super().__call__(scope, receive, send)
        else:
            await self.app(scope, receive, send)

app.add_middleware(CompressedJSON, minimum_size=1200, compresslevel=3)

# Reuse immutable transfers instead of serializing/compressing megabytes at each
# chapter visit. Work happens in the endpoint thread, never the audio stream or
# event loop. A byte limit bounds memory even for unusually large books.
response_cache = OrderedDict()
response_cache_bytes = 0
RESPONSE_CACHE_BYTES = 32 * 1024 * 1024

def cached_json_response(key, factory, request):
    global response_cache_bytes
    compressed = 'gzip' in request.headers.get('accept-encoding', '')
    key = (*key, compressed)
    with lock:
        payload = response_cache.get(key)
        if payload is not None:
            response_cache.move_to_end(key)
    if payload is None:
        payload = json.dumps(factory(), ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        if compressed:
            payload = gzip.compress(payload, compresslevel=3)
        with lock:
            if len(payload) <= RESPONSE_CACHE_BYTES and key not in response_cache:
                response_cache[key] = payload
                response_cache_bytes += len(payload)
                while response_cache_bytes > RESPONSE_CACHE_BYTES or len(response_cache) > 64:
                    _, removed = response_cache.popitem(last=False)
                    response_cache_bytes -= len(removed)
    return Response(payload, media_type='application/json', headers={'Vary': 'Accept-Encoding', **({'Content-Encoding':'gzip'} if compressed else {})})

def phone_access():
    """An exact private HTTPS host and account, written by the setup helper."""
    try:
        config = json.loads((DATA / 'phone-access.json').read_text())
        host, login = config['host'], config['login']
        if not isinstance(host, str) or not TAILSCALE_HOST.fullmatch(host):
            return None
        if not isinstance(login, str) or not login.strip():
            return None
        return config
    except (OSError, ValueError, KeyError, TypeError):
        return None

@app.middleware('http')
async def local_only(request: Request, call_next):
    # The server must stay bound to loopback. Tailscale Serve supplies verified
    # identity headers there; only the configured account can use its HTTPS URL.
    host = request.url.hostname
    local = host in {'127.0.0.1', 'localhost', 'testserver'}
    expected_origin = str(request.base_url).rstrip('/')
    if request.headers.get('tailscale-funnel-request'):
        return Response('Public access is disabled', status_code=403)
    forwarded = 'x-forwarded-host' in request.headers or 'tailscale-user-login' in request.headers
    if not local or forwarded:
        config = phone_access()
        try:
            login = str(make_header(decode_header(request.headers.get('tailscale-user-login', ''))))
        except (ValueError, LookupError):
            login = ''
        if not config or host != config['host'] or login != config['login']:
            return Response('Connect with your Tailscale account to open Margin', status_code=403)
        expected_origin = 'https://' + config['host']
    origin = request.headers.get('origin')
    if request.method not in {'GET', 'HEAD', 'OPTIONS'} and origin and origin != expected_origin:
        return Response('Cross-origin write denied', status_code=403)
    response = await call_next(request)
    if request.url.path.startswith('/api/integrations/'):
        response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if request.url.path in {'/', '/index.html', '/app.js', '/feeds.js', '/style.css', '/api/reading-state'} or request.url.path.startswith('/api/feeds') or request.url.path.startswith('/api/books') and not request.url.path.endswith(('/file', '/clip')):
        response.headers['Cache-Control'] = 'no-store'
    return response

def folder(book_id):
    if not BOOK_ID.fullmatch(book_id):
        raise HTTPException(404, 'Book not found')
    return DATA / book_id

# Cache parsed snapshots, never mutable caller-owned dictionaries. Stat keys
# notice atomic replacements from maintenance tools as well as this process.
book_cache = OrderedDict()
BOOK_CACHE_SIZE = 12

def file_key(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return None

def load(book_id):
    with lock:
        path = folder(book_id)
        key = (file_key(path / 'book.json'), file_key(path / 'highlights.json'))
        if key[0] is None:
            book_cache.pop(path, None)
            raise HTTPException(404, 'Book not found')
        cached = book_cache.get(path)
        if cached and cached[0] == key:
            book_cache.move_to_end(path)
            return copy.deepcopy(cached[1])
        original = (path / 'book.json').read_text()
        book = json.loads(original)
        if key[1] is not None:
            annotations = json.loads((path / 'highlights.json').read_text())
            book['highlights'] = annotations['highlights'] if isinstance(annotations, dict) else annotations
        if consolidate_highlights(book):
            backup = DATA / 'backups' / 'highlight-overlaps'
            backup.mkdir(parents=True, exist_ok=True)
            (backup / f'{book_id}-{uuid.uuid4().hex}.json').write_text(original)
            save_highlights(book)
            key = (key[0], file_key(path / 'highlights.json'))
        book_cache[path] = (key, book)
        book_cache.move_to_end(path)
        while len(book_cache) > BOOK_CACHE_SIZE:
            book_cache.popitem(last=False)
        return copy.deepcopy(book)

def save_highlights(book, receipt=None):
    """Atomic, small annotation writes; no book text or audio on this path.

    Existing book.json annotations remain a recovery copy. Once present,
    highlights.json is authoritative, including an empty list after deletion.
    """
    path = folder(book['id'])
    receipts = []
    if (path / 'highlights.json').exists():
        previous = json.loads((path / 'highlights.json').read_text())
        if isinstance(previous, dict): receipts = previous.get('receipts', [])
    if receipt and receipt not in receipts: receipts.append(receipt)
    payload = {'highlights': book['highlights'], 'receipts': receipts} if receipts else book['highlights']
    temp = path / 'highlights.tmp'
    temp.write_text(json.dumps(payload, ensure_ascii=False))
    temp.replace(path / 'highlights.json')
    cached = book_cache.get(path)
    if cached:
        snapshot = {**cached[1], 'highlights': copy.deepcopy(book['highlights'])}
        book_cache[path] = ((cached[0][0], file_key(path / 'highlights.json')), snapshot)
    readwise.wake.set()  # Uploads happen on the Readwise worker, never here.


def merge_highlight_group(book, group):
    # Keep the oldest entry's identity and all distinct notes.
    kept = dict(group[0])
    first = min(h['charStart'] for h in group)
    last = max(h['charEnd'] for h in group)
    kept.update(charStart=first, charEnd=last,
                text=book['chapters'][kept['chapter']]['text'][first:last])
    notes = list(dict.fromkeys(h.get('note', '') for h in group if h.get('note', '').strip()))
    kept['note'] = '\n\n'.join(notes)
    if book.get('publicationRequired') and publication_path(book).exists():
        voice = book.get('voice', 'am_michael')
        mapping = narrated_epub.read_timing(*narrated_epub.package_key(publication_path(book)), kept['chapter'])
        span = selection_audio_range(mapping, first, last)
        timed = [h for h in group if h['voice'] == voice and h.get('start') is not None and h.get('end') is not None]
        if span['start'] is not None:
            kept.update(voice=voice, start=min([span['start']] + [h['start'] for h in timed]),
                        end=max([span['end']] + [h['end'] for h in timed]))
            return kept
    # Different voices have different clocks: derive the union from one voice's
    # word map, preserving any audio padding saved with that voice.
    # Group timed highlights by voice once instead of rescanning the group
    # for every voice tried below.
    timed_by_voice = {}
    for h in group:
        if h.get('start') is not None and h.get('end') is not None:
            timed_by_voice.setdefault(h['voice'], []).append(h)
    for voice in dict.fromkeys(h['voice'] for h in group):
        base = folder(book['id']) / f"{kept['chapter']}-{voice}"
        timing_file = Path(str(base)+'.json')
        if timing_file.exists() and Path(str(base)+'.wav').exists():
            span = selection_audio_range(json.loads(timing_file.read_text()), first, last)
            if span['start'] is not None:
                timed = timed_by_voice.get(voice, [])
                kept.update(voice=voice, start=min([span['start']]+[h['start'] for h in timed]),
                            end=max([span['end']]+[h['end'] for h in timed]))
                return kept
    timed = [h for h in group if h.get('start') is not None and h.get('end') is not None]
    if len(timed) == len(group) and len({h['voice'] for h in group}) == 1:
        kept.update(start=min(h['start'] for h in timed), end=max(h['end'] for h in timed))
    else:
        covering = next((h for h in timed if h['charStart'] == first and h['charEnd'] == last), None)
        kept.update({k: covering[k] for k in ('voice', 'start', 'end')} if covering else {'start': None, 'end': None})
    return kept

def consolidate_highlights(book):
    mapped = [(i, h) for i, h in enumerate(book['highlights'])
              if all(k in h for k in ('chapter', 'charStart', 'charEnd', 'voice', 'id'))]
    groups = []
    for item in sorted(mapped, key=lambda item: (item[1]['chapter'], item[1]['charStart'])):
        h = item[1]
        if groups and h['chapter'] == groups[-1]['chapter'] and h['charStart'] < groups[-1]['end']:
            groups[-1]['items'].append(item)
            groups[-1]['end'] = max(groups[-1]['end'], h['charEnd'])
        else:
            groups.append({'chapter': h['chapter'], 'end': h['charEnd'], 'items': [item]})
    merged, replacements = {}, {}
    for group in groups:
        items = sorted(group['items'], key=lambda item: item[0])
        if len(items) < 2:
            continue
        kept = merge_highlight_group(book, [h for _, h in items])
        replacements[kept['id']] = kept
        merged.update({h['id']: kept['id'] for _, h in items[1:]})
    book['highlights'] = [replacements.get(h.get('id'), h) for h in book['highlights'] if h.get('id') not in merged]
    return merged

def highlight_result(book, highlight_id, merged, ignore_id=None):
    canonical_id = merged.get(highlight_id, highlight_id)
    h = next(h for h in book['highlights'] if h['id'] == canonical_id)
    removed = [old for old, kept in merged.items() if kept == canonical_id and old != ignore_id]
    return {**h, 'mergedIds': removed} if removed else h

def store_highlight(book, highlight):
    book['highlights'].append(highlight)
    merged = consolidate_highlights(book)
    save_highlights(book)
    return highlight_result(book, highlight['id'], merged, ignore_id=highlight['id'])

def save(book):
    path = folder(book['id'])
    path.mkdir(exist_ok=True)
    temp = path / 'book.tmp'
    temp.write_text(json.dumps(book, ensure_ascii=False))
    temp.replace(path / 'book.json')
    # Full-record saves (imports, metadata and migrations) also update the
    # authoritative annotations if this book has moved to the small file.
    if (path / 'highlights.json').exists():
        save_highlights(book)
    book_cache.pop(path, None)

def parse_epub(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw) if isinstance(raw, bytes) else raw) as archive:
            infos = archive.infolist()
            if len(infos) > 10000:
                raise ValueError('This EPUB contains more than 10,000 files.')
            # Only text and package metadata are extracted. Large images, fonts,
            # and embedded audio stay in the archive and do not count as text.
            text_bytes = 0
            def read_text(name):
                nonlocal text_bytes
                size = archive.getinfo(name).file_size
                text_bytes += size
                if size > MAX_EPUB_DOCUMENT_BYTES or text_bytes > MAX_EPUB_TEXT_BYTES:
                    raise ValueError('This EPUB contains too much text or markup in one section. Split its long sections and try again.')
                return archive.read(name)
            names = set(archive.namelist())
            if 'META-INF/encryption.xml' in names:
                enc = ET.fromstring(read_text('META-INF/encryption.xml'))
                algorithms = [e.attrib.get('Algorithm', '') for e in enc.iter() if e.tag.endswith('EncryptionMethod')]
                if any(a not in {'http://www.idpf.org/2008/embedding', 'http://ns.adobe.com/pdf/enc#RC'} for a in algorithms):
                    raise ValueError('This book is encrypted. Import a DRM-free EPUB.')
            container = ET.fromstring(read_text('META-INF/container.xml'))
            rootfile = next(e.attrib['full-path'] for e in container.iter() if e.tag.endswith('rootfile'))
            opf = ET.fromstring(read_text(rootfile))
            ns = {'o': 'http://www.idpf.org/2007/opf', 'dc': 'http://purl.org/dc/elements/1.1/'}
            # Match the PDF import: collapse whitespace, fall back when the
            # element is empty, and cap metadata so one hostile header cannot
            # bloat the stored record, exports, or filenames.
            title = ' '.join((opf.findtext('.//dc:title', namespaces=ns) or 'Untitled book').split())[:500] or 'Untitled book'
            author = ' '.join((opf.findtext('.//dc:creator', namespaces=ns) or 'Unknown author').split())[:500] or 'Unknown author'
            manifest = {e.attrib['id']: e.attrib for e in opf.findall('.//o:manifest/o:item', ns)}
            chapters = []
            for ref in opf.findall('.//o:spine/o:itemref', ns):
                if ref.attrib.get('linear') == 'no':
                    continue
                item = manifest.get(ref.attrib['idref'], {})
                if item.get('media-type') not in {'application/xhtml+xml', 'text/html'}:
                    continue
                href = posixpath.normpath(posixpath.join(posixpath.dirname(rootfile), unquote(item['href'].split('#')[0])))
                soup = BeautifulSoup(read_text(href), 'html.parser')
                for el in soup(['script', 'style', 'nav', 'noscript', 'svg']):
                    el.decompose()
                heading = soup.find(HEADING_TAG) or soup.title
                label = heading.get_text(' ', strip=True) if heading else f'Section {len(chapters)+1}'
                body = soup.body or soup
                blocks = body.find_all(['p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'blockquote', 'pre'])
                # Leaf blocks avoid duplicating nested paragraphs in lists and quotations.
                paragraphs = [' '.join(b.get_text(' ', strip=True).split()) for b in blocks if not b.find(['p', 'li', 'blockquote'])]
                paragraphs = [p for p in paragraphs if p]
                if not paragraphs:
                    paragraphs = [' '.join(body.get_text(' ', strip=True).split())]
                text = '\n\n'.join(paragraphs).strip()
                if text:
                    chapters.append({'title': label[:200], 'text': text, 'href': href})
            if not chapters:
                raise ValueError('No readable text found in the EPUB.')
            return {'id': uuid.uuid4().hex, 'title': title, 'author': author, 'chapters': chapters, 'highlights': []}
    except (zipfile.BadZipFile, ET.ParseError, KeyError, StopIteration) as exc:
        raise ValueError('Invalid EPUB: its package or reading order could not be read.') from exc

def parse_document(raw, filename=''):
    """Sniff the actual content, rather than trusting upload MIME types."""
    source = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    size = source.seek(0, io.SEEK_END)
    source.seek(0)
    head = source.read(1024)
    source.seek(0)
    is_pdf = b'%PDF-' in head or filename.lower().endswith('.pdf')
    limit = MAX_PDF_UPLOAD_BYTES if is_pdf else MAX_EPUB_UPLOAD_BYTES
    if size > limit:
        raise HTTPException(413, f'Please use {"a PDF of 50 MB" if is_pdf else "an EPUB of 500 MB"} or smaller.')
    if is_pdf:
        try:
            result = subprocess.run([sys.executable, str(ROOT / 'pdf_import.py'), filename],
                                    **({'input': raw} if isinstance(raw, bytes) else {'stdin': source}),
                                    capture_output=True, timeout=120)
            if result.returncode:
                raise ValueError('PDF import could not finish. Try a smaller PDF or export a fresh copy.')
            payload = json.loads(result.stdout)
            if 'error' in payload:
                raise ValueError(payload['error'])
            return payload['book']
        except subprocess.TimeoutExpired as exc:
            raise ValueError('This PDF took too long to read. Split it into smaller PDFs and try again.') from exc
        except (json.JSONDecodeError, KeyError) as exc:
            raise ValueError('This PDF could not be read. Try exporting a fresh copy.') from exc
    if head.startswith(b'PK') or filename.lower().endswith('.epub'):
        return parse_epub(source)
    raise ValueError('Please choose an EPUB or PDF file.')

def audio_progress(book, voice):
    # Hoist the chapter count: the ready shortcut, the completion check,
    # and the result dict below each used to recompute len(book['chapters']),
    # even though the chapter list does not change during a progress poll.
    chapter_count = len(book['chapters'])
    if book.get('publicationRequired') and voice == book.get('voice', 'am_michael') and publication_path(book).exists():
        return {'percent': 100, 'complete': chapter_count, 'total': chapter_count,
                'state': 'ready', 'voice': voice, 'failed': 0, 'retrying': 0}
    total = sum(len(c['text']) for c in book['chapters'])
    generated = 0
    complete = 0
    # Count the failure states and track which states are present in this
    # single pass: the state selection and the failed/retrying counts below
    # used to rescan the per-chapter state list six times per progress poll.
    failed = retrying = 0
    seen = set()
    # Hoist the book directory: the per-chapter completion check used to
    # re-validate the book id and rebuild both artifact paths (via string
    # concatenation) for every chapter on every progress poll, even though
    # the book never moves while its progress is being read.
    book_dir = folder(book['id'])
    for index, chapter in enumerate(book['chapters']):
        if (book_dir / f'{index}-{voice}.json').exists() and (book_dir / f'{index}-{voice}.wav').exists():
            complete += 1
            generated += len(chapter['text'])
        else:
            job = jobs.get(f"{book['id']}:{index}:{voice}", {})
            state = job.get('state', 'idle')
            seen.add(state)
            if state == 'error':
                failed += 1
            elif state == 'retrying':
                retrying += 1
            if state == 'working':
                generated += len(chapter['text']) * min(99, max(0, job.get('progress', 0))) / 100
    ready = complete == chapter_count
    state = ('ready' if ready else 'working' if 'working' in seen else
             'queued' if 'queued' in seen else 'retrying' if 'retrying' in seen else
             'error' if 'error' in seen else 'idle')
    return {'percent': 100 if ready else min(99, int(100 * generated / max(1, total))),
            'complete': complete, 'total': chapter_count, 'state': state,
            'voice': voice, 'failed': failed, 'retrying': retrying}

def publication_path(book):
    return folder(book['id']) / f"narrated-{book.get('voice', 'am_michael')}.epub"


def publication_status(book):
    path = publication_path(book)
    if path.exists():
        return {'state': 'ready', 'percent': 100, 'format': 'epub3', 'version': narrated_epub.VERSION,
                'voice': book.get('voice', 'am_michael'), 'bytes': path.stat().st_size}
    job = publication_jobs.get(book['id'])
    if job and job.get('state') != 'ready':
        return dict(job)
    progress = audio_progress(book, book.get('voice', 'am_michael'))
    return {'state': 'preparing', 'percent': progress['percent'], 'format': 'epub3',
            'audio': progress, 'message': 'The book opens when its narrated EPUB is complete.'}


def publication_record(book_id, state):
    publication_jobs[book_id] = state
    temp = folder(book_id) / 'publication.tmp'
    temp.write_text(json.dumps(state))
    temp.replace(folder(book_id) / 'publication.json')


def build_publication(book_id):
    temp = None
    try:
        # Hoist the book paths: the cancel guard below runs on every progress/
        # cancel probe while the narrated EPUB is assembled, and used to
        # re-validate the book id and rebuild the paths each time, even though
        # the book never moves while it is being packaged.
        book_dir = folder(book_id)
        book_path = book_dir / 'book.json'
        with lock:
            book = load(book_id)
            if stopping.is_set(): return
            publication_record(book_id, {'state': 'packaging', 'percent': 0, 'format': 'epub3'})
        temp = book_dir / f"narrated-{book.get('voice', 'am_michael')}.partial.epub"
        def cancelled():
            return stopping.is_set() or not book_path.exists()
        def progress(percent):
            with lock:
                if not cancelled():
                    publication_record(book_id, {'state': 'packaging', 'percent': percent, 'format': 'epub3'})
        narrated_epub.build(book, book_dir, temp, progress, cancelled)
        with lock:
            if cancelled(): return
            if narrated_epub.signature(load(book_id)) != narrated_epub.signature(book):
                raise RuntimeError('Book changed while its narrated EPUB was being created')
            temp.replace(publication_path(book))
            publication_record(book_id, publication_status(book))
            logger.info('Narrated EPUB ready for %s', book_id)
    except InterruptedError:
        pass  # Restart scans all incomplete publications again.
    except Exception as exc:
        logger.exception('Could not package narrated EPUB for %s', book_id)
        with lock:
            if not stopping.is_set() and book_path.exists():
                publication_record(book_id, {'state': 'retrying', 'percent': 0, 'format': 'epub3',
                                             'retryAt': time.time() + 60, 'message': 'Book assembly was interrupted. Retrying automatically.',
                                             'lastError': str(exc)[:1000]})
    finally:
        if temp: temp.unlink(missing_ok=True)


def queue_publication(book):
    with lock:
        if stopping.is_set() or not book.get('publicationRequired') or publication_path(book).exists(): return
        state = publication_jobs.get(book['id'], {})
        if state.get('state') in {'packaging', 'queued'} or state.get('retryAt', 0) > time.time(): return
        if audio_progress(book, book.get('voice', 'am_michael'))['state'] != 'ready': return
        publication_record(book['id'], {'state': 'queued', 'percent': 0, 'format': 'epub3'})
        publication_executor.submit(build_publication, book['id'])


def migrate_publications():
    """Durable, idempotent migration of every existing book, including archives."""
    for path in DATA.glob('*/book.json'):
        with lock:
            if not path.exists(): continue
            book = load(path.parent.name)
            if not book.get('publicationRequired'):
                backup = DATA / 'backups' / 'epub3-migration'
                backup.mkdir(parents=True, exist_ok=True)
                dest = backup / f"{book['id']}.json"
                if not dest.exists(): shutil.copy2(path, dest)
                book['publicationRequired'] = True
                book.setdefault('voice', 'am_michael')
                save(book)
            # An interrupted assembly is safe to start again. Completed narration
            # is left intact; only missing audio is queued.
            if publication_path(book).exists(): continue
            if book['id'] not in publication_jobs:
                try:
                    saved = json.loads((path.parent / 'publication.json').read_text())
                    if saved.get('state') == 'retrying': publication_jobs[book['id']] = saved
                except (FileNotFoundError, ValueError): pass
            for chapter in range(len(book['chapters'])):
                generate(book['id'], Generate(chapter=chapter, voice=book['voice']))
            queue_publication(book)


def reader_book(book):
    if not book.get('publicationRequired'):
        return book
    publication = publication_status(book)
    if publication['state'] != 'ready':
        return {**{k: v for k, v in book.items() if k not in {'chapters', 'highlights'}},
                'chapters': [], 'highlights': [], 'publication': publication,
                'audioProgress': audio_progress(book, book.get('voice', 'am_michael'))}
    contents = narrated_epub.read_book(*narrated_epub.package_key(publication_path(book)))
    return {**contents, 'highlights': book['highlights'], 'archived': book.get('archived', False),
            'publicationRequired': True, 'publication': publication}


@app.get('/api/books/{book_id}/publication')
def publication(book_id: str):
    return publication_status(load(book_id))


@app.get('/api/books/{book_id}/narrated.epub')
def download_publication(book_id: str):
    book = load(book_id)
    if not publication_path(book).exists():
        raise HTTPException(409, 'Your narrated EPUB is still being prepared.')
    filename = UNSAFE_FILENAME_CHARS.sub('', book['title'])[:120].strip() or 'Narrated book'
    return FileResponse(publication_path(book), media_type='application/epub+zip', filename=filename + '.epub')


@app.get('/api/books')
def books(voice: str | None = None, active_book: str | None = None):
    if voice is not None and voice not in VOICES:
        raise HTTPException(400, 'Invalid voice')
    result = []
    for p in DATA.glob('*/book.json'):
        try:
            b = load(p.parent.name)
        except (FileNotFoundError, HTTPException):
            continue
        selected_voice = voice if voice and b['id'] == active_book else b.get('voice', 'am_michael')
        result.append({'id': b['id'], 'title': b['title'], 'author': b['author'],
                       'archived': b.get('archived', False), 'audioProgress': audio_progress(b, selected_voice),
                       **({'importGroup': b['importGroup']} if b.get('importGroup') else {}),
                       **({'publication': publication_status(b)} if b.get('publicationRequired') else {})})
    return epub_parts.ordered_parts(result)

@app.post('/api/books')
async def upload(file: UploadFile = File(...), voice: str = Form(DEFAULT_IMPORT_VOICE)):
    if voice not in VOICES:
        raise HTTPException(400, 'Invalid voice')
    # UploadFile already spools large requests to disk. Keep parsing and copying
    # there, and off the event loop, rather than allocating the entire book.
    return await run_in_threadpool(import_uploaded_document, file.file, file.filename or '', voice)

def import_uploaded_document(source, filename, voice):
    try:
        book = parse_document(source, filename)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    parts = epub_parts.split_book(book)
    # Stage all parts before publishing any of them. A parse/copy failure must
    # never leave half an import in the library or start partial narration.
    with tempfile.TemporaryDirectory(prefix='.import-', dir=DATA) as staging:
        staged = Path(staging)
        for part in parts:
            part.update(voice=voice, publicationRequired=True)
            directory = staged / part['id']
            directory.mkdir()
            if len(parts) > 1:
                epub_parts.write_source(part, directory / 'source.epub')
            (directory / 'book.json').write_text(json.dumps(part, ensure_ascii=False))
        source.seek(0)
        original = 'original.epub' if len(parts) > 1 else ('source.pdf' if book.get('sourceFormat') == 'pdf' else 'source.epub')
        with (staged / parts[0]['id'] / original).open('wb') as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        with lock:
            published = []
            try:
                for part in parts:
                    destination = folder(part['id'])
                    if destination.exists():
                        raise FileExistsError('An import with this identity already exists.')
                    (staged / part['id']).rename(destination)
                    published.append(destination)
            except BaseException:
                for destination in published:
                    shutil.rmtree(destination)
                raise
            for part in parts:
                for index in range(len(part['chapters'])):
                    generate(part['id'], Generate(chapter=index, voice=voice))
    result = reader_book(parts[0])
    if len(parts) > 1:
        result['importedParts'] = [{'id': part['id'], 'title': part['title']} for part in parts]
    return result

def demo():
    for p in DATA.glob('*/book.json'):
        b = json.loads(p.read_text())
        if b.get('demo'):
            return reader_book(b)
    book = {'id': uuid.uuid4().hex, 'demo': True, 'title': 'The Art of Paying Attention', 'author': 'A Margin sample', 'chapters': [{'title': '1. A little room for an idea', 'href': 'sample.xhtml', 'text': 'We often think of reading as a quiet activity, something that happens in a comfortable chair with a book balanced on our knees. But a book can also follow us into the world. It can walk beside us on an empty street, keep us company while we wash the dishes, or fill the small spaces between one part of a day and the next.\n\nListening changes the shape of attention. A sentence arrives at its own pace. We cannot glance ahead to the end of the page. Instead, we follow the voice, and sometimes a thought catches us by surprise. We want to stop it from disappearing. We want to put a small mark beside it and say: this is something I would like to remember.\n\nThe useful thing about a highlight is not its color. It is the decision behind it. Out of all the words passing through our day, we have chosen a few to keep. Perhaps they describe a feeling we have never managed to name. Perhaps they disagree with something we were certain about. Perhaps they simply make us curious.\n\nThere is no need to collect every good sentence. A handful of passages, revisited slowly, can become a conversation with our future selves. When we return to them, we discover not only what the author was saying, but what we were ready to hear.\n\nSo give an idea a little room. Listen to the words that came before it, and the words that follow. Keep the context along with the spark. Then continue walking, knowing that the thought will be there when you come back.'}], 'highlights': []}
    with lock:
        save(book)
    return book

@app.post('/api/demo')
def import_demo():
    book = demo()
    with lock:
        book = load(book['id'])
        book['publicationRequired'] = True
        book.setdefault('voice', DEFAULT_IMPORT_VOICE)
        save(book)
        for chapter in range(len(book['chapters'])):
            generate(book['id'], Generate(chapter=chapter, voice=book['voice']))
        queue_publication(book)
    return reader_book(book)

class ArchiveBook(BaseModel):
    archived: bool

@app.patch('/api/books/{book_id}')
def archive_book(book_id: str, req: ArchiveBook):
    with lock:
        b = load(book_id)
        b['archived'] = req.archived
        save(b)
    return {'id': book_id, 'archived': req.archived}

@app.delete('/api/books/{book_id}')
def delete_book(book_id: str):
    with lock:
        load(book_id)
        shutil.rmtree(folder(book_id))
        publication_jobs.pop(book_id, None)
        for key in list(jobs):
            if key.startswith(book_id + ':'):
                jobs.pop(key, None)
    return {'ok': True}

def update_job(book_id, key, value):
    # Deleted books must never be recreated by an in-flight speech task.
    with lock:
        if not (folder(book_id) / 'book.json').exists():
            return False
        jobs[key] = value
        return True

@app.get('/api/books/{book_id}')
def book_detail(book_id: str, request: Request):
    with lock:
        b = load(book_id)
        path = folder(book_id)
        key = ('book', str(path), file_key(path/'book.json'), file_key(path/'highlights.json'), file_key(publication_path(b)))
    if b.get('publicationRequired') and not publication_path(b).exists():
        return JSONResponse(reader_book(b))
    return cached_json_response(key, lambda: reader_book(b), request)

def artifact(book_id, chapter, voice):
    b = load(book_id)
    if chapter < 0 or chapter >= len(b['chapters']) or voice not in VOICES:
        raise HTTPException(400, 'Invalid chapter or voice')
    return folder(book_id) / f'{chapter}-{voice}'

class Generate(BaseModel):
    chapter: int = Field(ge=0)
    voice: str = 'am_michael'

def audio_plan(book_id):
    """Only unfinished, explicitly requested chapter/voice pairs are retained."""
    path = folder(book_id) / 'audio-jobs.json'
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}

def save_audio_plan(book_id, plan):
    # Caller holds lock, also used by deletion and highlight writes.
    if not (folder(book_id) / 'book.json').exists():
        return
    temp = folder(book_id) / 'audio-jobs.tmp'
    temp.write_text(json.dumps(plan))
    temp.replace(folder(book_id) / 'audio-jobs.json')

def retry_delay(failures):
    return min(900, 30 * 2 ** min(max(0, failures - 1), 5))

def retry_status(saved):
    return {'state': 'retrying', 'progress': 0,
            'failures': saved['failures'], 'retryAt': saved['retryAt'],
            'lastError': saved.get('lastError', ''),
            'message': 'Audio was interrupted. Retrying automatically.'}

def retry_failed_audio(book_id, chapter, voice, key, exc):
    with lock:
        if stopping.is_set() or not (folder(book_id) / 'book.json').exists():
            return
        plan = audio_plan(book_id)
        item = f'{chapter}:{voice}'
        failures = plan.get(item, {}).get('failures', 0) + 1
        saved = {'failures': failures, 'retryAt': time.time() + retry_delay(failures),
                 'lastError': str(exc)[:1000]}
        jobs[key] = retry_status(saved)
        plan[item] = saved
        try:
            save_audio_plan(book_id, plan)
        except OSError:
            # A full disk must not stop in-memory retries either.
            logger.exception('Could not persist audio retry for %s', key)

def run_due_retries():
    with lock:
        for key, job in list(jobs.items()):
            if stopping.is_set():
                return
            if job.get('state') != 'retrying' or job['retryAt'] > time.time():
                continue
            book_id, chapter, voice = key.split(':')
            if not (folder(book_id) / 'book.json').exists():
                jobs.pop(key, None)
                continue
            generate(book_id, Generate(chapter=int(chapter), voice=voice))

def retry_loop():
    while not stopping.wait(2):
        try:
            audio_process.release_idle()
            run_due_retries()
            for path in DATA.glob('*/book.json'):
                try:
                    queue_publication(load(path.parent.name))
                except HTTPException:
                    pass
        except Exception:
            logger.exception('Could not queue an audio retry')

def recover_audio_jobs():
    """Restore persisted requests, and migrate unfinished imported books."""
    for path in DATA.glob('*/book.json'):
        try:
            book = json.loads(path.read_text())
            with lock:
                if book.get('publicationRequired') and publication_path(book).exists(): continue
                requests = dict(audio_plan(book['id']))
                # Import has always requested the whole book's original voice.
                # This also recovers older imports whose queue was memory-only.
                if not book.get('demo'):
                    voice = book.get('voice', 'am_michael')
                    for chapter in range(len(book['chapters'])):
                        requests.setdefault(f'{chapter}:{voice}', {})
                for item in requests:
                    chapter, voice = item.split(':')
                    generate(book['id'], Generate(chapter=int(chapter), voice=voice))
        except Exception:
            logger.exception('Could not restore audio requests for %s', path.parent.name)
    # Compatibility with queues saved before automatic recovery was available.
    legacy = DATA / 'restart-queue.json'
    if legacy.exists():
        for item in json.loads(legacy.read_text()):
            if (folder(item['book']) / 'book.json').exists():
                generate(item['book'], Generate(chapter=item['chapter'], voice=item['voice']))
        legacy.unlink()

from audio_alignment import align_token


def synthesize(book_id, chapter, voice, key):
    if parallel_audio:
        return synthesize_in_process(book_id, chapter, voice, key)
    global pipeline
    if stopping.is_set() or not (folder(book_id) / 'book.json').exists():
        return
    # Hoist the book path: the per-chunk deletion guard below used to
    # re-validate the book id and rebuild the path for every pipeline
    # chunk, even though the book never moves while it is being read.
    book_path = folder(book_id) / 'book.json'
    try:
        if not update_job(book_id, key, {'state': 'working', 'progress': 0, 'message': 'Loading Kokoro. First use downloads the voice model.'}):
            return
        import soundfile as sf
        import torch
        from kokoro import KPipeline
        torch.set_num_threads(max(1, min(4, os.cpu_count() or 2)))
        if stopping.is_set():
            return
        if pipeline is None:
            pipeline = KPipeline(lang_code='a', device='cpu', repo_id='hexgrad/Kokoro-82M')
        b = load(book_id)
        text = b['chapters'][chapter]['text']
        base = artifact(book_id, chapter, voice)
        words = []
        cursor = 0
        frames = 0
        # Hoist the progress denominator: it was recomputed as
        # max(1, len(text)) for every pipeline chunk, and the text does
        # not change while generating this chapter.
        text_len = max(1, len(text))
        # Write incrementally so book length does not determine peak audio memory.
        with sf.SoundFile(str(base)+'.partial.wav', mode='w', samplerate=24000, channels=1, subtype='PCM_16') as wav:
            for result in pipeline(text, voice=voice, speed=1, split_pattern=r'\n+'):
                if stopping.is_set() or not book_path.exists():
                    return
                if result.audio is None:
                    continue
                audio = result.audio.cpu().numpy()
                offset = frames / 24000
                for token in result.tokens or []:
                    token_text = token.text
                    start, end = align_token(text, token_text, cursor)
                    if token.start_ts is not None and token.end_ts is not None:
                        words.append({'text': text[start:end], 'charStart': start, 'charEnd': end, 'start': offset + float(token.start_ts), 'end': offset + float(token.end_ts)})
                    cursor = end
                wav.write(audio)
                frames += len(audio)
                if not update_job(book_id, key, {'state': 'working', 'progress': round(cursor/text_len*100), 'message': 'Creating audio and matching the words…'}):
                    return
        if not words or frames == 0:
            raise RuntimeError('No timed speech was produced for this chapter.')
        timing = {'duration': frames/24000, 'words': words, 'voice': voice, 'chapter': chapter}
        with lock:
            if not book_path.exists():
                return
            Path(str(base)+'.partial.json').write_text(json.dumps(timing))
            Path(str(base)+'.partial.wav').replace(str(base)+'.wav')
            Path(str(base)+'.partial.json').replace(str(base)+'.json')
            current_book = load(book_id)
            attach_selection_audio(current_book, chapter, voice, timing)
            save_highlights(current_book)
            jobs[key] = {'state': 'ready', 'progress': 100, 'message': 'Ready to listen'}
            plan = audio_plan(book_id)
            plan.pop(f'{chapter}:{voice}', None)
            save_audio_plan(book_id, plan)
        queue_publication(current_book)
    except Exception as exc:
        logger.exception('Audio attempt failed for %s', key)
        retry_failed_audio(book_id, chapter, voice, key, exc)

def synthesize_in_process(book_id, chapter, voice, key):
    """Only the API process commits book/annotation state; workers own temporary audio."""
    base = None
    try:
        # Hoist the book path: the cancel check below runs on every
        # progress/cancel probe while rendering, and used to re-validate
        # the book id and rebuild the path each time.
        book_path = folder(book_id) / 'book.json'
        if stopping.is_set() or not book_path.exists(): return
        if not update_job(book_id, key, {'state':'working', 'progress':0, 'message':'Loading narrator…'}): return
        book = load(book_id)
        base = artifact(book_id, chapter, voice)
        def cancelled(): return stopping.is_set() or not book_path.exists()
        def progress(percent):
            update_job(book_id, key, {'state':'working', 'progress':percent, 'message':'Creating audio and matching the words…'})
        mapping = audio_process.render(book['chapters'][chapter]['text'], voice, chapter, base, progress, cancelled)
        with lock:
            if cancelled(): return
            Path(str(base)+'.partial.wav').replace(str(base)+'.wav')
            Path(str(base)+'.partial.json').replace(str(base)+'.json')
            current_book = load(book_id)
            attach_selection_audio(current_book, chapter, voice, mapping)
            save_highlights(current_book)
            jobs[key] = {'state':'ready', 'progress':100, 'message':'Ready to listen'}
            plan = audio_plan(book_id); plan.pop(f'{chapter}:{voice}', None); save_audio_plan(book_id, plan)
        queue_publication(current_book)
    except InterruptedError:
        pass  # Durable requests are recovered on restart; deleted books stay deleted.
    except Exception as exc:
        logger.exception('Audio attempt failed for %s', key)
        retry_failed_audio(book_id, chapter, voice, key, exc)
    finally:
        if base:
            Path(str(base)+'.partial.wav').unlink(missing_ok=True)
            Path(str(base)+'.partial.json').unlink(missing_ok=True)

@app.post('/api/books/{book_id}/generate')
def generate(book_id: str, req: Generate):
    base = artifact(book_id, req.chapter, req.voice)
    key = f'{book_id}:{req.chapter}:{req.voice}'
    with lock:
        book = load(book_id)
        if book.get('publicationRequired') and req.voice == book.get('voice', 'am_michael') and publication_path(book).exists():
            return {'state': 'ready'}
        plan = audio_plan(book_id)
        item = f'{req.chapter}:{req.voice}'
        if Path(str(base)+'.json').exists() and Path(str(base)+'.wav').exists():
            if item in plan:
                plan.pop(item)
                save_audio_plan(book_id, plan)
            jobs.pop(key, None)
            return {'state': 'ready'}
        if stopping.is_set():
            raise HTTPException(503, 'Audio will resume after the app restarts.')
        if jobs.get(key, {}).get('state') not in {'queued', 'working'}:
            saved = plan.get(item, {'failures': 0})
            if saved.get('retryAt', 0) > time.time():
                jobs[key] = retry_status(saved)
                return jobs[key]
            plan[item] = saved
            save_audio_plan(book_id, plan)
            jobs[key] = {'state': 'queued', 'progress': 0, 'message': 'Waiting for the audio engine…'}
            executor.submit(synthesize, book_id, req.chapter, req.voice, key)
    return jobs[key]

@app.get('/api/books/{book_id}/audio/{chapter}/{voice}/status')
def status(book_id: str, chapter: int, voice: str):
    base = artifact(book_id, chapter, voice)
    b = load(book_id)
    if b.get('publicationRequired'):
        p = publication_status(b)
        if voice != b.get('voice', 'am_michael'):
            raise HTTPException(400, 'This narrated EPUB uses the voice chosen at import.')
        return {'state': 'ready' if p['state'] == 'ready' else 'preparing', 'publication': p}
    if Path(str(base)+'.json').exists() and Path(str(base)+'.wav').exists():
        return {'state': 'ready'}
    return jobs.get(f'{book_id}:{chapter}:{voice}', {'state': 'idle'})

def timing(book_id: str, chapter: int, voice: str):
    b = load(book_id)
    if b.get('publicationRequired'):
        artifact(book_id, chapter, voice)
        if voice != b.get('voice', 'am_michael') or not publication_path(b).exists():
            raise HTTPException(409, 'Your narrated EPUB is still being prepared.')
        return narrated_epub.read_timing(*narrated_epub.package_key(publication_path(b)), chapter)
    path = Path(str(artifact(book_id, chapter, voice))+'.json')
    if not path.exists():
        raise HTTPException(404, 'Audio not ready')
    return json.loads(path.read_text())

@app.get('/api/books/{book_id}/audio/{chapter}/{voice}/timing')
def timing_response(book_id: str, chapter: int, voice: str, request: Request):
    b = load(book_id)
    base = artifact(book_id, chapter, voice)
    path = publication_path(b) if b.get('publicationRequired') else Path(str(base)+'.json')
    key = ('timing', str(path), file_key(path), chapter, voice)
    return cached_json_response(key, lambda: timing(book_id, chapter, voice), request)

@app.api_route('/api/books/{book_id}/audio/{chapter}/{voice}/file', methods=['GET', 'HEAD'])
def audio_file(book_id: str, chapter: int, voice: str, request: Request):
    b = load(book_id)
    if b.get('publicationRequired'):
        artifact(book_id, chapter, voice)
        path = publication_path(b)
        if voice != b.get('voice', 'am_michael') or not path.exists():
            raise HTTPException(409, 'Your narrated EPUB is still being prepared.')
        offset, size, etag = narrated_epub.audio_member(path, chapter)
        start, end, partial = 0, size - 1, False
        header = request.headers.get('range')
        if request.headers.get('if-range', etag) != etag: header = None
        if header:
            match = BYTE_RANGE.fullmatch(header.strip())
            if not match or not any(match.groups()):
                return Response(status_code=416, headers={'Content-Range': f'bytes */{size}'})
            a, b_range = match.groups()
            start = int(a) if a else max(0, size - int(b_range))
            end = min(size - 1, int(b_range)) if a and b_range else size - 1
            if start >= size or start > end:
                return Response(status_code=416, headers={'Content-Range': f'bytes */{size}'})
            partial = True
        headers = {'Accept-Ranges': 'bytes', 'Content-Length': str(end - start + 1), 'ETag': etag,
                   'Cache-Control': 'private, max-age=31536000, immutable', 'Content-Type': 'audio/mp4'}
        if partial: headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        if request.method == 'HEAD': return Response(status_code=206 if partial else 200, headers=headers)
        return StreamingResponse(narrated_epub.audio_chunks(path, offset, start, end), status_code=206 if partial else 200, headers=headers)
    path = Path(str(artifact(book_id, chapter, voice))+'.wav')
    if not path.exists():
        raise HTTPException(404, 'Audio not ready')
    return FileResponse(path, media_type='audio/wav')

class Capture(Generate):
    at: float = Field(ge=0, allow_inf_nan=False)

def select_window(timing, at, text=None):
    if at > timing['duration'] + .1:
        raise HTTPException(400, 'Position exceeds chapter duration')
    start, end = max(0, at-15), min(timing['duration'], at+15)
    mapped = timing['words']
    words = mapped[bisect_right(mapped, start, key=lambda w: w['end']):bisect_left(mapped, end, key=lambda w: w['start'])]
    if not words:
        raise HTTPException(400, 'No spoken words in this interval')
    first, last = words[0]['charStart'], words[-1]['charEnd']
    if text is not None:
        # Expand the original interval to every paragraph it intersects.
        boundary = text.rfind('\n\n', 0, first)
        first = boundary + 2 if boundary >= 0 else 0
        boundary = text.find('\n\n', last)
        last = boundary if boundary >= 0 else len(text)
        paragraph_words = mapped[bisect_right(mapped, first, key=lambda w: w['charEnd']):bisect_left(mapped, last, key=lambda w: w['charStart'])]
        start = max(0, min(start, paragraph_words[0]['start']))
        end = min(timing['duration'], max(end, paragraph_words[-1]['end']))
    return start, end, first, last

@app.get('/api/books/{book_id}/highlights')
def highlights(book_id: str):
    return JSONResponse({'highlights': load(book_id)['highlights']})

class SyncedSelection(BaseModel):
    model_config = {'extra': 'forbid'}
    operation_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    chapter: int = Field(ge=0, strict=True)
    char_start: int = Field(ge=0, strict=True)
    char_end: int = Field(ge=0, strict=True)
    note: str = Field(default='', max_length=10000)

@app.post('/api/books/{book_id}/highlights/sync')
def sync_selection(book_id: str, req: SyncedSelection):
    """Commit an offline capture and its receipt together, once, even after deletion.

    The native outbox retries the same operation ID after a lost response. Keeping
    receipts in the atomic annotation file prevents deleted highlights returning.
    """
    with lock:
        b = load(book_id)
        path = folder(book_id) / 'highlights.json'
        saved = json.loads(path.read_text()) if path.exists() else []
        if isinstance(saved, dict) and req.operation_id in saved.get('receipts', []):
            return {'highlights': b['highlights']}
        if req.chapter >= len(b['chapters']): raise HTTPException(400, 'Invalid section')
        text = b['chapters'][req.chapter]['text']
        if req.char_start >= req.char_end or req.char_end > len(text) or not text[req.char_start:req.char_end].strip():
            raise HTTPException(400, 'Select a passage within this chapter.')
        voice = b.get('voice', 'am_michael')
        span = selection_audio_range(timing(book_id, req.chapter, voice), req.char_start, req.char_end)
        b['highlights'].append({'id': uuid.uuid4().hex, 'chapter': req.chapter, 'voice': voice,
                               'charStart': req.char_start, 'charEnd': req.char_end,
                               'text': text[req.char_start:req.char_end], 'note': req.note,
                               'created': datetime.now(timezone.utc).isoformat(), 'source': 'text', **span})
        consolidate_highlights(b)
        save_highlights(b, receipt=req.operation_id)
        return {'highlights': b['highlights']}

class ReadingState(BaseModel):
    model_config = {'extra': 'forbid', 'allow_inf_nan': False}
    chapter: int = Field(ge=0, strict=True)
    time: float = Field(ge=0, le=10_000_000)
    voice: str = 'am_michael'
    percent: float = Field(ge=0, le=100)
    lastPlayed: float = Field(ge=0)
    updatedAt: float = Field(gt=0)
    speed: float = Field(default=1, ge=.5, le=3)

def reading_state(book_id):
    path = folder(book_id) / 'reading-state.json'
    return json.loads(path.read_text()) if path.exists() else None

@app.get('/api/reading-state')
def reading_states():
    with lock:
        return {p.parent.name: json.loads(p.read_text()) for p in DATA.glob('*/reading-state.json')
                if (p.parent/'book.json').exists()}

@app.put('/api/books/{book_id}/reading-state')
def update_reading_state(book_id: str, req: ReadingState):
    with lock:
        b = load(book_id)
        if req.chapter >= len(b['chapters']) or req.voice not in VOICES:
            raise HTTPException(400, 'Invalid section or voice')
        if max(req.updatedAt, req.lastPlayed) > time.time()*1000 + 300_000:
            raise HTTPException(400, 'Check this device’s clock before syncing.')
        previous = reading_state(book_id)
        if previous and previous['updatedAt'] >= req.updatedAt: return previous
        value = req.model_dump()
        temp = folder(book_id) / 'reading-state.tmp'
        temp.write_text(json.dumps(value, allow_nan=False))
        temp.replace(folder(book_id) / 'reading-state.json')
        return value

@app.post('/api/books/{book_id}/highlights')
def capture(book_id: str, req: Capture):
    t = timing(book_id, req.chapter, req.voice)
    with lock:
        b = load(book_id)
        start, end, first, last = select_window(t, req.at, b['chapters'][req.chapter]['text'])
        h = {'id': uuid.uuid4().hex, 'chapter': req.chapter, 'voice': req.voice, 'start': start, 'end': end, 'charStart': first, 'charEnd': last, 'text': b['chapters'][req.chapter]['text'][first:last], 'note': '', 'created': datetime.now(timezone.utc).isoformat()}
        h = store_highlight(b, h)
    return h

class TextSelection(Generate):
    model_config = {'extra': 'forbid'}
    char_start: int = Field(ge=0, strict=True)
    char_end: int = Field(ge=0, strict=True)

def selection_audio_range(t, first, last):
    mapped = t['words']
    words = mapped[bisect_right(mapped, first, key=lambda w: w['charEnd']):bisect_left(mapped, last, key=lambda w: w['charStart'])]
    if not words:
        return {'start': None, 'end': None}
    start, end = max(0, words[0]['start']), min(t['duration'], words[-1]['end'])
    return {'start': start, 'end': end} if end > start else {'start': None, 'end': None}

def attach_selection_audio(b, chapter, voice, t):
    for h in b['highlights']:
        if h['chapter'] == chapter and h['voice'] == voice and h.get('start') is None:
            h.update(selection_audio_range(t, h['charStart'], h['charEnd']))

@app.post('/api/books/{book_id}/highlights/selection')
def highlight_selection(book_id: str, req: TextSelection):
    base = artifact(book_id, req.chapter, req.voice)
    with lock:
        b = load(book_id)
        text = b['chapters'][req.chapter]['text']
        first, last = req.char_start, req.char_end
        if first >= last or last > len(text) or not text[first:last].strip():
            raise HTTPException(400, 'Select a passage within this chapter.')
        # Exact text selection, including partial words; audio includes the overlapping spoken words.
        h = {'id': uuid.uuid4().hex, 'chapter': req.chapter, 'voice': req.voice,
             'charStart': first, 'charEnd': last, 'text': text[first:last],
             'start': None, 'end': None, 'source': 'text', 'note': '',
             'created': datetime.now(timezone.utc).isoformat()}
        timing_file = Path(str(base)+'.json')
        if b.get('publicationRequired') and publication_path(b).exists() and req.voice == b.get('voice', 'am_michael'):
            h.update(selection_audio_range(timing(book_id, req.chapter, req.voice), first, last))
        elif timing_file.exists() and Path(str(base)+'.wav').exists():
            h.update(selection_audio_range(json.loads(timing_file.read_text()), first, last))
        h = store_highlight(b, h)
    return h

class HighlightEdit(BaseModel):
    model_config = {'extra': 'forbid'}
    note: str | None = Field(default=None, max_length=10000)
    start_word: int | None = Field(default=None, ge=0, strict=True)
    end_word: int | None = Field(default=None, ge=0, strict=True)

def edited_range(timing, first, last):
    words = timing['words']
    if first > last or last >= len(words):
        raise HTTPException(400, 'Choose a start word before or at the end word, within this chapter.')
    start = max(0, words[first]['start'])
    end = min(timing['duration'], words[last]['end'])
    if end <= start:
        raise HTTPException(400, 'Select at least one spoken word.')
    return {'start': start, 'end': end, 'charStart': words[first]['charStart'], 'charEnd': words[last]['charEnd']}

@app.patch('/api/books/{book_id}/highlights/{highlight_id}')
def edit_highlight(book_id: str, highlight_id: str, req: HighlightEdit):
    with lock:
        b = load(book_id)
        h = next((h for h in b['highlights'] if h['id'] == highlight_id), None)
        if h is None:
            raise HTTPException(404, 'Highlight not found')
        if not req.model_fields_set:
            raise HTTPException(400, 'Choose a range or note to update.')
        updates = {}
        if 'note' in req.model_fields_set:
            if req.note is None:
                raise HTTPException(400, 'Note must be text.')
            updates['note'] = req.note
        if {'start_word', 'end_word'} & req.model_fields_set:
            if req.start_word is None or req.end_word is None:
                raise HTTPException(400, 'Both start and end words are required.')
            t = timing(book_id, h['chapter'], h['voice'])
            updates.update(edited_range(t, req.start_word, req.end_word))
            updates['text'] = b['chapters'][h['chapter']]['text'][updates['charStart']:updates['charEnd']]
        h.update(updates)
        merged = consolidate_highlights(b)
        save_highlights(b)
    return highlight_result(b, highlight_id, merged)

@app.delete('/api/books/{book_id}/highlights/{highlight_id}')
def delete_highlight(book_id: str, highlight_id: str):
    with lock:
        b = load(book_id)
        b['highlights'] = [h for h in b['highlights'] if h['id'] != highlight_id]
        save_highlights(b)
    return {'ok': True}

@app.get('/api/books/{book_id}/highlights/{highlight_id}/clip')
def clip(book_id: str, highlight_id: str):
    import soundfile as sf
    b = load(book_id)
    h = next((h for h in b['highlights'] if h['id'] == highlight_id), None)
    if h is None:
        raise HTTPException(404, 'Highlight not found')
    if h.get('start') is None or h.get('end') is None:
        raise HTTPException(409, 'Audio is not ready for this highlight yet.')
    if b.get('publicationRequired'):
        if not publication_path(b).exists():
            raise HTTPException(409, 'Your narrated EPUB is still being prepared.')
        try:
            data = narrated_epub.clip_audio(publication_path(b), h['chapter'], h['start'], h['end'])
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(503, 'The clip could not be exported. Please try again.') from exc
        return Response(data, media_type='audio/wav', headers={'Content-Disposition': 'attachment; filename="highlight.wav"'})
    path = str(artifact(book_id, h['chapter'], h['voice']))+'.wav'
    with sf.SoundFile(path) as source:
        source.seek(round(h['start']*source.samplerate))
        samples = source.read(round((h['end']-h['start'])*source.samplerate))
        out = io.BytesIO()
        sf.write(out, samples, source.samplerate, format='WAV', subtype='PCM_16')
    return Response(out.getvalue(), media_type='audio/wav', headers={'Content-Disposition': 'attachment; filename="highlight.wav"'})

def spreadsheet_cell(value):
    """Keep formulas literal without changing the machine-readable Readwise export."""
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


@app.get('/api/books/{book_id}/export/{kind}')
def export(book_id: str, kind: str):
    import html
    b = load(book_id)
    def location(h):
        audio = f"{h['start']:.1f}–{h['end']:.1f}s" if h.get('start') is not None and h.get('end') is not None else 'Audio not ready'
        chapter = b['chapters'][h['chapter']]
        pages = [p['number'] for p in chapter.get('pages', []) if p['charEnd'] > h['charStart'] and p['charStart'] < h['charEnd']]
        source = 'EPUB'
        if pages:
            label = f'PDF page {pages[0]}' if pages[0] == pages[-1] else f'PDF pages {pages[0]}–{pages[-1]}'
            source = label + ' · Text'
        return f"{chapter['title']} · {audio} · {source} characters {h['charStart']}–{h['charEnd']}"
    if kind in {'csv', 'csv-spreadsheet'}:
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        writer.writerow(['Highlight', 'Title', 'Author', 'Note', 'Location', 'Date'])
        for h in b['highlights']:
            row = [h['text'], b['title'], b['author'], '\n'.join(filter(None,[h['note'], location(h)])), h['charStart'], h['created']]
            if kind == 'csv-spreadsheet':
                row = [spreadsheet_cell(value) for value in row]
            writer.writerow(row)
        filename = 'spreadsheet-highlights.csv' if kind == 'csv-spreadsheet' else 'readwise-highlights.csv'
        return Response('\ufeff'+out.getvalue(), media_type='text/csv', headers={'Content-Disposition': f'attachment; filename="{filename}"'})
    if kind == 'md':
        # Escape user text so imported Markdown stays literal and cannot embed remote images.
        def md(value):
            return MARKDOWN_ESCAPE.sub(r'\\\1', value)
        parts = [f"# {md(b['title'])} — Highlights", md(b['author'])]
        for h in b['highlights']:
            parts.extend([f"## {md(location(h))}", '> ' + md(h['text']).replace('\n', '\n> '), md(h['note'])])
        return Response('\n\n'.join(parts), media_type='text/markdown', headers={'Content-Disposition': 'attachment; filename="reader-highlights.md"'})
    if kind == 'html':
        e = html.escape
        content = f'<!doctype html><html><head><meta charset="utf-8"><title>{e(b["title"])} — Highlights</title></head><body><h1>{e(b["title"])} — Highlights</h1><p>{e(b["author"])}</p>'
        for h in b['highlights']:
            content += f'<section><h2>{e(location(h))}</h2><blockquote>{e(h["text"])}</blockquote><p>{e(h["note"])}</p></section>'
        return Response(content+'</body></html>', media_type='text/html', headers={'Content-Disposition': 'attachment; filename="reader-highlights.html"'})
    raise HTTPException(404)

# ---- Feeds: follow RSS/Atom sources and turn entries into library books ----

class FeedAddress(BaseModel):
    model_config = {'extra': 'forbid'}
    url: str = Field(min_length=1, max_length=2000)

class FeedImport(BaseModel):
    model_config = {'extra': 'forbid'}
    voice: str = DEFAULT_IMPORT_VOICE

def feed_summary(feed):
    imported = feed.get('imported', {})
    items = []
    for item in feed.get('items', []):
        book_id = imported.get(item['id'])
        if book_id and not (folder(book_id) / 'book.json').exists():
            book_id = None
        job = None if book_id else feed_jobs.get((feed['id'], item['id']))
        items.append({**item, 'audio': bool(item.get('audio')),
                      **({'bookId': book_id} if book_id else {}), **({'job': job} if job else {})})
    return {'id': feed['id'], 'url': feed['url'], 'title': feed.get('title', ''), 'link': feed.get('link', ''),
            'refreshedAt': feed.get('refreshedAt', 0), 'error': feed.get('error', ''), 'items': items}

def find_feed(store, feed_id):
    feed = next((f for f in store['feeds'] if f['id'] == feed_id), None) if BOOK_ID.fullmatch(feed_id) else None
    if feed is None:
        raise HTTPException(404, 'Feed not found')
    return feed

def store_feed_items(feed, parsed):
    feed.update(title=parsed['title'], link=parsed['link'], refreshedAt=time.time(), error='',
                items=[feeds.public_item(item) for item in parsed['items']])

@app.get('/api/feeds')
def list_feeds():
    with lock:
        store = feeds.load_store(DATA)
        return {'feeds': [feed_summary(f) for f in store['feeds']], 'podcastSetup': feeds.podcast_support()}

@app.post('/api/feeds')
def add_feed(req: FeedAddress):
    try:
        url, parsed = feeds.subscribe(req.url)
    except feeds.FeedError as exc:
        raise HTTPException(400, str(exc))
    with lock:
        store = feeds.load_store(DATA)
        feed = next((f for f in store['feeds'] if f['url'] == url), None)
        if feed is None:
            if len(store['feeds']) >= feeds.MAX_FEEDS:
                raise HTTPException(400, f'Unfollow a feed first; Margin keeps up to {feeds.MAX_FEEDS}.')
            feed = {'id': uuid.uuid4().hex, 'url': url, 'added': time.time(), 'imported': {}}
            store['feeds'].insert(0, feed)
        store_feed_items(feed, parsed)
        feeds.save_store(DATA, store)
        return feed_summary(feed)

@app.post('/api/feeds/refresh')
def refresh_feeds(feed: str | None = None):
    """Refresh one feed now, or every feed not checked in the last half hour."""
    with lock:
        store = feeds.load_store(DATA)
        if feed is not None:
            targets = [find_feed(store, feed)]
        else:
            targets = [f for f in store['feeds'] if time.time() - f.get('refreshedAt', 0) > 1800]
        targets = [(f['id'], f['url']) for f in targets]
    def read(target):
        try:
            return target[0], feeds.refresh(target[1]), ''
        except feeds.FeedError as exc:
            return target[0], None, str(exc)
        except Exception:
            logger.exception('Could not refresh feed %s', target[0])
            return target[0], None, 'This feed could not be read.'
    if targets:
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(read, targets))
        with lock:
            store = feeds.load_store(DATA)
            for feed_id, parsed, error in results:
                saved = next((f for f in store['feeds'] if f['id'] == feed_id), None)
                if saved is None:
                    continue
                if parsed:
                    store_feed_items(saved, parsed)
                else:
                    saved.update(error=error, refreshedAt=time.time())
            feeds.save_store(DATA, store)
    return list_feeds()

@app.delete('/api/feeds/{feed_id}')
def remove_feed(feed_id: str):
    """Unfollow. Books already added from this feed stay in the library."""
    with lock:
        store = feeds.load_store(DATA)
        store['feeds'].remove(find_feed(store, feed_id))
        feeds.save_store(DATA, store)
    return {'ok': True}

@app.post('/api/feeds/{feed_id}/items/{item_id}/import')
def import_feed_item(feed_id: str, item_id: str, req: FeedImport):
    if req.voice not in VOICES:
        raise HTTPException(400, 'Invalid voice')
    with lock:
        feed = find_feed(feeds.load_store(DATA), feed_id)
        item = next((i for i in feed.get('items', []) if i['id'] == item_id), None)
        if item is None:
            raise HTTPException(404, 'This entry is no longer in the feed.')
        book_id = feed.get('imported', {}).get(item_id)
        if book_id and (folder(book_id) / 'book.json').exists():
            return {'state': 'ready', 'bookId': book_id}
        key = (feed_id, item_id)
        if feed_jobs.get(key, {}).get('state') in {'queued', 'working'}:
            return feed_jobs[key]
        if item.get('audio'):
            missing = feeds.podcast_support()
            if missing:
                raise HTTPException(409, missing)
        if stopping.is_set():
            raise HTTPException(503, 'Margin is restarting. Try again in a moment.')
        queued = feed_jobs[key] = {'state': 'queued', 'percent': 0, 'message': 'Waiting…'}
        feed_executor.submit(run_feed_import, feed_id, item_id, req.voice)
        return queued  # The job may already have finished and cleared itself.

def run_feed_import(feed_id, item_id, voice):
    key = (feed_id, item_id)
    def note(percent, message):
        with lock:
            feed_jobs[key] = {'state': 'working', 'percent': max(0, min(99, percent)), 'message': message}
    try:
        with lock:
            feed = find_feed(feeds.load_store(DATA), feed_id)
            item = next(i for i in feed.get('items', []) if i['id'] == item_id)
        note(2, 'Reading the feed…')
        try:
            # Entry bodies are not kept on disk; read the current copy.
            item = next((i for i in feeds.refresh(feed['url'])['items'] if i['id'] == item_id), item)
        except feeds.FeedError:
            pass
        book = {'id': uuid.uuid4().hex, 'title': item['title'][:500] or 'Untitled',
                'author': feed.get('title', '')[:500] or 'Unknown source', 'highlights': [],
                'voice': voice, 'publicationRequired': True,
                **({'sourceUrl': item['link']} if item.get('link') else {})}
        if item.get('audio'):
            import_episode(book, item, note)
        else:
            note(10, 'Reading the article…')
            book.update(sourceFormat='article', chapters=[{'title': book['title'][:200], 'text': feeds.article(item), 'href': 'article.xhtml'}])
            with lock:
                if stopping.is_set():
                    raise InterruptedError('Stopping')
                save(book)
                generate(book['id'], Generate(chapter=0, voice=voice))
        with lock:
            store = feeds.load_store(DATA)
            saved = next((f for f in store['feeds'] if f['id'] == feed_id), None)
            if saved is not None:
                saved.setdefault('imported', {})[item_id] = book['id']
                feeds.save_store(DATA, store)
            feed_jobs.pop(key, None)
    except (InterruptedError, HTTPException, StopIteration):
        feed_jobs.pop(key, None)  # Stopping, or unfollowed meanwhile.
    except feeds.FeedError as exc:
        feed_jobs[key] = {'state': 'error', 'percent': 0, 'message': str(exc)}
    except Exception:
        logger.exception('Could not add feed entry %s', item_id)
        feed_jobs[key] = {'state': 'error', 'percent': 0, 'message': 'This entry could not be added. Try again.'}

def import_episode(book, item, note):
    """A podcast episode keeps its own audio; a local transcript supplies the text.

    The transcript and decoded audio are written exactly like one narrated
    chapter, so playback, highlights and EPUB packaging need no special case.
    """
    voice = book['voice']
    with tempfile.TemporaryDirectory(prefix='.import-', dir=DATA) as staging:
        directory = Path(staging) / book['id']
        directory.mkdir()
        base = str(directory / f'0-{voice}')
        feeds.download(item['audio'], directory / 'source.audio',
                       lambda p: note(3 + round(p * .17), 'Downloading the episode…'), stopping.is_set)
        note(20, 'Preparing the audio…')
        duration = feeds.to_wav(directory / 'source.audio', base + '.wav', stopping.is_set)
        note(22, 'Transcribing the episode on this computer…')
        segments = feeds.transcribe(base + '.wav', lambda p: note(22 + round(p * .76), 'Transcribing the episode on this computer…'), stopping.is_set)
        text, words = feeds.transcript_document(segments, duration)
        book.update(sourceFormat='podcast', narration='original',
                    chapters=[{'title': book['title'][:200], 'text': text, 'href': 'episode.xhtml'}])
        Path(base + '.json').write_text(json.dumps({'duration': duration, 'words': words, 'voice': voice, 'chapter': 0}))
        (directory / 'book.json').write_text(json.dumps(book, ensure_ascii=False))
        with lock:
            if stopping.is_set():
                raise InterruptedError('Stopping')
            directory.rename(folder(book['id']))
    queue_publication(load(book['id']))

# ---- Readwise: optional one-way upload of highlights ----

def readwise_records():
    """Every book's highlights, with only the details Readwise needs."""
    records = []
    with lock:
        for path in sorted(DATA.glob('*/book.json')):
            try:
                # Most books have no highlights; skip them without reading their text.
                saved = json.loads((path.parent / 'highlights.json').read_text())
                if not (saved['highlights'] if isinstance(saved, dict) else saved):
                    continue
            except (OSError, ValueError, KeyError):
                pass
            try:
                book = load(path.parent.name)
            except HTTPException:
                continue
            if not book['highlights']:
                continue
            records.append({'id': book['id'], 'title': book['title'], 'author': book.get('author', ''),
                            'highlights': book['highlights'],
                            'chapters': [{'pages': c.get('pages', [])} for c in book['chapters']]})
    return records

readwise = ReadwiseSync(lambda: DATA / 'readwise', readwise_records)

class ReadwiseSettings(BaseModel):
    # The key is write-only: never returned by a settings/status endpoint.
    token: str | None = Field(default=None, repr=False)
    enabled: bool | None = None

@app.get('/api/integrations/readwise')
def readwise_status():
    return readwise.status()

@app.put('/api/integrations/readwise')
def configure_readwise(req: ReadwiseSettings):
    try:
        readwise.configure(req.token, req.enabled)
    except ReadwiseError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return readwise.status()

@app.delete('/api/integrations/readwise')
def disconnect_readwise():
    readwise.disconnect()
    return readwise.status()

@app.post('/api/integrations/readwise/sync')
def sync_readwise():
    readwise.wake.set()
    return readwise.status()

def silence():
    out = io.BytesIO()
    with wave.open(out, 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
        output.writeframes(bytes(640))
    return out.getvalue()

SILENCE = silence()

@app.get('/start-listening.wav')
def start_listening():
    """A moment of silence the player starts during a tap, so Safari allows playback."""
    return Response(SILENCE, media_type='audio/wav', headers={'Cache-Control': 'public, max-age=86400'})

app.mount('/', StaticFiles(directory=ROOT / 'dist', html=True), name='ui')

