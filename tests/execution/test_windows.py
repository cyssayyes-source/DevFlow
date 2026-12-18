import dataclasses
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.execution_v2 import execution_from_json, execution_to_json
from contracts.validation import ContractError

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.application.tool_execution.ports import ExecutionError, ExecutionReservation, ExecutionSpec


@unittest.skipUnless(os.name == "nt", "Real Windows Job Object test")
class WindowsExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.backend = WindowsExecutionBackend(verify_reservation=lambda _: True)
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run-test", workspace_id="ws-test", run_epoch=1,
                                              root=self.temp.name, execution_policy_digest="a" * 64)

    def spec(self, program, **changes):
        spec = ExecutionSpec("run-test", "ws-test", 1, "call-test", "reservation-test",
                             self.workspace.execution_workspace_ref, "a" * 64,
                             (sys.executable, "-c", program), timeout_seconds=5)
        return dataclasses.replace(spec, **changes)

    def reservation(self, spec):
        return ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                    spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))

    def execute(self, spec):
        identity = self.backend.start(spec, self.reservation(spec))
        observation = self.backend.wait(identity, 15)
        self.assertEqual(observation.state, "stopped")
        self.assertTrue(observation.tree_stopped)
        self.assertTrue(observation.writers_drained)
        return identity, self.backend.collect(identity)

    def test_prepare_does_not_execute_repository_files(self):
        marker = Path(self.temp.name) / "marker"
        (Path(self.temp.name) / "sitecustomize.py").write_text("open('marker', 'w').write('bad')")
        self.backend.prepare(run_id="r2", workspace_id="w2", run_epoch=1,
                             root=self.temp.name, execution_policy_digest="b" * 64)
        self.assertFalse(marker.exists())

    def test_real_process_identity_and_output(self):
        identity, output = self.execute(self.spec("import sys; print('hello'); print('error', file=sys.stderr)"))
        self.assertGreater(identity.pid, 0)
        self.assertGreater(identity.creation_time_100ns, 0)
        self.assertEqual(output.stdout, b"hello\r\n")
        self.assertEqual(output.stderr, b"error\r\n")
        self.assertEqual(output.observation.exit_code, 0)

    def test_reserved_command_must_match_exactly(self):
        spec = self.spec("print('authorized')")
        with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
            self.backend.start(dataclasses.replace(spec, argv=(sys.executable, "-c", "print('different')")), self.reservation(spec))

    def test_codec_integer_rules_match_real_backend_before_process_start(self):
        for changes, code in (({"run_epoch": 1.0}, "INVALID_EXECUTION_BINDING"),
                              ({"max_output_bytes": 1024.0}, "INVALID_EXECUTION_LIMIT")):
            spec = self.spec("open('marker', 'w').write('bad')", **changes)
            with self.subTest(changes=changes):
                with self.assertRaises(ContractError):
                    execution_to_json("ExecutionSpec", spec)
                with self.assertRaisesRegex(ExecutionError, code):
                    self.backend.start(spec, self.reservation(spec))
        self.assertFalse((Path(self.temp.name) / "marker").exists())
        valid = self.spec("print('decoded')", timeout_seconds=1.25, max_output_bytes=1024)
        decoded = ExecutionSpec(**execution_from_json("ExecutionSpec", execution_to_json("ExecutionSpec", valid)))
        self.assertIs(type(decoded.run_epoch), int)
        self.assertIs(type(decoded.max_output_bytes), int)
        _, output = self.execute(decoded)
        self.assertEqual(output.stdout, b"decoded\r\n")

    def test_reservation_cannot_be_replayed(self):
        spec = self.spec("pass")
        self.execute(spec)
        with self.assertRaisesRegex(ExecutionError, "RESERVATION_ALREADY_USED"):
            self.backend.start(spec, self.reservation(spec))

    def test_concurrent_start_consumes_reservation_once(self):
        spec = self.spec("open('marker', 'a').write('once\\n')")
        barrier = threading.Barrier(3)
        results = []
        def start():
            barrier.wait()
            try:
                results.append(self.backend.start(spec, self.reservation(spec)))
            except ExecutionError as exc:
                results.append(exc.code)
        workers = [threading.Thread(target=start) for _ in range(2)]
        for worker in workers:
            worker.start()
        barrier.wait()
        for worker in workers:
            worker.join(10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(results.count("RESERVATION_ALREADY_USED"), 1)
        identity = next(result for result in results if not isinstance(result, str))
        self.assertEqual(self.backend.wait(identity, 10).state, "stopped")
        self.assertEqual((Path(self.temp.name) / "marker").read_text(), "once\n")

    def test_cancel_before_pid_prevents_execution(self):
        self.backend.stop_reservation("reservation-test")
        spec = self.spec("open('marker', 'w').write('bad')")
        with self.assertRaisesRegex(ExecutionError, "CANCELLED_BEFORE_START"):
            self.backend.start(spec, self.reservation(spec))
        self.assertFalse((Path(self.temp.name) / "marker").exists())

    def test_runtime_verifier_rechecked_before_resume(self):
        calls = []
        def verify(_):
            calls.append(True)
            return len(calls) == 1
        self.backend._verify = verify
        spec = self.spec("open('marker', 'w').write('bad')")
        with self.assertRaisesRegex(ExecutionError, "RESERVATION_NOT_CURRENT"):
            self.backend.start(spec, self.reservation(spec))
        self.assertEqual(len(calls), 2)
        self.assertFalse((Path(self.temp.name) / "marker").exists())

    def test_job_assignment_failure_never_resumes(self):
        spec = self.spec("open('marker', 'w').write('bad')")
        with patch.object(self.backend._api.k, "AssignProcessToJobObject", return_value=0):
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_START_FAILED"):
                self.backend.start(spec, self.reservation(spec))
        self.assertFalse((Path(self.temp.name) / "marker").exists())

    def test_output_is_bounded_and_drained(self):
        _, output = self.execute(self.spec("import sys; sys.stdout.write('a'*200000); sys.stderr.write('b'*200000)", max_output_bytes=1024))
        self.assertEqual(len(output.stdout) + len(output.stderr), 1024)
        self.assertTrue(output.truncated)
        self.assertEqual(output.observation.exit_code, 0)

    def test_timeout_stops_multilevel_process_tree(self):
        grandchild = "import time; time.sleep(60)"
        child = "import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', " + repr(grandchild) + "]); time.sleep(60)"
        parent = "import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', " + repr(child) + "]); time.sleep(60)"
        _, output = self.execute(self.spec(parent, timeout_seconds=0.5))
        self.assertEqual(output.observation.stop_reason, "timeout")
        self.assertEqual(output.observation.active_processes, 0)

    def test_parent_exit_does_not_prove_tree_stopped(self):
        child = "import time; time.sleep(60)"
        parent = "import subprocess,sys; subprocess.Popen([sys.executable, '-c', " + repr(child) + "])"
        identity = self.backend.start(self.spec(parent, timeout_seconds=5), self.reservation(self.spec(parent, timeout_seconds=5)))
        self.assertEqual(self.backend._api.k.WaitForSingleObject(self.backend._record(identity).process, 5000), 0)
        observation = self.backend.inspect(identity)
        self.assertFalse(observation.tree_stopped)
        self.assertGreater(observation.active_processes, 0)
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
            self.backend.dispose(self.workspace.execution_workspace_ref)
        stopped = self.backend.stop(identity)
        self.assertEqual(stopped.state, "stopped")
        self.assertEqual(stopped.active_processes, 0)

    def test_pid_or_creation_time_tampering_rejected(self):
        identity, _ = self.execute(self.spec("pass"))
        for altered in (dataclasses.replace(identity, pid=identity.pid + 1),
                        dataclasses.replace(identity, creation_time_100ns=identity.creation_time_100ns + 1)):
            with self.assertRaisesRegex(ExecutionError, "PROCESS_IDENTITY_MISMATCH"):
                self.backend.stop(altered)

    def test_inherited_environment_secret_is_absent(self):
        with patch.dict(os.environ, {"DEVFLOW_FAKE_SECRET": "never-inherit", "PYTHONPATH": self.temp.name}):
            _, output = self.execute(self.spec("import os; print(os.environ.get('DEVFLOW_FAKE_SECRET')); print(os.environ.get('PYTHONPATH'))"))
        self.assertEqual(output.stdout, b"None\r\nNone\r\n")

    def test_unsupported_isolation_and_path_are_rejected(self):
        with self.assertRaisesRegex(ExecutionError, "CAPABILITY_UNAVAILABLE"):
            self.backend.prepare(run_id="r", workspace_id="w", run_epoch=1, root=self.temp.name,
                                 execution_policy_digest="a" * 64, required_capabilities=("network_isolation",))
        for cwd in ("../", ".. ", "NUL", "folder.", r"C:relative"):
            with self.subTest(cwd=cwd):
                spec = self.spec("pass", cwd=cwd)
                with self.assertRaisesRegex(ExecutionError, "WORKSPACE_PATH_INVALID"):
                    self.backend.start(spec, self.reservation(spec))

    def test_unknown_supervision_evidence_is_not_stopped(self):
        identity, _ = self.execute(self.spec("pass"))
        with patch.object(self.backend._api, "active_processes", side_effect=OSError("injected")):
            result = self.backend.inspect(identity)
            self.assertEqual(result.state, "unknown")
            self.assertFalse(result.tree_stopped)
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
                self.backend.collect(identity)

    def test_close_stops_all_jobs_despite_one_unverified_observation(self):
        identities = []
        for index in range(2):
            spec = self.spec("import time; time.sleep(60)", call_id=f"call-{index}",
                             reservation_id=f"reservation-{index}", timeout_seconds=60)
            identities.append(self.backend.start(spec, self.reservation(spec)))
        original_inspect = self.backend.inspect
        for failure in ("unknown", "exception"):
            with self.subTest(failure=failure):
                def inspect(identity):
                    if identity == identities[0]:
                        if failure == "exception":
                            raise OSError("Injected observation failure")
                        return dataclasses.replace(original_inspect(identity), state="unknown", tree_stopped=False)
                    return original_inspect(identity)
                with patch.object(self.backend, "inspect", side_effect=inspect):
                    with self.assertRaisesRegex(ExecutionError, "EXECUTION_STOP_UNVERIFIED"):
                        self.backend.close()
                for identity in identities:
                    observation = original_inspect(identity)
                    self.assertEqual(observation.state, "stopped")
                    self.assertTrue(observation.tree_stopped)
                    self.assertTrue(observation.writers_drained)
        self.backend.close()
        self.assertFalse(self.backend._processes)

    def test_close_broadcasts_stop_before_waiting_for_any_job(self):
        identities = []
        for index in range(2):
            spec = self.spec("import time; time.sleep(60)", call_id=f"call-{index}",
                             reservation_id=f"reservation-{index}", timeout_seconds=60)
            identities.append(self.backend.start(spec, self.reservation(spec)))
        first = self.backend._record(identities[0])
        second = self.backend._record(identities[1])
        original_wait = first.finished.wait
        def wait(timeout):
            self.assertEqual(second.stop_reason, "cancelled")
            return original_wait(timeout)
        with patch.object(first.finished, "wait", side_effect=wait):
            self.backend.close()
        self.assertFalse(self.backend._processes)

    def test_close_continues_after_a_stop_request_raises(self):
        records = []
        for index in range(2):
            spec = self.spec("import time; time.sleep(60)", call_id=f"call-{index}",
                             reservation_id=f"reservation-{index}", timeout_seconds=60)
            identity = self.backend.start(spec, self.reservation(spec))
            records.append(self.backend._record(identity))
        original_request = self.backend._request_stop
        def request_stop(record):
            if record is records[0]:
                raise OSError("Injected stop request failure")
            original_request(record)
        with patch.object(self.backend, "_request_stop", side_effect=request_stop), \
                patch.object(records[0].finished, "wait", return_value=False):
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_STOP_UNVERIFIED"):
                self.backend.close()
        self.assertEqual(self.backend.inspect(records[1].identity).state, "stopped")
        self.assertEqual(self.backend.inspect(records[0].identity).state, "running")
        self.backend.close()
        self.assertFalse(self.backend._processes)


if __name__ == "__main__":
    unittest.main()
