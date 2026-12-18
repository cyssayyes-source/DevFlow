"""Verify actual cross-process OS lease exclusion and crash release."""

import os
from queue import Queue
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.application.common.errors import StorageError


ROOT = Path(__file__).resolve().parents[2]
CHILD = """
import sys
from pathlib import Path
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
try:
    with DataDirectoryLease(Path(sys.argv[1])):
        print('acquired', flush=True)
        if len(sys.argv) > 2:
            sys.stdin.read(1)
except InstanceAlreadyRunning:
    print('busy', flush=True)
"""


class InstanceLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.environment = {**os.environ, "PYTHONPATH": str(ROOT / "backend/src") + os.pathsep + str(ROOT)}

    def child(self):
        return subprocess.run(
            [sys.executable, "-c", CHILD, str(self.directory)], env=self.environment,
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()

    def test_same_process_and_other_process_cannot_take_held_lease(self):
        with DataDirectoryLease(self.directory) as lease:
            lease.require_held()
            with self.assertRaises(InstanceAlreadyRunning):
                with DataDirectoryLease(self.directory):
                    self.fail("Duplicate lease acquired")
            self.assertEqual(self.child(), "busy")
        with self.assertRaises(StorageError):
            lease.require_held()
        self.assertEqual(self.child(), "acquired")
        self.assertTrue((self.directory / ".backend.lock").is_file())

    def test_process_termination_releases_kernel_lease(self):
        child = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(self.directory), "wait"], env=self.environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            output = Queue()
            reader = Thread(target=lambda: output.put(child.stdout.readline()), daemon=True)
            reader.start()
            self.assertEqual(output.get(timeout=10).strip(), "acquired")
            self.assertEqual(self.child(), "busy")
            child.kill()
            child.wait(timeout=10)
            self.assertEqual(self.child(), "acquired")
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)
            reader.join(timeout=10)

    def test_exception_releases_and_stale_file_is_not_ownership(self):
        (self.directory / ".backend.lock").write_bytes(b"stale")
        with self.assertRaisesRegex(RuntimeError, "injected"):
            with DataDirectoryLease(self.directory):
                raise RuntimeError("injected")
        self.assertEqual(self.child(), "acquired")

    def test_hardlinked_lock_file_is_rejected_without_mutation(self):
        source = self.directory / "user-file"
        source.write_bytes(b"unchanged")
        os.link(source, self.directory / ".backend.lock")
        with self.assertRaises(StorageError):
            with DataDirectoryLease(self.directory):
                self.fail("Hardlinked lock accepted")
        self.assertEqual(source.read_bytes(), b"unchanged")


if __name__ == "__main__":
    unittest.main()
