"""PDF-to-transcript import, isolated from the audio server in a bounded process.

Only the text layer is used. Page numbers always refer to physical PDF pages;
image-only pages are reported explicitly, never passed to TTS as empty text.
"""
import io
import copy
import json
import re
import sys
import unicodedata
import uuid
from collections import Counter
from pathlib import PurePosixPath

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTTextBox, LTFigure, LTImage
from pypdf import PdfReader

MAX_PAGES = 2000
MAX_CHARACTERS = 5_000_000
LIST_START = re.compile(r'^\s*(?:[•●▪‣*]|\d+[.)]|[ivxlcdm]+[.)]|[A-Za-z][.)])\s+')
# Page numbers / running heads consisting only of digits, roman numerals,
# and dashes; checked against every top/side margin block during import.
MARGIN_NUMBER = re.compile(r'[\divxlcdmIVXLCDM\s–—-]+')
# Digit runs replaced by '#' in margin_key(), which runs for every
# top/bottom margin block on every page; hoisted so the per-block hot
# path reuses one compiled pattern instead of an re.sub cache lookup.
DIGIT_RUN = re.compile(r'\d+')
# Whitespace / soft-hyphen runs stripped by reflow_existing_book()'s key(),
# which runs for every paragraph fragment on every repaired page; hoisted
# for the same reason as DIGIT_RUN above.
KEY_STRIP = re.compile(r'[\s\-\u00ad]+')
# Compound prefixes whose hyphen is part of the word itself, not a line
# break; checked when rejoining a word split across printed lines.
COMPOUND_PREFIXES = frozenset({'self', 'well', 'non', 'ex', 'half', 'twenty', 'thirty',
                               'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety'})


def clean(value):
    value = unicodedata.normalize('NFKC', str(value or ''))
    # Check the category of each distinct character once and delete any
    # control/format characters with a C-level translate: clean() runs on
    # every extracted PDF line, and the per-character generator repeated
    # the same category lookup for every common letter on the line.
    dropped = ''.join(c for c in set(value) if c not in '\n\t' and unicodedata.category(c).startswith('C'))
    return value.translate(str.maketrans('', '', dropped)) if dropped else value


def paragraph(lines):
    result = ''
    for line in lines:
        if line.rstrip().endswith('\xad'):
            line = line.rstrip()[:-1] + '-'
        line = ' '.join(clean(line).split())
        if not line:
            continue
        # Rejoin a word broken at the edge of a printed line. Keep common
        # compound prefixes, where the hyphen is part of the word itself.
        # Only the word immediately before a trailing hyphen can join, so
        # scan just that suffix: re-searching the whole accumulated result
        # on every line made long paragraphs quadratic.
        prefix = ''
        if result.endswith('-'):
            start = len(result) - 1
            while start > 0 and ('a' <= result[start - 1] <= 'z' or 'A' <= result[start - 1] <= 'Z'):
                start -= 1
            if start < len(result) - 1:
                prefix = result[start:-1]
        if prefix and line[0].islower():
            result = (result if prefix.lower() in COMPOUND_PREFIXES else result[:-1]) + line
        else:
            result += (' ' if result else '') + line
    return result.strip()


def layout_blocks(layout):
    """Keep PDFMiner's column reading order, including text in form objects."""
    blocks = []
    image_area = 0
    # Hoist the page dimensions: every block normalizes its coordinates
    # against them, and the layout does not change while visiting it.
    # page_area keeps the original max(1, width * height) form rather
    # than page_width * page_height, which can differ for sub-point dims.
    page_height = max(1, layout.height)
    page_width = max(1, layout.width)
    page_area = max(1, layout.width * layout.height)
    def visit(container):
        nonlocal image_area
        for item in container:
            if isinstance(item, LTTextBox):
                lines, paragraphs = [], []
                source_lines = [line for line in item if hasattr(line, 'get_text')]
                for line in source_lines:
                    # Read each line's text once: LTTextContainer.get_text()
                    # re-joins every character on every call, and this loop
                    # used to rebuild it twice per line.
                    line_text = line.get_text()
                    # An indented line can start a paragraph even without a
                    # vertical gap (common in typeset books).
                    if lines and (LIST_START.match(line_text) or
                                  line.x0 - item.x0 > max(8, line.height) and not lines[-1].rstrip().endswith('-')):
                        paragraphs.append(paragraph(lines)); lines = []
                    lines.append(line_text)
                if lines:
                    paragraphs.append(paragraph(lines))
                text = '\n\n'.join(p for p in paragraphs if p)
                if text:
                    first, last = source_lines[0], source_lines[-1]
                    block = {'text': text, 'top': item.y1 / page_height, 'bottom': item.y0 / page_height,
                             'left': item.x0 / page_width, 'right': item.x1 / page_width,
                             '_last': last, '_x': item.x0}
                    previous = blocks[-1] if blocks else None
                    if previous:
                        prior = previous['_last']
                        height = min(first.height, prior.height)
                        gap = prior.y0 - first.y1
                        outdent = previous['_x'] - first.x0
                        overlap = min(prior.x1, first.x1) - max(prior.x0, first.x0)
                        # PDFMiner sometimes isolates an indented first line.
                        # Rejoin its following, outdented line using geometry;
                        # never cross a column, larger gap, or list boundary.
                        if (height > 0 and 0 <= gap <= height * .8
                                and max(first.height, prior.height) <= height * 1.15
                                and 0 <= outdent <= height * 2.5
                                and overlap >= min(prior.width, first.width) * .7
                                and not LIST_START.match(text)):
                            left = previous['text'].split('\n\n')
                            right = text.split('\n\n')
                            previous['text'] = '\n\n'.join(left[:-1] + [paragraph([left[-1], right[0]])] + right[1:])
                            previous.update(bottom=block['bottom'], _last=last,
                                            left=min(previous['left'], block['left']),
                                            right=max(previous['right'], block['right']),
                                            _x=min(previous['_x'], item.x0))
                            continue
                    blocks.append(block)
            elif isinstance(item, LTImage):
                image_area += item.width * item.height
            elif isinstance(item, LTFigure):
                visit(item)
    visit(layout)
    for block in blocks:
        block.pop('_last'); block.pop('_x')
    return blocks, image_area / page_area


