import csv
import io
import unittest
from unittest.mock import patch
import server

class CSVSecurityTests(unittest.TestCase):
    def test_spreadsheet_export_neutralizes_formulas_but_readwise_preserves_text(self):
        for value in ['=1+1', '+1+1', '-1+1', '@SUM(1)', '\t=1+1', '\r\n=1+1', '  =1+1']:
            with self.subTest(value=value):
                book = {'title': value, 'author': value, 'chapters': [{'title': 'Chapter'}],
                        'highlights': [{'text': value, 'note': value, 'chapter': 0, 'charStart': 0, 'charEnd': 4, 'created': '2026-11-17'}]}
                with patch.object(server, 'load', return_value=book):
                    safe = server.export('a' * 32, 'csv-spreadsheet')
                    raw = server.export('a' * 32, 'csv')
                safe_row = list(csv.reader(io.StringIO(safe.body.decode('utf-8-sig'))))[1]
                raw_row = list(csv.reader(io.StringIO(raw.body.decode('utf-8-sig'))))[1]
                self.assertEqual(safe_row[:3], ["'" + value] * 3)
                self.assertTrue(safe_row[3].startswith("'" + value))
                self.assertEqual(raw_row[:3], [value] * 3)
                self.assertEqual(safe_row[4:], raw_row[4:])
                self.assertIn('spreadsheet-highlights.csv', safe.headers['content-disposition'])
                self.assertIn('readwise-highlights.csv', raw.headers['content-disposition'])

    def test_ordinary_text_and_numbers_are_unchanged(self):
        for value in ['ordinary text', 'A "quote", comma', '你好', 0, 42]:
            self.assertEqual(server.spreadsheet_cell(value), value)
