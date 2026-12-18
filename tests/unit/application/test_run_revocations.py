"""Run authorization revocation receipt integrity policy."""

import unittest

from devflow.application.common.errors import StorageError
from devflow.application.runs.revocations import verify_revocation_receipt
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class RunRevocationReceiptTests(unittest.TestCase):
    def setUp(self):
        self.intent = {"id": "creation_123", "run_id": "run_123"}

    def _prior(self, response, cancellation_key=None):
        encoded = encode_snapshot(response)
        return {
            "response": encoded,
            "response_hash": snapshot_hash(encoded),
            "run_id": "run_123",
            "cancellation_key": cancellation_key,
        }

    def test_accepts_terminal_revocation_response(self):
        response = {
            "intent_id": "creation_123", "run_id": "run_123", "authorization": "revoked",
            "run_version": 3, "status": "succeeded", "result_message_id": "message_123",
        }
        self.assertEqual(verify_revocation_receipt(self._prior(response), self.intent, None), response)

    def test_accepts_revocation_bound_to_cancellation_receipt(self):
        body = {
            "command_id": "cancel_123", "status": "cancelling",
            "identity": {"run_id": "run_123"}, "run_id": "run_123", "run_version": 3,
        }
        response = body | {"intent_id": "creation_123", "run_id": "run_123", "authorization": "revoked",
                           "run_version": 3}
        cancellation = {"response_status": 202, "response_body": encode_snapshot(body)}
        result = verify_revocation_receipt(self._prior(response, "cancel_123"), self.intent, cancellation)
        self.assertEqual(result, response)

    def test_rejects_tampered_revocation_hash(self):
        response = {
            "intent_id": "creation_123", "run_id": "run_123", "authorization": "revoked",
            "run_version": 3, "status": "succeeded", "result_message_id": "message_123",
        }
        prior = self._prior(response)
        prior["response_hash"] = "0" * 64
        with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_RECEIPT_CORRUPT"):
            verify_revocation_receipt(prior, self.intent, None)

    def test_rejects_mismatched_cancellation(self):
        response = {
            "command_id": "cancel_123", "status": "cancelling", "identity": {"run_id": "run_123"},
            "intent_id": "creation_123", "run_id": "run_123", "authorization": "revoked", "run_version": 3,
        }
        cancellation = {
            "response_status": 202,
            "response_body": encode_snapshot({"command_id": "other", "status": "cancelling",
                                               "identity": {"run_id": "run_123"}, "run_id": "run_123",
                                               "run_version": 3}),
        }
        with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_RECEIPT_CORRUPT"):
            verify_revocation_receipt(self._prior(response, "cancel_123"), self.intent, cancellation)


if __name__ == "__main__":
    unittest.main()
