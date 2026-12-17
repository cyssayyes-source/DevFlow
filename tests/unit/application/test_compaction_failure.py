from unittest import TestCase

from devflow.application.context.compaction_failure import is_invalid_summary_response


class FailureEligibilityTests(TestCase):
    def test_requires_incomplete_invalid_response_without_continuation(self):
        result = dict(
            error_code="MODEL_RESPONSE_INVALID", response_complete=False, continuation_ref=None, finish_reason="error"
        )
        self.assertTrue(is_invalid_summary_response(result, "MODEL_RESPONSE_INVALID"))
        self.assertFalse(is_invalid_summary_response(result, "MODEL_TIMEOUT"))
        for field, value in dict(
            error_code="MODEL_TIMEOUT", response_complete=0, continuation_ref="ref", finish_reason="stop"
        ).items():
            with self.subTest(field=field):
                self.assertFalse(is_invalid_summary_response(result | {field: value}, "MODEL_RESPONSE_INVALID"))
