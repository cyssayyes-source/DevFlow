"""One actual Gateway/HITL ledger workflow with replaceable execution ports.

The controlled backend creates no process. Only the Windows factory supplies OS
execution evidence; neither factory's exit code is a business validation result.
"""

import asyncio
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

from contracts.execution_v2 import execution_from_wire
from contracts.validation import loads
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.execution import ExecutionError
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.tools import ReadOnlyToolGateway
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend
from tests.integration.test_process_gateway import ProcessFixture


class RuntimeExecutionAssertions(ProcessFixture):
    """Public runtime assertions stay identical for both injected factories."""

    def setUp(self):
        self.setup_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def new_journal(self):
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, backend_factory=lambda verifier: self.execution_factory(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    async def test_committed_approval_reservation_identity_drain_and_durable_reuse(self):
        prepared = self.prepare(self.arguments("pass"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
        await self.approve(prepared)
        original_start = self.journal.backend.start
        starts = []

        def start(spec, reservation):
            # The exact authorization and started reservation must commit before
            # either backend may accept the externally supplied spec.
            with self.db.snapshot() as connection:
                row = connection.execute("SELECT status,reservation_id FROM tool_calls WHERE id=?", (spec.call_id,)).fetchone()
                self.assertEqual((row["status"], row["reservation_id"]), ("started", spec.reservation_id))
                self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations WHERE call_id=?", (spec.call_id,)).fetchone()[0], 1)
            with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                original_start(spec, replace(reservation, spec_digest="0" * 64))
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_BINDING_MISMATCH"):
                original_start(replace(spec, workspace_id="foreign"), reservation)
            identity = original_start(spec, reservation)
            with self.assertRaisesRegex(ExecutionError, "PROCESS_IDENTITY_MISMATCH"):
                self.journal.backend.stop(replace(identity, creation_time_100ns=identity.creation_time_100ns + 1))
            starts.append((spec, identity))
            return identity

        with patch.object(self.journal.backend, "start", start):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertEqual(len(starts), 1)
        spec, identity = starts[0]
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results WHERE call_id=?", (spec.call_id,)).fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("succeeded", 1))
            observation = execution_from_wire("ProcessObservation", loads(row["observation"]))
            self.assertEqual(observation["identity"], vars(identity))
            self.assertEqual((observation["state"], observation["tree_stopped"], observation["writers_drained"],
                observation["active_processes"], observation["exit_code"]), ("stopped", True, True, 0, 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")
        self.journal.close()
        self.journal = self.new_journal()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("durable result must not replay")):
            self.assertEqual(await self.gateway.execute(self.prepare(self.arguments("pass"))), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)

    async def test_unconsumed_approval_rejects_both_factories_before_start(self):
        prepared = self.prepare(self.arguments("pass"))
        await self.approve(prepared, consume=False)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("approval not consumed")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        # The decision is received but not consumed, so the common Gateway's
        # pending-input/source barrier rejects before process authorization.
        self.assertEqual(result.result["reason_code"], "CONTEXT_SUPERSEDED")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)

    async def test_unverified_disposal_retains_unknown_call_and_workspace_claim(self):
        prepared = self.prepare(self.arguments("pass"))
        await self.approve(prepared)
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("EXECUTION_NOT_DRAINED")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.result["reason_code"], "PROCESS_DISPOSAL_UNVERIFIED")
        with self.db.snapshot() as connection:
            call = connection.execute("SELECT status,reservation_id FROM tool_calls WHERE id='process'").fetchone()
            self.assertEqual(call["status"], "unknown")
            self.assertIsNotNone(call["reservation_id"])
            row = connection.execute("SELECT outcome,disposed FROM process_results WHERE call_id='process'").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("unknown", 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("unknown call must not replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.assertRaisesRegex(AdmissionDenied, "PROCESS_NOT_STARTED_UNVERIFIED"):
            self.journal.release_unstarted(self.identity, "process")
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_missing_capability_is_rejected_by_runtime_before_plan_or_start(self):
        backend = self.journal.backend
        capabilities = backend.capabilities()
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            backend.prepare(run_id=self.run["id"], workspace_id=self.run["workspace_id"],
                run_epoch=self.identity.execution_epoch, root=str(self.repo), execution_policy_digest="a" * 64,
                required_capabilities=("network_isolation",))
        unsupported = replace(capabilities, supported=tuple(value for value in capabilities.supported if value != "process_tree"))
        with patch.object(backend, "capabilities", return_value=unsupported), \
             patch.object(backend, "prepare", side_effect=AssertionError("unsupported backend must not prepare")), \
             patch.object(backend, "start", side_effect=AssertionError("unsupported backend must not start")):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                self.prepare(self.arguments("pass"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_plans").fetchone()[0], 0)


@unittest.skipUnless(os.name == "nt", "Production fixture requires actual Windows workspace identity")
class ControlledRuntimeExecutionTests(RuntimeExecutionAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(ControlledExecutionBackend)


@unittest.skipUnless(os.name == "nt", "Actual Windows execution required")
class WindowsRuntimeExecutionTests(RuntimeExecutionAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(WindowsExecutionBackend)


if __name__ == "__main__":
    unittest.main()
