"""Actual live Windows Jobs behind retained Grep input ownership."""

import asyncio
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionError, ExecutionReservation
from devflow.tools.directory_search import DirectorySearchTools
from devflow.tools.executor import ExecutionControl
from devflow.tools.grep import GrepExecutionError, GrepInputOwner, GrepSearchTool, RipgrepProfile
from devflow.tools.process import ForegroundProcessTool


@unittest.skipUnless(os.name == "nt", "Actual Windows Grep input lifetime")
class GrepLifetimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.target = self.root / "input.txt"
        self.original = b"hit with original input\n" * 20000
        self.target.write_bytes(self.original)
        executable = shutil.which("rg")
        if executable is None:
            self.fail("Ripgrep 15.2.0 is required; this acceptance must not skip")
        self.profile = RipgrepProfile(executable, hashlib.sha256(Path(executable).read_bytes()).hexdigest())
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda value: self.committed.get(value.reservation_id) == value)
        self.addCleanup(self.backend.close)
        self.execution = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
            root=str(self.root), execution_policy_digest="a" * 64)
        self.owner = GrepInputOwner()
        self.directory = DirectorySearchTools(WindowsWorkspace(self.root),
            access_guard=lambda path, operation: path in {".", "input.txt"}, checkpoint=lambda: None)
        self.tool = GrepSearchTool(self.directory, ForegroundProcessTool(self.backend), self.profile,
                                  input_owner=self.owner)
        self.release_readers = threading.Event()
        self.release_collection = threading.Event()
        self.addCleanup(self.cleanup_inputs)
        self.addCleanup(self.release_readers.set)
        self.addCleanup(self.release_collection.set)

    def cleanup_inputs(self):
        self.release_readers.set()
        self.release_collection.set()
        for state in self.owner.pending():
            stopped = self.owner.stop_once(state.reference)
            self.assertEqual(stopped.state, "released")
            self.owner.retire(state.reference)

    def assert_locked(self):
        with self.assertRaises(PermissionError):
            self.target.write_bytes(b"replacement is forbidden")
        with self.assertRaises(PermissionError):
            self.target.unlink()
        with self.assertRaises(PermissionError):
            self.root.rename(self.root.with_name(self.root.name + "-moved"))
        self.assertEqual(self.target.read_bytes(), self.original)

    def assert_alive(self, identity):
        record = self.backend._record(identity)
        self.assertEqual(self.backend._api.creation_time(record.process), identity.creation_time_100ns)
        self.assertEqual(self.backend._api.k.WaitForSingleObject(record.process, 0), 0x102)
        self.assertGreater(self.backend._api.active_processes(record.job), 0)

    async def exercise_live_unknown(self, *, lose_start_identity):
        prepared = self.tool.prepare({"scope": ".", "pattern": "hit", "mode": "literal",
            "case_sensitive": True, "context_lines": 0, "max_matches": 10,
            "timeout_seconds": 30, "max_output_bytes": 1048576}, self.execution,
            call_id="call", reservation_id="reservation")
        spec = prepared.spec
        reserved = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[spec.reservation_id] = reserved
        identities = []
        reader_started = [threading.Event(), threading.Event()]
        original_read = self.backend._read
        original_start = self.backend.start
        original_inspect = self.backend.inspect

        # Original pipe readers wait while the real rg process fills its pipes.
        # No command, process creation, Job assignment or resume is substituted.
        def held_reader(record, index, stream):
            reader_started[index].set()
            self.release_readers.wait(30)
            original_read(record, index, stream)

        def start(exact_spec, exact_reservation):
            self.assertEqual(exact_spec, spec)
            self.assertEqual(exact_reservation, reserved)
            identity = original_start(exact_spec, exact_reservation)
            identities.append(identity)
            for event in reader_started:
                self.assertTrue(event.wait(5))
            self.assert_alive(identity)
            if lose_start_identity:
                raise ExecutionError("INJECTED_START_RECEIPT_LOST")
            return identity

        def unavailable_observation(identity):
            observation = original_inspect(identity)
            self.assert_alive(identity)
            return replace(observation, state="unknown", tree_stopped=False, writers_drained=False,
                           exit_code=None, active_processes=None)

        with patch.object(self.backend, "_read", side_effect=held_reader), \
             patch.object(self.backend, "start", side_effect=start), \
             patch.object(self.backend, "inspect", side_effect=unavailable_observation), \
             patch.object(self.backend, "stop", side_effect=ExecutionError("INJECTED_STOP_UNAVAILABLE")), \
             patch.object(self.backend, "stop_reservation", side_effect=ExecutionError("INJECTED_STOP_UNAVAILABLE")):
            with self.assertRaises(GrepExecutionError) as raised:
                await asyncio.wait_for(self.tool.execute(prepared, reserved,
                    ExecutionControl(time.monotonic() + 30, lambda: False)), 10)

        identity, = identities
        error = raised.exception
        self.assertEqual(error.facts.outcome, "unknown")
        self.assertEqual(error.facts.spec_digest, execution_spec_digest(spec))
        if lose_start_identity:
            self.assertIsNone(error.facts.observation)
            self.assertEqual(error.code, "INJECTED_START_RECEIPT_LOST")
        else:
            self.assertEqual(error.facts.observation.identity, identity)
            self.assertEqual(error.code, "EXECUTION_STOP_UNVERIFIED")
        reference = error.retained_inputs
        self.assertIsNotNone(reference)
        self.assertEqual(reference.reservation_id, reserved.reservation_id)
        self.assertEqual(self.owner.query(reference).state, "retained")
        self.assert_alive(identity)
        self.assert_locked()
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
            self.backend.dispose(self.execution.execution_workspace_ref)
        with self.assertRaisesRegex(ExecutionError, "GREP_INPUTS_RETAINED"):
            self.owner.retire(reference)

        collection_started = asyncio.Event()
        loop = asyncio.get_running_loop()
        original_stop = self.backend._request_stop
        original_collect = self.backend.collect
        stop_identities = []

        def stop_and_unblock_readers(record):
            self.assertEqual(record.identity, identity)
            self.assert_alive(identity)
            self.assert_locked()
            stop_identities.append(record.identity)
            try:
                original_stop(record)
            finally:
                self.release_readers.set()

        def held_collection(actual_identity):
            self.assertEqual(actual_identity, identity)
            stopped = original_inspect(actual_identity)
            self.assertTrue(stopped.tree_stopped)
            self.assertTrue(stopped.writers_drained)
            loop.call_soon_threadsafe(collection_started.set)
            if not self.release_collection.wait(10):
                raise ExecutionError("TEST_COLLECTION_BARRIER_TIMEOUT")
            return original_collect(actual_identity)

        with patch.object(self.backend, "_request_stop", side_effect=stop_and_unblock_readers), \
             patch.object(self.backend, "collect", side_effect=held_collection), \
             patch.object(self.backend, "start", side_effect=AssertionError("Cleanup must not execute again")):
            cleanup = asyncio.create_task(asyncio.to_thread(self.owner.stop_once, reference))
            try:
                await asyncio.wait_for(collection_started.wait(), 10)
                self.assertEqual(self.backend._api.k.WaitForSingleObject(
                    self.backend._record(identity).process, 0), 0)
                self.assertEqual(self.owner.query(reference).state, "retained")
                self.assert_locked()
                with self.assertRaisesRegex(ExecutionError, "GREP_INPUT_OWNER_BUSY"):
                    self.owner.stop_once(reference)
            finally:
                self.release_collection.set()
                state = await asyncio.wait_for(cleanup, 15)

        self.assertEqual(stop_identities, [identity])
        self.assertEqual(state.state, "released")
        self.assertEqual(state.output.observation.identity, identity)
        self.assertTrue(state.output.observation.tree_stopped)
        self.assertTrue(state.output.observation.writers_drained)
        self.assertEqual(state.output.observation.active_processes, 0)
        self.assertEqual(error.facts.outcome, "unknown")
        self.assertLessEqual(len(state.output.stdout) + len(state.output.stderr), spec.max_output_bytes)
        with patch.object(self.backend, "stop", side_effect=AssertionError("No repeated stop")), \
             patch.object(self.backend, "stop_reservation", side_effect=AssertionError("No repeated reservation stop")):
            self.assertEqual(self.owner.stop_once(reference), state)
        self.target.write_bytes(b"allowed only after original stop and collection")
        self.owner.retire(reference)
        self.assertEqual(self.owner.pending(), ())
        self.backend.dispose(self.execution.execution_workspace_ref)
        self.assertEqual(self.backend._processes, {})
        self.temporary.cleanup()
        self.assertFalse(self.root.exists())

    async def test_live_job_unknown_retains_inputs_through_original_late_collection(self):
        await self.exercise_live_unknown(lose_start_identity=False)

    async def test_live_job_without_start_receipt_is_found_only_by_original_reservation(self):
        await self.exercise_live_unknown(lose_start_identity=True)


if __name__ == "__main__":
    unittest.main()
