from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from devflow.application.common.errors import IdempotencyConflict
from devflow.application.context.registration import stage_binding
from devflow.application.runs.ports import GraphIdentity
from devflow.context.ports import SourceGuard


class ContextBindingTests(TestCase):
    def test_binding_is_idempotent_but_rejects_a_different_source_or_basis(self):
        identity = GraphIdentity("run", "thread", 1, "graph", 1)
        digest = "a" * 64
        guard = SourceGuard("assembly", digest, sha256(b"[]").hexdigest(), digest, ())
        snapshot = dict(plan=None, based_input_seq=0, context_revision=1, evidence_digest=digest, step_id=None)
        current, insert = Mock(return_value=None), Mock()

        stage_binding(identity, guard, snapshot, "source", current=current, insert=insert)
        current.assert_called_once_with("assembly")
        insert.assert_called_once()
        current.return_value = insert.call_args.args
        insert.reset_mock()

        stage_binding(identity, guard, snapshot, "source", current=current, insert=insert)
        with self.assertRaises(IdempotencyConflict):
            stage_binding(identity, guard, snapshot, "other", current=current, insert=insert)
        with self.assertRaises(IdempotencyConflict):
            stage_binding(identity, guard, snapshot | {"context_revision": 2}, "source", current=current, insert=insert)
        insert.assert_not_called()