def margin_key(block):
    if block['bottom'] >= .91 or block['top'] <= .09:
        text = ' '.join(block['text'].split())
        if len(text) < 140:
            return DIGIT_RUN.sub('#', text).casefold()
    return None


def reflow_existing_book(book, corrected):
    """Repair source-confirmed breaks without changing saved character offsets.

    Two newlines become two spaces. Old/offline timings, page references and
    pending highlight uploads remain valid; reading order and words stay put.
    """
    if book.get('sourceFormat') != 'pdf' or corrected.get('sourceFormat') != 'pdf':
        raise ValueError('Spacing repair requires two PDF imports')
    def key(text):
        return KEY_STRIP.sub('', text)
    pages = {}
    for chapter in corrected['chapters']:
        for page in chapter.get('pages', []):
            text = chapter['text'][page['charStart']:page['charEnd']]
            pages[page['number']] = [key(p) for p in text.split('\n\n') if p.strip()]
    result = copy.deepcopy(book)
    for chapter in result['chapters']:
        text = chapter['text']
        replacements = []
        for page in chapter.get('pages', []):
            # Join this page's candidate keys once: key() strips every
            # whitespace character, so neither a candidate nor a sample can
            # contain '\n' and a sample match in the joined text can never
            # span the separator — it always lies inside one candidate.
            # The fragment loop below used to rescan every candidate with
            # a Python-level any() for each fragment pair on the page.
            candidate_text = '\n'.join(pages.get(page['number'], []))
            start, end = page['charStart'], page['charEnd']
            fragments = text[start:end].split('\n\n')
            offset = start
            for left, right in zip(fragments, fragments[1:]):
                offset += len(left)
                # Match within one actual paragraph on the same source page.
                # Never glue interleaved columns or different pages together.
                sample = key(left[-100:] + right[:100])
                if left.strip() and right.strip() and len(sample) >= 40 and sample in candidate_text:
                    replacements.append(offset)
                offset += 2
        chars = list(text)
        for offset in replacements:
            chars[offset:offset + 2] = '  '
        chapter['text'] = ''.join(chars)
    return result


