"""Trusted validation collection around approved real Windows foreground calls."""

import asyncio
from dataclasses import asdict, replace
import hashlib
import importlib.metadata
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactError, ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.application.tool_execution.ports import ExecutionError
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection, ValidationLimits
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.runtime.validation_records import ValidationArtifactLimits, ValidationJournal, ValidationRequest
from devflow.tools.validation_evidence import ValidationEvidenceCollector
from tests.integration.test_process_gateway import ProcessFixture


class ValidationProcessFixture(ProcessFixture):
    def setup_validation_process(self):
        self.setup_process()
        (self.repo / "reports").mkdir()
        self.write_test()
        self.executable = self.private_interpreter(self.data.parent / "runtime")
        self.selection = ManifestSelection("unit-tests", (".",), excluded_roots=("reports",))
        self.environment = EnvironmentSelection()
        self.validation_limits = ValidationLimits(max_file_bytes=8 * 1024 * 1024,
                                                   max_document_bytes=4 * 1024 * 1024)

    def new_journal(self):
        self.validation = ValidationJournal(self.scheduler, self.store,
            artifact_limits=getattr(self, "artifact_limits", None))
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, validation=self.validation,
            backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    def validation_request(self, **changes):
        request = ValidationRequest(executable=str(self.executable), selection=self.selection,
            environment=self.environment, requirements_ref=asdict(self.source.reference),
            report_directory="reports", limits=self.validation_limits,
            timeout_seconds=30, max_output_bytes=65536)
        return replace(request, **changes)

    def prepare_validation(self, request=None, *, call_id="validation"):
        return self.gateway.prepare_validation(self.identity, call_id, self.tool,
            request or self.validation_request(), based_input_seq=0, context_revision=0,
            source_ref=asdict(self.source.reference))

    def private_interpreter(self, runtime, *, clean=False, repository=None):
        source = Path(sys._base_executable).resolve()
        scripts = runtime / "Scripts"
        scripts.mkdir(parents=True)
        executable = scripts / "python.exe"
        shutil.copy2(source, executable)
        for dll in source.parent.glob("*.dll"):
            shutil.copy2(dll, scripts / dll.name)
        # Conda keeps these stdlib extension dependencies outside the Python
        # directory. The validation process starts with a restricted PATH.
        library = source.parent / "Library" / "bin"
        for pattern in ("*ffi*.dll", "*sqlite*.dll"):
            for dll in library.glob(pattern):
                if not (scripts / dll.name).exists():
                    shutil.copy2(dll, scripts / dll.name)
        (runtime / "pyvenv.cfg").write_text(
            f"home = {source.parent}\ninclude-system-site-packages = false\n"
            f"version = {sys.version_info.major}.{sys.version_info.minor}\n", encoding="utf-8")
        site = runtime / "Lib" / "site-packages"
        site.mkdir(parents=True)
        repository = repository or Path(__file__).resolve().parents[2]
        paths = [str(repository / "backend" / "src")]
        if clean:
            shutil.copytree(repository / "contracts", site / "contracts", ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("jsonschema", "jsonschema-specifications", "referencing", "attrs", "rpds-py",
                         "typing_extensions"):
                distribution = importlib.metadata.distribution(name)
                for relative in distribution.files:
                    if ".." in relative.parts or relative.suffix in {".pyc", ".pth"}:
                        continue
                    target = site / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(distribution.locate_file(relative), target)
        else:
            paths.append(str(repository))
            paths.append(str(Path(sys.prefix) / "Lib" / "site-packages"))
        (site / "trusted_test_paths.pth").write_text("\n".join(paths) + "\n", encoding="utf-8")
        return executable

    def write_test(self, body="self.assertEqual(2 + 2, 4)", *, imports=""):
        (self.repo / "test_sample.py").write_text(
            "import unittest\n" + imports + "\nclass Sample(unittest.TestCase):\n"
            " def test_sample(self):\n  " + body.replace("\n", "\n  ") + "\n", encoding="utf-8")

    def validation_rows(self, table):
        if table not in {"validation_requests", "validation_precaptures", "validation_records"}:
            raise ValueError("Unexpected validation table")
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall()]

    def artifact_bytes(self, reference):
        if isinstance(reference, str):
            record = self.artifacts.get_artifact(reference)
            self.assertIsNotNone(record)
            reference = asdict(record.reference)
        return self.store.read_internal(ArtifactRef(**reference), run_id=self.run["id"])

    def artifact_document(self, reference):
        return loads(self.artifact_bytes(reference))

    def original_request(self):
        return loads(self.validation_rows("validation_requests")[0]["document"])

    def validation_result(self):
        row = self.validation_rows("validation_records")[0]
        observed = loads(row["observed_result"])
        self.assertEqual(self.artifact_document(row["result_ref"]), observed)
        self.assertEqual(row["validation_status"], "inconclusive")
        self.assertEqual(observed["validation_status"], "inconclusive")
        return row, observed

    def assert_document_closure(self, row):
        documents = loads(row["documents"])
        for name, item in documents.items():
            with self.subTest(document=name):
                content = self.artifact_bytes(item["reference"])
                self.assertEqual(hashlib.sha256(content).hexdigest(), item["reference"]["sha256"])
                self.assertEqual(len(content), item["reference"]["size_bytes"])
                self.assertEqual(item["reference"]["classification"], "restricted_raw")
                with self.db.snapshot() as connection:
                    stored = connection.execute("SELECT run_id,kind FROM artifacts WHERE id=?",
                        (item["reference"]["artifact_id"],)).fetchone()
                self.assertEqual(tuple(stored), (self.run["id"], item["kind"]))
        return documents


