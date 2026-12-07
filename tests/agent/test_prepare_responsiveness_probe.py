"""Diagnostic cancellation still retains its actual thread and original error."""

import asyncio
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.agent import prepare_responsiveness_probe as probe


class PreparationDiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_cancel_joins_original_thread_and_delivery(self):
        loop = asyncio.get_running_loop()
        entered, delivered = asyncio.Event(), loop.create_future()
        release = threading.Event()

        def worker():
            loop.call_soon_threadsafe(entered.set)
            release.wait()
            loop.call_soon_threadsafe(delivered.set_result, None)

        thread = threading.Thread(target=worker)
        thread.start()
        drain = asyncio.create_task(probe.drain_notification(thread, delivered))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            for _ in range(2):
                drain.cancel()
                await asyncio.sleep(0)
                self.assertFalse(drain.done())
                self.assertTrue(thread.is_alive())
                self.assertFalse(delivered.done())
        finally:
            release.set()
            cancelled = await drain
        self.assertTrue(cancelled)
        self.assertFalse(thread.is_alive())
        self.assertTrue(delivered.done())

    async def test_cleanup_cancellation_preserves_original_prepare_failure(self):
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()
        original_timer = threading.Timer
        threads = []

        def timer(_interval, notify):
            def delayed():
                loop.call_soon_threadsafe(entered.set)
                release.wait()
                notify()
            thread = original_timer(0.001, delayed)
            threads.append(thread)
            return thread

        original_error = RuntimeError("Original preparation failed")

        async def original(identity, request):
            raise original_error

        consumer = probe.PreparationProbe()
        consumer.preparations = []
        with patch.object(probe.threading, "Timer", side_effect=timer):
            task = asyncio.create_task(consumer.measured_prepare(original, None, SimpleNamespace(role="planner")))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
                with self.assertRaises(RuntimeError) as caught:
                    await task
        self.assertIs(caught.exception, original_error)
        self.assertEqual(len(consumer.preparations), 1)
        self.assertFalse(threads[0].is_alive())


if __name__ == "__main__":
    unittest.main()
