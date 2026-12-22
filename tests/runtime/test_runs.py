"""Real SQLite creation, immutable input/configuration and arbitration evidence."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from contracts.events import validate_event
from contracts.validation import ContractError, loads, validate
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from tests.support.sqlite import fresh_database
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.run_history import SqliteHistoryReader
from devflow.application.runs.history import ACTIVE_SELECTION, SHADOW_SELECTION
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import IdempotencyConflict
from devflow.workspaces.models import FileIdentity
from devflow.runtime.runs import RunCreationError, RunService
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.models import WorkspaceRoot


NOW = "2026-12-06T00:00:00Z"


class RunCreationTests(unittest.TestCase):
    def test_graph_version_must_be_usable_by_frozen_runtime_admission(self):
        for version in ("graph.v1", "a" * 129, " "):
            with self.subTest(version=version), self.assertRaises(ContractError):
                self.prepare(graph_version=version)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.db = fresh_database(self.root / "business.sqlite3")
        self.blobs = self.root / "blobs"
        self.blobs.mkdir()
        self.reads = 0
        self.observations = 0
        self.metadata = SqliteToolMetadata(self.db, owner_id="catalog", reader=self.read)
        self.binding = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://api.example.invalid/v1", "secret")
        self.configurations = SqliteProviderConfigurations(self.db)
        self.configurations.register(self.binding, expected_version=None)
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace', 'test', 'C:/project', '10:20', ?)", (NOW,))
            for session in ("session", "other_session"):
                tx.execute("INSERT INTO sessions VALUES (?, 'workspace', 'test', NULL, ?)", (session, NOW))
            tx.commit()
        self.evidence = self.put({"validation": "trusted"})
        schema = {"$id": "urn:devflow:test:read", "type": "object", "additionalProperties": False,
                  "required": ["path"], "properties": {"path": {"type": "string", "maxLength": 32}}}
        schema_artifact = self.put(schema)
        schema_ref = {"schema_id": schema["$id"], "sha256": schema_artifact["sha256"], "document_ref": schema_artifact}
        definition = {"tool_id": "native.read", "version": 1,
                      "origin": {"kind": "native", "handler_key": "read", "implementation_digest": "a" * 64},
                      "description_ref": self.evidence, "input_schema": schema_ref, "output_schema": schema_ref,
                      "required_capabilities": ["read"], "effect_profile_ref": self.evidence,
                      "permission_profile_ref": self.evidence, "recovery_class": "read_only", "verifier_profile_ref": None,
                      "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                      "limits": {"timeout_ms": 1000, "max_argument_bytes": 1024, "max_result_bytes": 1024,
                                 "max_artifact_bytes": 4096, "max_items": 10}}
        self.tool = {"tool_id": definition["tool_id"], "version": 1, "definition_digest": digest(definition),
                     "definition_ref": self.put(definition)}
        proof = self.metadata.prepare_registration(self.tool)
        with self.db.transaction() as tx:
            self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                           evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        manifest = {"catalog_id": "native", "version": 1, "tools": [self.tool]}
        self.catalog = {"catalog_id": "native", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": self.put(manifest)}
        self.request = {"text": "Read A\U0001f680e\u0301", "execution_mode": "controlled_local",
                        "model": {"provider_id": "openai", "model_id": "offline-test", "api_profile": "openai.responses.v1", "configuration_ref": "provider"},
                        "budget": {"max_model_attempts": 5, "max_attempts_per_step": 2, "max_total_tokens": 5000,
                                   "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                                   "deadline_seconds": 120, "max_graph_steps": 20}}
        self.service = RunService(self.db, self.metadata, observe_root=self.observe)

    def read(self, reference, maximum):
        self.reads += 1
        return (self.blobs / reference["artifact_id"]).read_bytes()

    def observe(self, root):
        self.observations += 1
        return WorkspaceRoot(root, FileIdentity(10, 20))

    def put(self, value):
        raw = canonical_bytes(value)
        reference = {"artifact_id": "artifact_" + uuid4().hex, "sha256": hashlib.sha256(raw).hexdigest(),
                     "size_bytes": len(raw), "classification": "restricted_raw"}
        (self.blobs / reference["artifact_id"]).write_bytes(raw)
        proof = self.metadata.prepare_artifact(reference)
        with self.db.transaction() as tx:
            self.metadata.register_artifact(tx, proof, created_at=NOW)
            tx.commit()
        return reference

    def prepare(self, request=None, **overrides):
        values = {"binding": self.binding, "catalog": self.catalog, "graph_version": "bounded-run-v1",
                  "state_schema_version": 1, "capabilities": frozenset({"read"})}
        values.update(overrides)
        return self.service.prepare("session", request or self.request, **values)

    def create(self, request=None, key="create-one", prepared=None):
        request = request or self.request
        return self.service.create("session", request, idempotency_key=key, prepared=prepared or self.prepare(request))

    def count(self, table):
        with self.db.snapshot() as connection:
            return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def source(self, identifier="source", session_id="session", content="Original user context"):
        message = {"id": identifier, "session_id": session_id, "run_id": None, "role": "user", "status": "final",
                   "version": 1, "content": content, "content_offset": len(content), "created_at": NOW,
                   "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                   "based_input_seq": None, "context_revision": None, "usage_class": "process", "superseded_reason": None}
        with self.db.transaction() as tx:
            MessageRepository(self.db).create(tx, message)
            tx.commit()
        return message

    def test_creation_commits_message_input_config_events_and_receipt(self):
        result = self.create()
        validate("common.schema.json", result, "Run", version=2)
        self.assertEqual((result["status"], result["last_event_seq"], result["version"]), ("queued", 2, 1))
        config = self.service.configuration(result["id"])
        inputs = self.service.input_snapshot(result["id"])
        self.assertEqual(config["provider_binding"]["config_version"], 1)
        self.assertEqual(config["root_identity"], "10:20")
        self.assertEqual(config["permission_preset"], "ask")
        self.assertEqual(config["catalog"], self.catalog)
        self.assertEqual(inputs["trigger_message"]["content"], self.request["text"])
        self.assertEqual(inputs["trigger_message"]["content_offset"], len(self.request["text"]))
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM runs").fetchone()
            self.assertEqual(row["execution_epoch"], 0)
            self.assertEqual(row["graph_thread_id"], "devflow:run:" + result["id"])
            events = [dict(item) for item in connection.execute("SELECT * FROM run_events ORDER BY seq")]
            for event in events:
                event["payload"] = loads(event["payload"])
                validate_event(event, version=2)
            self.assertEqual([event["type"] for event in events], ["run.created", "message.finalized"])
        self.assertEqual(self.count("workspace_claims"), 0)
        self.assertEqual(self.count("command_receipts"), 1)
        restarted = RunService(SqliteDatabase(self.db.path), self.metadata, observe_root=self.observe)
        self.assertEqual(restarted.get(result["id"]), result)
        self.assertEqual(restarted.input_snapshot(result["id"]), inputs)

    def process_catalog(self, **changes):
        definition = loads(self.read(self.tool["definition_ref"], 1048576))
        definition.update(tool_id="native.process", recovery_class="non_replayable",
                          required_capabilities=["process_execute"])
        definition.update(changes)
        tool = {"tool_id": definition["tool_id"], "version": definition["version"],
                "definition_digest": digest(definition), "definition_ref": self.put(definition)}
        verified = self.metadata.prepare_registration(tool)
        with self.db.transaction() as tx:
            self.metadata.register(tx, verified, evidence_ref=self.evidence, created_at=NOW)
            self.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                                           evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        manifest = {"catalog_id": "native", "version": 2, "tools": [tool]}
        catalog = {"catalog_id": "native", "version": 2, "catalog_digest": digest(manifest),
                   "manifest_ref": self.put(manifest)}
        return tool, catalog

    def test_process_capability_requires_exact_trusted_definition(self):
        tool, catalog = self.process_catalog()
        with self.assertRaisesRegex(RunCreationError, 'EXECUTION_CAPABILITY_UNAVAILABLE'):
            self.prepare(catalog=catalog, capabilities=frozenset({'process_execute'}))
        self.service = RunService(self.db, self.metadata, observe_root=self.observe, process_tools=(tool,))
        with self.assertRaisesRegex(RunCreationError, 'EXECUTION_CAPABILITY_UNAVAILABLE'):
            self.prepare(catalog=catalog)
        prepared = self.prepare(catalog=catalog, capabilities=frozenset({'process_execute'}))
        run = self.create(prepared=prepared)
        configuration = self.service.configuration(run['id'])
        self.assertEqual(configuration['process_tools'], [tool])
        policy = configuration['execution_policy']
        self.assertEqual((policy['rule_version'], policy['network'], policy['environment'],
                          policy['sensitive_files'], policy['side_effects']),
                         ('approved-process-v1', 'unrestricted_local', 'minimal.v1',
                          'file_tools_denied_process_unisolated', 'approval_required'))
        self.assertEqual(configuration['execution_policy_digest'], digest(policy))
        self.assertEqual(self.count('tool_calls'), 0)

    def test_process_allowlist_rejects_unsafe_definition_and_conflicting_binding(self):
        tool, catalog = self.process_catalog(cancellation='unsupported')
        self.service = RunService(self.db, self.metadata, observe_root=self.observe, process_tools=(tool,))
        with self.assertRaisesRegex(RunCreationError, 'EXECUTION_CAPABILITY_UNAVAILABLE'):
            self.prepare(catalog=catalog, capabilities=frozenset({'process_execute'}))
        with self.assertRaises(ValueError):
            RunService(self.db, self.metadata, observe_root=self.observe,
                       process_tools=(tool,), patch_tools=(tool,))
        with self.assertRaises(ValueError):
            RunService(self.db, self.metadata, observe_root=self.observe, process_tools=(tool, tool))

    def test_replay_precedes_revoked_current_configuration_and_requires_no_preflight(self):
        result = self.create()
        self.configurations.revoke("provider", expected_version=1)
        repeated = self.service.create("session", self.request, idempotency_key="create-one")
        self.assertEqual(repeated, result)
        with self.assertRaises(IdempotencyConflict):
            self.service.create("session", {**self.request, "text": "changed"}, idempotency_key="create-one")
        self.assertEqual(self.count("runs"), 1)

    def test_same_key_concurrency_produces_one_run_and_same_original_receipt(self):
        proof = self.prepare()
        barrier = threading.Barrier(2)
        def create(_):
            barrier.wait(timeout=5)
            return self.service.create("session", self.request, idempotency_key="same", prepared=proof)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(create, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.count("messages"), 1)
        self.assertEqual(self.count("run_events"), 2)

    def test_same_session_concurrent_different_commands_have_one_winner(self):
        proof = self.prepare()
        barrier = threading.Barrier(2)
        def create(key):
            barrier.wait(timeout=5)
            try:
                self.service.create("session", self.request, idempotency_key=key, prepared=proof)
                return "created"
            except RunCreationError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(create, ("one", "two")))
        self.assertCountEqual(results, ["created", "SESSION_HAS_ACTIVE_RUN"])
        self.assertEqual(self.count("runs"), 1)

    def test_no_external_io_occurs_inside_creation_transaction(self):
        proof = self.prepare()
        reads, observations = self.reads, self.observations
        self.create(prepared=proof)
        self.assertEqual((self.reads, self.observations), (reads, observations))

    def test_revocation_replacement_or_tool_disable_after_preflight_rejects_without_facts(self):
        proof = self.prepare()
        self.configurations.revoke("provider", expected_version=1)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            self.create(prepared=proof)
        self.configurations.register(replace(self.binding, config_version=2), expected_version=1)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            self.create(prepared=proof)
        new_binding = replace(self.binding, config_version=2)
        proof = self.prepare(binding=new_binding)
        with self.db.transaction() as tx:
            self.metadata.set_availability(tx, self.tool, expected_revision=2, status="disabled", evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "TOOL_AVAILABILITY_CHANGED"):
            self.create(prepared=proof)
        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(self.count("messages"), 0)

    def test_mode_preset_capability_root_and_provider_mismatch_fail_closed(self):
        for overrides in ({"permission_preset": "allow"}, {"permission_preset": "deny"}, {"capabilities": frozenset()}):
            with self.subTest(overrides=overrides), self.assertRaises(RunCreationError):
                self.prepare(**overrides)
        with self.assertRaises(RunCreationError):
            self.prepare({**self.request, "execution_mode": "isolated_container"})
        with self.assertRaises(RunCreationError):
            self.prepare(binding=replace(self.binding, config_id="other"))
        wrong_root = RunService(self.db, self.metadata, observe_root=lambda root: WorkspaceRoot(root, FileIdentity(10, 21)))
        with self.assertRaisesRegex(RunCreationError, "WORKSPACE_IDENTITY_CHANGED"):
            wrong_root.prepare("session", self.request, binding=self.binding, catalog=self.catalog,
                               graph_version="v1", state_schema_version=1, capabilities=frozenset({"read"}))
        self.assertEqual(self.count("runs"), 0)

    def test_read_only_catalog_is_not_inferred_from_enabled_status(self):
        definition = self.metadata.definition(self.tool)
        definition.update(tool_id="native.write", recovery_class="verifiable_write", verifier_profile_ref=self.evidence)
        tool = {"tool_id": "native.write", "version": 1, "definition_digest": digest(definition), "definition_ref": self.put(definition)}
        proof = self.metadata.prepare_registration(tool)
        with self.db.transaction() as tx:
            self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            self.metadata.set_availability(tx, tool, expected_revision=1, status="enabled", evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        manifest = {"catalog_id": "writes", "version": 1, "tools": [tool]}
        catalog = {"catalog_id": "writes", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": self.put(manifest)}
        with self.assertRaisesRegex(RunCreationError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            self.prepare(catalog=catalog)

    def test_event_failure_rolls_back_all_created_business_facts(self):
        proof = self.prepare()
        with self.db.transaction() as tx:
            tx.execute("""CREATE TRIGGER reject_message_event BEFORE INSERT ON run_events
                          WHEN NEW.type='message.finalized' BEGIN SELECT RAISE(ABORT, 'injected'); END""")
            tx.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            self.create(prepared=proof)
        for table in ("runs", "run_configurations", "run_inputs", "messages", "run_events", "command_receipts"):
            self.assertEqual(self.count(table), 0, table)

    def test_source_snapshot_is_same_session_complete_and_pinned(self):
        source = self.source()
        request = {**self.request, "source_message_ids": [source["id"]]}
        result = self.create(request)
        snapshot = self.service.input_snapshot(result["id"])["source_messages"][0]
        self.assertEqual((snapshot["id"], snapshot["version"], snapshot["content"]), (source["id"], 1, source["content"]))
        self.assertEqual(snapshot["content_hash"], hashlib.sha256(source["content"].encode()).hexdigest())
        with self.db.transaction() as tx:
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("DELETE FROM messages WHERE id=?", (source["id"],))

    def test_foreign_and_missing_source_are_rejected(self):
        self.source("foreign", "other_session")
        for identifier in ("missing", "foreign"):
            request = {**self.request, "source_message_ids": [identifier]}
            with self.assertRaisesRegex(RunCreationError, "SOURCE_MESSAGE_NOT_ELIGIBLE"):
                self.create(request)
        self.assertEqual(self.count("runs"), 0)

    def test_automatic_history_is_session_scoped_and_keeps_stable_message_order(self):
        first = self.source("first", content="First user message")
        second = self.source("second", content="Second user message")
        self.source("foreign", session_id="other_session")
        with self.db.transaction() as tx:
            selected = self.service.selected_sources(tx, "session", {"history_selection": "automatic.v1"})
        self.assertEqual([item["id"] for item in selected], [first["id"], second["id"]])

    def test_automatic_history_has_content_byte_limit(self):
        for index in range(100):
            self.source(f"history_{index:03d}", content="界" * 4_000)
        with self.db.transaction() as tx:
            sources = self.service.selected_sources(tx, "session", {"history_selection": "automatic.v1"})
        self.assertEqual([item["id"] for item in sources], [f"history_{index:03d}" for index in range(13, 100)])
        self.assertEqual(sum(len(item["content"].encode("utf-8")) for item in sources), 1_044_000)

    def test_active_history_skips_whole_oversized_turn_and_ignores_truncated_start(self):
        self.source('older')
        self.source('latest')
        rows = [
            ('latest', None, 'user', None, 20),
            ('large_result', 'large', 'assistant', None, 1_048_577),
            ('large_guidance', 'large', 'user', 'entry', 20),
            ('large_trigger', 'large', 'user', None, 20),
            ('older', None, 'user', None, 20),
            ('orphan_guidance', 'truncated', 'user', 'orphan', 20),
        ]
        candidates = [dict(zip(('id', 'run_id', 'role', 'source_input_entry_id', 'content_bytes'), row)) for row in rows]
        request = {'history_selection': 'automatic.v1'}
        with self.db.transaction() as tx, patch.object(SqliteHistoryReader, 'candidates', return_value=candidates):
            for policy, expected in ((ACTIVE_SELECTION, ['older', 'latest']), (SHADOW_SELECTION, ['latest']),
                                     (None, ['latest'])):
                selected = self.service.selected_sources(tx, 'session', request, context_selection=policy)
                self.assertEqual([item['id'] for item in selected], expected)

    def test_automatic_history_materializes_only_newest_100_eligible_messages(self):
        for index in range(110):
            self.source(f"history_{index:03d}")
        with self.db.transaction() as tx:
            sources = self.service.selected_sources(tx, "session", {"history_selection": "automatic.v1"})
        self.assertEqual([item["id"] for item in sources], [f"history_{index:03d}" for index in range(10, 110)])

    def test_complete_process_or_unconfirmed_result_is_not_selected_as_formal_history(self):
        with self.db.transaction() as tx:
            tx.execute("""INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at)
                          VALUES ('source_run','session','workspace','running','devflow:run:source_run',?)""", (NOW,))
            message = {"id": "process", "session_id": "session", "run_id": "source_run", "role": "assistant",
                       "status": "final", "version": 1, "content": "Old candidate", "content_offset": 13,
                       "created_at": NOW, "source_model_step_id": None, "source_attempt_id": None,
                       "source_input_entry_id": None, "based_input_seq": 0, "context_revision": 0,
                       "usage_class": "process", "superseded_reason": None}
            MessageRepository(self.db).create(tx, message)
            tx.execute("UPDATE runs SET status='failed',finished_at=? WHERE id='source_run'", (NOW,))
            MessageRepository(self.db).create(tx, {**message, "id": "unconfirmed", "usage_class": "run_result"})
            tx.commit()
        for identifier in ("process", "unconfirmed"):
            with self.subTest(identifier=identifier), self.assertRaisesRegex(RunCreationError, "SOURCE_MESSAGE_NOT_ELIGIBLE"):
                self.create({**self.request, "source_message_ids": [identifier]})
        with self.db.transaction() as tx:
            self.assertEqual(self.service.selected_sources(tx, "session", {"history_selection": "automatic.v1"}), [])
        self.assertEqual(self.count("runs"), 1)

    def test_archived_session_after_prepare_rejects(self):
        proof = self.prepare()
        with self.db.transaction() as tx:
            tx.execute("UPDATE sessions SET archived_at=? WHERE id='session'", (NOW,))
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "WORKSPACE_IDENTITY_CHANGED"):
            self.create(prepared=proof)
        self.assertEqual(self.count("runs"), 0)

    def test_deleted_catalog_registration_after_prepare_rejects_before_run_creation(self):
        proof = self.prepare()
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM catalog_artifacts WHERE id=?", (self.catalog["manifest_ref"]["artifact_id"],))
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "TOOL_CATALOG_MISMATCH"):
            self.create(prepared=proof)
        self.assertEqual(self.count("runs"), 0)

    def test_prepared_values_are_detached_from_mutable_caller_request_and_catalog(self):
        request, catalog = deepcopy(self.request), deepcopy(self.catalog)
        proof = self.prepare(request, catalog=catalog)
        request["text"] = "caller mutation"
        catalog["catalog_digest"] = "b" * 64
        result = self.create(prepared=proof)
        self.assertEqual(self.service.input_snapshot(result["id"])["trigger_message"]["content"], self.request["text"])
        self.assertEqual(self.service.configuration(result["id"])["catalog"], self.catalog)

    def test_input_and_configuration_cannot_be_modified_and_bare_history_stays_inert(self):
        result = self.create()
        for table in ("run_configurations", "run_inputs"):
            with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(f"DELETE FROM {table}")
        with self.db.transaction() as tx:
            tx.execute("""INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at)
                          VALUES ('legacy','other_session','workspace','queued','devflow:run:legacy',?)""", (NOW,))
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "RUN_CONFIGURATION_UNAVAILABLE"):
            self.service.get("legacy")
        self.assertEqual(self.service.get(result["id"]), result)

    def test_proof_request_mutation_and_foreign_issuer_are_rejected(self):
        proof = self.prepare()
        request = deepcopy(self.request)
        request["text"] = "changed after preparation"
        with self.assertRaisesRegex(RunCreationError, "RUN_PREFLIGHT_REQUIRED"):
            self.service.create("session", request, idempotency_key="changed", prepared=proof)
        other = RunService(self.db, self.metadata, observe_root=self.observe)
        with self.assertRaisesRegex(RunCreationError, "RUN_PREFLIGHT_REQUIRED"):
            other.create("session", self.request, idempotency_key="foreign", prepared=proof)
        self.assertEqual(self.count("runs"), 0)


if __name__ == "__main__":
    unittest.main()