@unittest.skipUnless(os.name == "nt", "Real Windows Job and consumed human approval")
class ProcessValidationTests(ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_validation_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_exact_approved_request_precedes_real_start_and_all_raw_documents_close(self):
        request = self.validation_request()
        prepared = self.prepare_validation(request)
        await self.approve(prepared)
        original_request = self.original_request()
        second = self.prepare_validation(request)
        self.assertEqual(self.gateway._document(second)["request"], self.gateway._document(prepared)["request"])
        with self.assertRaises(IdempotencyConflict):
            self.prepare_validation(replace(request, pattern="other*.py"))
        start = self.journal.backend.start
        calls = []

        def verified_start(spec, reservation):
            before = self.validation_rows("validation_precaptures")
            self.assertEqual(len(before), 1)
            self.assertEqual(before[0]["reservation_id"], reservation.reservation_id)
            self.assertEqual(before[0]["request_hash"], self.validation_rows("validation_requests")[0]["request_hash"])
            self.assertEqual(tuple(original_request["arguments"]["command"]["argv"]), spec.argv[1:])
            self.assertEqual(spec.argv[spec.argv.index("--nonce") + 1], original_request["report"]["nonce"])
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)
            calls.append(spec)
            return start(spec, reservation)

        with patch.object(self.journal.backend, "start", verified_start):
            result = await self.gateway.execute(prepared)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertTrue(observed["report_verified"])
        self.assertEqual(observed["counts"]["tests"], 1)
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["disposed"])
        self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", observed["uncertainty_reasons"])
        documents = self.assert_document_closure(row)
        for stage in ("before", "after"):
            environment = self.artifact_document(documents["child_environment_" + stage]["reference"])
            self.assertEqual(environment["fingerprint_sha256"],
                             documents["child_environment_fingerprint_" + stage]["reference"]["sha256"])
        self.assertEqual(self.artifact_bytes(documents["report"]["reference"]),
                         (self.repo / original_request["report"]["path"]).read_bytes())
        before = self.validation_rows("validation_precaptures")[0]
        self.assertEqual({key: documents[key] for key in loads(before["documents"])}, loads(before["documents"]))
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("no collection replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, "validation"), result)
        self.assertEqual(len(self.validation_rows("validation_records")), 1)
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_actual_failed_tests_preserve_report_counts_and_physical_exit(self):
        self.write_test("self.fail('expected assertion failure')")
        prepared = self.prepare_validation()
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        _, observed = self.validation_result()
        self.assertTrue(observed["report_verified"])
        self.assertEqual(observed["counts"]["failures"], 1)
        self.assertEqual(observed["physical"]["observation"]["exit_code"], 1)
        self.assertEqual(observed["physical"]["outcome"], "failed")
        self.assertNotIn("PROCESS_INTERRUPTED_OR_FAILED", observed["uncertainty_reasons"])

    async def test_malformed_report_retains_raw_bytes_without_changing_physical_success(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        original = self.validation.collect_after

        def altered_report(doc, result):
            (self.repo / self.original_request()["report"]["path"]).write_bytes(b"success\n")
            return original(doc, result)

        with patch.object(self.validation, "collect_after", altered_report):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertFalse(observed["report_verified"])
        self.assertIsNone(observed["counts"])
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["uncertainty_reasons"])
        self.assertEqual(self.artifact_bytes(loads(row["documents"])["report"]["reference"]), b"success\n")

    async def test_unknown_writers_never_read_even_an_existing_success_report(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        execute = self.journal.process.execute
        report_file = ValidationEvidenceCollector._report_file
        reads = []

        async def unknown_after_real_stop(*args):
            facts = await execute(*args)
            return replace(facts, outcome="unknown", observation=replace(facts.observation, state="unknown"))

        def track_report(collector, path):
            reads.append(path)
            return report_file(collector, path)

        with patch.object(self.journal.process, "execute", unknown_after_real_stop), \
             patch.object(ValidationEvidenceCollector, "_report_file", track_report):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(reads, [self.original_request()["report"]["path"]])
        row, observed = self.validation_result()
        self.assertFalse(observed["report_verified"])
        self.assertIn("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED", observed["uncertainty_reasons"])
        self.assertNotIn("report", loads(row["documents"]))

    async def test_disposal_unknown_keeps_report_unread_and_original_physical_facts(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        report_file = ValidationEvidenceCollector._report_file
        reads = []

        def track_report(collector, path):
            reads.append(path)
            return report_file(collector, path)

        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_TEST_FAILURE")), \
             patch.object(ValidationEvidenceCollector, "_report_file", track_report):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(reads, [self.original_request()["report"]["path"]])
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertEqual(observed["physical"]["observation"]["state"], "stopped")
        self.assertEqual(observed["effective_result"]["kind"], "unknown")
        self.assertFalse(observed["disposed"])
        self.assertFalse(observed["report_verified"])
        self.assertNotIn("report", loads(row["documents"]))
        self.assertIn("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED", observed["uncertainty_reasons"])

    async def test_post_collection_cancel_waits_original_worker_and_retains_physical_facts(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        entered, release = threading.Event(), threading.Event()
        original = self.validation.collect_after

        def delayed(doc, result):
            entered.set()
            if not release.wait(15):
                raise AssertionError("post collector was not released")
            return original(doc, result)

        with patch.object(self.validation, "collect_after", delayed):
            task = asyncio.create_task(self.gateway.execute(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                task.cancel()
                self.gateway.signal_stop(self.identity)
                self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.02))
                self.assertFalse(task.done())
                self.assertEqual(self.validation_rows("validation_records"), [])
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertTrue(await self.gateway.drain_run(self.identity))
        _, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["disposed"])
        self.assertFalse(loads(self.validation_rows("validation_records")[0]["applicability"])["tool_adopted"])

    async def test_cancelled_actual_process_retains_start_frame_and_verified_stop(self):
        self.write_test("Path('reports/started').write_bytes(b'1')\ntime.sleep(60)",
                        imports="import time\nfrom pathlib import Path")
        prepared = self.prepare_validation()
        await self.approve(prepared)
        task = asyncio.create_task(self.gateway.execute(prepared))
        try:
            async with asyncio.timeout(20):
                while not (self.repo / "reports" / "started").exists():
                    if task.done():
                        self.fail(f"Process exited before readiness: {await task}")
                    await asyncio.sleep(0.02)
            self.gateway.signal_stop(self.identity)
            result = await task
        finally:
            if not task.done():
                self.gateway.signal_stop(self.identity)
                await task
        self.assertEqual(result.status, "cancelled")
        self.assertTrue(await self.gateway.drain_run(self.identity))
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "cancelled")
        observation = observed["physical"]["observation"]
        self.assertTrue(observation["tree_stopped"] and observation["writers_drained"])
        self.assertEqual(observation["active_processes"], 0)
        self.assertFalse(observed["report_verified"])
        raw = self.artifact_bytes(loads(row["documents"])["report"]["reference"])
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertIn("PROCESS_INTERRUPTED_OR_FAILED", observed["uncertainty_reasons"])

    async def test_result_transaction_rollback_retries_original_candidate_only(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        finish = ValidationEvidenceCollector.finish
        settle = self.validation.settle_in
        finish_count = 0
        candidate_bytes = []

        def finished(collector, *args, **kwargs):
            nonlocal finish_count
            finish_count += 1
            value = finish(collector, *args, **kwargs)
            candidate_bytes.append(value.document.content)
            return value

        def rollback(tx, doc, *, adopted):
            settle(tx, doc, adopted=adopted)
            self.assertEqual(tx.execute("SELECT count(*) FROM validation_records").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)
            raise sqlite3.OperationalError("injected validation settlement failure")

        with patch.object(ValidationEvidenceCollector, "finish", finished), \
             patch.object(self.validation, "settle_in", rollback):
            with self.assertRaises(sqlite3.DatabaseError):
                await self.gateway.execute(prepared)
        self.assertEqual(finish_count, 1)
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
        fresh_validation = ValidationJournal(self.scheduler, self.store)
        fresh_process = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, validation=fresh_validation,
            backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier))
        self.addCleanup(fresh_process.close)
        fresh_gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=fresh_process)
        with self.assertRaisesRegex(AdmissionDenied, "VALIDATION_OWNER_REQUIRED"):
            await fresh_gateway.retry_validation_settlement(self.identity, "validation")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("single use finish")), \
             patch.object(self.validation._captures["validation"].manifests, "capture", side_effect=AssertionError("no resampling")):
            result = await self.gateway.retry_validation_settlement(self.identity, "validation")
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)
        row, _ = self.validation_result()
        self.assertEqual(self.artifact_bytes(loads(row["documents"])["evidence"]["reference"]), candidate_bytes[0])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)

    async def test_result_artifact_failure_reuses_cached_single_use_candidate(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        publish = self.store.publish_raw
        finish = ValidationEvidenceCollector.finish
        finished = []

        def track_finish(collector, *args, **kwargs):
            value = finish(collector, *args, **kwargs)
            finished.append(value.document.content)
            return value

        def reject_result(run_id, content):
            if b'"profile":"devflow.validation-result.v1"' in content:
                raise ArtifactError("injected validation result publication failure")
            return publish(run_id, content)

        with patch.object(ValidationEvidenceCollector, "finish", track_finish), \
             patch.object(self.store, "publish_raw", reject_result):
            with self.assertRaises(ArtifactError):
                await self.gateway.execute(prepared)
        self.assertEqual(len(finished), 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
        owned = self.validation._captures["validation"]
        original_publications = dict(owned.publications)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("single use candidate")), \
             patch.object(owned.manifests, "capture", side_effect=AssertionError("no repeated post sampling")):
            result = await self.gateway.retry_validation_settlement(self.identity, "validation")
        self.assertEqual(result.status, "succeeded")
        row, _ = self.validation_result()
        documents = loads(row["documents"])
        self.assertEqual(self.artifact_bytes(documents["evidence"]["reference"]), finished[0])
        for name, publication in original_publications.items():
            self.assertEqual(documents[name]["reference"], asdict(publication.reference))

    async def test_independent_validation_quota_rejects_before_physical_dispatch(self):
        # Seven pre documents fit, but the complete result closure cannot fit.
        self.validation.artifact_limits = ValidationArtifactLimits(max_documents=8)
        prepared = self.prepare_validation()
        await self.approve(prepared)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no dispatch")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual(result.result["reason_code"], "VALIDATION_ARTIFACT_LIMIT")
        self.assertEqual(self.validation_rows("validation_precaptures"), [])
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as connection:
            definition = loads(connection.execute("SELECT definition FROM tool_definitions WHERE tool_id=?",
                (self.tool["tool_id"],)).fetchone()[0])
        self.assertEqual(definition["limits"]["max_artifact_bytes"], 1048576)
        self.assertEqual(self.validation._captures, {})
        self.assertEqual(self.validation._requests, {})

    async def test_aggregate_quota_reserves_full_post_closure_before_start(self):
        self.validation.artifact_limits = ValidationArtifactLimits(max_total_bytes=8 * 1024 * 1024)
        prepared = self.prepare_validation()
        await self.approve(prepared)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no quota expansion")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["reason_code"], "VALIDATION_ARTIFACT_LIMIT")
        self.assertEqual(self.validation_rows("validation_precaptures"), [])
        self.assertEqual(self.validation_rows("validation_records"), [])

    async def test_same_scope_name_with_changed_selection_cannot_supersede(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        await self.gateway.execute(prepared)
        first, _ = self.validation_result()
        request = self.validation_request(selection=replace(self.selection, excluded_roots=("reports", "unused")),
                                          supersedes_id=first["id"])
        next_call = self.prepare_validation(request, call_id="changed_scope")
        with self.assertRaisesRegex(AdmissionDenied, "VALIDATION_RERUN_SCOPE_MISMATCH"):
            self.gateway.plan(next_call)
        self.assertEqual(len(self.validation_rows("validation_requests")), 1)
        same_scope = self.prepare_validation(self.validation_request(supersedes_id=first["id"]), call_id="same_scope")
        self.gateway.plan(same_scope)
        rows = self.validation_rows("validation_requests")
        self.assertEqual(len(rows), 2)
        self.assertEqual(next(item for item in rows if item["call_id"] == "same_scope")["supersedes_id"], first["id"])

    async def test_changed_publisher_limits_after_approval_are_rejected_before_start(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        self.validation.artifact_limits = replace(self.validation.artifact_limits, max_documents=31)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("original publisher only")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["reason_code"], "VALIDATION_PUBLISHER_CHANGED")
        self.assertEqual(self.validation_rows("validation_precaptures"), [])

    async def test_source_revoked_after_capture_prevents_start_and_capture_registration(self):
        revoked = False

        def current(tx, doc, reserved):
            if revoked:
                raise AdmissionDenied("SOURCE_REVOKED")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal, call_check=current)
        prepared = self.prepare_validation()
        await self.approve(prepared)
        begin = ValidationEvidenceCollector.begin

        def revoke(collector, **kwargs):
            nonlocal revoked
            capture = begin(collector, **kwargs)
            revoked = True
            return capture

        with patch.object(ValidationEvidenceCollector, "begin", revoke), \
             patch.object(self.journal.backend, "start", side_effect=AssertionError("no stale dispatch")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual(result.result["reason_code"], "SOURCE_REVOKED")
        self.assertEqual(self.validation_rows("validation_precaptures"), [])
        self.assertEqual(self.validation_rows("validation_records"), [])

    async def test_foreign_run_requirements_artifact_rejected_before_plan_or_capture(self):
        config = self.runs.configuration(self.run["id"])
        session = conversation_service(self.db).create_session(workspace_id=config["workspace_id"], title="foreign")
        request = {"text": "Foreign validation requirements", "execution_mode": "controlled_local",
            "model": config["model"], "budget": config["budget"]}
        prepared_run = self.runs.prepare(session["id"], request, binding=ProviderBinding(**config["provider_binding"]),
            catalog=self.installed.snapshot, graph_version="process-human-v2", state_schema_version=2,
            capabilities=frozenset({"process_execute"}))
        foreign = self.runs.create(session["id"], request, idempotency_key="foreign", prepared=prepared_run)
        raw = self.store.publish_raw(foreign["id"], b'{"foreign":"requirements"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, raw, kind="validation_requirements", created_at="2026-12-06T00:00:00Z")
            tx.commit()
        with patch.object(self.journal.backend, "prepare", side_effect=AssertionError("no execution preparation")):
            with self.assertRaises(ArtifactError):
                self.prepare_validation(self.validation_request(requirements_ref=asdict(raw.reference)))
        self.assertEqual(self.validation_rows("validation_requests"), [])
        self.assertEqual(self.validation_rows("validation_precaptures"), [])


if __name__ == "__main__":
    unittest.main()
