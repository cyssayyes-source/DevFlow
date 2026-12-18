"""Original non-useful summaries retain their input and durable refusal to repeat."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_fallback import CompactionFallbackService
from devflow.runtime.compaction_fallback_records import (
    load_fallback_record, require_summary_not_suppressed, suppression_binding,
)
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.runtime.compaction_requests import CompactionModelRequests
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.agent.state.role_preparation import StoppedRolePreparation
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.runtime.ports.control import PauseCommand
from devflow.runtime.ports.context import CapacityPolicy
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_replacement as support
from tests.runtime import test_stopped_compaction as source_support
from tests.runtime import test_logical_preparation as logical_support


class CompactionFallbackTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    async def prepare_fallback(self, *, final_step=False):
        await self.prepare_ready(final_step=final_step)
        self.measured = await self.replacement.evaluate(self.position)
        self.fallback = CompactionFallbackService(self.coordinator, self.runtime)

    def stable_rows(self):
        return self.rows(*self.originals(), "artifacts", "command_receipts", "compaction_successors",
                         "compaction_adoptions", "compaction_fallbacks")

    def assert_no_fallback(self):
        self.assertEqual(self.rows("compaction_fallbacks")["compaction_fallbacks"], [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts "
                "WHERE scope='compaction_fallback:loop'").fetchone()[0], 0)

    async def test_last_slot_original_input_replay_and_cross_request_suppression(self):
        await self.prepare_fallback(final_step=True)
        before = self.stable_rows()
        checkpoints = await self.checkpoint_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("fallback published new bytes")):
            result = await self.fallback.register(self.position)
        self.assertEqual(result.disposition, "no_benefit")
        self.assertEqual(result.original_input_ref, self.material.original.input_ref)
        self.assertNotEqual(result.original_input_ref, result.result.request.context_ref)
        self.assertEqual(result.evaluation_ref, self.measured.evaluation_ref)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        for table, rows in before.items():
            if table not in {"compaction_fallbacks", "command_receipts"}:
                self.assertEqual(self.rows(table)[table], rows)
        self.assertEqual(len(self.rows("command_receipts")["command_receipts"]), len(before["command_receipts"]) + 1)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        complete = self.stable_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("replay republished")):
            replay = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(replay, result)
        self.assertEqual(self.stable_rows(), complete)
        selection = self.material.original
        other = replace(selection, selection_id="other_selection",
            requested_role=replace(selection.requested_role, request_id="other_role_request", role="evaluator"),
            units=tuple(replace(unit, unit_id="changed_" + str(index), ordinal=index + 10)
                        for index, unit in enumerate(selection.units)))
        self.assertEqual(suppression_binding(other), suppression_binding(selection))
        with self.db.transaction() as tx:
            self.assertEqual(load_fallback_record(tx, self.identity, result.result.request.summary_request), result)
            require_summary_not_suppressed(tx, selection)
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SAME_SOURCES_SUPPRESSED"):
                require_summary_not_suppressed(tx, other)
            require_summary_not_suppressed(tx, replace(other, config_hash="a" * 64))
            changed = replace(other.units[0], source=replace(other.units[0].source,
                validity_version=other.units[0].source.validity_version + 1))
            require_summary_not_suppressed(tx, replace(other, units=(changed, *other.units[1:])))
        for statement in ("UPDATE compaction_fallbacks SET created_at=created_at", "DELETE FROM compaction_fallbacks"):
            with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(statement)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "Successor cannot replace"), self.db.transaction() as tx:
            snapshot = tx.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                                  (selection.requested_role.request_id,)).fetchone()[0]
            tx.execute("INSERT INTO compaction_successors VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "forbidden_successor", "loop", result.result.request.summary_request.request_id,
                selection.requested_role.request_id, selection.requested_role.request_id, snapshot,
                self.measured.input_ref.artifact_id, self.measured.evaluation_ref.artifact_id,
                selection.manifest_ref.artifact_id, selection.assembly_ref.artifact_id,
                "{}", "a" * 64, self.now.isoformat()))
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_evaluation_required_then_pause_and_source_change_refuse_without_new_decision(self):
        await self.prepare_ready()
        self.fallback = CompactionFallbackService(self.coordinator, self.runtime)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_REPLACEMENT_REQUIRED"):
            await self.fallback.register(self.position)
        self.assert_no_fallback()
        await self.replacement.evaluate(self.position)
        before = self.stable_rows()
        read = self.fallback.replacement._read

        def paused(*args):
            read(*args)
            self.scheduler.set_pause(PauseCommand("loop", 0, "fallback_pause", "pause"))

        with patch.object(self.fallback.replacement, "_read", side_effect=paused):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.fallback.register(self.position)
        self.assert_no_fallback()
        self.scheduler.set_pause(PauseCommand("loop", 1, "fallback_continue", "continue"))

        def invalidate(*args):
            read(*args)
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id="loop", source_id="loop_trigger", expected_validity_version=1,
                    status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()

        with patch.object(self.fallback.replacement, "_read", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.fallback.register(self.position)
        self.assert_no_fallback()
        for table in ("model_steps", "model_attempts", "model_retirements", "artifacts", "compaction_ready"):
            self.assertEqual(self.rows(table)[table], before[table])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_sql_failure_rolls_back_decision_and_suppression(self):
        await self.prepare_fallback()
        before = self.stable_rows()
        store = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = store(tx, *args, **kwargs)
            if args[0] == "compaction_fallback:loop":
                reached.append(tx.execute("SELECT count(*) FROM compaction_fallbacks").fetchone()[0])
                tx.execute("SELECT * FROM missing_fallback_receipt_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.fallback.register(self.position)
        self.assertEqual(reached, [1])
        self.assertEqual(self.stable_rows(), before)
        self.assert_no_fallback()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_passive_and_owner_cancellation_join_before_releasing_reader(self):
        await self.prepare_fallback()
        entered, release = Event(), Event()
        read = self.fallback.replacement._read

        def blocked(*args):
            read(*args)
            entered.set()
            if not release.wait(25):
                raise AssertionError("fallback evidence read was not released")

        with patch.object(self.fallback.replacement, "_read", side_effect=blocked):
            caller = asyncio.create_task(self.fallback.register(self.position))
            owner = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "fallback_busy")
                self.assert_no_fallback()
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertTrue(owner.cancelled())
        result = await self.fallback.register(self.position)
        self.assertEqual(len(self.rows("compaction_fallbacks")["compaction_fallbacks"]), 1)
        self.assertEqual(result.disposition, "no_benefit")
        self.assert_original_send()

    async def test_corrupt_original_input_never_becomes_fallback(self):
        await self.prepare_fallback()
        before = self.stable_rows()
        self.store._path(self.material.original.input_ref.artifact_id).write_bytes(b"damaged original input")
        with self.assertRaises(ArtifactIntegrityError):
            await self.fallback.register(self.position)
        self.assertEqual(self.stable_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_corrupt_receipt_is_storage_fault_without_new_writes(self):
        await self.prepare_fallback()
        await self.fallback.register(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        before = self.stable_rows()
        with self.assertRaises(StorageError):
            await self.fallback.register(self.position)
        self.assertEqual(self.stable_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_new_role_source_material_is_suppressed_before_summary_registration(self):
        await self.prepare_fallback()
        fallback = await self.fallback.register(self.position)
        # This is an explicit role/source ledger fixture, not a graph route.
        other = logical_support.LogicalPreparationTests.role_request(self, "later_role")
        preparation = CompactionPreparationService(self.runtime)
        context = preparation.prepare_original_context(self.identity, other)
        manifest = loads(self.store.read_internal(context.manifest_ref, run_id="loop"))
        units = tuple(unit["unit_id"] for unit in manifest["units"]
                      if unit["source_ids"] in ([identifier] for identifier in self.history_ids))
        material = preparation.prepare_material(self.identity, other, unit_ids=units)
        self.assertEqual(suppression_binding(material.original), suppression_binding(self.material.original))
        before = self.stable_rows()
        facts = StoppedRolePreparation(self.position, self.position, other, other.purpose_ref, None, 0, 0)
        registrar = CompactionModelRequests(CompactionContextService(self.runtime))
        with patch.object(registrar.contexts, "_prepare", side_effect=AssertionError("suppressed summary input built")):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SAME_SOURCES_SUPPRESSED"):
                registrar._prepare(facts, unit_ids=units)
        self.assertEqual(self.stable_rows(), before)
        with self.db.transaction() as tx:
            original = tx.execute("SELECT identity,request FROM compaction_model_requests WHERE id=?",
                                  (fallback.result.request.summary_request.request_id,)).fetchone()
            tx.execute("DROP TRIGGER immutable_compaction_model_request")
            tx.commit()
        for field, damaged in (("identity", "[]"), ("request", "[]")):
            with self.subTest(field=field):
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE compaction_model_requests SET {field}=? WHERE id=?",
                               (damaged, fallback.result.request.summary_request.request_id))
                    tx.commit()
                try:
                    with self.db.transaction() as tx:
                        with self.assertRaises(StorageError):
                            require_summary_not_suppressed(tx, material.original)
                finally:
                    with self.db.transaction() as tx:
                        tx.execute(f"UPDATE compaction_model_requests SET {field}=? WHERE id=?",
                                   (original[field], fallback.result.request.summary_request.request_id))
                        tx.commit()
        with self.db.transaction() as tx:
            tx.execute("UPDATE compaction_model_requests SET request='[]' WHERE id=?",
                       (fallback.result.request.summary_request.request_id,))
            tx.commit()

        def scan():
            with self.db.transaction() as tx:
                require_summary_not_suppressed(tx, material.original)

        with self.assertRaises(StorageError):
            ActiveCompactionPreparation(self.coordinator, self.runtime)._operation(scan)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()


class RejectedCandidateCompactionFallbackTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    async def prepare_rejected_candidate(self):
        await self.prepare_summary()
        invalid = loads(self.summary_text)
        invalid["execution_observations"] = []
        self.summary_text = canonical_bytes(invalid).decode()
        await self.to_summary_result()
        self.fallback = CompactionFallbackService(self.coordinator, self.runtime)

    def rejection_rows(self):
        return self.rows("model_steps", "model_attempts", "model_retirements", "compaction_ready",
            "compaction_successors", "compaction_adoptions", "compaction_fallbacks",
            "compaction_candidate_fallbacks", "command_receipts", "artifacts")

    async def test_complete_invalid_candidate_persists_exact_evidence_and_replays(self):
        await self.prepare_rejected_candidate()
        before = self.rejection_rows()
        checkpoints = await self.checkpoint_rows()
        result = await self.fallback.register(self.position)
        self.assertEqual(result.disposition, "candidate_invalid")
        self.assertEqual(result.evidence_code, "COMPACTION_CANDIDATE_INVALID")
        self.assertIsNone(result.evaluation_ref)
        self.assertEqual(result.original_input_ref, self.material.original.input_ref)
        self.assertEqual(result.result.position, self.position)
        self.assertIsNotNone(result.evidence_ref)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        after = self.rejection_rows()
        for table in ("model_steps", "model_attempts", "model_retirements", "compaction_ready",
                      "compaction_successors", "compaction_adoptions", "compaction_fallbacks"):
            self.assertEqual(after[table], before[table])
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        evidence = loads(self.store.read_internal(result.evidence_ref, run_id="loop"))
        attempt = self.attempt()
        saved_result = loads(attempt["result"])
        self.assertEqual(evidence["format"], "devflow.compaction-candidate-rejection-evidence.v1")
        self.assertEqual(evidence["candidate_error_code"], "COMPACTION_CANDIDATE_INVALID")
        self.assertEqual(evidence["response_ref"], saved_result["response_ref"])
        self.assertEqual(evidence["request_sha256"], sha256(
            canonical_bytes(loads(attempt["request"]))).hexdigest())
        with self.db.transaction() as tx:
            self.assertEqual(load_fallback_record(tx, self.identity, result.result.request.summary_request), result)
        completed = self.rejection_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("replayed rejection republished")):
            replay = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(replay, result)
        self.assertEqual(self.rejection_rows(), completed)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_damaged_candidate_rejection_evidence_faults_without_new_decision(self):
        await self.prepare_rejected_candidate()
        result = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.store._path(result.evidence_ref.artifact_id).write_bytes(b"damaged candidate rejection evidence")
        before = self.rejection_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("damaged evidence republished")):
            with self.assertRaises(ArtifactIntegrityError):
                await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(self.rejection_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_candidate_rejection_receipt_failure_rolls_back_metadata(self):
        await self.prepare_rejected_candidate()
        before = self.rejection_rows()
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[0] == "compaction_fallback:loop":
                reached.append(tx.execute("SELECT count(*) FROM compaction_candidate_fallbacks").fetchone()[0])
                tx.execute("SELECT * FROM missing_candidate_fallback_receipt")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(reached, [1])
        self.assertEqual(self.rejection_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()


class UsefulCompactionFallbackTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = "Original historical detail remains unresolved. " * 180

    async def test_useful_replacement_cannot_register_fallback(self):
        await self.prepare_ready()
        result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.disposition, "useful")
        before = self.rows(*self.originals(), "artifacts", "command_receipts", "compaction_fallbacks")
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_NON_USEFUL_RESULT_REQUIRED"):
            await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        successor = await CompactionSuccessorService(self.coordinator, self.runtime).register(self.position)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "Fallback requires"), self.db.transaction() as tx:
            tx.execute("INSERT INTO compaction_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                successor.compaction.summary_request.request_id, "loop", successor.compaction.summary_request.request_id,
                successor.compaction.original_request.request_id, self.material.original.input_ref.artifact_id,
                result.evaluation_ref.artifact_id, "a" * 64, "{}", "{}", "a" * 64, self.now.isoformat()))
        self.assert_original_send()


class CapacityCompactionFallbackTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.object(source_support, "CapacityPolicy", return_value=CapacityPolicy(30000, 28000, 1000, 1000)):
            super().setUp()

    async def prepare_summary(self):
        request = await support._Fixture.prepare_summary(self)
        body = loads(self.summary_text)
        citations = body["unresolved_work"][0]["excerpt_ids"]
        body["risks"] = [{"text": str(index) + " Original uncertainties remain. " * 125,
                          "excerpt_ids": citations} for index in range(10)]
        self.summary_text = canonical_bytes(body).decode()
        return request

    async def test_replacement_over_capacity_keeps_fitting_original_and_no_step_refund(self):
        await self.prepare_ready()
        result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.disposition, "capacity_exceeded")
        self.assertGreater(result.replacement_measurement.input_tokens, 28000)
        self.assertLessEqual(result.original_measurement.input_tokens, 28000)
        before = self.rows(*self.originals(), "artifacts")
        fallback = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(fallback.disposition, "capacity_exceeded")
        self.assertEqual(fallback.original_input_ref, self.material.original.input_ref)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assert_original_send()
