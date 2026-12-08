"""Build and read Margin's self-contained EPUB 3 Media Overlay publications.

The EPUB is the reader's source of text (XHTML), synchronization (SMIL), and
compressed audio. book.json remains the import/annotation working record.
"""
import hashlib
import json
import math
import shutil
import struct
import subprocess
import zipfile
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

VERSION = 1
X = {'x': 'http://www.w3.org/1999/xhtml', 's': 'http://www.w3.org/ns/SMIL',
     'o': 'http://www.idpf.org/2007/opf', 'dc': 'http://purl.org/dc/elements/1.1/'}
HEADER = '<?xml version="1.0" encoding="utf-8"?>\n'
CSS = 'body{font-family:serif;line-height:1.65;margin:5%;}p{white-space:pre-wrap}.margin-active{background:#dcf291;}h1{line-height:1.2}'


def signature(book):
    # Highlights and archive state deliberately do not invalidate narration.
    value = {k: book.get(k) for k in ('id', 'title', 'author', 'chapters', 'voice')}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def xml_page(title, body):
    return (HEADER + '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">'
            '<head><meta charset="utf-8"/><title>' + escape(title) + '</title><link rel="stylesheet" type="text/css" href="style.css"/></head><body>' + body + '</body></html>')


def clock(seconds):
    return f'{seconds:.6f}s'


def content_documents(chapter, timing, index):
    text, words = chapter['text'], timing['words']
    duration = timing['duration']
    if not words or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Section has no timed narration')
    # Hoist the lengths: the validation, paragraph, and SMIL loops below
    # run once per word and used to recompute len(text) / len(words) on
    # every iteration, even though neither collection changes here.
    text_len, word_count = len(text), len(words)
    end_char, end_time = 0, 0
    for w in words:
        a, b, start, end = w['charStart'], w['charEnd'], w['start'], w['end']
        if not (end_char <= a < b <= text_len and math.isfinite(start) and math.isfinite(end)
                and end_time <= start < end <= duration + .1 and '\n\n' not in text[a:b]):
            raise ValueError(f'Invalid word alignment in section {index + 1}')
        end_char, end_time = b, end
    # Retain every character and its Unicode-codepoint offset for old highlights.
    paragraphs, cursor, wi = [], 0, 0
    for paragraph in text.split('\n\n'):
        last = cursor + len(paragraph)
        bits, pos = [], cursor
        while wi < word_count and words[wi]['charStart'] < last:
            w = words[wi]; a, b = w['charStart'], w['charEnd']
            bits.append(escape(text[pos:a]))
            bits.append(f'<span id="w{wi}" data-start="{a}" data-end="{b}">{escape(text[a:b])}</span>')
            pos = b; wi += 1
        bits.append(escape(text[pos:last]))
        paragraphs.append('<p>' + ''.join(bits) + '</p>')
        cursor = last + 2
    title = chapter.get('title', '').strip() or f'Section {index + 1}'
    xhtml = xml_page(title, '\n\n'.join(paragraphs))
    pars = []
    for i, word in enumerate(words):
        # Keep natural pauses in the continuous audio rather than skipping them.
        start = 0 if i == 0 else word['start']
        end = words[i + 1]['start'] if i + 1 < word_count else duration
        pars.append(f'<par id="p{i}"><text src="chapter-{index}.xhtml#w{i}"/><audio src="audio/{index}.m4a" clipBegin="{clock(start)}" clipEnd="{clock(end)}"/></par>')
    smil = (HEADER + '<smil xmlns="http://www.w3.org/ns/SMIL" xmlns:epub="http://www.idpf.org/2007/ops" version="3.0"><body>'
            f'<seq id="s{index}" epub:textref="chapter-{index}.xhtml">' + ''.join(pars) + '</seq></body></smil>')
    return xhtml, smil


