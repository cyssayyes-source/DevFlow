"""Application policy for Run credential slots and durable receipts."""

import unittest

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.credentials import validate_credential_scope, verify_credential_receipt
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash
from devflow.application.common.serialization import request_digest


class RunCredentialPolicyTests(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "provider_binding": {"credential_ref": "credential_123"},
            "model_binding": {"model_id": "model_123"},
            "tool_catalog": {"catalog_id": "catalog_123"},
            "max_output_tokens": 100,
            "timeout_seconds": 20,
            "streaming": False,
            "capacity": {"max_tokens": 200},
            "estimate_policy": {"version": 1},
        }
        self.request = {
            "profile_hash": snapshot_hash(encode_snapshot(self.profile)),
            "intent_id": "creation_123",
            "digest": "a" * 64,
            "run_id": "run_123",
        }
        self.configuration = {
            **self.profile,
            "creation_intent_id": "creation_123",
            "creation_intent_hash": "a" * 64,
        }

    def test_accepts_profile_scoped_secret_lookup(self):
        validate_credential_scope(
            self.profile, self.profile, self.request, self.configuration, "credential_123"
        )

    def test_rejects_credential_reference_outside_profile(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_SCOPE_MISMATCH"):
            validate_credential_scope(
                self.profile, self.profile, self.request, self.configuration, "other_credential"
            )

    def test_rejects_profile_change(self):
        expected_profile = dict(self.profile, max_output_tokens=101)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_SCOPE_MISMATCH"):
            validate_credential_scope(
                self.profile, expected_profile, self.request, self.configuration, "credential_123"
            )

    def test_rejects_intent_binding_change_as_corruption(self):
        configuration = dict(self.configuration, creation_intent_id="other_creation")
        with self.assertRaisesRegex(StorageError, "RUN_CREDENTIAL_BINDING_CORRUPT"):
            validate_credential_scope(self.profile, self.profile, self.request, configuration, "credential_123")

    def test_verifies_exact_secretless_install_receipt(self):
        request = encode_snapshot(self.request)
        response = encode_snapshot({"version": "devflow.run-credential.v1", "run_id": "run_123"})
        receipt = {
            "response_status": 201,
            "request_hash": request_digest(self.request),
            "response_body": response,
        }
        verify_credential_receipt(receipt, "run_123", request.encode(), response.encode())

    def test_rejects_missing_or_mismatched_receipt(self):
        request = encode_snapshot(self.request).encode()
        response = encode_snapshot({"version": "devflow.run-credential.v1", "run_id": "run_123"}).encode()
        for receipt in (None, {"response_status": 201, "request_hash": "0" * 64,
                               "response_body": response.decode()}):
            with self.subTest(receipt=receipt), self.assertRaisesRegex(StorageError, "RUN_CREDENTIAL_RECEIPT_CORRUPT"):
                verify_credential_receipt(receipt, "run_123", request, response)


if __name__ == "__main__":
    unittest.main()
