"""Divide oversized imports into independent, ordered listening books."""
import uuid
import zipfile
from datetime import datetime, timezone
from html import escape

SINGLE_BOOK_CHARACTERS = 5_000_000
PART_CHARACTERS = 1_000_000
LONG_SECTION_CHARACTERS = 50_000


def text_chunks(text, limit):
    """Prefer paragraph/word boundaries, retaining every character exactly once."""
    # Hoist the length: it is checked on every chunk iteration and for
    # the final remainder, and the text does not change while chunking.
    text_len = len(text)
    start = 0
    while text_len - start > limit:
        end = start + limit
        paragraph = text.rfind('\n\n', start + limit // 2, end)
        if paragraph >= 0:
            end = paragraph + 2
        else:
            space = text.rfind(' ', start + limit // 2, end)
            if space >= 0:
                end = space + 1
        yield text[start:end]
        start = end
    if start < text_len:
        yield text[start:]


def split_book(book):
    if book.get('sourceFormat') == 'pdf' or sum(len(c['text']) for c in book['chapters']) <= SINGLE_BOOK_CHARACTERS:
        return [book]
    groups, current, count = [], [], 0
    for chapter in book['chapters']:
        if len(chapter['text']) > PART_CHARACTERS:
            pieces = list(text_chunks(chapter['text'], min(PART_CHARACTERS, LONG_SECTION_CHARACTERS)))
            sections = [{**chapter, 'title': f"{chapter['title']} · Section {i + 1} of {len(pieces)}",
                         'text': text} for i, text in enumerate(pieces)]
        else:
            sections = [chapter]
        for section in sections:
            # Hoist the length: it is used for both the part-boundary
            # check and the running total, and the text does not change
            # while grouping sections into parts.
            section_len = len(section['text'])
            if current and count + section_len > PART_CHARACTERS:
                groups.append(current)
                current, count = [], 0
            current.append(section)
            count += section_len
    if current:
        groups.append(current)
    # Hoist the part count: it is used for both the title and the
    # import-group total of every part, and the grouping is complete
    # by the time the part dicts are built.
    groups_len = len(groups)
    return [{**book, 'id': book['id'] if i == 0 else uuid.uuid4().hex,
             'title': f"{book['title']} — Part {i + 1} of {groups_len}",
             'chapters': chapters, 'highlights': [],
             'importGroup': {'id': book['id'], 'title': book['title'], 'part': i + 1, 'total': groups_len}}
            for i, chapters in enumerate(groups)]


def ordered_parts(books):
    """Keep each collection in reading order, without reordering other books."""
    groups, sequence = {}, []
    for book in books:
        group = book.get('importGroup')
        if not group:
            sequence.append([book])
        else:
            if group['id'] not in groups:
                groups[group['id']] = []
                sequence.append(groups[group['id']])
            groups[group['id']].append(book)
    return [book for group in sequence for book in sorted(group, key=lambda b: b.get('importGroup', {}).get('part', 0))]


def write_source(book, path):
    """Save a compact, valid text EPUB for each part; never modify the original."""
    header = '<?xml version="1.0" encoding="UTF-8"?>'
    modified = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml', header + '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        manifest, spine, links = [], [], []
        for i, chapter in enumerate(book['chapters']):
            title = escape(chapter['title'])
            paragraphs = ''.join(f'<p>{escape(p)}</p>' for p in chapter['text'].split('\n\n'))
            z.writestr(f'EPUB/chapter-{i}.xhtml', header + f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{title}</title></head><body>{paragraphs}</body></html>')
            manifest.append(f'<item id="c{i}" href="chapter-{i}.xhtml" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            links.append(f'<li><a href="chapter-{i}.xhtml">{title}</a></li>')
        z.writestr('EPUB/nav.xhtml', header + '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><h1>Contents</h1><ol>' + ''.join(links) + '</ol></nav></body></html>')
        z.writestr('EPUB/package.opf', header + '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   f'<dc:identifier id="book-id">urn:uuid:{book["id"]}</dc:identifier><dc:title>{escape(book["title"])}</dc:title><dc:creator>{escape(book["author"])}</dc:creator><dc:language>en</dc:language><meta property="dcterms:modified">{modified}</meta></metadata><manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                   + ''.join(manifest) + '</manifest><spine>' + ''.join(spine) + '</spine></package>')
