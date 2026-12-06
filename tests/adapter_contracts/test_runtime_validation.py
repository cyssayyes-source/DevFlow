"""The same approved validation ledger workflow over both execution factories.

Only Windows executes tests. The controlled backend must preserve missing report
evidence even when its simulated process exits successfully.
"""

import asyncio
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.execution import ExecutionError
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.runtime.validation_records import ValidationJournal
from devflow.tools.input_manifest import ManifestCollector
from devflow.tools.validation_environment import PythonEnvironmentCollector
from devflow.tools.validation_evidence import ValidationEvidenceCollector
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend
from tests.integration.test_process_validation import ValidationProcessFixture


class RuntimeValidationAssertions(ValidationProcessFixture):
    def setUp(self):
        self.setup_validation_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def new_journal(self):
        self.validation = ValidationJournal(self.scheduler, self.store)
        return self.process_journal(self.validation)

    def process_journal(self, validation):
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, validation=validation,
            backend_factory=lambda verifier: self.execution_factory(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    def durable_facts(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("validation_requests", "validation_precaptures", "validation_records",
                    "tool_calls", "tool_observations", "process_authorizations", "process_results",
                    "artifacts", "run_events", "budget_accounts", "workspace_claims", "runs")}

    def assert_nonterminal_result(self):
        self.assertEqual(self.runs.get(self.run["id"])["validation_status"], "not_run")
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT status,result_message_id FROM runs").fetchone()
            self.assertEqual(tuple(run), ("running", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    async def test_original_approval_capture_and_evidence_survive_result_replay(self):
        request = self.validation_request()
        prepared = self.prepare_validation(request)
        await self.approve(prepared)
        original = self.original_request()
        start = self.journal.backend.start
        starts = []

        def verified_start(spec, reservation):
            capture = self.validation_rows("validation_precaptures")
            self.assertEqual(len(capture), 1)
            self.assertEqual(capture[0]["reservation_id"], reservation.reservation_id)
            self.assertEqual(capture[0]["request_hash"], self.validation_rows("validation_requests")[0]["request_hash"])
            self.assertEqual(spec.argv[0], original["arguments"]["command"]["executable"])
            self.assertEqual(spec.argv[1:], tuple(original["arguments"]["command"]["argv"]))
            self.assertEqual(spec.argv[spec.argv.index("--nonce") + 1], original["report"]["nonce"])
            starts.append(spec)
            return start(spec, reservation)

        with patch.object(self.journal.backend, "start", verified_start):
            result = await self.gateway.execute(prepared)
        self.assertEqual(len(starts), 1)
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["disposed"])
        self.assertEqual(observed["report_verified"], self.produces_report)
        documents = self.assert_document_closure(row)
        if self.produces_report:
            self.assertEqual(observed["counts"]["tests"], 1)
            self.assertEqual(self.artifact_bytes(documents["report"]["reference"]),
                (self.repo / original["report"]["path"]).read_bytes())
            self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", observed["uncertainty_reasons"])
        else:
            self.assertIsNone(observed["counts"])
            self.assertIn("REPORT_MISSING", observed["uncertainty_reasons"])
            self.assertNotIn("report", documents)
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No execution replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No evidence replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, "validation"), result)
        self.assertEqual(self.durable_facts(), persisted)

    async def test_unknown_disposal_never_reads_report_or_becomes_acceptance(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        report_file = ValidationEvidenceCollector._report_file
        reads = []

        def track_report(collector, path):
            reads.append(path)
            return report_file(collector, path)

        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_UNVERIFIED")), \
             patch.object(ValidationEvidenceCollector, "_report_file", track_report):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(reads, [self.original_request()["report"]["path"]])
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["physical"]["observation"]["tree_stopped"])
        self.assertTrue(observed["physical"]["observation"]["writers_drained"])
        self.assertFalse(observed["disposed"])
        self.assertFalse(observed["report_verified"])
        self.assertIsNone(observed["counts"])
        self.assertIn("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED", observed["uncertainty_reasons"])
        self.assertNotIn("report", self.assert_document_closure(row))
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        self.journal.backend.close()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Unknown cannot execute again")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(self.durable_facts(), persisted)

    async def test_rollback_keeps_original_candidate_and_refuses_new_owner(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        finish = ValidationEvidenceCollector.finish
        settle = self.validation.settle_in
        candidates = []

        def finished(collector, *args, **kwargs):
            value = finish(collector, *args, **kwargs)
            candidates.append(value.document.content)
            return value

        def rollback(tx, doc, *, adopted):
            settle(tx, doc, adopted=adopted)
            self.assertEqual(tx.execute("SELECT count(*) FROM validation_records").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)
            raise sqlite3.OperationalError("Injected result transaction failure")

        with patch.object(ValidationEvidenceCollector, "finish", finished), \
             patch.object(self.validation, "settle_in", rollback):
            with self.assertRaises(sqlite3.DatabaseError):
                await self.gateway.execute(prepared)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        fresh = self.process_journal(ValidationJournal(self.scheduler, self.store))
        gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=fresh)
        with self.assertRaisesRegex(AdmissionDenied, "VALIDATION_OWNER_REQUIRED"):
            await gateway.retry_validation_settlement(self.identity, "validation")
        # Workspace changes after collection must not replace the retained sample.
        self.write_test("self.fail('changed after original collection')")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No collector replay")), \
             patch.object(ManifestCollector, "capture", side_effect=AssertionError("No input resampling")), \
             patch.object(PythonEnvironmentCollector, "capture_current", side_effect=AssertionError("No environment resampling")):
            result = await self.gateway.retry_validation_settlement(self.identity, "validation")
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)
        row, observed = self.validation_result()
        self.assertEqual(observed["report_verified"], self.produces_report)
        documents = self.assert_document_closure(row)
        self.assertEqual(self.artifact_bytes(documents["evidence"]["reference"]), candidates[0])
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, "validation"), result)
        self.assertEqual(self.durable_facts(), persisted)


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace and validation capture required")
class ControlledRuntimeValidationTests(RuntimeValidationAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(ControlledExecutionBackend)
    produces_report = False


@unittest.skipUnless(os.name == "nt", "Actual Windows Job and validation capture required")
class WindowsRuntimeValidationTests(RuntimeValidationAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(WindowsExecutionBackend)
    produces_report = True


if __name__ == "__main__":
    unittest.main()