def build(book, directory, target, progress=lambda _: None, cancelled=lambda: False):
    """Write to a staging path; caller publishes with an atomic rename."""
    voice = book.get('voice', 'am_michael')
    book_title = book.get('title', '').strip() or 'Untitled book'
    author = book.get('author', '').strip() or 'Unknown author'
    encoder = shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
    scratch = directory / ('epub-work-' + voice)
    scratch.mkdir(exist_ok=True)
    durations, manifest, spine, links = [], [], [], []
    # Hoist the chapter count: the per-chapter loop below used to recompute
    # len(book['chapters']) for every progress update, even though the
    # chapter list does not change while building.
    chapter_count = len(book['chapters'])
    metadata = {k: book[k] for k in ('id', 'sourceFormat', 'pageCount', 'importWarnings', 'skippedPages', 'importGroup') if k in book}
    metadata.update(version=VERSION, voice=voice, signature=signature(book), chapters=[])
    try:
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
            z.writestr('META-INF/container.xml', HEADER + '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
            z.writestr('EPUB/style.css', CSS)
            for i, chapter in enumerate(book['chapters']):
                if cancelled():
                    raise InterruptedError('Publication paused')
                base = directory / f'{i}-{voice}'
                title = chapter.get('title', '').strip() or f'Section {i + 1}'
                timing = json.loads(Path(str(base) + '.json').read_text())
                xhtml, smil = content_documents(chapter, timing, i)
                audio = scratch / f'{i}.m4a'
                # One encoder thread leaves the Mac responsive while TTS runs.
                proc = subprocess.Popen([encoder, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(base) + '.wav',
                                         '-map', '0:a:0', '-c:a', 'aac', '-b:a', '64k', '-threads', '1', '-movflags', '+faststart', str(audio)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                try:
                    while True:
                        try:
                            _, error = proc.communicate(timeout=1)
                            break
                        except subprocess.TimeoutExpired:
                            if cancelled():
                                raise InterruptedError('Publication paused')
                    if proc.returncode:
                        raise RuntimeError('Could not encode narration: ' + error.decode(errors='replace')[-500:])
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try: proc.wait(timeout=3)
                        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
                z.writestr(f'EPUB/chapter-{i}.xhtml', xhtml)
                z.writestr(f'EPUB/overlay-{i}.smil', smil)
                # Stored entries support bounded, direct byte-range playback from
                # inside the archive without unpacking or reading a whole chapter.
                z.write(audio, f'EPUB/audio/{i}.m4a', compress_type=zipfile.ZIP_STORED)
                audio.unlink()
                durations.append(timing['duration'])
                metadata['chapters'].append({**{k: v for k, v in chapter.items() if k not in {'text', 'href'}}, 'title': title})
                manifest.extend([f'<item id="c{i}" href="chapter-{i}.xhtml" media-type="application/xhtml+xml" media-overlay="mo{i}"/>',
                                 f'<item id="mo{i}" href="overlay-{i}.smil" media-type="application/smil+xml"/>',
                                 f'<item id="a{i}" href="audio/{i}.m4a" media-type="audio/mp4"/>'])
                spine.append(f'<itemref idref="c{i}"/>')
                links.append(f'<li><a href="chapter-{i}.xhtml">{escape(title)}</a></li>')
                progress(round((i + 1) / chapter_count * 95))
            z.writestr('EPUB/nav.xhtml', xml_page('Contents', '<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>' + ''.join(links) + '</ol></nav>'))
            z.writestr('EPUB/margin.json', json.dumps(metadata, ensure_ascii=False))
            modified = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            # EPUB's default reserved media: prefix covers duration/narrator.
            opf = HEADER + '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">'
            opf += '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            opf += f'<dc:identifier id="book-id">urn:uuid:{uuid.UUID(book["id"])}</dc:identifier><dc:title>{escape(book_title)}</dc:title><dc:creator>{escape(author)}</dc:creator><dc:language>en</dc:language>'
            opf += f'<meta property="dcterms:modified">{modified}</meta><meta property="media:duration">{clock(sum(durations))}</meta><meta property="media:active-class">margin-active</meta><meta property="media:narrator">{escape(author if book.get("narration") == "original" else "Kokoro " + voice.removeprefix("am_").title())}</meta>'
            opf += ''.join(f'<meta property="media:duration" refines="#mo{i}">{clock(d)}</meta>' for i, d in enumerate(durations))
            opf += '</metadata><manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="css" href="style.css" media-type="text/css"/><item id="margin" href="margin.json" media-type="application/json"/>'
            opf += ''.join(manifest) + '</manifest><spine>' + ''.join(spine) + '</spine></package>'
            z.writestr('EPUB/package.opf', opf)
        # Validate references, text round-trip, and clip coverage before publishing.
        validate(target, book)
        progress(100)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def package_key(path):
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


def rewrite_spacing(book, source, target):
    """Stage a whitespace-only repair without re-encoding narration.

    The caller backs up and atomically publishes the separate target after
    checking that the working record has not changed during staging.
    """
    if Path(source).resolve() == Path(target).resolve():
        raise ValueError('Use a separate staging path for spacing repairs')
    original = read_book(*package_key(source))
    if original['id'] != book['id'] or len(original['chapters']) != len(book['chapters']):
        raise ValueError('Spacing repair cannot change book identity or sections')
    updates = {}
    for i, (before, after) in enumerate(zip(original['chapters'], book['chapters'])):
        old, new = before['text'], after['text']
        if len(old) != len(new) or any(a != b and not (a.isspace() and b.isspace()) for a, b in zip(old, new)):
            raise ValueError('Spacing repair must preserve character offsets and words')
        if before.get('pages') != after.get('pages'):
            raise ValueError('Spacing repair must preserve page references')
        if old != new:
            timing = read_timing(*package_key(source), i)
            if any(old[w['charStart']:w['charEnd']] != new[w['charStart']:w['charEnd']] for w in timing['words']):
                raise ValueError('Spacing repair cannot change timed words')
            updates[f'EPUB/chapter-{i}.xhtml'] = content_documents(after, timing, i)[0].encode()
    with zipfile.ZipFile(source) as incoming, zipfile.ZipFile(target, 'w') as outgoing:
        metadata = json.loads(incoming.read('EPUB/margin.json'))
        metadata['signature'] = signature(book)
        updates['EPUB/margin.json'] = json.dumps(metadata, ensure_ascii=False).encode()
        for item in incoming.infolist():
            if item.filename in updates:
                outgoing.writestr(item, updates[item.filename])
            else:
                with incoming.open(item) as src, outgoing.open(item, 'w') as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
    validate(target, book)


def _chapter(z, i):
    doc = ET.fromstring(z.read(f'EPUB/chapter-{i}.xhtml'))
    paragraphs = doc.findall('x:body/x:p', X)
    return '\n\n'.join(''.join(p.itertext()) for p in paragraphs), doc


@lru_cache(maxsize=3)
def read_book(filename, mtime, size):
    with zipfile.ZipFile(filename) as z:
        meta = json.loads(z.read('EPUB/margin.json'))
        opf = ET.fromstring(z.read('EPUB/package.opf'))
        chapters = []
        for ref in opf.findall('o:spine/o:itemref', X):
            i = int(ref.attrib['idref'][1:])
            text, _ = _chapter(z, i)
            chapter = {**meta['chapters'][i], 'text': text, 'href': f'EPUB/chapter-{i}.xhtml'}
            # Already present in every generated EPUB, including older books.
            # Read the small OPF metadata instead of all word-timing maps.
            value = opf.findtext(f'o:metadata/o:meta[@property="media:duration"][@refines="#mo{i}"]', namespaces=X)
            if value:
                duration = float(value.removesuffix('s'))
                if math.isfinite(duration) and duration >= 0:
                    chapter['duration'] = duration
            chapters.append(chapter)
        return {**{k: v for k, v in meta.items() if k not in {'version', 'signature', 'chapters'}},
                'title': opf.findtext('o:metadata/dc:title', namespaces=X),
                'author': opf.findtext('o:metadata/dc:creator', namespaces=X), 'chapters': chapters}


@lru_cache(maxsize=3)
def _read_margin(filename, mtime, size):
    # Parse the small package metadata once per package version: every
    # chapter's timing map used to re-open the archive and re-parse it
    # just to read the voice, even though it is identical for all
    # chapters of one package.
    with zipfile.ZipFile(filename) as z:
        return json.loads(z.read('EPUB/margin.json'))


@lru_cache(maxsize=24)
def read_timing(filename, mtime, size, chapter):
    with zipfile.ZipFile(filename) as z:
        text, doc = _chapter(z, chapter)
        spans = {s.attrib['id']: s for s in doc.findall('.//x:span', X)}
        smil = ET.fromstring(z.read(f'EPUB/overlay-{chapter}.smil'))
        words = []
        for par in smil.findall('.//s:par', X):
            ref, audio = par.find('s:text', X), par.find('s:audio', X)
            span = spans[ref.attrib['src'].split('#')[1]]
            first, last = int(span.attrib['data-start']), int(span.attrib['data-end'])
            word = ''.join(span.itertext())
            if text[first:last] != word:
                raise ValueError('EPUB text anchor does not match its passage')
            words.append({'text': word, 'charStart': first, 'charEnd': last,
                          'start': float(audio.attrib['clipBegin'].removesuffix('s')),
                          'end': float(audio.attrib['clipEnd'].removesuffix('s'))})
        return {'words': words, 'duration': words[-1]['end'], 'chapter': chapter,
                'voice': _read_margin(filename, mtime, size)['voice'], 'source': 'epub3-media-overlay'}


def validate(path, book):
    key = package_key(path)
    with zipfile.ZipFile(path) as z:
        first_entry = z.infolist()[0]
        if first_entry.filename != 'mimetype' or first_entry.compress_type != zipfile.ZIP_STORED:
            raise ValueError('Invalid EPUB container')
        if z.testzip() is not None:
            raise ValueError('EPUB checksum validation failed')
        opf = ET.fromstring(z.read('EPUB/package.opf'))
        nav = ET.fromstring(z.read('EPUB/nav.xhtml'))
        if not opf.findtext('o:metadata/dc:title', default='', namespaces=X).strip() or any(not ''.join(a.itertext()).strip() for a in nav.findall('.//x:a', X)):
            raise ValueError('EPUB titles and navigation labels must not be empty')
        for item in opf.findall('o:manifest/o:item', X):
            z.getinfo('EPUB/' + item.attrib['href'])
        for i, chapter in enumerate(book['chapters']):
            text, doc = _chapter(z, i)
            if text != chapter['text']:
                raise ValueError('EPUB conversion changed the book text')
            if not doc.findtext('x:head/x:title', default='', namespaces=X).strip():
                raise ValueError('EPUB section title must not be empty')
            t = read_timing(*key, i)
            end = 0
            for word in t['words']:
                if abs(word['start'] - end) > .00001 or word['end'] <= word['start']:
                    raise ValueError('Media overlay has a gap or overlap')
                end = word['end']


def audio_member(path, chapter):
    return _audio_member(*package_key(path), chapter)


@lru_cache(maxsize=256)
def _audio_member(filename, modified, size, chapter):
    path = Path(filename)
    with zipfile.ZipFile(path) as z:
        info = z.getinfo(f'EPUB/audio/{chapter}.m4a')
        if info.compress_type != zipfile.ZIP_STORED:
            raise ValueError('Audio entry must be stored for range playback')
    with path.open('rb') as f:
        f.seek(info.header_offset)
        header = f.read(30)
        if header[:4] != b'PK\x03\x04':
            raise ValueError('Invalid audio member header')
        name, extra = struct.unpack_from('<HH', header, 26)
    return info.header_offset + 30 + name + extra, info.file_size, f'"epub-{info.CRC:08x}-{info.file_size}"'


def audio_chunks(path, offset, start, end):
    with path.open('rb') as f:
        f.seek(offset + start)
        remaining = end - start + 1
        while remaining:
            chunk = f.read(min(256 * 1024, remaining))
            if not chunk:
                raise OSError('Narrated EPUB was interrupted')
            yield chunk
            remaining -= len(chunk)


def clip_audio(path, chapter, start, end):
    offset, size, _ = audio_member(path, chapter)
    source = f'subfile,,start,{offset},end,{offset + size},,:{path}'
    try:
        result = subprocess.run([shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg', '-nostdin', '-hide_banner',
                                 '-loglevel', 'error', '-ss', str(start), '-i', source, '-t', str(end - start),
                                 '-map', '0:a:0', '-c:a', 'pcm_s16le', '-threads', '1', '-f', 'wav', 'pipe:1'],
                                capture_output=True, timeout=120)
    except OSError as exc:
        # A missing encoder is a retryable 503 at the clip endpoint, not a 500.
        raise RuntimeError('Could not export the audio clip') from exc
    if result.returncode:
        raise RuntimeError('Could not export the audio clip')
    return result.stdout
