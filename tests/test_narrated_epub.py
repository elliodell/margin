import io
import json
import re
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
import narrated_epub as epub
import server


class NarratedEPUBTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name, value in [('DATA', Path(self.temp.name)), ('publication_jobs', {}), ('jobs', {}), ('stopping', threading.Event())]:
            p = patch.object(server, name, value); p.start(); self.addCleanup(p.stop)
        self.audio_submit = patch.object(server.executor, 'submit').start()
        self.package_submit = patch.object(server.publication_executor, 'submit').start()
        self.addCleanup(patch.stopall)
        self.client = TestClient(server.app)
        self.book = {'id': 'f' * 32, 'title': 'A & B: narrated', 'author': 'Test Author', 'voice': 'am_michael',
                     'publicationRequired': True, 'sourceFormat': 'pdf', 'pageCount': 2, 'highlights': [], 'chapters': [
                         {'title': 'One · Page 1', 'text': 'Hello 🌍 & welcome.\n\nA thought worth keeping.', 'pageStart': 1, 'pageEnd': 1},
                         {'title': 'Two · Page 2', 'text': 'Next section. Keep listening.', 'pageStart': 2, 'pageEnd': 2}]}
        for c in self.book['chapters']:
            c['pages'] = [{'number': c['pageStart'], 'charStart': 0, 'charEnd': len(c['text'])}]
        server.save(self.book)
        self.root = server.folder(self.book['id'])
        self.url = '/api/books/' + self.book['id']

    def audio(self):
        for i, c in enumerate(self.book['chapters']):
            words = [{'text': m.group(), 'charStart': m.start(), 'charEnd': m.end(), 'start': j * .3 + .05, 'end': j * .3 + .2}
                     for j, m in enumerate(re.finditer(r'\S+', c['text']))]
            duration = len(words) * .3 + .1
            (self.root / f'{i}-am_michael.json').write_text(json.dumps({'words': words, 'duration': duration, 'voice': 'am_michael'}))
            sf.write(str(self.root / f'{i}-am_michael.wav'), np.sin(np.arange(round(duration * 24000)) * .04) * .03, 24000)

    def build(self):
        self.audio()
        server.build_publication(self.book['id'])
        path = server.publication_path(self.book)
        self.assertTrue(path.exists(), server.publication_jobs)
        return path

    def test_complete_package_is_the_source_for_text_timing_audio_and_download(self):
        # Preparation cannot expose a partial book through the reader API.
        pending = self.client.get(self.url).json()
        self.assertEqual(pending['chapters'], [])
        self.assertEqual(pending['publication']['state'], 'preparing')
        self.assertEqual(self.client.get(self.url + '/narrated.epub').status_code, 409)
        path = self.build()
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.read('mimetype'), b'application/epub+zip')
            self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
            opf = ET.fromstring(z.read('EPUB/package.opf'))
            self.assertEqual(opf.attrib['version'], '3.0')
            self.assertEqual(len(opf.findall('o:spine/o:itemref', epub.X)), 2)
            self.assertEqual(len(opf.findall('o:manifest/o:item[@media-overlay]', epub.X)), 2)
            audio = z.read('EPUB/audio/0.m4a')
        # No fallback to the old loose WAV/timing files is possible after this.
        for p in self.root.glob('[0-9]*-am_michael.*'): p.unlink()
        ready = self.client.get(self.url).json()
        self.assertEqual(ready['publication']['state'], 'ready')
        self.assertEqual([c['text'] for c in ready['chapters']], [c['text'] for c in self.book['chapters']])
        self.assertEqual(ready['chapters'][1]['pages'], self.book['chapters'][1]['pages'])
        for i, chapter in enumerate(ready['chapters']):
            self.assertAlmostEqual(chapter['duration'], epub.read_timing(*epub.package_key(path), i)['duration'])
        t = self.client.get(self.url + '/audio/0/am_michael/timing').json()
        self.assertEqual(t['source'], 'epub3-media-overlay')
        self.assertEqual(t['words'][0]['start'], 0)
        self.assertEqual(t['words'][-1]['end'], t['duration'])
        for left, right in zip(t['words'], t['words'][1:]): self.assertEqual(left['end'], right['start'])
        for w in t['words']: self.assertEqual(w['text'], ready['chapters'][0]['text'][w['charStart']:w['charEnd']])
        self.assertEqual(self.client.get(self.url + '/audio/0/am_michael/file').content, audio)
        self.assertEqual(self.client.get(self.url + '/narrated.epub').content, path.read_bytes())
        selected = self.client.post(self.url + '/highlights/selection', json={'chapter': 0, 'char_start': 0, 'char_end': 5}).json()
        self.assertIsNotNone(selected['start'])
        self.assertEqual(self.client.get('/api/books').json()[0]['audioProgress']['percent'], 100)
        h = self.client.post(self.url + '/highlights', json={'chapter': 0, 'at': 1}).json()
        exported = self.client.get(self.url + '/highlights/' + h['id'] + '/clip')
        self.assertEqual(exported.status_code, 200)
        samples, rate = sf.read(io.BytesIO(exported.content))
        self.assertAlmostEqual(len(samples) / rate, h['end'] - h['start'], delta=.05)
        server.migrate_publications()
        self.audio_submit.assert_not_called()
        self.package_submit.assert_not_called()

    def test_spacing_repair_preserves_audio_timings_pages_and_highlights(self):
        path = self.build()
        old_text = self.book['chapters'][0]['text']
        old_timing = epub.read_timing(*epub.package_key(path), 0)
        self.book['chapters'][0]['text'] = old_text.replace('\n\n', '  ')
        target = self.root / 'spacing-repaired.epub'
        epub.rewrite_spacing(self.book, path, target)
        contents = epub.read_book(*epub.package_key(target))
        self.assertEqual(contents['chapters'][0]['text'], self.book['chapters'][0]['text'])
        self.assertEqual(contents['chapters'][0]['pages'], self.book['chapters'][0]['pages'])
        self.assertEqual(epub.read_timing(*epub.package_key(target), 0), old_timing)
        self.assertEqual(epub.read_book(*epub.package_key(path))['chapters'][0]['text'], old_text)
        with zipfile.ZipFile(path) as before, zipfile.ZipFile(target) as after:
            for name in before.namelist():
                if name not in {'EPUB/chapter-0.xhtml', 'EPUB/margin.json'}:
                    self.assertEqual(before.read(name), after.read(name), name)
        # Neither adding/removing characters nor same-length word edits are safe.
        for changed in [old_text + ' ', old_text.replace('Hello', 'Other')]:
            self.book['chapters'][0]['text'] = changed
            with self.assertRaisesRegex(ValueError, 'offsets and words'):
                epub.rewrite_spacing(self.book, path, target)

    def test_blank_front_matter_titles_receive_valid_section_labels(self):
        self.book['chapters'][0]['title'] = ''
        server.save(self.book)
        path = self.build()
        with zipfile.ZipFile(path) as z:
            chapter = ET.fromstring(z.read('EPUB/chapter-0.xhtml'))
            self.assertEqual(chapter.findtext('x:head/x:title', namespaces=epub.X), 'Section 1')
            nav = ET.fromstring(z.read('EPUB/nav.xhtml'))
            self.assertTrue(all(''.join(a.itertext()).strip() for a in nav.findall('.//x:a', epub.X)))
        self.assertEqual(self.client.get(self.url).json()['chapters'][0]['title'], 'Section 1')

    def test_iphone_range_playback_and_download_requests_read_exact_epub_bytes(self):
        path = self.build()
        with zipfile.ZipFile(path) as z: audio = z.read('EPUB/audio/1.m4a')
        url = self.url + '/audio/1/am_michael/file'
        for header, start, end in [('bytes=0-0', 0, 0), ('bytes=15-120', 15, 120), ('bytes=-35', len(audio)-35, len(audio)-1), ('bytes=60-', 60, len(audio)-1)]:
            r = self.client.get(url, headers={'Range': header})
            self.assertEqual(r.status_code, 206)
            self.assertEqual(r.content, audio[start:end+1])
            self.assertEqual(r.headers['Content-Range'], f'bytes {start}-{end}/{len(audio)}')
            self.assertEqual(r.headers['Content-Type'], 'audio/mp4')
        self.assertEqual(self.client.head(url).headers['Content-Length'], str(len(audio)))
        for value in ['bytes=99999999-', 'bytes=0-1,4-5', 'bytes=-0', 'bytes=10-1']:
            self.assertEqual(self.client.get(url, headers={'Range': value}).status_code, 416)
        self.assertEqual(self.client.get(url, headers={'Range': 'bytes=0-0', 'If-Range': 'old'}).status_code, 200)
        self.assertEqual(self.client.get(self.url + '/audio/1/am_puck/file').status_code, 409)
        self.assertEqual(self.client.get(self.url + '/audio/2/am_michael/file').status_code, 400)

    def test_highlights_notes_editing_and_exports_survive_conversion(self):
        self.audio()
        start, end = 6, 18
        h = self.client.post(self.url + '/highlights/selection', json={'chapter': 0, 'char_start': start, 'char_end': end}).json()
        self.client.patch(self.url + '/highlights/' + h['id'], json={'note': 'Keep my note'})
        server.build_publication(self.book['id'])
        b = self.client.get(self.url).json()
        self.assertEqual(b['highlights'][0]['id'], h['id'])
        self.assertEqual(b['highlights'][0]['note'], 'Keep my note')
        self.assertEqual(b['highlights'][0]['text'], b['chapters'][0]['text'][start:end])
        edited = self.client.patch(self.url + '/highlights/' + h['id'], json={'start_word': 1, 'end_word': 4}).json()
        self.assertIn('🌍', edited['text'])
        self.assertEqual(edited['note'], 'Keep my note')
        self.assertIn('PDF page 1', self.client.get(self.url + '/export/csv').text)
        self.assertEqual(len(self.client.post(self.url + '/highlights', json={'chapter': 0, 'at': 1}).json()['text']), len(self.book['chapters'][0]['text']))

    def test_migration_is_durable_idempotent_includes_archives_and_preserves_ready_audio(self):
        self.audio()
        self.book.pop('publicationRequired'); self.book['archived'] = True; server.save(self.book)
        old_audio = (self.root / '0-am_michael.wav').read_bytes()
        server.migrate_publications(); server.migrate_publications()
        self.assertTrue(server.load(self.book['id'])['publicationRequired'])
        self.assertTrue(server.load(self.book['id'])['archived'])
        self.assertEqual(self.package_submit.call_count, 1)
        self.audio_submit.assert_not_called()
        self.assertEqual((self.root / '0-am_michael.wav').read_bytes(), old_audio)
        backup = server.DATA / 'backups' / 'epub3-migration' / (self.book['id'] + '.json')
        self.assertEqual(json.loads(backup.read_text()), self.book)
        server.publication_jobs.clear()  # Simulate a stopped/restarted packaging job.
        server.migrate_publications()
        self.assertEqual(self.package_submit.call_count, 2)

    def test_failed_assembly_never_publishes_partial_book_and_can_retry(self):
        self.audio()
        with patch.object(epub, 'build', side_effect=RuntimeError('encoder interrupted')), self.assertLogs('margin.audio', level='ERROR'):
            server.build_publication(self.book['id'])
        self.assertFalse(server.publication_path(self.book).exists())
        self.assertEqual(self.client.get(self.url).json()['chapters'], [])
        server.queue_publication(server.load(self.book['id']))
        self.package_submit.assert_not_called()
        server.publication_jobs[self.book['id']]['retryAt'] = 0
        server.queue_publication(server.load(self.book['id']))
        self.assertEqual(self.package_submit.call_count, 1)
        server.build_publication(self.book['id'])
        self.assertEqual(server.publication_status(self.book)['state'], 'ready')

    def test_deleting_or_stopping_during_assembly_cannot_publish_or_recreate_book(self):
        self.audio()
        def deleted(*args): server.delete_book(self.book['id']); raise InterruptedError()
        with patch.object(epub, 'build', side_effect=deleted): server.build_publication(self.book['id'])
        self.assertFalse(self.root.exists())
        self.assertNotIn(self.book['id'], server.publication_jobs)

    def test_alignment_handles_dropped_quotes_but_never_guesses_different_words(self):
        for text, token in [('memory’(Anālayo', 'memory(Anālayo'), ('id(‘b8ce2’)', 'id(b8ce2)'), ('teachings’(Anderson', 'teachings(Anderson')]:
            a, b = server.align_token(text, token, 0)
            self.assertEqual((a, b), (0, len(text)))
        self.assertEqual(server.align_token('first memory’(Author then memory(Author', 'memory(Author', 6), (6, 20))
        with self.assertRaises(RuntimeError): server.align_token('different words', 'missing', 0)

    def test_clip_without_an_encoder_reports_unavailable_instead_of_crashing(self):
        self.build()
        h = self.client.post(self.url + '/highlights', json={'chapter': 0, 'at': 1}).json()
        with patch.object(epub.shutil, 'which', return_value='/nonexistent/ffmpeg'):
            response = self.client.get(self.url + '/highlights/' + h['id'] + '/clip')
        self.assertEqual(response.status_code, 503)

if __name__ == '__main__': unittest.main()
