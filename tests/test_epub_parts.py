import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from html import escape
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from fastapi import UploadFile
from fastapi.testclient import TestClient
import epub_parts
import server


def epub(texts):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
        manifest = ''.join(f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(texts)))
        spine = ''.join(f'<itemref idref="c{i}"/>' for i in range(len(texts)))
        z.writestr('book.opf', '<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Collected posts</dc:title><dc:creator>A Writer</dc:creator></metadata><manifest>' + manifest + '</manifest><spine>' + spine + '</spine></package>')
        for i, text in enumerate(texts):
            z.writestr(f'c{i}.xhtml', f'<html><head><title>Post {i + 1}</title></head><body><p>{escape(text)}</p></body></html>')
    return output.getvalue()


class EPUBPartsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch.object(server, 'DATA', self.data).start()
        self.submit = patch.object(server.executor, 'submit').start()
        self.client = TestClient(server.app)

    def test_actual_five_million_character_limit_creates_complete_ordered_parts(self):
        texts = [(f'Post {i + 1}. ' + '🌍 café & words. ' * 60_000).strip() for i in range(6)]
        self.assertGreater(sum(map(len, texts)), 5_000_000)
        raw = epub(texts)
        response = self.client.post('/api/books', files={'file': ('big.epub', raw)}, data={'voice': 'am_puck'})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        parts = [server.load(p['id']) for p in result['importedParts']]
        self.assertEqual(len(parts), 6)
        self.assertEqual([p['title'] for p in parts], [f'Collected posts — Part {i} of 6' for i in range(1, 7)])
        self.assertEqual([c['text'] for p in parts for c in p['chapters']], texts)
        self.assertEqual([c['title'] for p in parts for c in p['chapters']], [f'Post {i}' for i in range(1, 7)])
        self.assertTrue(all(sum(len(c['text']) for c in p['chapters']) <= 1_000_000 for p in parts))
        self.assertEqual(self.submit.call_count, 6)
        self.assertTrue(all(call.args[3] == 'am_puck' for call in self.submit.call_args_list))
        self.assertEqual([b['id'] for b in self.client.get('/api/books').json()], [p['id'] for p in parts])
        self.assertEqual((server.folder(parts[0]['id']) / 'original.epub').read_bytes(), raw)
        self.assertEqual(len(list(self.data.glob('*/original.epub'))), 1)
        for part in parts:
            source = server.folder(part['id']) / 'source.epub'
            with zipfile.ZipFile(source) as z:
                self.assertEqual(z.infolist()[0].filename, 'mimetype')
                self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
                for name in z.namelist():
                    if name.endswith(('.xml', '.opf', '.xhtml')):
                        ET.fromstring(z.read(name))
            with source.open('rb') as f:
                parsed = server.parse_document(f, 'part.epub')
            self.assertEqual(parsed['title'], part['title'])
            self.assertEqual([c['text'] for c in parsed['chapters']], [c['text'] for c in part['chapters']])

    def test_one_oversized_chapter_splits_without_losing_unicode_or_boundaries(self):
        text = ('A whole paragraph 🌍.\n\nAnother café paragraph. ' * 30) + 'z' * 150
        book = {'id': 'a' * 32, 'title': 'Long chapter', 'author': 'Writer', 'highlights': [],
                'chapters': [{'title': 'One chapter', 'text': text, 'href': 'one.xhtml'}]}
        with patch.object(epub_parts, 'SINGLE_BOOK_CHARACTERS', 300), patch.object(epub_parts, 'PART_CHARACTERS', 200), patch.object(epub_parts, 'LONG_SECTION_CHARACTERS', 80):
            parts = epub_parts.split_book(book)
        chunks = [c['text'] for p in parts for c in p['chapters']]
        self.assertEqual(''.join(chunks), text)
        self.assertTrue(all(len(c) <= 80 for c in chunks))
        self.assertTrue(all(sum(len(c['text']) for c in p['chapters']) <= 200 for p in parts))
        self.assertEqual(book['chapters'][0]['text'], text)

    def test_small_books_and_pdfs_are_unchanged_including_exact_limit(self):
        book = {'id': 'a' * 32, 'title': 'Small', 'chapters': [{'text': 'a' * 20}]}
        with patch.object(epub_parts, 'SINGLE_BOOK_CHARACTERS', 20):
            self.assertIs(epub_parts.split_book(book)[0], book)
        book['sourceFormat'] = 'pdf'
        with patch.object(epub_parts, 'SINGLE_BOOK_CHARACTERS', 1):
            self.assertIs(epub_parts.split_book(book)[0], book)

    def test_parts_sort_numerically_and_stay_together(self):
        parts = [{'id': str(i), 'importGroup': {'id': 'group', 'part': i}} for i in [12, 2, 1, 11]]
        ordered = epub_parts.ordered_parts([{'id': 'before'}, parts[0], {'id': 'after'}, *parts[1:]])
        self.assertEqual([p['id'] for p in ordered], ['before', '1', '2', '11', '12', 'after'])

    def test_failed_split_does_not_publish_partial_books_or_start_narration(self):
        original = server.demo()
        original_bytes = (server.folder(original['id']) / 'book.json').read_bytes()
        with patch.object(epub_parts, 'SINGLE_BOOK_CHARACTERS', 10), patch.object(epub_parts, 'PART_CHARACTERS', 20), patch.object(epub_parts, 'write_source', side_effect=[None, OSError('disk full')]):
            with self.assertRaisesRegex(OSError, 'disk full'):
                asyncio.run(server.upload(UploadFile(file=io.BytesIO(epub(['one ' * 4, 'two ' * 4])), filename='book.epub'), 'am_michael'))
        self.assertEqual(list(self.data.iterdir()), [server.folder(original['id'])])
        self.assertEqual((server.folder(original['id']) / 'book.json').read_bytes(), original_bytes)
        self.submit.assert_not_called()
