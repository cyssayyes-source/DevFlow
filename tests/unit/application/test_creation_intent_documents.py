"""Integrity checks for durable creation intent documents."""

import unittest

from devflow.application.common.errors import StorageError
from devflow.application.runs.intent_documents import creation_document
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class CreationIntentDocumentTests(unittest.TestCase):
    def setUp(self):
        self.document = {
            "version": "devflow.run-creation-intent.v1",
            "id": "creation_123",
            "session_id": "session_123",
            "idempotency_key": "key-123",
            "worker_id": "worker_123",
            "instance_id": "instance_123",
            "backend_identity": {"pid": 1},
            "storage_binding": {"path": "database.sqlite3"},
            "confirmation_scope": "scope_123",
            "request": {"text": "hello"},
            "configuration": {"workspace_id": "workspace_123"},
            "sources": [],
            "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2026-01-01T00:05:00Z",
        }
        encoded = encode_snapshot(self.document)
        self.row = {
            **self.document,
            "document": encoded,
            "document_hash": snapshot_hash(encoded),
        }

    def test_accepts_canonical_document_bound_to_index_columns(self):
        self.assertEqual(creation_document(self.row), self.document)

    def test_rejects_tampered_document_hash(self):
        row = dict(self.row, document_hash="0" * 64)
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_INTENT_CORRUPT"):
            creation_document(row)

    def test_rejects_mismatched_index_column(self):
        row = dict(self.row, confirmation_scope="scope_other")
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_INTENT_CORRUPT"):
            creation_document(row)

    def test_rejects_noncanonical_persisted_bytes(self):
        encoded = self.row["document"] + " "
        row = dict(self.row, document=encoded, document_hash=snapshot_hash(encoded))
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_INTENT_CORRUPT"):
            creation_document(row)


if __name__ == "__main__":
    unittest.main()
