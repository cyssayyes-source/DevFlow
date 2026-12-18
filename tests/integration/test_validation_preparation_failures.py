"""Validation preparation keeps worker storage failures visible through cancel."""

import asyncio
from dataclasses import asdict
import os
import sqlite3
import threading
import unittest
from unittest.mock import patch

from devflow.application.common.artifacts import ArtifactError
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError
from tests.integration.test_process_validation import ValidationProcessFixture


@unittest.skipUnless(os.name == "nt", "Original Windows process Gateway and validation journal")
class ValidationPreparationFailureTests(ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_validation_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def failed_preparation(self, error, *, cancelled, fault_reason=None):
        entered, release = threading.Event(), threading.Event()

        def failed(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Validation preparation worker was not released")
            raise error

        with patch.object(self.validation, "prepare_request", failed):
            task = asyncio.create_task(self.gateway.prepare_validation_async(self.identity, "validation", self.tool,
                self.validation_request(), based_input_seq=0, context_revision=0,
                source_ref=asdict(self.source.reference)))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                if fault_reason is not None:
                    self.health.storage_fault(fault_reason)
                if cancelled:
                    task.cancel()
                    await asyncio.sleep(0)
                    task.cancel()
                    await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertIn(self.identity, self.gateway._task_owners.values())
                self.assertFalse(await self.gateway.wait_quiescent(self.identity, timeout=0.01))
            finally:
                release.set()
                try:
                    result = await task
                except BaseException as caught:
                    result = caught
        self.assertFalse(self.gateway._tasks)
        self.assertFalse(self.gateway._task_owners)
        self.assertEqual(self.validation_rows("validation_requests"), [])
        self.assertEqual(self.validation_rows("validation_precaptures"), [])
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        return result

    async def assert_storage_failure(self, error, *, cancelled):
        result = await self.failed_preparation(error, cancelled=cancelled)
        self.assertIs(result, error)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.health.snapshot().reason_code, "TOOL_STORAGE_UNAVAILABLE")
        self.assertTrue(self.gateway._closed)

    async def test_storage_failure_survives_repeated_caller_cancel(self):
        await self.assert_storage_failure(StorageError("VALIDATION_TEST_STORAGE_FAILED"), cancelled=True)

    async def test_sqlite_failure_survives_repeated_caller_cancel(self):
        await self.assert_storage_failure(sqlite3.OperationalError("injected database read failure"), cancelled=True)

    async def test_artifact_failure_survives_repeated_caller_cancel(self):
        await self.assert_storage_failure(ArtifactError("injected artifact read failure"), cancelled=True)

    async def test_storage_failure_without_cancel_still_closes_health(self):
        await self.assert_storage_failure(StorageError("VALIDATION_TEST_STORAGE_FAILED"), cancelled=False)

    async def test_idempotency_conflict_is_preserved_without_storage_fault(self):
        error = IdempotencyConflict("Validation call already has another specification")
        self.assertIs(await self.failed_preparation(error, cancelled=False), error)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.gateway._closed)

    async def test_cancelled_idempotency_conflict_does_not_become_storage_fault(self):
        error = IdempotencyConflict("Validation call already has another specification")
        self.assertIs(await self.failed_preparation(error, cancelled=True), error)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.gateway._closed)

    async def test_prior_storage_fault_reason_is_preserved_after_cancel(self):
        error = StorageError("VALIDATION_TEST_STORAGE_FAILED")
        self.assertIs(await self.failed_preparation(error, cancelled=True, fault_reason="ORIGINAL_STORAGE_FAULT"), error)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.health.snapshot().reason_code, "ORIGINAL_STORAGE_FAULT")
        self.assertTrue(self.gateway._closed)

    async def test_admission_refusal_does_not_fault_healthy_storage(self):
        error = AdmissionDenied("VALIDATION_PREPARATION_DENIED")
        self.assertIs(await self.failed_preparation(error, cancelled=False), error)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.gateway._closed)

    async def test_real_corrupt_source_artifact_faults_before_probe_or_approval(self):
        self.store._path(self.source.reference.artifact_id).write_bytes(b"corrupt source bytes")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No test process start")), \
                patch("devflow.runtime.validation_child_environment.capture_child_environment",
                      side_effect=AssertionError("No environment probe after corrupt source")), \
                self.assertRaises(ArtifactError):
            await self.gateway.prepare_validation_async(self.identity, "validation", self.tool,
                self.validation_request(), based_input_seq=0, context_revision=0,
                source_ref=asdict(self.source.reference))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.health.snapshot().reason_code, "TOOL_STORAGE_UNAVAILABLE")
        self.assertTrue(self.gateway._closed)
        self.assertFalse(self.gateway._tasks)
        self.assertEqual(self.validation_rows("validation_requests"), [])
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
