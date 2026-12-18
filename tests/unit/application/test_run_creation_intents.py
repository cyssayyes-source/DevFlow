"""Creation intent value contracts and expiry policy."""

from datetime import datetime, timezone
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.creation_intents import (
    CreationResolution,
    RunCreationIntent,
    require_intent_unused,
    validate_intent_lifetime,
    validate_intent_reference,
)


class RunCreationIntentPolicyTests(unittest.TestCase):
    def test_value_objects_preserve_the_immutable_reference(self):
        intent = RunCreationIntent("creation_123", "a" * 64, b'{"version":1}')
        self.assertEqual(intent.document(), {"version": 1})
        self.assertEqual(CreationResolution("prepared", None).status, "prepared")

    def test_accepts_well_formed_intent_reference(self):
        validate_intent_reference("creation_123", "a" * 64, "scope_123")

    def test_rejects_invalid_intent_digest(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_DIGEST_REQUIRED"):
            validate_intent_reference("creation_123", "g" * 64, "scope_123")

    def test_rejects_invalid_identifiers_before_digest(self):
        with self.assertRaises(ValueError):
            validate_intent_reference("bad id", "invalid", "scope_123")

    def test_intent_lifetime_is_bounded_and_rejects_bool(self):
        for seconds in (1, 300):
            validate_intent_lifetime(seconds)
        for seconds in (0, 301, True):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                validate_intent_lifetime(seconds)

    def test_prepared_intent_is_valid_at_creation_and_invalid_at_expiry(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        created = "2026-01-01T00:00:00+00:00"
        expires = "2026-01-01T00:05:00+00:00"
        require_intent_unused("prepared", created, expires, now)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_EXPIRED"):
            require_intent_unused("prepared", created, expires, datetime.fromisoformat(expires))

    def test_status_is_checked_before_expiry(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_REVOKED"):
            require_intent_unused("consumed", "invalid", "invalid", datetime.now(timezone.utc))


if __name__ == "__main__":
    unittest.main()
