"""Bounded best-effort service extraction, never on the response critical path."""
import queue
import threading


class MemoryJobs:
    def __init__(self, capacity=8):
        self.pending = queue.Queue(maxsize=capacity)
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.worker = None
        self.skipped = 0
        self.failed = 0

    def submit(self, job):
        with self.lock:
            if self.stopped.is_set():
                return False
            try:
                self.pending.put_nowait(job)
            except queue.Full:
                self.skipped += 1
                return False
            if self.worker is None:
                self.worker = threading.Thread(target=self._run, name="nero-memory", daemon=True)
                self.worker.start()
            return True

    def _run(self):
        while not self.stopped.is_set():
            try:
                job = self.pending.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                if not self.stopped.is_set():
                    job()
            except Exception:
                # Optional memory must never expose upstream/user data in logs.
                self.failed += 1
            finally:
                self.pending.task_done()

    def close(self):
        with self.lock:
            self.stopped.set()
            while True:
                try:
                    self.pending.get_nowait()
                    self.pending.task_done()
                except queue.Empty:
                    break
        if self.worker is not None:
            self.worker.join(timeout=0.2)
