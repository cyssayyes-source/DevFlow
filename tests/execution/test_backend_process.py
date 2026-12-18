import ctypes
from ctypes import wintypes
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.application.tool_execution.backend_process import (
    BackendProcessError, BackendProcessIdentity, BackendProcessObservation,
)


WORKER = """
from dataclasses import asdict
import json, os, sys
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
with WindowsBackendProcessProbe() as probe:
    print(json.dumps(asdict(probe.capture_current())), flush=True)
    sys.stdin.buffer.read(1)
os._exit(259)
"""


class BackendProcessIdentityTests(unittest.TestCase):
    def test_identity_requires_exact_bounded_integers(self):
        identity = BackendProcessIdentity("scope", 23, 134000000000000001)
        for value in (True, 1.0, 0, -1, 2**32, "23", None):
            with self.subTest(pid=value), self.assertRaises(ValueError):
                replace(identity, pid=value)
        for value in (True, 1.0, 0, -1, 2**64, "134000000000000001", None):
            with self.subTest(time=value), self.assertRaises(ValueError):
                replace(identity, creation_time_100ns=value)
        for value in ("", "a b", "a\n", "a\0", "a\x7f", "x" * 257, None):
            with self.subTest(scope=value), self.assertRaises(ValueError):
                replace(identity, local_scope=value)
        self.assertEqual(BackendProcessIdentity(**json.loads(json.dumps(asdict(identity)))), identity)

    def test_observation_state_and_basis_must_agree(self):
        identity = BackendProcessIdentity("scope", 23, 134000000000000001)
        for state, reason in (("alive", "pid_reused"), ("exited", None),
                              ("exited", "access_denied"), ("unknown", None),
                              ("unknown", "pid_not_found"), ("stopped", None)):
            with self.subTest(state=state, reason=reason), self.assertRaises(ValueError):
                BackendProcessObservation(identity, state, reason)


