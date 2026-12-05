from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.infrastructure.checkpoints.sqlite import (
    CheckpointStoreInUse, TrackedSqliteSaver, open_checkpoint_store,
)


class CheckpointWriterTests(unittest.IsolatedAsyncioTestCase):
    async def test_other_process_cannot_open_active_checkpoint_store(self):
        program = """import asyncio, sys
from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store
async def main():
    try:
        async with open_checkpoint_store(sys.argv[1]):
            pass
    except CheckpointStoreInUse:
        sys.exit(9)
asyncio.run(main())
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.db"
            async with open_checkpoint_store(path):
                child = await asyncio.create_subprocess_exec(
                    sys.executable, "-c", program, str(path),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                try:
                    output, errors = await asyncio.wait_for(child.communicate(), 15)
                except BaseException:
                    child.kill()
                    await child.wait()
                    raise
                self.assertEqual(child.returncode, 9, (output, errors))

    async def test_second_store_for_same_database_is_rejected_until_close(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.db"
            async with open_checkpoint_store(path):
                with self.assertRaises(CheckpointStoreInUse):
                    async with open_checkpoint_store(path):
                        self.fail("Second store opened")
            async with open_checkpoint_store(path) as saver:
                self.assertFalse(saver.driver_active("thread"))

    async def test_concurrent_close_joins_through_repeated_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.db"
            async with open_checkpoint_store(path) as saver:
                entered, release = asyncio.Event(), asyncio.Event()
                connection_close = saver.conn.close

                async def blocked_close():
                    entered.set()
                    await release.wait()
                    await connection_close()

                with patch.object(saver.conn, "close", side_effect=blocked_close) as close:
                    first = asyncio.create_task(saver.close())
                    await asyncio.wait_for(entered.wait(), 1)
                    second = asyncio.create_task(saver.close())
                    try:
                        for _ in range(3):
                            first.cancel()
                            await asyncio.sleep(0)
                            self.assertFalse(first.done())
                            self.assertFalse(second.done())
                            self.assertFalse(saver._closed)
                        with self.assertRaises(RuntimeError):
                            saver.acquire_driver("other")
                        operation = AsyncMock()
                        with self.assertRaises(RuntimeError):
                            await saver._write("other", operation)
                        operation.assert_not_called()
                        with self.assertRaises(CheckpointStoreInUse):
                            async with open_checkpoint_store(path):
                                self.fail("Connection is still closing")
                    finally:
                        release.set()
                        results = await asyncio.gather(first, second, return_exceptions=True)
                    self.assertIsInstance(results[0], asyncio.CancelledError)
                    self.assertIsNone(results[1])
                    self.assertTrue(saver._closed)
                    await saver.close()
                    close.assert_awaited_once()
                    async with open_checkpoint_store(path):
                        pass

    async def test_active_driver_must_stop_before_close_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            async with open_checkpoint_store(Path(directory) / "checkpoint.db") as saver:
                saver.acquire_driver("thread")
                try:
                    with self.assertRaises(RuntimeError):
                        await saver.close()
                    self.assertIsNone(saver._close_task)
                    self.assertFalse(saver._closed)
                finally:
                    saver.release_driver("thread")

    async def test_connection_close_failure_is_shared_and_keeps_lease(self):
        for failure in (OSError("injected close failure"), asyncio.CancelledError()):
            with self.subTest(failure=type(failure).__name__):
                entered, release = asyncio.Event(), asyncio.Event()

                async def failed_close():
                    entered.set()
                    await release.wait()
                    raise failure

                conn = SimpleNamespace(close=AsyncMock(side_effect=failed_close))
                lease = SimpleNamespace(close=Mock())
                saver = TrackedSqliteSaver(conn, lease)
                first = asyncio.create_task(saver.close())
                await asyncio.wait_for(entered.wait(), 1)
                second = asyncio.create_task(saver.close())
                try:
                    first.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(first.done())
                finally:
                    release.set()
                    results = await asyncio.gather(first, second, return_exceptions=True)
                for result in results:
                    self.assertIsInstance(result, type(failure))
                with self.assertRaises(type(failure)):
                    await saver.close()
                conn.close.assert_awaited_once()
                lease.close.assert_not_called()
                self.assertFalse(saver._closed)
                with self.assertRaises(RuntimeError):
                    saver.acquire_driver("after-failed-close")

    async def test_lease_close_failure_is_not_success_or_implicit_retry(self):
        conn = SimpleNamespace(close=AsyncMock())
        lease = SimpleNamespace(close=Mock(side_effect=OSError("lease close failed")))
        saver = TrackedSqliteSaver(conn, lease)
        for _ in range(2):
            with self.assertRaises(OSError):
                await saver.close()
        conn.close.assert_awaited_once()
        lease.close.assert_called_once()
        self.assertFalse(saver._closed)

    async def test_cancelled_await_does_not_hide_sqlite_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            async with open_checkpoint_store(Path(directory) / "checkpoint.db") as saver:
                config = {"configurable": {"thread_id": "thread", "checkpoint_ns": ""}}
                checkpoint = empty_checkpoint()
                await saver.lock.acquire()
                try:
                    caller = asyncio.create_task(saver.aput(config, checkpoint, {}, {}))
                    await asyncio.wait_for(self._wait_pending(saver), 1)
                    caller.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                    self.assertEqual(saver.pending("thread"), 1)
                    with self.assertRaises(RuntimeError):
                        await saver.close()
                finally:
                    saver.lock.release()
                await saver.drain("thread")
                self.assertEqual(saver.pending("thread"), 0)
                stored = await saver.aget_tuple(config)
                self.assertEqual(stored.checkpoint["id"], checkpoint["id"])

    @staticmethod
    async def _wait_pending(saver):
        while not saver.pending("thread"):
            await asyncio.sleep(0)

    async def test_write_failure_remains_visible_after_drain(self):
        with tempfile.TemporaryDirectory() as directory:
            async with open_checkpoint_store(Path(directory) / "checkpoint.db") as saver:
                async def fail():
                    raise OSError("injected storage failure")

                with self.assertRaises(OSError):
                    await saver._write("thread", fail)
                await saver.drain("thread")
                self.assertEqual(saver.pending("thread"), 0)
                self.assertEqual(saver.failures("thread"), 1)


if __name__ == "__main__":
    unittest.main()
