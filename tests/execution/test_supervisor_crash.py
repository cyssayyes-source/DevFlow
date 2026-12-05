import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid

from devflow.infrastructure.execution.win32 import Win32


@unittest.skipUnless(os.name == "nt", "Real Windows Job lifetime test")
class SupervisorCrashTests(unittest.TestCase):
    def test_abrupt_supervisor_exit_closes_job_and_stops_descendants(self):
        api = Win32()
        api.k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        api.k.CreateEventW.restype = wintypes.HANDLE
        api.k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.k.OpenProcess.restype = wintypes.HANDLE
        name = "Local\\DevFlowCrashTest-" + uuid.uuid4().hex
        ready = api.check(api.k.CreateEventW(None, True, False, name))
        self.addCleanup(api.close, ready)
        with tempfile.TemporaryDirectory() as root:
            worker = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).with_name("crash_worker.py")), root, name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            line = queue.Queue()
            reader = threading.Thread(target=lambda: line.put(worker.stdout.readline()), daemon=True)
            reader.start()
            handles = []
            supervisor = None
            try:
                identity = json.loads(line.get(timeout=15))
                supervisor = api.check(api.k.OpenProcess(0x100000 | 0x1000 | 1, False, identity["supervisor_pid"]))
                self.assertEqual(api.k.WaitForSingleObject(ready, 15000), 0,
                                 "The descendant must explicitly signal readiness before the crash")
                parent_pid = int(Path(root, "parent.pid").read_text())
                leaf_pid = int(Path(root, "leaf.pid").read_text())
                # A Windows venv launcher may own a distinct PID from the
                # interpreter running the script. Both belong to the Job.
                for pid in dict.fromkeys((identity["pid"], parent_pid, leaf_pid)):
                    handle = api.check(api.k.OpenProcess(0x100000 | 0x1000, False, pid))
                    handles.append(handle)
                    self.assertEqual(api.k.WaitForSingleObject(handle, 0), 0x102)
                self.assertEqual(api.creation_time(handles[0]), identity["created"])
                worker.stdin.write(b"x")
                worker.stdin.flush()
                self.assertEqual(worker.wait(timeout=10), 17)
                # Retained kernel handles prove the original processes stopped;
                # checking whether these PIDs currently exist would allow reuse.
                for handle in handles:
                    self.assertEqual(api.k.WaitForSingleObject(handle, 10000), 0)
            finally:
                if supervisor and api.k.WaitForSingleObject(supervisor, 0) == 0x102:
                    api.check(api.k.TerminateProcess(supervisor, 18))
                    api.k.WaitForSingleObject(supervisor, 10000)
                if not worker.stdin.closed:
                    worker.stdin.close()
                if worker.poll() is None and supervisor is None:
                    worker.kill()
                worker.wait(timeout=10)
                reader.join(5)
                for stream in (worker.stdin, worker.stdout, worker.stderr):
                    stream.close()
                for handle in handles:
                    api.k.WaitForSingleObject(handle, 10000)
                    api.close(handle)
                api.close(supervisor)
                self.assertFalse(reader.is_alive())


if __name__ == "__main__":
    unittest.main()