def parse_pdf(raw, filename='Book.pdf'):
    if b'%PDF-' not in raw[:1024]:
        raise ValueError('Invalid PDF. Please choose a readable PDF file.')
    try:
        reader = PdfReader(io.BytesIO(raw), strict=False)
        if reader.is_encrypted and not reader.decrypt(''):
            raise ValueError('This PDF needs a password. Save an unlocked copy, then import it.')
        count = len(reader.pages)
        if not 0 < count <= MAX_PAGES:
            raise ValueError(f'Please use a PDF with 1–{MAX_PAGES:,} pages.')
        metadata = reader.metadata or {}
        fallback = PurePosixPath(filename.replace('\\', '/')).stem
        title = ' '.join(clean(metadata.get('/Title') or fallback or 'Untitled PDF').split())[:500]
        author = ' '.join(clean(metadata.get('/Author') or 'Unknown author').split())[:500]
        bookmarks = {}
        def outline(items, depth=0):
            if depth > 8:
                return
            for item in items[:5000]:
                if isinstance(item, list):
                    outline(item, depth + 1)
                else:
                    try:
                        page = reader.get_destination_page_number(item) + 1
                        label = ' '.join(clean(item.title).split())[:160]
                        if 1 <= page <= count and label:
                            bookmarks.setdefault(page, label)
                    except (AttributeError, TypeError, ValueError, KeyError):
                        continue
        try:
            outline(reader.outline)
        except Exception:
            pass  # Broken optional bookmarks must not discard otherwise valid text.
        pages, total = [], 0
        # Printed prose often has a line gap of half the font height. A .4
        # margin split those lines into separate boxes (and interleaved facing
        # pages). Group them before PDFMiner determines column reading order.
        for number, layout in enumerate(extract_pages(io.BytesIO(raw), caching=False,
                laparams=LAParams(line_margin=.8, boxes_flow=.5, all_texts=True)), 1):
            if number > MAX_PAGES:
                raise ValueError(f'Please use a PDF with at most {MAX_PAGES:,} pages.')
            blocks, coverage = layout_blocks(layout)
            total += sum(len(block['text']) for block in blocks)
            if total > MAX_CHARACTERS:
                raise ValueError('Book exceeds the 5-million-character limit.')
            pages.append({'number': number, 'blocks': blocks, 'imageCoverage': coverage})
        # Strip repeating running heads/feet, while retaining unique titles.
        # Compute each block's margin key once: margin_key() re-splits and
        # normalizes the block text, and the strip loop below used to redo
        # that work for every block after the counting pass had done it.
        margin_keys = [[margin_key(b) for b in page['blocks']] for page in pages]
        margins = Counter(key for keys in margin_keys for key in set(keys) if key)
        repeated = {key for key, appearances in margins.items() if appearances >= max(3, (len(pages)+1)//2)}
        readable, skipped, image_only = [], [], []
        for page, keys in zip(pages, margin_keys):
            parts = []
            for block, key in zip(page['blocks'], keys):
                text = block['text']
                # Some books put rotated running heads and page numbers in
                # the outer side margins, rather than at the top or bottom.
                side = block['right'] <= .06 or block['left'] >= .94
                # Split once: this check used to build the same word list
                # twice (once for its length, once to scan it).
                if side and (MARGIN_NUMBER.fullmatch(text)
                             or (words := text.split()) and len(words) >= 4 and all(len(w) == 1 for w in words)):
                    continue
                if key in repeated:
                    continue
                if block['top'] <= .09 and MARGIN_NUMBER.fullmatch(text):
                    continue
                parts.append(text)
            text = '\n\n'.join(parts).strip()
            # Only 0, <30, and >=30 letters are distinguished below, so stop
            # counting at 30 instead of scanning the whole page text; counts
            # below 30 — the only ones compared exactly — are unchanged.
            letters = 0
            for c in text:
                if c.isalpha():
                    letters += 1
                    if letters >= 30:
                        break
            if not letters or page['imageCoverage'] > .65 and letters < 30:
                skipped.append(page['number'])
                if page['imageCoverage'] > .1:
                    image_only.append(page['number'])
                continue
            readable.append({'number': page['number'], 'text': text})
        if not readable:
            raise ValueError('This PDF has no readable text. If it is a scan, run text recognition (OCR) and import the searchable PDF.')
        chapters, current, heading = [], [], ''
        def finish():
            if not current:
                return
            start, end = current[0]['number'], current[-1]['number']
            label = f'Page {start}' if start == end else f'Pages {start}–{end}'
            spans, offset = [], 0
            for page in current:
                spans.append({'number': page['number'], 'charStart': offset, 'charEnd': offset + len(page['text'])})
                offset += len(page['text']) + 2
            chapters.append({'title': f'{heading} · {label}' if heading else label,
                'text': '\n\n'.join(p['text'] for p in current), 'href': f'#page={start}',
                'pageStart': start, 'pageEnd': end, 'pages': spans})
        # Track the running chapter length instead of re-summing the text
        # length of every page already in the chapter for each new page.
        current_chars = 0
        for page in readable:
            new_heading = bookmarks.get(page['number'])
            if current and (new_heading or len(current) >= 5 or current_chars + len(page['text']) > 24000):
                finish(); current = []; current_chars = 0
            if new_heading:
                heading = new_heading
            current.append(page)
            current_chars += len(page['text'])
        finish()
        warnings = []
        if image_only:
            numbers = ', '.join(map(str, image_only[:16])) + ('…' if len(image_only) > 16 else '')
            warnings.append(f'No readable text on PDF pages {numbers}. These image-only pages are not included in the audio. Use a searchable PDF to include them.')
        return {'id': uuid.uuid4().hex, 'title': title, 'author': author, 'sourceFormat': 'pdf',
                'pageCount': count, 'skippedPages': skipped, 'importWarnings': warnings,
                'chapters': chapters, 'highlights': []}
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('This PDF could not be read. Try exporting a fresh, unlocked PDF and importing it again.') from exc


if __name__ == '__main__':
    # Resource limits apply only to this parser process, never to the TTS worker.
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (90, 90))
        resource.setrlimit(resource.RLIMIT_AS, (2_000_000_000, 2_000_000_000))
    except (ImportError, ValueError, OSError):
        pass
    try:
        result = parse_pdf(sys.stdin.buffer.read(50_000_001), sys.argv[1] if len(sys.argv) > 1 else 'Book.pdf')
        print(json.dumps({'book': result}, ensure_ascii=False))
    except ValueError as exc:
        print(json.dumps({'error': str(exc)}))
    except Exception:
        print(json.dumps({'error': 'PDF import ran out of resources. Try importing a smaller PDF.'}))
