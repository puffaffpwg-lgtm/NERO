import asyncio

import pytest

from nero_backend.stt_queue import STTQueue
from nero_backend.discord_bot import LocalSTT


@pytest.mark.parametrize("workers", [1, 2])
def test_speaker_fifo_parallelism_and_ordered_delivery(workers):
    async def exercise():
        queue = STTQueue(workers)
        first = asyncio.Event()
        other = asyncio.Event()
        release = asyncio.Event()
        delivered = asyncio.Event()
        started = []
        results = []

        async def recognize(item):
            started.append(item)
            if item == ("A", 1):
                first.set()
                await release.wait()
            if item[0] == "B":
                other.set()
            return item

        async def deliver(item, task):
            assert task.result() == item
            results.append(item)
            if len(results) == 3:
                delivered.set()

        items = [("A", 1), ("A", 2), ("B", 1)]
        for item in items:
            queue.put_nowait(item)
        runner = asyncio.create_task(queue.run(recognize, deliver))
        try:
            await asyncio.wait_for(first.wait(), 1)
            if workers == 2:
                await asyncio.wait_for(other.wait(), 1)
                assert ("A", 2) not in started
            else:
                assert started == [("A", 1)]
            assert results == []
            release.set()
            await asyncio.wait_for(delivered.wait(), 1)
            assert results == items
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
        assert queue.active == 0 and queue.qsize() == 0
    asyncio.run(exercise())


def test_bounded_queue_cancels_all_inflight_work_without_delivery():
    async def exercise():
        queue = STTQueue(2, maxsize=2)
        queue.put_nowait(("A", 1))
        queue.put_nowait(("B", 1))
        with pytest.raises(asyncio.QueueFull):
            queue.put_nowait(("C", 1))
        entered = asyncio.Event()
        cancelled = []
        running = 0

        async def recognize(item):
            nonlocal running
            running += 1
            if running == 2:
                entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(item)

        async def deliver(*_args):
            pytest.fail("disconnected work was delivered")

        runner = asyncio.create_task(queue.run(recognize, deliver))
        await asyncio.wait_for(entered.wait(), 1)
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        assert len(cancelled) == 2
        assert queue.active == 0 and queue.qsize() == 0
    asyncio.run(exercise())


def test_global_slots_released_on_cancellation(monkeypatch):
    monkeypatch.delenv("NERO_DISCORD_STT_MODE", raising=False)
    async def exercise():
        stt = LocalSTT()
        entered = asyncio.Event()
        async def recognize(_pcm):
            if stt.active_workers == 2:
                entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(stt, "_recognize", recognize)
        tasks = [asyncio.create_task(stt.recognize(b"")) for _ in range(3)]
        await asyncio.wait_for(entered.wait(), 1)
        assert stt.active_workers == 2 and stt.worker_count == 2
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert stt.active_workers == 0
        async def ready(_pcm):
            return "ok", "ok", {}
        monkeypatch.setattr(stt, "_recognize", ready)
        assert (await asyncio.wait_for(stt.recognize(b""), 1))[0] == "ok"
    asyncio.run(exercise())
