"""Explicit prior user selection remains immutable data in a new Run context."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.context import CapacityPolicy
from devflow.runtime.sources import ContextSourceService, EMPTY_EVIDENCE_DIGEST
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_sources import Meter


class HistoricalUserTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.content = "Earlier user requirement, quoted for reference"
        with self.db.transaction() as tx:
            for identifier in ("chosen", "not_chosen"):
                MessageRepository(self.db).create(tx, {"id": identifier, "session_id": "first", "run_id": None,
                    "role": "user", "status": "final", "version": 1, "content": self.content,
                    "content_offset": len(self.content), "created_at": self.now.isoformat(),
                    "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": None, "context_revision": None, "usage_class": "process", "superseded_reason": None})
            tx.commit()
        request = {"text": "Current instruction", "source_message_ids": ["chosen"], "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.service.prepare("first", request, binding=self.binding, catalog=self.catalog,
            graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
        self.run = self.service.create("first", request, idempotency_key="with-history", prepared=prepared)
        self.identity = self.scheduler.schedule(self.run["id"])
        self.sources = ContextSourceService(self.db, self.store, self.store)

    def acquire(self, identifier="chosen"):
        return self.sources.acquire(self.run["id"], identifier, kind="historical_user", server_now=self.now)

    def build(self, source, *, mutate=None):
        profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": "test", "capability_version": "test"}
        with self.db.snapshot() as db:
            trigger_id = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        trigger = self.sources.acquire(self.run["id"], trigger_id, kind="trigger", server_now=self.now)
        history = self.sources.prepare_unit(source, unit_id="history", ordinal=0, server_now=self.now)
        if mutate is not None:
            message = deepcopy(history.messages[0])
            mutate(message)
            history = replace(history, messages=(message,))
        units = (history, self.sources.prepare_unit(trigger, unit_id="trigger", ordinal=1, mandatory=True, server_now=self.now))
        return DeterministicContextBuilder(Meter()).build(assembly_id="history-context", role="actor",
            context={"run_id": self.run["id"], "workspace_id": "one", "execution_epoch": 1,
                "based_input_seq": 0, "context_revision": 0}, model_profile=profile, units=units,
            sources=(source.source, trigger.source), exposure=freeze_tool_exposure(role="actor", catalog=self.catalog,
                profile_sha256=sha256(canonical_bytes(profile)).hexdigest(), entries=()),
            capacity=CapacityPolicy(20000, 18000, 1000, 0), server_now=self.now)

    def register(self, prepared):
        publication = self.sources.prepare_context(self.run["id"], prepared)
        with self.db.transaction() as tx:
            registered = self.sources.register_context(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        return registered

    def test_selected_user_history_is_exact_data_and_reopens(self):
        source = self.acquire()
        prepared = self.build(source)
        self.register(prepared)
        first = loads(prepared.input_bytes)["messages"][0]
        self.assertEqual(first["message"]["role"], "user")
        self.assertTrue(first["message"]["content"].startswith("Historical user message reference."))
        self.assertIsNone(first["continuation_ref"])
        self.assertIsNone(first["provenance"]["source_input_entry_id"])
        self.assertIsNone(first["provenance"]["based_input_seq"])
        self.assertIn(self.content, first["message"]["content"])
        self.assertEqual(source.source.sha256, sha256(self.content.encode()).hexdigest())
        self.sources = ContextSourceService(self.db, self.store, self.store)
        self.assertEqual(self.acquire(), source)
        self.assertEqual(self.service.input_snapshot(self.run["id"])["source_messages"][0]["id"], "chosen")

    def test_unselected_or_foreign_user_cannot_be_acquired(self):
        with self.assertRaisesRegex(AdmissionDenied, "HISTORY_USER_NOT_ELIGIBLE"):
            self.acquire("not_chosen")
        foreign = self.new_run(session="third")
        with self.assertRaises(AdmissionDenied):
            self.sources.acquire(foreign["id"], "chosen", kind="historical_user", server_now=self.now)
        with self.assertRaisesRegex(AdmissionDenied, "HISTORY_NOT_INSTRUCTION"):
            self.sources.prepare_unit(self.acquire(), unit_id="history", ordinal=0, mandatory=True, server_now=self.now)

    def test_bare_body_or_forged_history_binding_cannot_register(self):
        source = self.acquire()
        for mutation in (lambda item: item["message"].update(content=self.content),
                         lambda item: item["message"].update(content=item["message"]["content"].replace('"message_id":"chosen"', '"message_id":"not_chosen"'))):
            with self.subTest(mutation=mutation), self.assertRaises(AdmissionDenied):
                self.register(self.build(source, mutate=mutation))
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM context_assemblies").fetchone()[0], 0)

    def test_revocation_blocks_existing_context_and_reacquisition(self):
        source = self.acquire()
        prepared = self.build(source)
        self.register(prepared)
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.run["id"], source_id="chosen", expected_validity_version=1,
                status="stale", reason="revoked", actor="runtime", server_now=self.now)
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "SOURCE_INVALIDATED"):
            self.acquire()
        basis = DecisionBasis(self.run["id"], 1, 0, 0, prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            self.sources.source_check(tx, basis, self.now)


class HistoricalUserMigrationTests(RuntimeFixture, unittest.TestCase):
    def test_upgrade_preserves_existing_source_versions_and_cas_guards(self):
        original = SqliteDatabase.initialize
        source_dir = Path("backend/migrations").absolute()
        with tempfile.TemporaryDirectory() as directory:
            migrations = Path(directory)
            for source in source_dir.glob("*.sql"):
                if int(source.name[:4]) < 25:
                    shutil.copy2(source, migrations / source.name)

            def through_previous(database):
                database.migrations_dir = migrations
                return original(database)
            with patch.object(SqliteDatabase, "initialize", through_previous):
                self.setup_runtime()
            run = self.new_run()
            self.scheduler.schedule(run["id"])
            with self.db.snapshot() as db:
                trigger = db.execute("SELECT trigger_message_id FROM run_inputs").fetchone()[0]
            now = datetime.now(timezone.utc)
            sources = ContextSourceService(self.db, self.store, self.store)
            sources.acquire(run["id"], trigger, kind="trigger", server_now=now)
            with self.db.transaction() as tx:
                sources.invalidate(tx, run_id=run["id"], source_id=trigger, expected_validity_version=1,
                    status="stale", reason="revoked", actor="runtime", server_now=now)
                tx.commit()
            with self.db.snapshot() as db:
                before = [tuple(row) for row in db.execute("SELECT * FROM context_source_versions ORDER BY validity_version")]
            self.db.migrations_dir = source_dir
            self.assertEqual(self.db.initialize(), len(list(source_dir.glob("*.sql"))))
            with self.db.snapshot() as db:
                self.assertEqual([tuple(row) for row in db.execute(
                    "SELECT * FROM context_source_versions ORDER BY validity_version")], before)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for command in ("UPDATE context_source_versions SET reason='changed'", "DELETE FROM context_source_versions",
                            "INSERT INTO context_source_versions SELECT * FROM context_source_versions LIMIT 1"):
                with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                    tx.execute(command)
