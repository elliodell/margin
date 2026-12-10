"""Durable, one-way Readwise uploads for Margin's shared library.

Only this worker calls Readwise; saving highlights never waits on the network.
Keys are write-only and kept in a private file on the Mac. Readwise URLs stay
stable across retries, restarts, edits and client reconnects.
"""
import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = 'https://readwise.io/api/v2/'
LIMIT = 8191


class ReadwiseError(Exception):
    def __init__(self, status, message, retry_after=0):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def atomic_private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.readwise-')
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_json(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def payloads(book):
    """Split long passages without dropping text; preserve PDF page locations."""
    ordered = sorted(book['highlights'], key=lambda h: (h['chapter'], h['charStart'], h['id']))
    for order, highlight in enumerate(ordered, 1):
        text = highlight['text']
        if not text.strip():
            continue
        for part, start in enumerate(range(0, len(text), LIMIT)):
            key = f"{book['id']}:{highlight['id']}:{part}"
            payload = {
                'text': text[start:start + LIMIT],
                'title': book['title'][:511], 'author': book.get('author', '')[:1024],
                'source_type': 'margin', 'category': 'books',
                # A stable, non-private URL identifier, with no Mac address or key.
                'highlight_url': f"https://margin.invalid/books/{book['id']}/highlights/{highlight['id']}/{part}",
                'location_type': 'order', 'location': order,
            }
            # CREATE rejects an empty optional note; PATCH accepts it to clear.
            if highlight.get('note'):
                payload['note'] = highlight['note']
            pages = book['chapters'][highlight['chapter']].get('pages', [])
            page = next((p['number'] for p in pages if p['charEnd'] > highlight['charStart'] and p['charStart'] < highlight['charEnd']), None)
            if page is not None:
                payload.update(location_type='page', location=page)
            if highlight.get('created'):
                payload['highlighted_at'] = highlight['created']
            yield key, payload


class ReadwiseSync:
    def __init__(self, root, records):
        self.root, self.records = root, records
        self.config_lock = threading.RLock()
        self.sync_lock = threading.Lock()
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.thread = None
        self.runtime_error = None

    def config(self):
        with self.config_lock:
            return read_json(self.root() / 'connection.json')

    def state_path(self, token):
        return self.root() / (hashlib.sha256(token.encode()).hexdigest() + '.json')

    def request(self, token, path, method='GET', body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(BASE + path, data=data, method=method, headers={
            'Authorization': 'Token ' + token, 'Content-Type': 'application/json',
            'User-Agent': 'Margin/1.0',
        })
        try:
            with build_opener(NoRedirect()).open(request, timeout=12) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except HTTPError as exc:
            retry = 0
            if exc.code == 429:
                value = exc.headers.get('Retry-After', '60')
                try:
                    retry = float(value)
                except ValueError:
                    try:
                        retry = parsedate_to_datetime(value).timestamp() - time.time()
                    except (ValueError, TypeError, OverflowError):
                        retry = 60
                message = 'Readwise is busy. Uploads will retry automatically.'
            elif exc.code in (401, 403):
                message = 'Readwise rejected this API key. Check your key and Readwise account.'
            elif exc.code in (400, 422):
                message = 'Readwise could not accept a highlight. Check its text, note and date in Margin.'
            else:
                message = 'Readwise is unavailable. Uploads will retry automatically.'
            raise ReadwiseError(exc.code, message, max(0, retry)) from None
        except (URLError, OSError, ValueError):
            raise ReadwiseError(503, 'Couldn’t reach Readwise. Uploads will retry automatically.') from None

    def configure(self, token=None, enabled=None):
        if token is not None:
            token = token.strip()
            if not token or len(token) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in token):
                raise ReadwiseError(400, 'Enter a valid Readwise API key.')
            # Validate before replacing a working connection; never echo API bodies.
            self.request(token, 'auth/')
        with self.config_lock:
            config = self.config()
            if token is not None:
                config.update(token=token, enabled=True)
            if enabled is not None:
                config['enabled'] = enabled
            if config.get('enabled') and not config.get('token'):
                raise ReadwiseError(400, 'Connect a Readwise API key first.')
            atomic_private(self.root() / 'connection.json', config)
        self.wake.set()

    def disconnect(self):
        with self.config_lock:
            atomic_private(self.root() / 'connection.json', {})
        self.wake.set()

    def items(self):
        return [item for book in self.records() for item in payloads(book)]

    def status(self):
        config = self.config()
        token = config.get('token')
        state = read_json(self.state_path(token)) if token else {}
        entries = state.get('entries', {})
        items = self.items() if token else []
        synced = sum(entries.get(key, {}).get('fingerprint') == fingerprint(value) for key, value in items)
        errors = [entry['error'] for key, value in items
                  if (entry := entries.get(key, {})).get('rejected') == fingerprint(value) and entry.get('error')]
        return {
            'connected': bool(token), 'enabled': bool(token and config.get('enabled')),
            'syncing': self.sync_lock.locked(), 'synced': synced, 'pending': len(items) - synced,
            'lastSync': state.get('lastSync'), 'error': self.runtime_error or state.get('error') or next(iter(errors), None),
            'retryAt': state.get('retryAt'),
        }

    def remote_id(self, token, response, payload):
        if not isinstance(response, list):
            raise ReadwiseError(502, 'Readwise returned an unexpected response. Uploads will retry automatically.')
        ids = [i for book in response for i in book.get('modified_highlights', [])]
        if len(ids) == 1 and isinstance(ids[0], int):
            return ids[0]
        # After an interrupted response, a repeated POST may be a no-op. Recover
        # the ID so later note/text edits use PATCH instead of creating a copy.
        for book in response:
            if not isinstance(book.get('id'), int):
                continue
            for page in range(1, 101):
                result = self.request(token, f"highlights/?book_id={book['id']}&page_size=1000&page={page}")
                for highlight in result.get('results', []):
                    if highlight.get('url') == payload['highlight_url'] or (
                        highlight.get('text') == payload['text'] and highlight.get('location') == payload['location']):
                        return highlight['id']
                if not result.get('next'):
                    break
        raise ReadwiseError(502, 'Couldn’t confirm the Readwise highlight. Uploads will retry automatically.')

    def upload(self, token, payload, previous):
        remote = previous.get('remoteID')
        changes = {k: payload[k] for k in ('text', 'location')}
        changes['note'] = payload.get('note', '')
        if remote:
            try:
                self.request(token, f'highlights/{int(remote)}/', 'PATCH', changes)
                return remote
            except ReadwiseError as exc:
                if exc.status != 404:
                    raise
        response = self.request(token, 'highlights/', 'POST', {'highlights': [payload]})
        remote = self.remote_id(token, response, payload)
        # Also applies a note after replay/deduplication, including clearing it.
        self.request(token, f'highlights/{int(remote)}/', 'PATCH', changes)
        return remote

    def run_once(self):
        if not self.sync_lock.acquire(blocking=False):
            return
        try:
            config = self.config()
            token = config.get('token')
            if not token or not config.get('enabled'):
                return
            path = self.state_path(token)
            state = read_json(path)
            if state.get('retryAt', 0) > time.time():
                return
            entries = state.setdefault('entries', {})
            changed = False
            uploaded = 0
            for key, payload in self.items():
                current = self.config()
                if self.stopping.is_set() or current.get('token') != token or not current.get('enabled'):
                    break
                previous = entries.get(key, {})
                digest = fingerprint(payload)
                if previous.get('fingerprint') == digest or previous.get('rejected') == digest:
                    continue
                try:
                    if len(payload.get('note', '')) > LIMIT:
                        raise ReadwiseError(422, 'A note exceeds Readwise’s 8,191-character limit. Shorten it in Margin to upload it.')
                    remote = self.upload(token, payload, previous)
                    entries[key] = {'fingerprint': digest, 'remoteID': remote}
                    state.update(lastSync=datetime.now(timezone.utc).isoformat(), error=None, retryAt=0, failures=0)
                    atomic_private(path, state)  # Acknowledge each upload before continuing.
                    changed = True
                    uploaded += 1
                    if uploaded >= 50:
                        break
                except ReadwiseError as exc:
                    if exc.status in (400, 422):
                        entries[key] = {**previous, 'rejected': digest, 'error': str(exc)}
                        atomic_private(path, state)
                        continue
                    failures = state.get('failures', 0) + 1
                    delay = max(exc.retry_after, min(1800, 30 * 2 ** min(failures - 1, 6)))
                    state.update(error=str(exc), failures=failures, retryAt=time.time() + delay)
                    atomic_private(path, state)
                    return
            if not changed and state.get('error'):
                state.update(error=None, retryAt=0, failures=0)
                atomic_private(path, state)
        finally:
            self.sync_lock.release()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopping.clear()
        self.thread = threading.Thread(target=self.loop, name='readwise-uploads', daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=1)

    def loop(self):
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self.run_once()
                self.runtime_error = None
            except Exception:
                # Disk errors must never kill the worker or log credentials.
                # Source highlights stay authoritative and are retried next time.
                self.runtime_error = 'Couldn’t prepare Readwise uploads. Check the Mac’s available storage. Uploads will retry automatically.'
            self.wake.wait(15)
