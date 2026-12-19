import asyncio
import ctypes
from ctypes import wintypes
from multiprocessing import active_children, get_context
import os
import subprocess
import sys
import threading
from time import monotonic
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.tools.executor import ExecutionControl
from devflow.tools.local_worker import run_local


class ActualWorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == "nt", "Suspends a Windows child process via ntdll")
    async def test_blocked_input_deadline_and_cancel_kill_suspended_original_child(self):
        process_type = type(get_context("spawn").Process())
        start = process_type.start
        native = ctypes.WinDLL("ntdll")
        native.NtSuspendProcess.argtypes = [wintypes.HANDLE]
        native.NtSuspendProcess.restype = wintypes.LONG
        originals = []

        def suspend(process):
            start(process)
            originals.append(process)
            if native.NtSuspendProcess(process.sentinel) < 0:
                process.kill()
                process.join()
                self.fail("Cannot suspend the original child for the blocked-IPC test")

        for action in ("deadline", "cancel"):
            with self.subTest(action=action), patch.object(process_type, "start", suspend):
                before = monotonic()
                control = ExecutionControl(before + (.15 if action == "deadline" else 5), lambda: False)
                task = asyncio.create_task(run_local("symbols", {"padding": "x" * 1048576}, control,
                                                     memory_bytes=256 * 1048576))
                if action == "cancel":
                    await asyncio.sleep(.15)
                    task.cancel()
                with self.assertRaises((ContractError, asyncio.CancelledError)):
                    await task
                self.assertLess(monotonic() - before, 3)
                self.assertEqual(active_children(), [])
                self.assertFalse(any(thread.name == "devflow-index-io" for thread in threading.enumerate()))
        self.assertEqual(len(originals), 2)

    async def test_event_loop_shutdown_drains_original_executor_future(self):
        source = """
import asyncio
from multiprocessing import active_children
from time import monotonic
from devflow.tools.executor import ExecutionControl
from devflow.tools.local_worker import run_local
async def main():
    asyncio.create_task(run_local('symbols', {'padding': 'x'},
        ExecutionControl(monotonic() + 2, lambda: False), memory_bytes=268435456))
    await asyncio.sleep(.05)
    print('main_returning', flush=True)
asyncio.run(main())
assert active_children() == []
print('shutdown_finished', flush=True)
"""
        result = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", source],
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("main_returning", result.stdout)
        self.assertIn("shutdown_finished", result.stdout)


if __name__ == "__main__":
    unittest.main()
