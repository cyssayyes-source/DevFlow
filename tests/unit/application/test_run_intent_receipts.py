"""Cross-record integrity rules for Run creation receipts."""

import unittest

from devflow.application.common.errors import StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.intent_receipts import verify_creation_receipt
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class RunIntentReceiptTests(unittest.TestCase):
    def setUp(self):
        self.document = {
            "request": {"text": "Original request"},
            "configuration": {"workspace_id": "workspace_123"},
            "sources": [{"id": "source_123"}],
        }
        config = {
            **self.document["configuration"],
            "creation_intent_id": "creation_123",
            "creation_intent_hash": "a" * 64,
        }
        config_snapshot = encode_snapshot(config)
        config_hash = snapshot_hash(config_snapshot)
        source = {
            "source_messages": self.document["sources"],
            "trigger_message": {"content": self.document["request"]["text"]},
            "config_hash": config_hash,
        }
        input_snapshot = encode_snapshot(source)
        self.inputs = {
            "input_snapshot": input_snapshot,
            "input_hash": snapshot_hash(input_snapshot),
            "source_message_ids": encode_snapshot(["source_123"]),
        }
        self.configuration = {"config_snapshot": config_snapshot, "config_hash": config_hash}
        response_body = encode_snapshot({"id": "run_123", "session_id": "session_123"})
        self.receipt = {
            "response_status": 201,
            "request_hash": request_digest(self.document["request"]),
            "response_body": response_body,
        }
        self.intent = {
            "id": "creation_123",
            "document_hash": "a" * 64,
            "receipt_hash": snapshot_hash(response_body),
            "run_id": "run_123",
            "session_id": "session_123",
        }

    def test_accepts_receipt_bound_to_original_configuration_and_sources(self):
        result = verify_creation_receipt(
            self.intent, self.document, self.receipt, self.configuration, self.inputs
        )
        self.assertEqual(result, {"id": "run_123", "session_id": "session_123"})

    def test_rejects_missing_receipt_facts(self):
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_RECEIPT_CORRUPT"):
            verify_creation_receipt(self.intent, self.document, None, self.configuration, self.inputs)

    def test_rejects_source_message_id_mismatch(self):
        inputs = dict(self.inputs, source_message_ids=encode_snapshot(["other_source"]))
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_RECEIPT_CORRUPT"):
            verify_creation_receipt(self.intent, self.document, self.receipt, self.configuration, inputs)


if __name__ == "__main__":
    unittest.main()
