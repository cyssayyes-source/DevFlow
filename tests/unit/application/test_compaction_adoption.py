from unittest import TestCase
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.adoption import require_unsent_successor


class AdoptionPolicyTests(TestCase):
    def test_only_prepared_successor_without_attempts_can_be_adopted(self):
        ready = dict(status="prepared", current_attempt_id=None, accepted_attempt_id=None, response_ref=None)
        has_attempt = Mock(return_value=False)
        require_unsent_successor(ready, has_attempt)
        has_attempt.assert_called_once_with()

        has_attempt.return_value = True
        with self.assertRaisesRegex(AdmissionDenied, "^COMPACTION_SUCCESSOR_ALREADY_SENT$"):
            require_unsent_successor(ready, has_attempt)

        has_attempt.reset_mock()
        for field, value in dict(
            status="requesting", current_attempt_id="a", accepted_attempt_id="a", response_ref="r"
        ).items():
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(AdmissionDenied, "^COMPACTION_SUCCESSOR_ALREADY_SENT$"),
            ):
                require_unsent_successor(ready | {field: value}, has_attempt)
        has_attempt.assert_not_called()
