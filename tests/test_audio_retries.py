import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from fastapi.testclient import TestClient
import server


class AudioRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patches = [patch.object(server, 'DATA', Path(self.temp.name)),
                        patch.object(server, 'jobs', {}),
                        patch.object(server, 'stopping', threading.Event()),
                        patch.object(server, 'pipeline', None)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.submit_patch = patch.object(server.executor, 'submit')
        self.submit = self.submit_patch.start()
        self.addCleanup(self.submit_patch.stop)
        self.client = TestClient(server.app)
        self.book = server.demo()
        self.book.pop('demo')
        self.book['chapters'] = [{'title': 'One', 'text': 'Hello'}, {'title': 'Two', 'text': 'World'}]
        self.book['voice'] = 'am_michael'
        server.save(self.book)
        self.bid = self.book['id']
        self.key = f'{self.bid}:0:am_michael'
        self.request = server.Generate(chapter=0)

    def test_failed_worker_releases_queue_then_retries_to_success(self):
        audio = SimpleNamespace(cpu=lambda: SimpleNamespace(numpy=lambda: np.zeros(2400)))
        token = SimpleNamespace(text='Hello', start_ts=0, end_ts=0.1)
        result = SimpleNamespace(audio=audio, tokens=[token])
        pipeline = Mock(side_effect=[RuntimeError('Temporary synthesis failure'), iter([result])])
        modules = {'torch': SimpleNamespace(set_num_threads=lambda _: None),
                   'kokoro': SimpleNamespace(KPipeline=lambda **_: pipeline)}
        with patch.dict(sys.modules, modules), patch.object(server.time, 'time', return_value=1000):
            server.generate(self.bid, self.request)
            with self.assertLogs('margin.audio', level='ERROR'):
                server.synthesize(self.bid, 0, 'am_michael', self.key)
            self.assertEqual(server.status(self.bid, 0, 'am_michael')['state'], 'retrying')
            self.assertEqual(server.jobs[self.key]['retryAt'], 1030)
            self.assertEqual(server.audio_progress(self.book, 'am_michael')['retrying'], 1)
            # Other work can be queued during the retry delay.
            server.generate(self.bid, server.Generate(chapter=1))
            self.assertEqual(self.submit.call_count, 2)
            server.generate(self.bid, self.request)
            server.run_due_retries()
            self.assertEqual(self.submit.call_count, 2)
        with patch.dict(sys.modules, modules), patch.object(server.time, 'time', return_value=1030):
            server.run_due_retries()
            server.run_due_retries()
            self.assertEqual(self.submit.call_count, 3)
            server.synthesize(self.bid, 0, 'am_michael', self.key)
        self.assertEqual(server.status(self.bid, 0, 'am_michael')['state'], 'ready')
        self.assertNotIn('0:am_michael', server.audio_plan(self.bid))
        base = server.artifact(self.bid, 0, 'am_michael')
        self.assertTrue(Path(str(base)+'.wav').read_bytes().startswith(b'RIFF'))
        self.assertEqual(json.loads(Path(str(base)+'.json').read_text())['words'][0]['text'], 'Hello')
        server.generate(self.bid, self.request)
        self.assertEqual(self.submit.call_count, 3)

    def test_backoff_keeps_retrying_with_fifteen_minute_maximum(self):
        with patch.object(server.time, 'time', return_value=1000):
            server.generate(self.bid, self.request)
            for attempt, delay in enumerate([30, 60, 120, 240, 480, 900, 900, 900, 900, 900], 1):
                server.retry_failed_audio(self.bid, 0, 'am_michael', self.key, RuntimeError('offline'))
                job = server.jobs[self.key]
                self.assertEqual((job['state'], job['failures'], job['retryAt']), ('retrying', attempt, 1000+delay))
                self.assertEqual(server.audio_plan(self.bid)['0:am_michael']['failures'], attempt)

    def test_restart_restores_requests_and_delay_without_regenerating_ready_audio(self):
        base = server.artifact(self.bid, 0, 'am_michael')
        Path(str(base)+'.wav').write_bytes(b'existing audio')
        Path(str(base)+'.json').write_text('{}')
        with patch.object(server.time, 'time', return_value=1000):
            server.generate(self.bid, server.Generate(chapter=0, voice='am_puck'))
            server.retry_failed_audio(self.bid, 0, 'am_puck', f'{self.bid}:0:am_puck', RuntimeError('offline'))
            server.generate(self.bid, server.Generate(chapter=1))
        server.jobs.clear()
        self.submit.reset_mock()
        with patch.object(server.time, 'time', return_value=1010):
            server.recover_audio_jobs()
            server.recover_audio_jobs()
        self.assertEqual(self.submit.call_count, 1)
        self.assertEqual(self.submit.call_args.args[2:4], (1, 'am_michael'))
        self.assertEqual(server.jobs[f'{self.bid}:0:am_puck']['retryAt'], 1030)
        self.assertNotIn(f'{self.bid}:1:am_puck', server.jobs)
        self.assertEqual(Path(str(base)+'.wav').read_bytes(), b'existing audio')

    def test_legacy_partial_import_is_resumed_but_unused_demo_is_not(self):
        unused_demo = server.demo()
        server.recover_audio_jobs()
        self.assertEqual(self.submit.call_count, 2)
        self.assertFalse(any(key.startswith(unused_demo['id']) for key in server.jobs))
        self.assertEqual(len(server.audio_plan(self.bid)), 2)

    def test_deletion_cancels_retries_without_recreating_book(self):
        server.generate(self.bid, self.request)
        server.retry_failed_audio(self.bid, 0, 'am_michael', self.key, RuntimeError('offline'))
        self.client.delete(f'/api/books/{self.bid}')
        with patch.object(server.time, 'time', return_value=10**12):
            server.run_due_retries()
            server.retry_failed_audio(self.bid, 0, 'am_michael', self.key, RuntimeError('late failure'))
            server.recover_audio_jobs()
        self.assertEqual(self.submit.call_count, 1)
        self.assertFalse(server.folder(self.bid).exists())
        self.assertNotIn(self.key, server.jobs)

    def test_background_loop_retries_without_a_browser(self):
        server.generate(self.bid, self.request)
        with patch.object(server, 'retry_delay', return_value=0):
            server.retry_failed_audio(self.bid, 0, 'am_michael', self.key, RuntimeError('offline'))
        retried = threading.Event()
        self.submit.side_effect = lambda *args: retried.set()
        worker = threading.Thread(target=server.retry_loop)
        worker.start()
        try:
            self.assertTrue(retried.wait(4), 'Background loop did not queue the retry')
        finally:
            server.stopping.set()
            worker.join(timeout=3)
        self.assertEqual(self.submit.call_count, 2)
        self.assertIn('0:am_michael', server.audio_plan(self.bid))

    def test_shutdown_leaves_request_saved_and_does_not_retry(self):
        server.generate(self.bid, self.request)
        server.retry_failed_audio(self.bid, 0, 'am_michael', self.key, RuntimeError('offline'))
        server.stopping.set()
        with patch.object(server.time, 'time', return_value=10**12):
            server.run_due_retries()
            server.synthesize(self.bid, 0, 'am_michael', self.key)
        self.assertEqual(self.submit.call_count, 1)
        self.assertIn('0:am_michael', server.audio_plan(self.bid))
