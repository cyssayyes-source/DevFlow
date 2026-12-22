"""Explicit prior user selection remains immutable data in a new Run context."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime import sources as source_module
from devflow.agent.decisions import DecisionBasis
from devflow.context.builder import DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite.repositories.run_creation import SqliteCreationLedger
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.runtime.sources import ContextSourceService, EMPTY_EVIDENCE_DIGEST
from devflow.runtime.sources_v2 import GenericContextSourceService
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_sources import Meter
from tests.support.sqlite import historical_runtime


class HistoricalUserTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.content = "Earlier user requirement, quoted for reference"
        with self.db.transaction() as tx:
            for identifier in ("chosen", "chosen_second", "not_chosen"):
                MessageRepository(self.db).create(tx, {"id": identifier, "session_id": "first", "run_id": None,
                    "role": "user", "status": "final", "version": 1, "content": self.content,
                    "content_offset": len(self.content), "created_at": self.now.isoformat(),
                    "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": None, "context_revision": None, "usage_class": "process", "superseded_reason": None})
            tx.commit()
        request = {"text": "Current instruction", "source_message_ids": ["chosen", "chosen_second"], "execution_mode": "controlled_local",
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

    def test_batch_hashes_and_parses_the_same_snapshot_once_per_read_phase(self):
        hashes, decoded = [], []
        original_hash, original_loads = source_module.sha256, source_module.loads
        with self.db.snapshot() as db:
            raw = db.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0].encode()

        def hashing(value):
            if value == raw:
                hashes.append(value)
            return original_hash(value)

        def decoding(value):
            if value == raw:
                decoded.append(value)
            return original_loads(value)

        ids = ("chosen", "chosen_second")
        with patch.object(source_module, "sha256", side_effect=hashing), patch.object(source_module, "loads", side_effect=decoding):
            acquired = self.sources.acquire_many(self.run["id"], tuple((key, "historical_user") for key in ids), server_now=self.now)
        self.assertEqual(len(hashes), 2)  # Before and after the external content-read boundary.
        self.assertEqual(len(decoded), 2)
        self.assertTrue(all(left is right for left, right in zip(hashes, decoded)))
        hashes.clear()
        decoded.clear()
        with self.db.transaction() as tx, patch.object(source_module, "sha256", side_effect=hashing), \
                patch.object(source_module, "loads", side_effect=decoding):
            run = self.sources._run(tx, self.run["id"])
            actual = self.sources._current_many(tx, run, ids, self.now)
        self.assertEqual(actual, tuple(item.source for item in acquired))
        self.assertEqual(len(hashes), 1)
        self.assertEqual(len(decoded), 1)
        self.assertIs(hashes[0], decoded[0])

    def test_batch_rejects_duplicate_requested_ids_and_rolls_back_on_missing_source(self):
        for ids in (("chosen", "chosen"), ("chosen", "not_chosen")):
            with self.subTest(ids=ids), self.assertRaises(AdmissionDenied):
                self.sources.acquire_many(self.run["id"], tuple((key, "historical_user") for key in ids), server_now=self.now)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM context_source_versions").fetchone()[0], 0)

    def test_repeated_batch_preserves_order_and_bounds_reads_per_phase(self):
        ids = ("chosen_second", "chosen")
        requested = tuple((key, "historical_user") for key in ids)
        expected = tuple(self.acquire(key) for key in ids)
        with patch.object(self.sources, "_fact", wraps=self.sources._fact) as facts:
            self.assertEqual(self.sources.acquire_many(self.run["id"], requested, server_now=self.now), expected)
            self.assertEqual(facts.call_count, 2 * len(ids))
        with self.db.transaction() as tx:
            run = self.sources.require_source_run(tx, self.run["id"])
            with patch.object(tx, "execute", wraps=tx.execute) as queries:
                current = self.sources._current_many(tx, run, ids, self.now)
                # Version heads, snapshot, ordered selection, and joined history.
                self.assertLessEqual(queries.call_count, 4)
            self.assertEqual(current, tuple(item.source for item in expected))
            with self.assertRaisesRegex(AdmissionDenied, "SOURCE_INVALIDATED"):
                self.sources._current_many(tx, run, ("chosen", "not_chosen"), self.now)

    def test_selection_rejects_corrupt_bytes_duplicate_ids_wrong_order_and_version(self):
        for mutation in ("hash", "json", "duplicate", "order", "version", "run", "content"):
            with self.subTest(mutation=mutation), self.db.transaction() as tx:
                row = tx.execute("SELECT input_snapshot,input_hash FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()
                document = loads(row[0])
                if mutation == "duplicate":
                    document["source_messages"][1] = document["source_messages"][0]
                elif mutation == "order":
                    document["source_messages"].reverse()
                elif mutation == "version":
                    document["source_messages"][0]["version"] += 1
                elif mutation == "run":
                    document["run_id"] = "another_run"
                elif mutation == "content":
                    document["source_messages"][0]["content"] = "Changed history with a recomputed snapshot hash"
                raw = '{"duplicate":1,"duplicate":2}' if mutation == "json" else canonical_bytes(document).decode()
                digest = "0" * 64 if mutation == "hash" else sha256(raw.encode()).hexdigest()
                tx.execute("DROP TRIGGER immutable_run_input")
                tx.execute("UPDATE run_inputs SET input_snapshot=?,input_hash=? WHERE run_id=?", (raw, digest, self.run["id"]))
                with self.assertRaisesRegex(AdmissionDenied, "HISTORY_SELECTION_CHANGED"):
                    self.sources._fact(tx, self.sources._run(tx, self.run["id"]), "chosen", "historical_user")

    def test_selection_rejects_ordinal_gaps_and_cannot_cross_transaction_or_write(self):
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_source")
            tx.execute("UPDATE run_source_messages SET ordinal=99 WHERE ordinal=1 AND run_id=?", (self.run["id"],))
            with self.assertRaisesRegex(AdmissionDenied, "HISTORY_SELECTION_CHANGED"):
                self.sources._history_selection(tx, self.run["id"])
        with self.db.transaction() as tx:
            run = self.sources._run(tx, self.run["id"])
            selection = self.sources._history_selection(tx, self.run["id"])
            self.sources._fact(tx, run, "chosen", "historical_user", selection=selection)
            tx.execute("SAVEPOINT changed")
            tx.execute("ROLLBACK TO changed")
            with self.assertRaisesRegex(AdmissionDenied, "HISTORY_SELECTION_CHANGED"):
                self.sources._fact(tx, run, "chosen", "historical_user", selection=selection)
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "HISTORY_SELECTION_CHANGED"):
                self.sources._fact(tx, run, "chosen", "historical_user", selection=selection)

    def test_batch_rechecks_revocation_between_content_read_and_commit(self):
        self.acquire()
        self.acquire("chosen_second")
        original = self.sources._history_selection
        calls = 0

        def load(tx, run_id):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.sources.invalidate(tx, run_id=run_id, source_id="chosen_second", expected_validity_version=1,
                    status="stale", reason="revoked", actor="runtime", server_now=self.now)
            return original(tx, run_id)

        with patch.object(self.sources, "_history_selection", side_effect=load), self.assertRaisesRegex(AdmissionDenied, "SOURCE_INVALIDATED"):
            self.sources.acquire_many(self.run["id"], (("chosen", "historical_user"), ("chosen_second", "historical_user")),
                                      server_now=self.now)

    def test_plain_history_does_not_enter_model_replay_audit(self):
        service = GenericContextSourceService(self.db, self.store, self.store, catalog=self.catalog_manager.metadata)
        ids = ("chosen", "chosen_second")
        with patch.object(service.replay, "fact", side_effect=AssertionError("User history is not model replay")):
            acquired = service.acquire_many(self.run["id"], tuple((key, "historical_user") for key in ids), server_now=self.now)
            with self.db.transaction() as tx:
                actual = service._current_many(tx, service._run(tx, self.run["id"]), ids, self.now)
        self.assertEqual(actual, tuple(item.source for item in acquired))

    def test_batch_still_checks_current_message_version_and_expiry(self):
        expiry = self.now + timedelta(seconds=1)
        self.sources.acquire_many(self.run["id"], (("chosen", "historical_user"), ("chosen_second", "historical_user")),
                                  expires_at=expiry.isoformat(), server_now=self.now)
        with self.db.transaction() as tx:
            run = self.sources._run(tx, self.run["id"])
            with self.assertRaisesRegex(AdmissionDenied, "SOURCE_EXPIRED"):
                self.sources._current_many(tx, run, ("chosen", "chosen_second"), expiry)
            tx.execute("UPDATE messages SET version=version+1 WHERE id='chosen_second'")
            with self.assertRaisesRegex(AdmissionDenied, "HISTORY_USER_NOT_ELIGIBLE"):
                self.sources._current_many(tx, run, ("chosen", "chosen_second"), self.now)

    def test_registration_reuses_candidates_for_guard_but_next_action_rechecks(self):
        prepared = self.build(self.acquire())
        with patch.object(self.sources, "_history_selection", wraps=self.sources._history_selection) as selection:
            self.register(prepared)
            self.assertEqual(selection.call_count, 1)
            basis = DecisionBasis(self.run["id"], 1, 0, 0, prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
            with self.db.transaction() as tx:
                self.sources.source_check(tx, basis, self.now)
            self.assertEqual(selection.call_count, 2)


class HistoricalUserMigrationTests(RuntimeFixture, unittest.TestCase):
    def test_upgrade_preserves_existing_source_versions_and_cas_guards(self):
        with historical_runtime(24):
            self.setup_runtime()
            # Creation intents were introduced in schema 32.
            with patch.object(SqliteCreationLedger, "intent", return_value=None):
                run = self.new_run()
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
        self.assertEqual(self.db.initialize(), len(self.db._migrations()))
        with self.db.snapshot() as db:
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT * FROM context_source_versions ORDER BY validity_version")], before)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        for command in ("UPDATE context_source_versions SET reason='changed'", "DELETE FROM context_source_versions",
                        "INSERT INTO context_source_versions SELECT * FROM context_source_versions LIMIT 1"):
            with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(command)
