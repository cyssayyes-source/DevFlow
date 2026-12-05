from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from langgraph.checkpoint.base import empty_checkpoint

from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store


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
