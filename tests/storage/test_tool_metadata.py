"""SQLite management facts consume C's actual immutable tool validation."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from contracts.validation import ContractError
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.application.common.errors import StorageError
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest


NOW = "2026-12-05T02:00:00Z"


class ToolMetadataTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.blobs = self.root / "catalog"
        self.blobs.mkdir()
        self.database = SqliteDatabase(self.root / "business.sqlite3")
        self.database.initialize()
        self.allow_reads = True
        self.metadata = SqliteToolMetadata(self.database, owner_id="catalog_owner", reader=self.read)
        self.evidence = self.put({"validation": "trusted configuration"})
        self.definition = self.make_definition()
        self.tool = self.tool_ref(self.definition)

    def read(self, reference, maximum):
        self.assertTrue(self.allow_reads, "File I/O inside business transaction")
        return (self.blobs / (reference["artifact_id"] + ".blob")).read_bytes()

    def put(self, value, *, commit=True):
        data = canonical_bytes(value)
        reference = {"artifact_id": "catalog_" + uuid4().hex, "sha256": hashlib.sha256(data).hexdigest(),
                     "size_bytes": len(data), "classification": "restricted_raw"}
        (self.blobs / (reference["artifact_id"] + ".blob")).write_bytes(data)
        proof = self.metadata.prepare_artifact(reference)
        with self.database.transaction() as tx:
            self.metadata.register_artifact(tx, proof, created_at=NOW)
            if commit:
                tx.commit()
        return reference

    def make_definition(self, version=1):
        schema = {"$id": "urn:devflow:test:echo", "type": "object", "additionalProperties": False,
                  "required": ["text"], "properties": {"text": {"type": "string", "maxLength": 32}}}
        schema_artifact = self.put(schema)
        schema_ref = {"schema_id": schema["$id"], "sha256": schema_artifact["sha256"], "document_ref": schema_artifact}
        return {"tool_id": "native.test", "version": version,
                "origin": {"kind": "native", "handler_key": "test", "implementation_digest": "a" * 64},
                "description_ref": self.evidence, "input_schema": schema_ref, "output_schema": schema_ref,
                "required_capabilities": ["test_read"], "effect_profile_ref": self.evidence,
                "permission_profile_ref": self.evidence, "recovery_class": "read_only", "verifier_profile_ref": None,
                "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                "limits": {"timeout_ms": 1000, "max_argument_bytes": 1024,
                           "max_result_bytes": 1024, "max_artifact_bytes": 4096, "max_items": 10}}

    def tool_ref(self, definition):
        return {"tool_id": definition["tool_id"], "version": definition["version"],
                "definition_digest": digest(definition), "definition_ref": self.put(definition)}

    def register(self, tool=None):
        proof = self.metadata.prepare_registration(tool or self.tool)
        with self.database.transaction() as tx:
            result = self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            tx.commit()
        return result

    def count(self, table):
        with self.database.snapshot() as connection:
            return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_disabled_registration_survives_restart_and_feeds_c_registry(self):
        self.register()
        restarted = SqliteToolMetadata(SqliteDatabase(self.database.path), owner_id="catalog_owner", reader=self.read)
        registry = ToolRegistry(restarted.read_artifact, restarted.availability)
        registry.register(self.tool)
        self.assertEqual(registry.definition(self.tool), self.definition)
        self.assertEqual(registry.availability(self.tool), {
            "tool": self.tool, "status": "disabled", "revision": 1, "evidence_ref": self.evidence,
        })
        self.assertEqual(self.count("tool_availability_audit"), 1)
        self.assertEqual(self.count("runs"), 0)

    def test_registration_requires_c_validation_and_committed_references(self):
        invalid = deepcopy(self.definition)
        unsupported = {"$id": "urn:bad:external", "$ref": "https://example.invalid/schema"}
        reference = self.put(unsupported)
        invalid["input_schema"] = {"schema_id": unsupported["$id"], "sha256": reference["sha256"], "document_ref": reference}
        with self.assertRaises(ContractError):
            self.metadata.prepare_registration(self.tool_ref(invalid))
        self.assertEqual(self.count("tool_definitions"), 0)
        invalid = deepcopy(self.definition)
        invalid["description_ref"] = self.put({"missing": "registration"}, commit=False)
        with self.assertRaises(StorageError):
            self.metadata.prepare_registration(self.tool_ref(invalid))
        self.assertEqual(self.count("tool_definitions"), 0)

    def test_transaction_does_not_read_files_and_uncommitted_tool_is_invisible(self):
        proof = self.metadata.prepare_registration(self.tool)
        self.allow_reads = False
        with self.database.transaction() as tx:
            self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            with self.assertRaises(StorageError):
                self.metadata.availability(self.tool)
            tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["status"], "disabled")

    def test_register_rollback_has_no_partial_definition_or_audit(self):
        proof = self.metadata.prepare_registration(self.tool)
        with self.database.transaction() as tx:
            self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
        for table in ("tool_definitions", "tool_availability", "tool_definition_artifacts", "tool_availability_audit"):
            self.assertEqual(self.count(table), 0)

    def test_same_digest_returns_original_reference_without_reenabling(self):
        self.register()
        alias = self.tool_ref(self.definition)
        self.assertNotEqual(alias["definition_ref"]["artifact_id"], self.tool["definition_ref"]["artifact_id"])
        self.assertEqual(self.register(alias), self.tool)
        self.assertEqual(self.count("tool_definitions"), 1)
        self.assertEqual(self.count("tool_availability_audit"), 1)
        with self.assertRaises(StorageError):
            self.metadata.availability(alias)

    def test_conflicting_version_and_invalid_evidence_poison_uow(self):
        self.register()
        changed = deepcopy(self.definition)
        changed["cancellation"] = "unsupported"
        proof = self.metadata.prepare_registration(self.tool_ref(changed))
        with self.database.transaction() as tx:
            tx.store_receipt("unrelated", "key", {}, 201, {}, NOW)
            with self.assertRaises(StorageError):
                self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.count("command_receipts"), 0)
        altered = {**self.evidence, "size_bytes": self.evidence["size_bytes"] + 1}
        with self.database.transaction() as tx:
            with self.assertRaises(StorageError):
                self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                               evidence_ref=altered, occurred_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["revision"], 1)

    def test_cross_owner_artifacts_and_proofs_are_rejected(self):
        other = SqliteToolMetadata(self.database, owner_id="other_catalog", reader=self.read)
        with self.assertRaises(StorageError):
            other.prepare_registration(self.tool)
        proof = self.metadata.prepare_registration(self.tool)
        with self.database.transaction() as tx:
            with self.assertRaises(StorageError):
                other.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()

    def test_stage_methods_reject_foreign_database_and_poison_transaction(self):
        other = SqliteDatabase(self.root / "other.sqlite3")
        other.initialize()
        artifact = self.metadata.prepare_artifact(self.evidence)
        definition = self.metadata.prepare_registration(self.tool)
        operations = (
            lambda tx: self.metadata.register_artifact(tx, artifact, created_at=NOW),
            lambda tx: self.metadata.register(tx, definition, evidence_ref=self.evidence, created_at=NOW),
            lambda tx: self.metadata.set_availability(
                tx, self.tool, expected_revision=1, status="enabled", evidence_ref=self.evidence, occurred_at=NOW,
            ),
        )
        for operation in operations:
            with self.subTest(operation=operation), other.transaction() as tx:
                tx.store_receipt("test", "foreign", {}, 201, {}, NOW)
                with self.assertRaisesRegex(StorageError, "different database"):
                    operation(tx)
                with self.assertRaises(StorageError):
                    tx.commit()
        with other.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM catalog_artifacts").fetchone()[0], 0)

    def test_mutating_caller_evidence_cannot_change_verified_audit_reference(self):
        proof = self.metadata.prepare_registration(self.tool)
        expected = deepcopy(self.evidence)
        original = self.metadata._require_committed_artifact

        def verify_then_mutate_caller(reference):
            original(reference)
            self.evidence["sha256"] = "f" * 64

        with patch.object(self.metadata, "_require_committed_artifact", verify_then_mutate_caller):
            with self.database.transaction() as tx:
                self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
                tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["evidence_ref"], expected)
        self.evidence = deepcopy(expected)
        with patch.object(self.metadata, "_require_committed_artifact", verify_then_mutate_caller):
            with self.database.transaction() as tx:
                self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                               evidence_ref=self.evidence, occurred_at=NOW)
                tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["evidence_ref"], expected)

    def test_catalog_reader_checks_bound_and_actual_bytes(self):
        for reference in (
            {**self.evidence, "sha256": "b" * 64},
            {**self.evidence, "classification": "redacted_projection"},
            {**self.evidence, "size_bytes": self.evidence["size_bytes"] + 1},
        ):
            with self.subTest(reference=reference), self.assertRaises(StorageError):
                self.metadata.read_artifact(reference, 1048576)
        for maximum in (-1, True, "1"):
            with self.subTest(maximum=maximum), self.assertRaises(ValueError):
                self.metadata.read_artifact(self.evidence, maximum)
        with self.assertRaises(ContractError):
            self.metadata.read_artifact(self.evidence, 0)
        (self.blobs / (self.evidence["artifact_id"] + ".blob")).write_bytes(b"changed")
        with self.assertRaises(ContractError):
            self.metadata.read_artifact(self.evidence, 1048576)

    def test_replaced_catalog_metadata_inside_transaction_cannot_be_bound(self):
        proof = self.metadata.prepare_registration(self.tool)
        with self.database.transaction() as tx:
            tx.execute("DELETE FROM catalog_artifacts WHERE id=?", (self.evidence["artifact_id"],))
            tx.execute("INSERT INTO catalog_artifacts VALUES (?, ?, ?, ?, ?, ?)",
                       (self.evidence["artifact_id"], "catalog_owner", "d" * 64,
                        self.evidence["size_bytes"], "restricted_raw", NOW))
            with self.assertRaisesRegex(StorageError, "changed within"):
                self.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.count("tool_definitions"), 0)
        self.assertEqual(self.metadata.read_artifact(self.evidence, 1048576),
                         canonical_bytes({"validation": "trusted configuration"}))

    def test_uncommitted_evidence_cannot_authorize_availability_change(self):
        self.register()
        evidence = self.put({"pending": "validation"}, commit=False)
        proof = self.metadata.prepare_artifact(evidence)
        with self.database.transaction() as tx:
            self.metadata.register_artifact(tx, proof, created_at=NOW)
            with self.assertRaises(StorageError):
                self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                               evidence_ref=evidence, occurred_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["revision"], 1)

    def test_audit_failure_rolls_back_availability_update(self):
        self.register()
        with self.database.transaction() as tx:
            tx.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON tool_availability_audit
                          BEGIN SELECT RAISE(ABORT, 'injected audit failure'); END""")
            tx.commit()
        with self.database.transaction() as tx:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "injected audit failure"):
                self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                               evidence_ref=self.evidence, occurred_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.metadata.availability(self.tool)["status"], "disabled")
        self.assertEqual(self.metadata.availability(self.tool)["revision"], 1)
        self.assertEqual(self.count("tool_availability_audit"), 1)

    def test_availability_cas_writes_audit_atomically_and_revocation_is_terminal(self):
        self.register()
        with self.database.transaction() as tx:
            state = self.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                                                   evidence_ref=self.evidence, occurred_at=NOW)
            self.assertEqual(state["revision"], 2)
        self.assertEqual(self.metadata.availability(self.tool)["status"], "disabled")
        self.assertEqual(self.count("tool_availability_audit"), 1)
        with self.database.transaction() as tx:
            self.metadata.set_availability(tx, self.tool, expected_revision=1, status="revoked",
                                           evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        for status in ("enabled", "disabled", "unavailable", "revoked"):
            with self.subTest(status=status), self.database.transaction() as tx:
                with self.assertRaises(StorageError):
                    self.metadata.set_availability(tx, self.tool, expected_revision=2, status=status,
                                                   evidence_ref=self.evidence, occurred_at=NOW)
        self.assertEqual(self.count("tool_availability_audit"), 2)
        self.assertEqual(self.register(), self.tool)
        self.assertEqual(self.metadata.availability(self.tool)["status"], "revoked")

    def test_concurrent_cas_has_one_winner_and_one_audit(self):
        self.register()
        barrier = threading.Barrier(2)

        def update(status):
            barrier.wait(timeout=5)
            try:
                with self.database.transaction() as tx:
                    self.metadata.set_availability(tx, self.tool, expected_revision=1, status=status,
                                                   evidence_ref=self.evidence, occurred_at=NOW)
                    tx.commit()
                return "updated"
            except StorageError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ("enabled", "unavailable")))
        self.assertCountEqual(results, ["updated", "conflict"])
        self.assertEqual(self.metadata.availability(self.tool)["revision"], 2)
        self.assertEqual(self.count("tool_availability_audit"), 2)

    def test_new_version_does_not_change_old_definition_or_availability(self):
        self.register()
        newer = self.tool_ref(self.make_definition(version=2))
        self.register(newer)
        with self.database.transaction() as tx:
            self.metadata.set_availability(tx, newer, expected_revision=1, status="enabled",
                                           evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        self.assertEqual(self.metadata.definition(self.tool), self.definition)
        self.assertEqual(self.metadata.availability(self.tool)["status"], "disabled")
        self.assertEqual(self.metadata.availability(newer)["status"], "enabled")

    def test_sql_constraints_retain_definitions_references_and_audit(self):
        self.register()
        for sql in (
            "UPDATE tool_definitions SET definition='{}'",
            "DELETE FROM tool_definitions",
            "DELETE FROM catalog_artifacts",
            "DELETE FROM tool_definition_artifacts",
            "DELETE FROM tool_availability_audit",
            "UPDATE tool_availability SET revision=revision",
        ):
            with self.subTest(sql=sql), self.database.transaction() as tx:
                with self.assertRaises(sqlite3.IntegrityError):
                    tx.execute(sql)


if __name__ == "__main__":
    unittest.main()
