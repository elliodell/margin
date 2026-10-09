import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voice_migration import switch_pending


class VoiceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.backup = self.data / 'backups' / 'puck'

    def book(self, name, ready=False, voice='am_michael'):
        directory = self.data / name
        directory.mkdir()
        book = {'id': name, 'title': name, 'voice': voice, 'publicationRequired': True,
                'chapters': [{'text': 'First chapter'}, {'text': 'Second chapter'}], 'highlights': []}
        (directory / 'book.json').write_text(json.dumps(book))
        (directory / 'audio-jobs.json').write_text(json.dumps({f'1:{voice}': {'failures': 2}}))
        (directory / '0-am_michael.wav').write_bytes(b'preserved recording')
        if ready:
            (directory / f'narrated-{voice}.epub').write_bytes(b'completed publication')
        return directory

    def test_only_pending_books_switch_and_old_recordings_are_retained(self):
        pending = self.book('pending')
        completed = self.book('completed', ready=True)
        existing = self.book('already-puck', voice='am_puck')
        before_completed = {p.name: p.read_bytes() for p in completed.iterdir()}
        before_pending = {p.name: p.read_bytes() for p in pending.iterdir()}
        report = switch_pending(self.data, 'am_puck', self.backup)
        self.assertEqual([b['id'] for b in report], ['pending'])
        self.assertEqual(json.loads((pending / 'book.json').read_text())['voice'], 'am_puck')
        self.assertEqual(set(json.loads((pending / 'audio-jobs.json').read_text())), {'0:am_puck', '1:am_puck'})
        self.assertEqual((pending / '0-am_michael.wav').read_bytes(), b'preserved recording')
        self.assertEqual({p.name: p.read_bytes() for p in completed.iterdir()}, before_completed)
        self.assertEqual((self.backup / 'pending' / 'book.json').read_bytes(), before_pending['book.json'])
        self.assertEqual(switch_pending(self.data, 'am_puck', self.backup), [])

    def test_legacy_highlights_are_not_silently_retimed(self):
        directory = self.book('has-highlights')
        (directory / 'highlights.json').write_text(json.dumps([{'id': 'keep', 'start': 12, 'voice': 'am_michael'}]))
        before = (directory / 'book.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'saved highlights'):
            switch_pending(self.data, 'am_puck', self.backup)
        self.assertEqual((directory / 'book.json').read_bytes(), before)

    def test_write_failure_restores_all_original_metadata(self):
        directory = self.book('pending')
        before = {p.name: p.read_bytes() for p in directory.iterdir()}
        original_replace = Path.replace
        def replace(path, target):
            if path.name == 'book.json.voice-change':
                raise OSError('disk full')
            return original_replace(path, target)
        with patch.object(Path, 'replace', replace), self.assertRaisesRegex(OSError, 'disk full'):
            switch_pending(self.data, 'am_puck', self.backup)
        self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)
