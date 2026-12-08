"""RSS/Atom subscriptions: guarded fetching, parsing, and text/transcript assembly.

This module never touches the library. server.py turns its results into books.
Every address comes from a feed or a person, so requests are limited to public
http(s) hosts, bounded in size and time, and never follow other URL schemes.
"""
import hashlib
import http.client
import importlib.util
import ipaddress
import json
import math
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
USER_AGENT = 'Margin/1.0 (self-hosted feed reader)'
MAX_FEED_BYTES = 10_000_000
MAX_PAGE_BYTES = 10_000_000
MAX_AUDIO_BYTES = 1_000_000_000
MAX_ITEMS = 50
MAX_FEEDS = 200
MAX_ARTICLE_CHARACTERS = 2_000_000
AUDIO_EXTENSIONS = ('.mp3', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.wav', '.flac', '.mp4')
# Self-hosted feeds on a home network are opt-in; by default only public
# addresses are fetched, so a feed cannot point Margin at local services.
ALLOW_PRIVATE_HOSTS = os.environ.get('MARGIN_FEEDS_ALLOW_PRIVATE') == '1'


class FeedError(ValueError):
    """A message that is safe and useful to show in the interface."""


def public_address(value):
    try:
        address = ipaddress.ip_address(value.split('%')[0])
    except ValueError:
        return False
    if getattr(address, 'ipv4_mapped', None):
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def check_peer(connection):
    # Checked on the connected socket, so a DNS answer cannot change between
    # validation and use. Nothing has been sent yet.
    if ALLOW_PRIVATE_HOSTS:
        return
    if not public_address(connection.sock.getpeername()[0]):
        connection.close()
        raise FeedError('That address is on a private network. Margin only fetches public feeds.')


class GuardedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        check_peer(self)


class GuardedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        check_peer(self)


class GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(GuardedHTTPConnection, request)


class GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(GuardedHTTPSConnection, request, context=ssl.create_default_context())


class LimitedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5


def opener():
    # Built by hand: no proxy, file, ftp or data handlers.
    director = urllib.request.OpenerDirector()
    for handler in (urllib.request.UnknownHandler(), GuardedHTTPHandler(), GuardedHTTPSHandler(),
                    urllib.request.HTTPDefaultErrorHandler(), LimitedRedirects(),
                    urllib.request.HTTPErrorProcessor()):
        director.add_handler(handler)
    return director


def clean_url(value, base=None):
    """An absolute http(s) URL without credentials, or ''."""
    value = (value or '').strip()
    if base:
        value = urljoin(base, value)
    try:
        parts = urlsplit(value)
        if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password:
            return ''
        parts.port
    except ValueError:
        return ''
    return value[:2000]


def open_url(url, accept, timeout):
    if not clean_url(url):
        raise FeedError('Enter a web address that starts with http:// or https://.')
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': accept})
    try:
        return opener().open(request, timeout=timeout)
    except FeedError:
        raise
    except urllib.error.HTTPError as exc:
        raise FeedError(f'The site answered with an error ({exc.code}).') from exc
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
        reason = getattr(exc, 'reason', None)
        if isinstance(reason, FeedError):
            raise reason
        raise FeedError('Could not reach that address. Check it and your connection.') from exc


def fetch(url, limit=MAX_FEED_BYTES, accept='*/*', timeout=20, seconds=60):
    """Return (body, final URL, content type); bounded in bytes and total time."""
    deadline = time.monotonic() + seconds
    with open_url(url, accept, timeout) as response:
        chunks, size = [], 0
        try:
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit or time.monotonic() > deadline:
                    raise FeedError('That page is too large or too slow to read.')
                chunks.append(chunk)
        except (OSError, http.client.HTTPException) as exc:
            raise FeedError('The connection was interrupted. Try again.') from exc
        return b''.join(chunks), response.geturl(), response.headers.get_content_type()


def download(url, target, progress=lambda _: None, cancelled=lambda: False, limit=MAX_AUDIO_BYTES, seconds=3600):
    deadline = time.monotonic() + seconds
    with open_url(url, 'audio/*,*/*;q=0.5', 30) as response:
        try:
            total = int(response.headers.get('Content-Length') or 0)
        except ValueError:
            total = 0
        if total > limit:
            raise FeedError('This episode is larger than 1 GB.')
        size = 0
        try:
            with open(target, 'wb') as output:
                while True:
                    if cancelled():
                        raise InterruptedError('Download cancelled')
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit or time.monotonic() > deadline:
                        raise FeedError('This episode is too large or too slow to download.')
                    output.write(chunk)
                    if total:
                        progress(min(100, round(size / total * 100)))
        except (OSError, http.client.HTTPException) as exc:
            raise FeedError('The episode download was interrupted. Try again.') from exc
    if not size:
        raise FeedError('The episode file is empty.')


# ---- text ----

BLOCKS = ['p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'blockquote', 'pre']
NOISE = ['script', 'style', 'nav', 'noscript', 'svg', 'header', 'footer', 'aside', 'form',
         'iframe', 'button', 'figcaption', 'template', 'select']


def squeeze(value):
    return ' '.join((value or '').split())


def block_text(node):
    """Leaf blocks, like the EPUB importer, so nested quotes are not repeated."""
    paragraphs = [squeeze(b.get_text(' ', strip=True)) for b in node.find_all(BLOCKS)
                  if not b.find(['p', 'li', 'blockquote'])]
    paragraphs = [p for p in paragraphs if p]
    if not paragraphs:
        paragraphs = [squeeze(line) for line in node.get_text('\n').split('\n')]
        paragraphs = [p for p in paragraphs if p]
    return '\n\n'.join(paragraphs)


def html_text(markup):
    soup = BeautifulSoup(markup or '', 'html.parser')
    for element in soup(NOISE):
        element.decompose()
    return block_text(soup)[:MAX_ARTICLE_CHARACTERS]


def article_text(page):
    """The main text of a web page: its longest <article>, else <main>, else body."""
    soup = BeautifulSoup(page, 'html.parser')
    for element in soup(NOISE):
        element.decompose()
    candidates = sorted((block_text(a) for a in soup.find_all('article')), key=len, reverse=True)
    if candidates and len(candidates[0]) >= 500:
        return candidates[0][:MAX_ARTICLE_CHARACTERS]
    return block_text(soup.find('main') or soup.body or soup)[:MAX_ARTICLE_CHARACTERS]


def discover(page, base):
    """A feed advertised by a web page's <link rel="alternate">."""
    soup = BeautifulSoup(page, 'html.parser')
    for link in soup.find_all('link', href=True):
        rel = link.get('rel') or []
        rel = rel if isinstance(rel, list) else [rel]
        kind = (link.get('type') or '').lower()
        if 'alternate' in [r.lower() for r in rel] and kind in {'application/rss+xml', 'application/atom+xml', 'application/feed+xml', 'application/xml', 'text/xml'}:
            found = clean_url(link['href'], base)
            if found:
                return found
    return None


# ---- feeds ----

def local(element):
    return element.tag.rsplit('}', 1)[-1].lower() if isinstance(element.tag, str) else ''


def namespace(element):
    return element.tag[1:].split('}')[0].lower() if isinstance(element.tag, str) and element.tag.startswith('{') else ''


def child(element, name):
    return next((e for e in element if local(e) == name), None)


def child_text(element, *names):
    for name in names:
        found = child(element, name)
        if found is not None:
            value = squeeze(''.join(found.itertext()))
            if value:
                return value
    return ''


def parse_date(value):
    value = (value or '').strip()
    if not value:
        return ''
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            return ''
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        return moment.astimezone(timezone.utc).isoformat()
    except (OverflowError, ValueError):
        return ''


def is_audio(url, kind):
    kind = (kind or '').lower()
    if kind.startswith('audio/'):
        return True
    return not kind.startswith(('image/', 'text/')) and urlsplit(url).path.lower().endswith(AUDIO_EXTENSIONS)


def entry_link(element, base):
    links = [e for e in element if local(e) == 'link']
    for link in links:  # Atom
        if link.get('href') and link.get('rel', 'alternate') == 'alternate':
            return clean_url(link.get('href'), base)
    for link in links:  # RSS
        if not link.get('href') and squeeze(link.text):
            return clean_url(squeeze(link.text), base)
    return ''


def entry_audio(element, base):
    for e in element.iter():
        name = local(e)
        url = None
        if name == 'enclosure' or (name == 'content' and 'search.yahoo.com/mrss' in namespace(e)):
            url = e.get('url')
        elif name == 'link' and e.get('rel') == 'enclosure':
            url = e.get('href')
        url = clean_url(url, base) if url else ''
        if url and is_audio(url, e.get('type')):
            return url
    return ''


def entry_markup(element):
    """The fullest body a feed offers: content:encoded, Atom content, then summary."""
    best = ''
    for e in element:
        name = local(e)
        if name == 'encoded' or (name == 'content' and 'search.yahoo.com/mrss' not in namespace(e)) or name in {'description', 'summary'}:
            if e.get('type') == 'xhtml':
                value = ''.join(ET.tostring(c, encoding='unicode') for c in e)
            else:
                value = e.text or ''
                if len(e):
                    value = ''.join(e.itertext())
            if len(value) > len(best):
                best = value
    return best


def parse_feed(raw, url):
    """RSS 2.0, RSS 1.0 and Atom. Returns title, link and newest entries."""
    if b'<!ENTITY' in raw[:200_000].upper():
        raise FeedError('This feed uses XML entities Margin does not read.')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise FeedError('That address is not an RSS or Atom feed.') from exc
    kind = local(root)
    if kind == 'feed':
        channel = root
        entries = [e for e in root if local(e) == 'entry']
    elif kind in {'rss', 'rdf'}:
        channel = child(root, 'channel')
        if channel is None:
            raise FeedError('That address is not an RSS or Atom feed.')
        entries = [e for e in channel if local(e) == 'item'] + [e for e in root if local(e) == 'item']
    else:
        raise FeedError('That address is not an RSS or Atom feed.')
    items, seen = [], set()
    for entry in entries:
        link = entry_link(entry, url)
        audio = entry_audio(entry, url)
        title = child_text(entry, 'title')[:500]
        published = parse_date(child_text(entry, 'pubdate', 'published', 'updated', 'date'))
        markup = entry_markup(entry)
        text = html_text(markup) if markup else ''
        identity = child_text(entry, 'guid', 'id') or link or audio or title + published
        if not identity or not (title or text):
            continue
        item_id = hashlib.sha256(identity.encode()).hexdigest()[:32]
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({'id': item_id, 'title': title or squeeze(text)[:80] or 'Untitled', 'link': link,
                      'published': published, 'summary': squeeze(text)[:280], 'audio': audio,
                      'text': text})
        if len(items) >= MAX_ITEMS:
            break
    return {'title': child_text(channel, 'title')[:500] or urlsplit(url).hostname or 'Untitled feed',
            'link': entry_link(channel, url), 'items': items}


def subscribe(address):
    """Fetch a feed, or the feed a web page advertises. Returns (feed URL, parsed)."""
    address = (address or '').strip()
    if address.lower().startswith('feed:'):
        address = address[5:].lstrip('/')
    if '://' not in address:
        address = 'https://' + address
    accept = 'application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.5'
    raw, final, _ = fetch(address, accept=accept)
    try:
        return final, parse_feed(raw, final)
    except FeedError:
        found = discover(raw, final)
        if not found:
            raise FeedError('No RSS or Atom feed was found at that address.')
    raw, final, _ = fetch(found, accept=accept)
    return final, parse_feed(raw, final)


def refresh(url):
    raw, final, _ = fetch(url, accept='application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5')
    return parse_feed(raw, final)


def public_item(item):
    return {k: v for k, v in item.items() if k != 'text'}


def article(item):
    """Full text for one entry: the feed's own body, or the linked page if longer."""
    text = item.get('text', '')
    if len(text) < 1500 and item.get('link'):
        try:
            raw, _, kind = fetch(item['link'], limit=MAX_PAGE_BYTES, accept='text/html, application/xhtml+xml;q=0.9, */*;q=0.5')
            if kind in {'text/html', 'application/xhtml+xml', 'text/plain'}:
                page = article_text(raw)
                if len(page) > len(text):
                    text = page
        except FeedError:
            if not text:
                raise
    if len(text.strip()) < 200:
        raise FeedError('This entry has too little readable text to narrate. Open the original instead.')
    return text


# ---- storage ----

def load_store(data):
    try:
        store = json.loads((data / 'feeds.json').read_text())
        return store if isinstance(store.get('feeds'), list) else {'feeds': []}
    except (OSError, ValueError, AttributeError):
        return {'feeds': []}


def save_store(data, store):
    temp = data / 'feeds.tmp'
    temp.write_text(json.dumps(store, ensure_ascii=False))
    temp.replace(data / 'feeds.json')


# ---- podcasts ----

def whisper_model():
    return os.environ.get('MARGIN_WHISPER_MODEL', 'base')


def podcast_support():
    """None when episodes can be transcribed, else what to install."""
    if importlib.util.find_spec('faster_whisper') is None:
        return 'Podcast transcripts need the optional transcriber. Run: .venv/bin/python -m pip install -r requirements-podcasts.txt'
    if not ffmpeg():
        return 'Podcast transcripts need ffmpeg on this computer.'
    return None


def ffmpeg():
    found = shutil.which('ffmpeg')
    return found or ('/opt/homebrew/bin/ffmpeg' if Path('/opt/homebrew/bin/ffmpeg').exists() else None)


def run_cancellable(command, cancelled, on_line=None):
    """Run a helper process; stop it promptly when the server stops."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors='replace')
    lines, errors = queue.Queue(), []
    def read_out():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)
    def read_err():
        errors.append(process.stderr.read()[-2000:])
    threads = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
    for thread in threads:
        thread.start()
    try:
        while True:
            if cancelled():
                raise InterruptedError('Cancelled')
            try:
                line = lines.get(timeout=.5)
            except queue.Empty:
                continue
            if line is None:
                break
            if on_line:
                on_line(line)
        process.wait()
        for thread in threads:
            thread.join(timeout=2)
        return process.returncode, ''.join(errors)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        process.stdout.close()
        process.stderr.close()


def to_wav(source, target, cancelled=lambda: False):
    """Decode one downloaded media file to the narration format (24 kHz mono)."""
    with open(source, 'rb') as file:
        head = file.read(2048)
    # Playlists and scripts are text; refusing them keeps ffmpeg from opening
    # any other file or address named inside a download.
    if b'\0' not in head and not head.startswith((b'ID3', b'\xff')):
        raise FeedError('This episode is not an audio file Margin can read.')
    code, error = run_cancellable([ffmpeg(), '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                                   '-protocol_whitelist', 'file', '-i', str(source), '-map', '0:a:0', '-vn',
                                   '-ac', '1', '-ar', '24000', '-c:a', 'pcm_s16le', '-threads', '1', str(target)], cancelled)
    if code:
        raise FeedError('This episode’s audio could not be decoded.')
    import wave
    with wave.open(str(target), 'rb') as wav:
        duration = wav.getnframes() / wav.getframerate()
    if duration <= 0:
        raise FeedError('This episode has no audio.')
    return duration


def transcribe(wav, progress=lambda _: None, cancelled=lambda: False):
    """Timed words from a separate faster-whisper process."""
    output = Path(str(wav) + '.transcript.json')
    failure = []
    def on_line(line):
        if line.startswith('MARGIN_EVENT '):
            try:
                value = json.loads(line[13:])
            except ValueError:
                return
            if 'progress' in value:
                progress(value['progress'])
            if 'error' in value:
                failure.append(value['error'])
    code, _ = run_cancellable([sys.executable, '-u', str(ROOT / 'transcribe_worker.py'), str(wav), str(output), whisper_model()],
                              cancelled, on_line)
    try:
        if code or failure or not output.exists():
            raise FeedError('The episode could not be transcribed. ' + (failure[0][:300] if failure else ''))
        return json.loads(output.read_text())['segments']
    finally:
        output.unlink(missing_ok=True)


def transcript_document(segments, duration):
    """Join recognized words into paragraphs with exact character offsets.

    Returns (text, words) in the same shape narration timing uses, so the
    reader, highlights and EPUB packaging treat a transcript like any chapter.
    """
    parts, words = [], []
    length, last_end, paragraph, previous_end = 0, 0.0, 0, None
    for segment in segments:
        tokens = [w for w in segment.get('words') or [] if str(w.get('text', '')).strip()]
        if not tokens:
            continue
        pause = previous_end is not None and float(segment.get('start', 0)) - previous_end > 2
        closed = bool(parts) and parts[-1].rstrip().endswith(('.', '?', '!', '…', '"', '”', '。'))
        for index, word in enumerate(tokens):
            raw = str(word['text'])
            text = squeeze(raw)
            if not parts:
                gap = ''
            elif index == 0 and (pause or (paragraph > 700 and closed)):
                gap, paragraph = '\n\n', 0
            else:
                # Whisper marks word boundaries itself; languages written
                # without spaces must not gain any.
                gap = ' ' if raw[:1].isspace() or index == 0 else ''
            parts.append(gap + text)
            first = length + len(gap)
            length = first + len(text)
            paragraph += len(gap) + len(text)
            try:
                start, end = max(float(word['start']), last_end), float(word['end'])
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(start) and math.isfinite(end)):
                continue
            if end <= start:
                end = start + .02
            if end > duration:
                continue
            words.append({'text': text, 'charStart': first, 'charEnd': length, 'start': start, 'end': end})
            last_end = end
        previous_end = float(segment.get('end', last_end))
    if not words:
        raise FeedError('No speech was recognized in this episode.')
    return ''.join(parts), words
