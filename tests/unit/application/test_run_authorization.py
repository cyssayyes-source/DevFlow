"""Run authorization application policy over repository facts."""

import unittest

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.authorization import require_run_authorization
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class FakeAuthorizationReader:
    def __init__(self, row):
        self.row = row

    def authorization(self, run_id):
        return self.row

    def intent_for_run(self, run_id):
        return None

    def receipt_facts(self, intent):
        return None, None, None

    def is_revoked(self, run_id):
        return False


def stored_run(configuration):
    encoded = encode_snapshot(configuration)
    return {
        "config_snapshot": encoded,
        "config_hash": snapshot_hash(encoded),
        "session_id": "session_123",
        "execution_epoch": 0,
        "worker_id": "worker_123",
    }


class RunAuthorizationApplicationTests(unittest.TestCase):
    def test_allows_unmarked_internal_run_when_native_authorization_is_optional(self):
        require_run_authorization(
            FakeAuthorizationReader(stored_run({})),
            "run_123",
            owner=None,
        )

    def test_rejects_unmarked_run_when_native_authorization_is_required(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NATIVE_CONFIRMATION_REQUIRED"):
            require_run_authorization(
                FakeAuthorizationReader(stored_run({})),
                "run_123",
                owner=None,
                require_native=True,
            )

    def test_rejects_unavailable_run_configuration(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CONFIGURATION_UNAVAILABLE"):
            require_run_authorization(FakeAuthorizationReader(None), "run_123", owner=None)

    def test_rejects_corrupted_configuration_snapshot(self):
        row = stored_run({})
        row["config_hash"] = "0" * 64
        with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_CONFIGURATION_CORRUPT"):
            require_run_authorization(FakeAuthorizationReader(row), "run_123", owner=None)


if __name__ == "__main__":
    unittest.main()
