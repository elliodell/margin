"""Bounded, memory-aware, fair admission for narration work."""
from collections import OrderedDict, Counter, deque
from concurrent.futures import Future, ThreadPoolExecutor
import os
import threading
import psutil

GiB = 1024**3

def memory_allows_second(active):
    memory = psutil.virtual_memory()
    reserve = max(4*GiB, memory.total * .12)
    # Include room for a model that is still loading and hasn't raised RSS yet.
    return memory.available >= reserve + 8*GiB*(1+active)

class FairAudioExecutor:
    def __init__(self, max_workers=None, admission=memory_allows_second):
        self.max_workers = max_workers or max(1, min(2, (os.cpu_count() or 2)//4))
        self.admission = admission
        self.pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix='narrator')
        self.pending = OrderedDict()
        self.active = Counter()
        self.condition = threading.Condition()
        self.closed = False
        self.dispatcher = None

    def submit(self, function, book_id, *args):
        future = Future()
        with self.condition:
            if self.closed: raise RuntimeError('Narration queue is shutting down')
            self.pending.setdefault(book_id, deque()).append((future, function, book_id, args))
            if self.dispatcher is None:
                self.dispatcher = threading.Thread(target=self._dispatch, name='narration-admission', daemon=True)
                self.dispatcher.start()
            self.condition.notify_all()
        return future

    def _dispatch(self):
        while True:
            with self.condition:
                count = sum(self.active.values())
                if self.closed: return
                if not self.pending or count >= self.max_workers or (count and not self.admission(count)):
                    self.condition.wait(timeout=2); continue
                # Prefer another book, then rotate the queue after every section.
                book_id = next((b for b in self.pending if not self.active[b]), next(iter(self.pending)))
                queue = self.pending[book_id]
                task = queue.popleft()
                if queue: self.pending.move_to_end(book_id)
                else: del self.pending[book_id]
                if not task[0].set_running_or_notify_cancel(): continue
                self.active[book_id] += 1
                self.pool.submit(self._run, task)

    def _run(self, task):
        future, function, book_id, args = task
        try: future.set_result(function(book_id, *args))
        except BaseException as exc: future.set_exception(exc)
        finally:
            with self.condition:
                self.active[book_id] -= 1
                if not self.active[book_id]: del self.active[book_id]
                self.condition.notify_all()

    def shutdown(self, wait=True, cancel_futures=False):
        with self.condition:
            self.closed = True
            if cancel_futures:
                for queue in self.pending.values():
                    for future, *_ in queue: future.cancel()
            self.pending.clear(); self.condition.notify_all()
        if self.dispatcher and wait: self.dispatcher.join(timeout=3)
        self.pool.shutdown(wait=wait, cancel_futures=cancel_futures)
