"""Structural regressions for the hot path; no machine-dependent time limits."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import server

class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        p = patch.object(server, 'DATA', Path(self.temp.name)); p.start(); self.addCleanup(p.stop)
        self.book = {'id': 'e'*32, 'title': 'Large book', 'author': 'Test', 'highlights': [],
                     'chapters': [{'title': str(i), 'text': 'A long book. '*10000} for i in range(20)]}
        server.save(self.book)
        self.path = server.folder(self.book['id'])
        self.url = '/api/books/'+self.book['id']
        self.client = TestClient(server.app)

    def test_highlight_crud_never_rewrites_text_or_creates_audio(self):
        original = (self.path/'book.json').read_bytes()
        with patch.object(server.subprocess, 'run', side_effect=AssertionError('Audio encoding during capture')):
            h = self.client.post(self.url+'/highlights/selection', json={'chapter':0,'char_start':2,'char_end':11}).json()
            self.client.patch(self.url+'/highlights/'+h['id'], json={'note':'Keep this'})
        server.book_cache.clear()  # Simulated restart: the small file is authoritative.
        self.assertEqual(server.load(self.book['id'])['highlights'][0]['note'], 'Keep this')
        result = self.client.get(self.url+'/highlights')
        self.assertEqual(set(result.json()), {'highlights'})
        self.assertLess(len(result.content), 1000)
        self.client.delete(self.url+'/highlights/'+h['id'])
        server.book_cache.clear()
        self.assertEqual(server.load(self.book['id'])['highlights'], [])
        self.assertEqual((self.path/'book.json').read_bytes(), original)
        self.assertEqual({p.name for p in self.path.iterdir()}, {'book.json','highlights.json'})

    def test_cached_records_are_isolated_and_external_changes_invalidate(self):
        a = server.load(self.book['id']); a['chapters'][0]['text'] = 'Unsaved change'
        self.assertNotEqual(server.load(a['id'])['chapters'][0]['text'], a['chapters'][0]['text'])
        with patch.object(server.json, 'loads', side_effect=AssertionError('Reparsed cached book')):
            server.load(a['id'])
        changed = {**self.book, 'title':'New title'}
        (self.path/'book.json').write_text(json.dumps(changed))
        self.assertEqual(server.load(a['id'])['title'], 'New title')
        (self.path/'highlights.json').write_text('[{"id":"external", "note":"kept"}]')
        self.assertEqual(server.load(a['id'])['highlights'][0]['note'], 'kept')

    def test_full_metadata_saves_preserve_latest_annotations(self):
        h = self.client.post(self.url+'/highlights/selection', json={'chapter':0,'char_start':0,'char_end':1}).json()
        self.client.patch(self.url, json={'archived':True})
        server.book_cache.clear()
        b = server.load(self.book['id'])
        self.assertTrue(b['archived']); self.assertEqual(b['highlights'][0]['id'], h['id'])

    def test_large_json_is_compressed_but_remains_exact(self):
        response = self.client.get(self.url, headers={'Accept-Encoding':'gzip'})
        self.assertEqual(response.headers['Content-Encoding'], 'gzip')
        self.assertEqual(response.json()['chapters'], self.book['chapters'])
        self.assertLess(int(response.headers['Content-Length']), len(response.content)//10)

    def test_binary_ranges_match_linear_reference_at_boundaries(self):
        words = [{'charStart':i*3, 'charEnd':i*3+2, 'start':i*.7, 'end':(i+1)*.7} for i in range(300)]
        mapping = {'words':words,'duration':210}
        for first,last in [(0,1),(2,3),(2,4),(899,900),(30,63),(301,750)]:
            overlap = [w for w in words if w['charEnd']>first and w['charStart']<last]
            expected = {'start':overlap[0]['start'],'end':overlap[-1]['end']} if overlap else {'start':None,'end':None}
            self.assertEqual(server.selection_audio_range(mapping,first,last),expected)

    def test_cached_reader_responses_invalidate_after_annotation_edits(self):
        self.assertEqual(self.client.get(self.url).json()['highlights'], [])
        h = self.client.post(self.url+'/highlights/selection', json={'chapter':0,'char_start':0,'char_end':5}).json()
        self.assertEqual(self.client.get(self.url).json()['highlights'][0]['id'], h['id'])
        self.client.patch(self.url+'/highlights/'+h['id'], json={'note':'Latest'})
        self.assertEqual(self.client.get(self.url).json()['highlights'][0]['note'], 'Latest')
        self.client.delete(self.url+'/highlights/'+h['id'])
        self.assertEqual(self.client.get(self.url).json()['highlights'], [])