@unittest.skipUnless(os.name == "nt", "Real Windows backend-root identity test")
class WindowsBackendProcessTests(unittest.TestCase):
    def setUp(self):
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)

    def worker(self):
        program = "import sys;sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + "\n" + WORKER
        child = subprocess.Popen(
            [sys._base_executable, "-u", "-c", program], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addCleanup(self.cleanup_worker, child)
        lines = queue.Queue()
        reader = threading.Thread(target=lambda: lines.put(child.stdout.readline()), daemon=True)
        reader.start()
        try:
            identity = BackendProcessIdentity(**json.loads(lines.get(timeout=10)))
        except BaseException:
            self.cleanup_worker(child)
            reader.join(5)
            raise
        reader.join(5)
        self.assertFalse(reader.is_alive())
        self.assertEqual(identity.pid, child.pid, "Use the real interpreter, not a venv redirector")
        return child, identity

    def cleanup_worker(self, child):
        if child.poll() is None:
            try:
                child.stdin.write(b"x")
                child.stdin.flush()
                child.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                child.kill()
                child.wait(timeout=5)
        for stream in (child.stdin, child.stdout, child.stderr):
            stream.close()
        # Popen otherwise retains the exited kernel object until garbage collection.
        child._handle.Close()

    def test_capture_is_current_stable_and_handles_are_not_inheritable(self):
        identity = self.probe.capture_current()
        self.assertEqual(identity.pid, os.getpid())
        self.assertEqual(self.probe.capture_current(), identity)
        self.assertEqual(self.probe.inspect(identity), BackendProcessObservation(identity, "alive"))
        with WindowsBackendProcessProbe() as fresh:
            self.assertEqual(fresh.capture_current(), identity)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
        kernel.GetHandleInformation.restype = wintypes.BOOL
        flags = wintypes.DWORD()
        self.assertTrue(kernel.GetHandleInformation(self.probe._handles[identity], ctypes.byref(flags)))
        self.assertEqual(flags.value & 1, 0)

    def test_retained_original_handle_proves_exit_even_with_exit_code_259(self):
        child, identity = self.worker()
        self.assertEqual(self.probe.inspect(identity).state, "alive")
        self.cleanup_worker(child)
        self.assertEqual(child.returncode, 259)
        with patch.object(self.probe._api, "open", side_effect=AssertionError("Do not reopen retained identity")):
            for _ in range(2):
                self.assertEqual(self.probe.inspect(identity),
                                 BackendProcessObservation(identity, "exited", "handle_signaled"))

    def test_fresh_probe_reads_captured_identity_after_real_child_exit(self):
        child, identity = self.worker()
        self.cleanup_worker(child)
        with WindowsBackendProcessProbe() as fresh:
            observation = fresh.inspect(BackendProcessIdentity(**json.loads(json.dumps(asdict(identity)))))
        self.assertEqual(observation.state, "exited")
        self.assertIn(observation.reason, {"handle_signaled", "pid_not_found", "pid_reused"})

    def test_close_releases_handles_without_terminating_observed_root(self):
        child, identity = self.worker()
        self.assertEqual(self.probe.inspect(identity).state, "alive")
        self.probe.close()
        self.probe.close()
        self.assertEqual(self.probe.inspect(identity).reason, "probe_closed")
        self.assertIsNone(child.poll())
        with WindowsBackendProcessProbe() as fresh:
            self.assertEqual(fresh.inspect(identity).state, "alive")
        with self.assertRaisesRegex(BackendProcessError, "PROBE_CLOSED"):
            self.probe.capture_current()

    def test_cross_scope_refuses_before_any_process_open(self):
        identity = replace(self.probe.capture_current(), local_scope="other-machine")
        with patch.object(self.probe._api, "open", side_effect=AssertionError("Cross-host lookup forbidden")):
            self.assertEqual(self.probe.inspect(identity),
                             BackendProcessObservation(identity, "unknown", "scope_mismatch"))

    def test_machine_scope_failure_has_no_weak_fallback(self):
        with patch("winreg.OpenKey", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(BackendProcessError, "SCOPE_UNAVAILABLE"):
                WindowsBackendProcessProbe()
        for value in ("not-a-guid", "00000000-0000-0000-0000-000000000000", 123):
            with self.subTest(value=value), patch("winreg.QueryValueEx", return_value=(value, 1)):
                with self.assertRaisesRegex(BackendProcessError, "SCOPE_UNAVAILABLE"):
                    WindowsBackendProcessProbe()

    def test_exact_open_error_mapping_does_not_turn_access_failure_into_exit(self):
        child, identity = self.worker()
        for code, state, reason in ((87, "exited", "pid_not_found"),
                                    (5, "unknown", "access_denied"),
                                    (1168, "unknown", "process_unavailable"),
                                    (6, "unknown", "inspection_failed"),
                                    (0, "unknown", "inspection_failed")):
            with self.subTest(code=code), patch.object(self.probe._api, "open", side_effect=ctypes.WinError(code)):
                self.assertEqual(self.probe.inspect(identity), BackendProcessObservation(identity, state, reason))
        # The preceding 87 was fault injection, not a real exit observation.
        self.assertIsNone(child.poll())
        with patch.object(self.probe._api, "open", side_effect=OSError("unspecified")):
            self.assertEqual(self.probe.inspect(identity).reason, "inspection_failed")
        self.assertEqual(self.probe.inspect(identity).state, "alive")

    def test_wait_or_time_failure_is_unknown_and_does_not_cache_invalid_handles(self):
        _, identity = self.worker()
        for method, fault in (("wait", {"return_value": 0xFFFFFFFF}),
                              ("wait", {"return_value": 0x80}),
                              ("creation_time", {"side_effect": ctypes.WinError(5)}),
                              ("creation_time", {"return_value": 0})):
            with self.subTest(method=method, fault=fault), patch.object(self.probe._api, method, **fault):
                self.assertEqual(self.probe.inspect(identity),
                                 BackendProcessObservation(identity, "unknown", "inspection_failed"))
            self.assertEqual(len(self.probe._handles), 0)
        self.assertEqual(self.probe.inspect(identity).state, "alive")

    def test_reuse_branch_never_adopts_or_stops_the_different_process(self):
        child, identity = self.worker()
        # Controlled stale timestamp against a real root; this is not claimed
        # as an actual OS PID-reuse experiment or a trusted persisted identity.
        stale = replace(identity, creation_time_100ns=identity.creation_time_100ns - 1)
        self.assertEqual(self.probe.inspect(stale), BackendProcessObservation(stale, "exited", "pid_reused"))
        self.assertEqual(len(self.probe._handles), 0)
        self.assertIsNone(child.poll())
        self.assertEqual(self.probe.inspect(identity).state, "alive")
        with patch.object(self.probe._api, "creation_time", return_value=identity.creation_time_100ns - 1):
            self.assertEqual(self.probe.inspect(identity),
                             BackendProcessObservation(identity, "unknown", "identity_mismatch"))

    def test_bound_refuses_new_handles_without_evicting_original_evidence(self):
        _, identity = self.worker()
        with WindowsBackendProcessProbe(max_handles=1) as probe:
            current = probe.capture_current()
            with patch.object(probe._api, "open", side_effect=AssertionError("Handle bound exceeded")):
                self.assertEqual(probe.inspect(identity),
                                 BackendProcessObservation(identity, "unknown", "resource_limit"))
                self.assertEqual(probe.inspect(current).state, "alive")

    def test_close_failure_is_reported_and_original_handle_can_be_released_on_retry(self):
        _, identity = self.worker()
        self.assertEqual(self.probe.inspect(identity).state, "alive")
        with patch.object(self.probe._api, "close", side_effect=ctypes.WinError(5)):
            with self.assertRaisesRegex(BackendProcessError, "HANDLE_CLOSE_FAILED"):
                self.probe.close()
        self.assertEqual(len(self.probe._handles), 1)
        self.assertEqual(self.probe.inspect(identity).reason, "probe_closed")
        self.probe.close()
        self.assertEqual(len(self.probe._handles), 0)

    def test_unverified_handle_release_failure_is_retained_for_close(self):
        _, identity = self.worker()
        with patch.object(self.probe._api, "wait", return_value=0xFFFFFFFF), \
                patch.object(self.probe._api, "close", side_effect=ctypes.WinError(5)):
            self.assertEqual(self.probe.inspect(identity).reason, "inspection_failed")
        self.assertEqual(len(self.probe._pending_close), 1)
        self.probe.close()
        self.assertFalse(self.probe._pending_close)


if __name__ == "__main__":
    unittest.main()
