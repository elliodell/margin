import copy
import json
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import server
from readwise_sync import ReadwiseSync, ReadwiseError, payloads, read_json


class ReadwiseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.book = {'id': 'a'*32, 'title': 'A Book', 'author': 'An Author',
                     'chapters': [{'title': 'One', 'text': 'Hello 😀 readers.'}],
                     'highlights': [{'id': 'b'*32, 'chapter': 0, 'charStart': 0, 'charEnd': 16,
                                     'text': 'Hello 😀 readers.', 'note': 'My note', 'created': '2026-11-18T10:00:00Z'}]}
        self.sync = ReadwiseSync(lambda: self.root/'readwise', lambda: [copy.deepcopy(self.book)])
        self.remote = Mock(side_effect=self.respond)
        self.sync.request = self.remote
        self.sync.configure('test-key')
        self.remote.reset_mock()

    def respond(self, token, path, method='GET', body=None):
        if path == 'auth/': return None
        if method == 'POST': return [{'id': 123, 'modified_highlights': [456]}]
        if method == 'PATCH': return {'id': 456}
        raise AssertionError(path)

    def test_validation_private_key_and_write_only_status(self):
        self.assertEqual(stat.S_IMODE((self.root/'readwise/connection.json').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.root/'readwise').stat().st_mode), 0o700)
        self.assertNotIn('test-key', json.dumps(self.sync.status()))
        self.remote.side_effect = ReadwiseError(401, 'Rejected')
        with self.assertRaises(ReadwiseError): self.sync.configure('bad-key')
        self.assertEqual(self.sync.config()['token'], 'test-key')
        for token in ('', 'key\nheader', '☃', 'x'*513):
            with self.assertRaises(ReadwiseError): self.sync.configure(token)

    def test_upload_metadata_unicode_and_restart_does_not_duplicate(self):
        self.sync.run_once()
        call = next(c for c in self.remote.call_args_list if len(c.args) > 2 and c.args[2] == 'POST')
        p = call.args[3]['highlights'][0]
        self.assertEqual(p['text'], 'Hello 😀 readers.')
        self.assertEqual((p['title'], p['author'], p['note'], p['source_type']), ('A Book', 'An Author', 'My note', 'margin'))
        self.assertEqual(self.sync.status()['pending'], 0)
        replacement = ReadwiseSync(lambda: self.root/'readwise', self.sync.records)
        replacement.request = Mock(side_effect=AssertionError('No duplicate'))
        replacement.run_once()
        self.assertEqual(replacement.status()['synced'], 1)

    def test_edits_patch_existing_remote_and_empty_note_clears(self):
        self.sync.run_once(); self.remote.reset_mock()
        self.book['highlights'][0].update(text='Changed passage', note='')
        self.sync.run_once()
        self.remote.assert_called_once_with('test-key', 'highlights/456/', 'PATCH', {'text': 'Changed passage', 'note': '', 'location': 1})

    def test_create_omits_blank_note_but_patch_can_clear_it(self):
        self.book['highlights'][0]['note'] = ''
        self.sync.run_once()
        post = next(c for c in self.remote.call_args_list if c.args[2] == 'POST')
        self.assertNotIn('note', post.args[3]['highlights'][0])
        patch_call = self.remote.call_args_list[-1]
        self.assertEqual(patch_call.args[3]['note'], '')
        self.assertEqual(self.sync.status()['pending'], 0)

    def test_retry_after_survives_restart_and_no_receipt_before_success(self):
        self.remote.side_effect = ReadwiseError(429, 'Busy', 120)
        before = time.time(); self.sync.run_once()
        self.assertEqual(self.sync.status()['pending'], 1)
        self.assertGreaterEqual(self.sync.status()['retryAt'], before+120)
        replacement = ReadwiseSync(lambda: self.root/'readwise', self.sync.records)
        replacement.request = Mock(side_effect=AssertionError('Backoff'))
        replacement.run_once()
        state = read_json(self.sync.state_path('test-key')); state['retryAt'] = 0
        self.sync.state_path('test-key').write_text(json.dumps(state))
        self.remote.side_effect = self.respond
        self.sync.run_once()
        self.assertEqual(self.sync.status()['pending'], 0)
        self.assertIsNone(self.sync.status()['error'])

    def test_replay_recovers_remote_id_then_updates_note(self):
        def replay(token, path, method='GET', body=None):
            if method == 'POST': return [{'id':123, 'modified_highlights':[]}]
            if method == 'PATCH': return {'id':456}
            return {'results':[{'id':456,'url':next(payloads(self.book))[1]['highlight_url']}], 'next':None}
        self.remote.side_effect = replay
        self.sync.run_once()
        self.assertEqual(self.sync.status()['pending'], 0)
        self.assertIn('highlights/?book_id=123', self.remote.call_args_list[1].args[1])

    def test_pause_disconnect_and_rotated_key_have_separate_receipts(self):
        self.sync.configure(enabled=False); self.remote.reset_mock(); self.sync.run_once()
        self.remote.assert_not_called()
        self.sync.configure(enabled=True); self.sync.run_once()
        self.sync.disconnect(); self.remote.reset_mock(); self.sync.run_once()
        self.remote.assert_not_called()
        self.assertFalse(self.sync.status()['connected'])
        self.sync.configure('other-key'); self.sync.run_once()
        self.assertTrue(any(c.args[0] == 'other-key' and len(c.args)>2 and c.args[2]=='POST' for c in self.remote.call_args_list))

    def test_long_passages_split_without_losing_text_and_pdf_page_is_used(self):
        text = '😀'*17000; self.book['highlights'][0]['text'] = text
        self.book['chapters'][0]['pages'] = [{'number':14,'charStart':0,'charEnd':100}]
        parts = list(payloads(self.book))
        self.assertEqual(''.join(p['text'] for _,p in parts), text)
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(p['location'] == 14 and p['location_type'] == 'page' for _,p in parts))
        self.assertEqual(len({p['highlight_url'] for _,p in parts}), 3)

    def test_oversize_note_keeps_pending_but_other_highlights_upload(self):
        self.book['highlights'][0]['note'] = 'x'*8192
        other = dict(self.book['highlights'][0], id='c'*32, text='Second', note='Okay', charStart=20)
        self.book['highlights'].append(other)
        self.sync.run_once()
        self.assertEqual((self.sync.status()['synced'], self.sync.status()['pending']), (1,1))
        self.assertIn('8,191', self.sync.status()['error'])
        self.book['highlights'][0]['note'] = 'Shortened'; self.sync.run_once()
        self.assertEqual(self.sync.status()['pending'], 0)
        self.assertIsNone(self.sync.status()['error'])

    def test_local_deletion_never_deletes_readwise(self):
        self.sync.run_once(); self.remote.reset_mock()
        self.book['highlights'] = []; self.sync.run_once()
        self.remote.assert_not_called()

    def test_api_guards_token_and_reads_library_highlights(self):
        with patch.object(server, 'DATA', self.root), patch.object(server, 'readwise', self.sync):
            client = TestClient(server.app)
            result = client.get('/api/integrations/readwise')
            self.assertEqual(result.headers['cache-control'], 'no-store')
            self.assertNotIn('test-key', result.text)
            denied = client.put('/api/integrations/readwise', json={'enabled':False}, headers={'Origin':'https://evil.example'})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(client.put('/api/integrations/readwise', json={'enabled':False}).status_code, 200)
            self.assertFalse(self.sync.config()['enabled'])
            server.save(self.book)
            self.assertEqual(server.readwise_records()[0]['highlights'], self.book['highlights'])
            self.sync.wake.clear()
            server.save_highlights(server.load(self.book['id']))
            self.assertTrue(self.sync.wake.is_set(), 'A saved highlight queues an upload')


if __name__ == '__main__':
    unittest.main()
