"""Malformed adapter facts cannot become process success or stop evidence."""

from dataclasses import replace
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.windows import execution_spec_digest
from devflow.application.tool_execution.ports import (
    ExecutionError, ExecutionReservation, ProcessIdentity, ProcessObservation,
)
from devflow.tools.executor import ExecutionControl
from devflow.tools.process import ForegroundProcessTool
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend


class ProcessBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.committed = {}
        self.backend = ControlledExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation)
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
            root=self.temporary.name, execution_policy_digest="a" * 64)
        self.tool = ForegroundProcessTool(self.backend)
        self.sequence = 0

    def prepare(self):
        self.sequence += 1
        spec = self.tool.prepare({"command": {"mode": "direct", "executable": sys.executable,
            "argv": ["-c", "pass"]}, "cwd": ".", "timeout_seconds": 5, "max_output_bytes": 1024},
            self.workspace, call_id=f"call-{self.sequence}", reservation_id=f"reservation-{self.sequence}")
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return spec, reservation

    async def execute(self, spec, reservation):
        return await self.tool.execute(spec, reservation, ExecutionControl(time.monotonic() + 10, lambda: False))

    async def test_invalid_observation_types_remain_unknown_and_are_not_collected(self):
        inspect = self.backend.inspect
        for changes in ({"exit_code": False}, {"exit_code": 0.0}, {"active_processes": False},
                        {"active_processes": 0.0}, {"tree_stopped": 1}, {"writers_drained": 1},
                        {"stop_reason": 7}):
            with self.subTest(changes=changes):
                spec, reservation = self.prepare()
                with patch.object(self.backend, "inspect", side_effect=lambda identity: replace(inspect(identity), **changes)), \
                     patch.object(self.backend, "collect", side_effect=AssertionError("Malformed facts cannot be collected")):
                    facts = await self.execute(spec, reservation)
                self.assertEqual(facts.outcome, "unknown")
                self.assertEqual(facts.error_code, "EXECUTION_STOP_UNVERIFIED")
                self.assertIsNone(facts.observation)
                self.assertEqual((facts.stdout, facts.stderr), (b"", b""))

    async def test_invalid_output_does_not_escape_as_success_or_raw_bytes(self):
        collect = self.backend.collect
        for changes in ({"truncated": 0}, {"truncated": "false"}, {"stdout": bytearray(b"raw")},
                        {"stdout": b"x" * 1025}, {"stderr": "raw"}):
            with self.subTest(changes=changes):
                spec, reservation = self.prepare()
                with patch.object(self.backend, "collect", side_effect=lambda identity: replace(collect(identity), **changes)):
                    facts = await self.execute(spec, reservation)
                self.assertEqual(facts.outcome, "unknown")
                self.assertEqual(facts.error_code, "EXECUTION_OUTPUT_UNVERIFIED")
                self.assertEqual((facts.stdout, facts.stderr, facts.truncated), (b"", b"", False))
                self.assertTrue(facts.observation.tree_stopped)
                self.assertTrue(facts.observation.writers_drained)

    async def test_untrusted_start_identity_only_cleans_up_original_reservation(self):
        start = self.backend.start
        stop_reservation = self.backend.stop_reservation
        for changes in ({"backend_id": "different-backend"}, {"call_id": "different-call"},
                        {"run_epoch": True}, {"pid": True}, {"creation_time_100ns": 100.0}):
            with self.subTest(changes=changes):
                spec, reservation = self.prepare()
                with patch.object(self.backend, "start", side_effect=lambda *args: replace(start(*args), **changes)), \
                     patch.object(self.backend, "stop", wraps=self.backend.stop) as stop, \
                     patch.object(self.backend, "stop_reservation", wraps=stop_reservation) as cleanup:
                    facts = await self.execute(spec, reservation)
                cleanup.assert_called_once_with(spec.reservation_id)
                self.assertEqual(stop.call_count, 1)
                original = stop.call_args.args[0]
                self.assertEqual(original.call_id, spec.call_id)
                self.assertEqual(original.backend_id, "controlled-test")
                self.assertIs(type(original.run_epoch), int)
                self.assertIs(type(original.pid), int)
                self.assertEqual(facts.outcome, "failed")
                self.assertEqual(facts.error_code, "PROCESS_IDENTITY_MISMATCH")
                self.assertEqual(facts.observation.identity, original)

    async def test_foreign_reservation_stop_observation_is_not_retained(self):
        spec, reservation = self.prepare()
        identity = ProcessIdentity("controlled-test", spec.execution_workspace_ref, spec.run_id, spec.workspace_id,
            spec.run_epoch, "foreign-call", spec.reservation_id, 1, 100, "job")
        observation = ProcessObservation(identity, "stopped", True, True, 0, None, 0)
        with patch.object(self.backend, "start", side_effect=ExecutionError("EXECUTION_START_FAILED")), \
             patch.object(self.backend, "stop_reservation", return_value=observation), \
             patch.object(self.backend, "collect", side_effect=AssertionError("Foreign result cannot be collected")):
            facts = await self.execute(spec, reservation)
        self.assertEqual(facts.outcome, "unknown")
        self.assertIsNone(facts.observation)
        self.assertEqual((facts.stdout, facts.stderr), (b"", b""))

    async def test_valid_collected_observation_cannot_swap_original_identity(self):
        spec, reservation = self.prepare()
        collect = self.backend.collect

        def foreign(identity):
            output = collect(identity)
            return replace(output, observation=replace(output.observation,
                identity=replace(identity, backend_id="different-backend")))

        with patch.object(self.backend, "collect", side_effect=foreign):
            facts = await self.execute(spec, reservation)
        self.assertEqual(facts.outcome, "unknown")
        self.assertEqual(facts.error_code, "EXECUTION_OUTPUT_UNVERIFIED")
        self.assertEqual(facts.observation.identity.backend_id, "controlled-test")
        self.assertEqual((facts.stdout, facts.stderr), (b"", b""))


if __name__ == "__main__":
    unittest.main()
