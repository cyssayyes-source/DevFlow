"""Synthetic state13 data bindings; no retired-attempt or live-route authority."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import unittest

from devflow.agent import compaction_fallback_documents as old
from devflow.agent.compaction_fault_documents import (
    MAX_DOCUMENT_BYTES, CompactionFaultDocumentError,
    decode_compaction_fault_document as decode, encode_compaction_fault_document as encode,
)
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.compaction_fallback import CompactionFallback
from devflow.runtime.ports.compaction_fault import FAULT_GRAPH_VERSION, FAULT_PROTOCOL, FAULT_STATE_VERSION
from devflow.runtime.ports.logical_model import ModelLoopLimit
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from tests.agent.test_compaction_fallback_documents import fallback_fixture
from tests.agent.test_compaction_link_documents import canonical


def fault_fixture(*, accepted=False):
    original = fallback_fixture()
    result = original.fallback.result
    identity = replace(result.request.identity, graph_version=FAULT_GRAPH_VERSION,
                       state_schema_version=FAULT_STATE_VERSION)
    node = "compaction_ready" if accepted else "compaction_result"
    position = replace(result.position, identity=identity, next_nodes=(node,),
                       tasks=(replace(result.position.tasks[0], node=node),))
    outcome = result.outcome if accepted else ModelOutcome(
        result.preparation.step.model_step_id, "fault", "failed-attempt", error_code="MODEL_RESPONSE_INVALID")
    result = replace(result, position=position, origin=replace(result.origin, identity=identity),
        request=replace(result.request, identity=identity), preparation=replace(result.preparation, identity=identity),
        outcome=outcome)
    return replace(original, fallback=replace(original.fallback, result=result),
                   preparation=replace(original.preparation, identity=identity))


class CompactionFaultDocumentsTests(unittest.TestCase):
    def setUp(self):
        self.prepared = fault_fixture()
        self.raw = json.loads(encode(self.prepared))

    def reject(self, content):
        with self.assertRaises(CompactionFaultDocumentError) as caught:
            decode(content)
        self.assertEqual(caught.exception.code, "COMPACTION_FAULT_DOCUMENT_INVALID")
        self.assertEqual(str(caught.exception), "Compaction fault document rejected")
        self.assertIsNone(caught.exception.__cause__)

    def mutate(self, path, value):
        document = deepcopy(self.raw)
        target = document
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        self.reject(canonical(document))

    def test_accepted_and_fault_roundtrip_preserve_distinct_original_gates(self):
        for accepted in (False, True):
            prepared = fault_fixture(accepted=accepted)
            for value in (prepared.fallback, prepared):
                with self.subTest(accepted=accepted, kind=type(value).__name__):
                    content = encode(value)
                    self.assertEqual(decode(content, expected_type=type(value)), value)
                    self.assertEqual(encode(decode(content)), content)
                    self.assertEqual(json.loads(content)["protocol"], FAULT_PROTOCOL)
        fault = decode(encode(self.prepared)).fallback.result
        self.assertEqual(fault.position.next_nodes, ("compaction_result",))
        self.assertIsNone(fault.outcome.response_ref)
        self.assertIsNone(fault.outcome.retry_ref)
        self.assertIsInstance(fault.position.tasks, tuple)

    def test_old_and_new_codecs_reject_each_others_versions_and_envelopes(self):
        legacy = fallback_fixture()
        self.assertEqual(old.decode_compaction_fallback_document(old.encode_compaction_fallback_document(legacy)), legacy)
        self.reject(old.encode_compaction_fallback_document(legacy))
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                value = fault_fixture(accepted=accepted)
                with self.assertRaises(old.CompactionFallbackDocumentError):
                    old.encode_compaction_fallback_document(value)
                with self.assertRaises(old.CompactionFallbackDocumentError):
                    old.decode_compaction_fallback_document(encode(value))
        with self.assertRaises(CompactionFaultDocumentError):
            encode(legacy)
        for graph, version in (("devflow-run-graph-compaction-request-v1", 9),
                               ("devflow-run-graph-compaction-successor-v1", 10),
                               ("devflow-run-graph-compaction-adopted-v1", 11),
                               ("devflow-run-graph-compaction-fallback-v1", 12)):
            document = deepcopy(self.raw)
            result = document["value"]["fallback"]["result"]
            for slot in ("position", "origin", "request", "preparation"):
                result[slot]["identity"].update(graph_version=graph, state_schema_version=version)
            document["value"]["preparation"]["identity"].update(graph_version=graph, state_schema_version=version)
            self.reject(canonical(document))

    def test_unavailable_retry_stale_and_unclassified_faults_never_become_eligible_data(self):
        prefix = ("value", "fallback", "result", "outcome")
        for kind, code in (("unavailable", "MODEL_RETIREMENT_UNVERIFIED"),
                           ("unavailable", "MODEL_ATTEMPT_UNSETTLED"),
                           ("stale", "MODEL_CONTEXT_SUPERSEDED"),
                           ("fault", "MODEL_REQUEST_FAILED"), ("fault", "MODEL_TIMEOUT"),
                           ("fault", "MODEL_STEP_FAILED"), ("fault", "MODEL_RESPONSE_INVALID_EXTRA")):
            self.mutate(prefix, asdict(ModelOutcome("summary-step", kind, "failed-attempt", error_code=code)))
        self.mutate(prefix, asdict(ModelOutcome("summary-step", "retry_wait", "failed-attempt",
                                              retry_ref="retry", error_code="MODEL_RATE_LIMITED")))
        self.mutate((*prefix, "attempt_id"), None)
        self.mutate((*prefix, "model_step_id"), "other-step")
        self.mutate((*prefix, "response_ref"), "invented-response")
        self.mutate((*prefix, "retry_ref"), "pending-retry")
        self.mutate(("value", "fallback", "result", "outcome"), None)

    def test_original_ready_retry_survives_final_fault_without_reusing_its_attempt(self):
        result = self.prepared.fallback.result
        retry = ModelRetryResolution(result.request.identity, result.preparation.step,
            ModelOutcome("summary-step", "retry_wait", "prior-attempt", retry_ref="original-retry",
                         error_code="MODEL_RATE_LIMITED"), "ready", "original-retry-decision")
        value = replace(self.prepared.fallback, result=replace(result, retry_resolution=retry))
        self.assertEqual(decode(encode(value)), value)
        for changed in (replace(retry, disposition="wait"), replace(retry, disposition="superseded"),
                        replace(retry, identity=replace(retry.identity, execution_epoch=2)),
                        replace(retry, original_outcome=replace(retry.original_outcome, attempt_id="failed-attempt")),
                        replace(retry, step=replace(retry.step, input_sha256="e" * 64))):
            with self.subTest(retry=changed), self.assertRaises(CompactionFaultDocumentError):
                encode(replace(value, result=replace(result, retry_resolution=changed)))

    def test_gate_task_origin_and_complete_identity_cannot_be_mixed(self):
        prefix = ("value", "fallback", "result")
        for slot in ("position", "origin", "request", "preparation"):
            for field, value in (("run_id", "foreign"), ("graph_thread_id", "foreign"),
                                 ("execution_epoch", 2), ("state_schema_version", 12), ("graph_version", "other")):
                self.mutate((*prefix, slot, "identity", field), value)
        for slot in ("position", "origin"):
            for field, value in (("kind", "completion_candidate"), ("tasks", []), ("waits", [{}]),
                                 ("next_nodes", ["compaction_ready"])):
                self.mutate((*prefix, slot, field), value)
            self.mutate((*prefix, slot, "tasks", 0, "checkpoint_namespace"), "foreign-child")
            self.mutate((*prefix, slot, "tasks", 0, "checkpoint_id"), "foreign-checkpoint")
        result = self.prepared.fallback.result
        for changed in (replace(result, origin=replace(result.origin, checkpoint_id=result.position.checkpoint_id,
                            tasks=(replace(result.origin.tasks[0], checkpoint_id=result.position.checkpoint_id),))),
                        replace(result, outcome=ModelOutcome("summary-step", "accepted", "failed-attempt", "response"))):
            with self.assertRaises(CompactionFaultDocumentError):
                encode(replace(self.prepared.fallback, result=changed))

    def test_request_input_and_receipt_are_exact_but_not_authenticated(self):
        prefix = ("value", "fallback")
        for field, value in (("artifact_id", "summary-input"), ("sha256", "A" * 64),
                             ("classification", "redacted_projection"), ("size_bytes", 0)):
            self.mutate((*prefix, "original_input_ref", field), value)
        for value in (None, "", "retirement_123", "compaction_fallback_" + "A" * 64,
                      "compaction_fallback_" + "e" * 63, "compaction_fallback_" + "e" * 65):
            self.mutate((*prefix, "decision_ref"), value)
        for path, value in ((("request", "summary_request", "purpose_ref"), "different-selection"),
                            (("request", "original_request", "role"), "compactor"),
                            (("preparation", "step", "input_ref"), "ordinary-input"),
                            (("request", "context_ref", "size_bytes"), 0)):
            self.mutate((*prefix, "result", *path), value)
        original = self.prepared.fallback
        changed = replace(original, decision_ref="compaction_fallback_" + "e" * 64)
        self.assertEqual(decode(encode(changed)), changed)
        self.assertNotEqual(changed, original)

    def test_prepared_ordinary_task_keeps_original_input_limits_and_summary_count(self):
        prefix = ("value", "preparation")
        for path, value in ((("identity", "execution_epoch"), 2), (("request", "request_id"), "new-request"),
                            (("request", "purpose_ref"), "different-purpose"),
                            (("step", "input_ref"), "summary-input"), (("step", "input_sha256"), "e" * 64),
                            (("step", "model_step_id"), "summary-step"), (("limits_ref",), "e" * 64),
                            (("max_loops",), 6), (("ordinal",), 2)):
            self.mutate((*prefix, *path), value)
        fallback = self.prepared.fallback
        last = replace(fallback, result=replace(fallback.result,
            preparation=replace(fallback.result.preparation, ordinal=5)))
        self.assertEqual(decode(encode(last)), last)
        with self.assertRaises(CompactionFaultDocumentError):
            encode(replace(self.prepared, fallback=last, preparation=replace(self.prepared.preparation, ordinal=5)))
        for path, prepared in ((("value", "preparation"), self.prepared.preparation),
                               (("value", "fallback", "result", "preparation"), fallback.result.preparation)):
            limit = ModelLoopLimit(prepared.identity, prepared.request, "limit", prepared.limits_ref, 5, 5)
            self.mutate(path, asdict(limit))

    def test_all_objects_reject_missing_or_additional_fields(self):
        def objects(value, path=()):
            if type(value) is dict:
                yield path, value
                for key, child in value.items():
                    yield from objects(child, (*path, key))
            elif type(value) is list:
                for index, child in enumerate(value):
                    yield from objects(child, (*path, index))
        for path, value in objects(self.raw):
            for key in (*value, "unexpected"):
                with self.subTest(path=path, key=key):
                    document = deepcopy(self.raw)
                    target = document
                    for part in path:
                        target = target[part]
                    if key == "unexpected":
                        target[key] = "not-for-error-output"
                    else:
                        del target[key]
                    self.reject(canonical(document))

    def test_parser_bounds_duplicate_members_and_scalar_types_are_strict(self):
        for path in (("schema_version",), ("value", "preparation", "ordinal"),
                     ("value", "fallback", "original_input_ref", "size_bytes")):
            for value in (True, 1.0, "1"):
                self.mutate(path, value)
        content = encode(self.prepared)
        for value in (b"", bytearray(content), content.decode(), b"x" * (MAX_DOCUMENT_BYTES + 1),
                      b'{"schema_version":1,' + content[1:], b'{"x":NaN}', b'{"x":Infinity}',
                      b"[" * 70 + b"0" + b"]" * 70, b'{"x":"\\ud800"}'):
            self.reject(value)
        self.mutate(("protocol",), "compaction-fallback.v1")
        self.mutate(("type",), "StoppedCompactionResult")
        with self.assertRaises(CompactionFaultDocumentError):
            decode(content, expected_type=CompactionFallback)

    def test_encoder_rejects_subclasses_arbitrary_objects_and_cycles(self):
        class Derived(CompactionFallback):
            pass
        fallback = self.prepared.fallback
        cycle = replace(self.prepared)
        object.__setattr__(cycle, "fallback", cycle)
        for value in (None, self.raw, object(), cycle,
                      Derived(fallback.result, fallback.original_input_ref, fallback.decision_ref),
                      replace(fallback, decision_ref="x" * (MAX_DOCUMENT_BYTES + 1))):
            with self.assertRaises(CompactionFaultDocumentError):
                encode(value)


if __name__ == "__main__":
    unittest.main()
