import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import server
from audio_scheduler import FairAudioExecutor, memory_allows_second, GiB

class SchedulerTests(unittest.TestCase):
    def test_two_books_run_together_and_queue_rotates(self):
        gate=threading.Event();started=[];changed=threading.Condition()
        executor=FairAudioExecutor(2,admission=lambda _:True)
        def work(book, chapter):
            with changed: started.append((book,chapter));changed.notify_all()
            gate.wait(3)
        try:
            with executor.condition:
                futures=[executor.submit(work,'a',i) for i in range(3)]+[executor.submit(work,'b',0),executor.submit(work,'c',0)]
            with changed: self.assertTrue(changed.wait_for(lambda:len(started)>=2,timeout=2))
            self.assertEqual({b for b,_ in started},{'a','b'})
            gate.set()
            for future in futures: future.result(timeout=3)
            self.assertLess(started.index(('c',0)),started.index(('a',2)))
        finally: gate.set();executor.shutdown(cancel_futures=True)
    def test_memory_pressure_holds_extra_job_without_cancelling_current(self):
        gate=threading.Event();started=threading.Event();second=threading.Event()
        executor=FairAudioExecutor(2,admission=lambda _:False)
        try:
            a=executor.submit(lambda _: (started.set(),gate.wait(3)),'a')
            self.assertTrue(started.wait(1));b=executor.submit(lambda _:second.set(),'b')
            self.assertFalse(second.wait(.15));gate.set();a.result(2);b.result(2);self.assertTrue(second.is_set())
        finally: gate.set();executor.shutdown(cancel_futures=True)
    def test_cancelled_queued_job_is_not_started(self):
        gate=threading.Event();started=threading.Event()
        executor=FairAudioExecutor(1)
        try:
            a=executor.submit(lambda _:(started.set(),gate.wait(3)),'a');self.assertTrue(started.wait(1))
            b=executor.submit(lambda _:self.fail('Cancelled task ran'),'b');self.assertTrue(b.cancel())
            gate.set();a.result(2)
        finally: gate.set();executor.shutdown(cancel_futures=True)
    def test_headroom_accounts_for_loading_model(self):
        from types import SimpleNamespace
        with patch('audio_scheduler.psutil.virtual_memory',return_value=SimpleNamespace(total=96*GiB,available=40*GiB)):
            self.assertTrue(memory_allows_second(1))
        with patch('audio_scheduler.psutil.virtual_memory',return_value=SimpleNamespace(total=96*GiB,available=18*GiB)):
            self.assertFalse(memory_allows_second(1))

class ProcessCommitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        for name,value in [('DATA',Path(self.temp.name)),('stopping',threading.Event()),('jobs',{})]:
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        self.book={'id':'d'*32,'title':'Test','author':'Test','voice':'am_michael','chapters':[{'title':'One','text':'Hello world'}],'highlights':[]}
        server.save(self.book);self.key=self.book['id']+':0:am_michael'
    def fake_render(self,text,voice,chapter,base,progress,cancelled):
        self.assertFalse(cancelled());progress(50)
        # A website annotation arrives while speech generation is running.
        b=server.load(self.book['id']);b['highlights']=[{'id':'h','chapter':0,'voice':voice,'charStart':0,'charEnd':5,'text':'Hello','note':'Keep me','created':'today','start':None,'end':None}];server.save_highlights(b)
        mapping={'duration':1,'words':[{'text':'Hello','charStart':0,'charEnd':5,'start':0,'end':.5}], 'voice':voice,'chapter':chapter}
        Path(str(base)+'.partial.wav').write_bytes(b'RIFFtest');Path(str(base)+'.partial.json').write_text(json.dumps(mapping));return mapping
    def test_parent_preserves_live_highlights_and_publishes_only_complete_audio(self):
        with patch.object(server.audio_process,'render',side_effect=self.fake_render): server.synthesize_in_process(self.book['id'],0,'am_michael',self.key)
        self.assertEqual(server.jobs[self.key]['state'],'ready')
        h=server.load(self.book['id'])['highlights'][0]
        self.assertEqual(h['note'],'Keep me');self.assertEqual(h['start'],0)
        self.assertFalse(list(server.folder(self.book['id']).glob('*.partial.*')))
    def test_worker_crash_retries_without_publishing_partial_audio(self):
        with patch.object(server.audio_process,'render',side_effect=RuntimeError('worker stopped')),self.assertLogs('margin.audio',level='ERROR'):
            server.synthesize_in_process(self.book['id'],0,'am_michael',self.key)
        self.assertEqual(server.jobs[self.key]['state'],'retrying')
        self.assertFalse(list(server.folder(self.book['id']).glob('*.wav')))
    def test_deleted_book_is_never_recreated(self):
        def deleted(*args):
            import shutil
            shutil.rmtree(server.folder(self.book['id']));raise InterruptedError()
        with patch.object(server.audio_process,'render',side_effect=deleted): server.synthesize_in_process(self.book['id'],0,'am_michael',self.key)
        self.assertFalse(server.folder(self.book['id']).exists())

class WorkerRestartTests(unittest.TestCase):
    def test_restarting_a_dead_worker_closes_its_pipes(self):
        import audio_process
        from unittest.mock import MagicMock
        worker = audio_process.Worker()
        dead = MagicMock()
        dead.poll.return_value = 1
        worker.process = dead
        replacement = MagicMock()
        replacement.poll.return_value = None
        replacement.stdout.__iter__.return_value = iter(())
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(audio_process, 'ROOT', Path(tmp)):
                with patch.object(audio_process.subprocess, 'Popen', return_value=replacement):
                    worker.start()
        dead.stdin.close.assert_called_once()
        dead.stdout.close.assert_called_once()
        self.assertIs(worker.process, replacement)
