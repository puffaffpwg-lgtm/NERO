"""Bounded STT dispatch with per-speaker exclusion and ordered result delivery."""
import asyncio
from collections import deque


class STTQueue:
    def __init__(self, workers=2, maxsize=8):
        self.workers = workers
        self.maxsize = maxsize
        self.pending = deque()
        self.changed = asyncio.Event()
        self.active = 0

    def qsize(self):
        return sum(task is None for _, task in self.pending)

    def put_nowait(self, item):
        if self.qsize() >= self.maxsize:
            raise asyncio.QueueFull
        self.pending.append([item, None])
        self.changed.set()

    async def run(self, recognize, deliver):
        busy = set()
        tasks = set()
        try:
            while True:
                self.changed.clear()
                for entry in self.pending:
                    item, task = entry
                    key = item[0]
                    if self.active >= self.workers:
                        break
                    if task is None and key not in busy:
                        task = asyncio.create_task(recognize(item))
                        entry[1] = task
                        busy.add(key)
                        tasks.add(task)
                        self.active += 1
                        task.add_done_callback(lambda _: self.changed.set())
                # Commit in capture order, even when another speaker finishes first.
                while self.pending and self.pending[0][1] is not None and self.pending[0][1].done():
                    item, task = self.pending.popleft()
                    tasks.remove(task)
                    busy.remove(item[0])
                    self.active -= 1
                    await deliver(item, task)
                    self.changed.set()
                await self.changed.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.pending.clear()
            self.active = 0
