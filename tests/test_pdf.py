import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import server
import pdf_import
from pdf_fixtures import make_pdf, listening_pdf


class PDFTests(unittest.TestCase):
    def test_pages_metadata_bookmarks_wrapping_and_exact_offsets(self):
        book = pdf_import.parse_pdf(listening_pdf(), 'upload.pdf')
        self.assertEqual((book['title'], book['author'], book['sourceFormat']), ('PDF Listening Check', 'Margin test', 'pdf'))
        self.assertEqual(book['pageCount'], 3)
        self.assertEqual([c['title'] for c in book['chapters']], ['Beginning · Pages 1–2', 'Continuing · Page 3'])
        chapter = book['chapters'][0]
        self.assertIn('A PDF can become a book to listen to. Keep a thought', chapter['text'])
        for section in book['chapters']:
            for page in section['pages']:
                extracted = section['text'][page['charStart']:page['charEnd']]
                self.assertTrue(extracted)
                self.assertFalse(extracted.endswith(str(page['number'])))
            self.assertEqual(section['pages'][-1]['charEnd'], len(section['text']))
        self.assertTrue(chapter['text'][chapter['pages'][1]['charStart']:].startswith('Then, we continue.'))

    def test_columns_are_read_down_the_left_then_down_the_right(self):
        raw = make_pdf([[(72, 700, 'Left column first.'), (330, 700, 'Right column first.'),
                        (72, 684, 'Left column second.'), (330, 684, 'Right column second.')]])
        text = pdf_import.parse_pdf(raw)['chapters'][0]['text']
        self.assertEqual(text, 'Left column first. Left column second.\n\nRight column first. Right column second.')

    def test_running_headers_page_numbers_and_section_bounds(self):
        raw = make_pdf([[(72, 760, 'A repeated running header'), (72, 650, f'Readable content for page {i}.'),
                        (300, 36, str(i))] for i in range(1, 8)], title=None)
        book = pdf_import.parse_pdf(raw, 'My Book.pdf')
        self.assertEqual(book['title'], 'My Book')
        self.assertEqual([len(c['pages']) for c in book['chapters']], [5, 2])
        self.assertNotIn('running header', str(book['chapters']))
        self.assertIn('Readable content for page 7.', book['chapters'][1]['text'])

    def test_blank_and_image_pages_are_handled_without_silent_partial_scans(self):
        for pages in [['scan'], [[]]]:
            with self.assertRaisesRegex(ValueError, 'no readable text.*OCR'):
                pdf_import.parse_pdf(make_pdf(pages))
        book = pdf_import.parse_pdf(make_pdf([[(72, 700, 'Readable opening page.')], 'scan', [], [(72, 700, 'Readable last page.')]]))
        self.assertEqual(book['skippedPages'], [2, 3])
        self.assertIn('PDF pages 2.', book['importWarnings'][0])
        self.assertEqual([p['number'] for p in book['chapters'][0]['pages']], [1, 4])

    def test_password_and_malformed_errors_are_actionable(self):
        with self.assertRaisesRegex(ValueError, 'password.*unlocked'):
            pdf_import.parse_pdf(make_pdf([[(72, 700, 'Protected content.')]], password='secret'))
        for raw in [b'not a PDF', b'%PDF-1.7\ninvalid']:
            with self.assertRaisesRegex(ValueError, 'PDF'):
                pdf_import.parse_pdf(raw)
        book = pdf_import.parse_pdf(make_pdf([[(72, 700, 'No password needed.')]], password=''))
        self.assertIn('No password needed.', book['chapters'][0]['text'])

    def test_limits_and_line_break_repair(self):
        with patch.object(pdf_import, 'MAX_PAGES', 1), self.assertRaisesRegex(ValueError, 'pages'):
            pdf_import.parse_pdf(listening_pdf())
        with patch.object(pdf_import, 'MAX_CHARACTERS', 10), self.assertRaisesRegex(ValueError, 'character'):
            pdf_import.parse_pdf(listening_pdf())
        self.assertEqual(pdf_import.paragraph(['An inter-', 'esting idea with self-', 'confidence.']), 'An interesting idea with self-confidence.')
        self.assertEqual(pdf_import.paragraph(['An inter\xad\n', 'esting idea.']), 'An interesting idea.')

    def test_widely_spaced_prose_keeps_headings_gaps_and_indents(self):
        raw = make_pdf([[(72, 730, 'An opening heading', 18),
                        (72, 680, 'A printed line continues with an inter-', 9),
                        (72, 666, 'esting idea on the following line.', 9),
                        (72, 638, 'A genuinely separate paragraph starts here.', 9),
                        (72, 624, 'Its second line should stay together.', 9),
                        (86, 610, 'An indented paragraph begins here.', 9),
                        (72, 596, 'And this line belongs with it.', 9)]])
        text = pdf_import.parse_pdf(raw)['chapters'][0]['text']
        self.assertEqual(text, 'An opening heading\n\nA printed line continues with an interesting idea on the following line.\n\n'
                         'A genuinely separate paragraph starts here. Its second line should stay together.\n\n'
                         'An indented paragraph begins here. And this line belongs with it.')

    def test_widely_spaced_columns_are_not_interleaved(self):
        raw = make_pdf([[(72, 700, 'The left page starts with a sentence', 9),
                        (330, 700, 'The right page begins much later', 9),
                        (72, 686, 'and continues before the right page.', 9),
                        (330, 686, 'and must stay in its own column.', 9)]])
        text = pdf_import.parse_pdf(raw)['chapters'][0]['text']
        self.assertEqual(text, 'The left page starts with a sentence and continues before the right page.\n\n'
                         'The right page begins much later and must stay in its own column.')

    def test_list_items_stay_separate_and_side_page_numbers_are_removed(self):
        raw = make_pdf([[(20, 720, '2', 9), (72, 700, 'A readable paragraph opens here.', 9),
                        (72, 672, '1. A first list item worth keeping.', 9),
                        (72, 658, '2. A second list item is separate.', 9),
                        (72, 644, '3. A third list item is separate.', 9)]])
        text = pdf_import.parse_pdf(raw)['chapters'][0]['text']
        self.assertEqual(text, 'A readable paragraph opens here.\n\n1. A first list item worth keeping.\n\n'
                         '2. A second list item is separate.\n\n3. A third list item is separate.')

    def test_source_confirmed_reflow_preserves_all_offsets(self):
        left = 'An existing passage continues with several words'
        right = 'on the following printed line, including a 🌍.'
        separate = 'A separate paragraph keeps its original boundary.'
        text = left + '\n\n' + right + '\n\n' + separate
        def book(value):
            return {'sourceFormat': 'pdf', 'chapters': [{'text': value, 'pages': [
                {'number': 2, 'charStart': 0, 'charEnd': len(value)}]}], 'highlights': [{'charStart': len(left) + 2, 'charEnd': len(left) + 20}]}
        old = book(text)
        corrected = book(left + ' ' + right + '\n\n' + separate)
        fixed = pdf_import.reflow_existing_book(old, corrected)
        self.assertEqual(fixed['chapters'][0]['text'], left + '  ' + right + '\n\n' + separate)
        self.assertEqual(old['chapters'][0]['text'], text)
        self.assertEqual(fixed['highlights'], old['highlights'])
        self.assertEqual(fixed['chapters'][0]['pages'], old['chapters'][0]['pages'])
        self.assertEqual(len(fixed['chapters'][0]['text'].encode('utf-16-le')), len(text.encode('utf-16-le')))
        mixed = book(left + '\n\n' + separate + '\n\n' + right)
        self.assertEqual(pdf_import.reflow_existing_book(mixed, corrected), mixed)
        self.assertEqual(pdf_import.reflow_existing_book(fixed, corrected), fixed)

    def test_real_worker_upload_autoqueues_and_page_aware_highlight_exports(self):
        # Exercise the isolated parser process, upload, persistence, queueing,
        # exact text selection, and the same export route used by EPUBs.
        with tempfile.TemporaryDirectory() as directory, patch.object(server, 'DATA', Path(directory)), \
                patch.object(server.executor, 'submit') as submit:
            client = TestClient(server.app)
            response = client.post('/api/books', files={'file': ('Reading.PDF', listening_pdf(), 'application/pdf')}, data={'voice': 'am_puck'})
            self.assertEqual(response.status_code, 200, response.text)
            book = response.json()
            self.assertEqual(submit.call_count, 2)
            self.assertEqual([call.args[2] for call in submit.call_args_list], [0, 1])
            self.assertTrue(all(call.args[3] == 'am_puck' for call in submit.call_args_list))
            self.assertEqual(server.load(book['id'])['sourceFormat'], 'pdf')
            self.assertEqual(book['chapters'], [])
            book = server.load(book['id'])
            chapter = book['chapters'][0]
            start, end = 0, chapter['pages'][1]['charStart'] + 18
            highlight = client.post(f"/api/books/{book['id']}/highlights/selection", json={
                'chapter': 0, 'voice': 'am_puck', 'char_start': start, 'char_end': end}).json()
            self.assertEqual(highlight['text'], chapter['text'][start:end].strip())
            rows = list(csv.reader(io.StringIO(client.get(f"/api/books/{book['id']}/export/csv").text.lstrip('\ufeff'))))
            self.assertIn('PDF pages 1–2', rows[1][3])
            self.assertEqual(rows[1][0], highlight['text'])
            self.assertIn('PDF pages 1–2', client.get(f"/api/books/{book['id']}/export/md").text)
            self.assertEqual(len(client.get('/api/books').json()), 1)
            bad = client.post('/api/books', files={'file': ('scan.pdf', make_pdf(['scan']))})
            self.assertEqual(bad.status_code, 400)
            self.assertIn('OCR', bad.json()['detail'])
            self.assertEqual(len(client.get('/api/books').json()), 1)


if __name__ == '__main__':
    unittest.main()
