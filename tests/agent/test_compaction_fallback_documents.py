"""Synthetic complete bindings; these tests grant no live checkpoint authority."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import unittest

from devflow.agent.compaction_fallback_documents import (
    MAX_DOCUMENT_BYTES, CompactionFallbackDocumentError,
    decode_compaction_fallback_document as decode,
    encode_compaction_fallback_document as encode,
)
from devflow.agent.compaction_link_documents import (
    CompactionLinkDocumentError, encode_compaction_link_document,
)
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.compaction_boundary import StoppedCompactionResult
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION,
    CompactionFallback, PreparedCompactionFallback,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, TaskPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from tests.agent.test_compaction_link_documents import canonical, link_fixture, reference


def fallback_fixture():
    identity = GraphIdentity("run-1", "thread-1", 1, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)
    ordinary = ModelRoleRequest("ordinary", "actor", "plan-step")
    summary = ModelRoleRequest("summary", "compactor", "selection")
    request = CompactionRequest(identity, ordinary, summary, reference("summary-input"), "a" * 64,
                                "compaction_request_" + "b" * 64)
    prepared = PreparedLogicalModel(identity, summary,
        PreparedModelStep("summary", "summary-step", "compactor", "summary-input", reference("summary-input").sha256),
        "summary-logical-receipt", "c" * 64, 2, 5)
    origin = GraphPosition(identity, "checkpoint-origin", ("compactor",),
        (TaskPosition("compactor-task", "compactor", "", "checkpoint-origin"),), (), "boundary")
    position = GraphPosition(identity, "checkpoint-result", ("compaction_ready",),
        (TaskPosition("route-task", "compaction_ready", "", "checkpoint-result"),), (), "boundary")
    result = StoppedCompactionResult(position, origin, request, prepared,
        ModelOutcome("summary-step", "accepted", "summary-attempt", "summary-response"), None)
    fallback = CompactionFallback(result, reference("ordinary-input"), "compaction_fallback_" + "d" * 64)
    task = PreparedLogicalModel(identity, ordinary,
        PreparedModelStep("ordinary", "ordinary-step", "actor", "ordinary-input", reference("ordinary-input").sha256),
        "ordinary-logical-receipt", "c" * 64, 3, 5)
    return PreparedCompactionFallback(fallback, task)


class CompactionFallbackDocumentsTests(unittest.TestCase):
    def setUp(self):
        self.prepared = fallback_fixture()
        self.raw = json.loads(encode(self.prepared))

    def reject(self, content):
        with self.assertRaises(CompactionFallbackDocumentError) as caught:
            decode(content)
        self.assertEqual(caught.exception.code, "COMPACTION_FALLBACK_DOCUMENT_INVALID")
        self.assertEqual(str(caught.exception), "Compaction fallback document rejected")
        self.assertIsNone(caught.exception.__cause__)

    def mutate(self, path, value):
        document = deepcopy(self.raw)
        target = document
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        self.reject(canonical(document))

    def test_complete_roundtrip_retains_original_result_request_input_and_count(self):
        for value in (self.prepared.fallback, self.prepared):
            with self.subTest(kind=type(value).__name__):
                encoded = encode(value)
                self.assertEqual(decode(encoded, expected_type=type(value)), value)
                self.assertEqual(encode(decode(encoded)), encoded)
                self.assertEqual(json.loads(encoded)["protocol"], FALLBACK_PROTOCOL)
        result = decode(encode(self.prepared))
        self.assertEqual(result.preparation.request, result.fallback.result.request.original_request)
        self.assertNotEqual(result.preparation.step.input_ref, result.fallback.result.request.context_ref.artifact_id)
        self.assertIsInstance(result.fallback.result.position.tasks, tuple)
        self.assertGreater(result.preparation.ordinal, result.fallback.result.preparation.ordinal)

    def test_opaque_receipt_and_positions_are_data_not_authenticated_decisions(self):
        fallback = self.prepared.fallback
        position = replace(fallback.result.position, checkpoint_id="another-checkpoint", tasks=(
            replace(fallback.result.position.tasks[0], checkpoint_id="another-checkpoint"),))
        changed = replace(fallback, decision_ref="compaction_fallback_" + "e" * 64,
                          result=replace(fallback.result, position=position))
        self.assertEqual(decode(encode(changed)), changed)
        self.assertNotEqual(changed, fallback)
        # Only the original active reader and ledger can authenticate these values.

    def test_last_slot_keeps_pending_fallback_without_promising_a_prepared_step(self):
        fallback = self.prepared.fallback
        summary = replace(fallback.result.preparation, ordinal=5)
        limited = replace(fallback, result=replace(fallback.result, preparation=summary))
        self.assertEqual(decode(encode(limited)), limited)
        with self.assertRaises(CompactionFallbackDocumentError):
            encode(replace(self.prepared, fallback=limited, preparation=replace(self.prepared.preparation, ordinal=5)))

    def test_all_objects_reject_missing_and_unknown_fields(self):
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
                        target[key] = "do-not-echo"
                    else:
                        del target[key]
                    self.reject(canonical(document))

    def test_old_or_mixed_identities_do_not_become_fallback_graphs(self):
        prefix = ("value", "fallback", "result")
        for slot in ("position", "origin", "request", "preparation"):
            for field, value in (("run_id", "foreign"), ("execution_epoch", 2), ("graph_thread_id", "foreign"),
                                 ("state_schema_version", 11), ("graph_version", "devflow-run-graph-compaction-adopted-v1")):
                with self.subTest(slot=slot, field=field):
                    self.mutate((*prefix, slot, "identity", field), value)
        for graph, state in (("devflow-run-graph-compaction-request-v1", 9),
                             ("devflow-run-graph-compaction-successor-v1", 10),
                             ("devflow-run-graph-compaction-adopted-v1", 11)):
            document = deepcopy(self.raw)
            for slot in ("position", "origin", "request", "preparation"):
                document["value"]["fallback"]["result"][slot]["identity"].update(
                    graph_version=graph, state_schema_version=state)
            document["value"]["preparation"]["identity"].update(graph_version=graph, state_schema_version=state)
            self.reject(canonical(document))
        old_link = link_fixture()
        changed = replace(old_link.successor, compaction=replace(old_link.successor.compaction,
            identity=self.prepared.preparation.identity))
        with self.assertRaises(CompactionLinkDocumentError):
            encode_compaction_link_document(changed)

    def test_ready_and_original_compactor_positions_must_be_complete_root_boundaries(self):
        prefix = ("value", "fallback", "result")
        for slot in ("position", "origin"):
            for field, value in (("kind", "completion_candidate"), ("next_nodes", ["request_once"]),
                                 ("tasks", []), ("waits", [{}])):
                self.mutate((*prefix, slot, field), value)
            self.mutate((*prefix, slot, "tasks", 0, "checkpoint_namespace"), "foreign-child")
            self.mutate((*prefix, slot, "tasks", 0, "checkpoint_id"), "foreign-checkpoint")
        document = deepcopy(self.raw)
        document["value"]["fallback"]["result"]["origin"]["checkpoint_id"] = "checkpoint-result"
        document["value"]["fallback"]["result"]["origin"]["tasks"][0]["checkpoint_id"] = "checkpoint-result"
        self.reject(canonical(document))

    def test_only_original_accepted_summary_has_a_fallback_representation(self):
        prefix = ("value", "fallback", "result")
        for value in (None, asdict(ModelOutcome("summary-step", "unavailable", "summary-attempt",
                                               error_code="MODEL_UNAVAILABLE")),
                      asdict(ModelOutcome("summary-step", "retry_wait", "summary-attempt",
                                          retry_ref="original-retry", error_code="MODEL_RETRYABLE"))):
            self.mutate((*prefix, "outcome"), value)
        self.mutate((*prefix, "outcome", "model_step_id"), "foreign-step")
        self.mutate((*prefix, "request", "original_request", "role"), "compactor")
        self.mutate((*prefix, "preparation", "request", "purpose_ref"), "foreign-selection")
        self.mutate((*prefix, "preparation", "step", "input_ref"), "ordinary-input")
        self.mutate((*prefix, "preparation", "step", "input_sha256"), "f" * 64)
        self.mutate((*prefix, "request", "context_ref", "size_bytes"), 0)

    def test_summary_retry_is_preserved_only_for_original_ready_step(self):
        result = self.prepared.fallback.result
        retry = ModelRetryResolution(result.request.identity, result.preparation.step,
            ModelOutcome("summary-step", "retry_wait", "prior-attempt", retry_ref="original-retry", error_code="RETRY"),
            "ready", "retry-receipt")
        value = replace(self.prepared.fallback, result=replace(result, retry_resolution=retry))
        self.assertEqual(decode(encode(value)), value)
        for invalid in (replace(retry, disposition="wait"), replace(retry, disposition="superseded"),
                        replace(retry, identity=replace(retry.identity, execution_epoch=2)),
                        replace(retry, original_outcome=replace(retry.original_outcome, attempt_id="summary-attempt"))):
            with self.subTest(retry=invalid):
                with self.assertRaises(CompactionFallbackDocumentError):
                    encode(replace(value, result=replace(result, retry_resolution=invalid)))

    def test_original_input_and_receipt_cannot_alias_summary_or_weaken_classification(self):
        prefix = ("value", "fallback")
        for field, value in (("artifact_id", "summary-input"), ("classification", "redacted_projection"),
                             ("size_bytes", 0), ("sha256", "A" * 64)):
            self.mutate((*prefix, "original_input_ref", field), value)
        for value in (None, "", "other-receipt", "compaction_fallback_" + "A" * 64,
                      "compaction_fallback_" + "a" * 63, "compaction_fallback_" + "a" * 65):
            self.mutate((*prefix, "decision_ref"), value)

    def test_ordinary_preparation_retains_input_identity_limits_and_summary_count(self):
        prefix = ("value", "preparation")
        for path, value in ((("identity", "execution_epoch"), 2), (("request", "request_id"), "new-request"),
                            (("request", "purpose_ref"), "other-purpose"), (("step", "model_step_id"), "summary-step"),
                            (("step", "input_ref"), "summary-input"), (("step", "input_sha256"), "0" * 64),
                            (("limits_ref",), "f" * 64), (("max_loops",), 6), (("ordinal",), 2)):
            self.mutate((*prefix, *path), value)
        for target, prepared in ((("value", "preparation"), self.prepared.preparation),
                                 (("value", "fallback", "result", "preparation"), self.prepared.fallback.result.preparation)):
            limit = ModelLoopLimit(prepared.identity, prepared.request, "limit-receipt", prepared.limits_ref, 5, 5)
            self.mutate(target, asdict(limit))

    def test_scalar_types_and_parser_bounds_are_strict(self):
        for path in (("schema_version",), ("value", "preparation", "ordinal"),
                     ("value", "fallback", "original_input_ref", "size_bytes"),
                     ("value", "fallback", "result", "request", "identity", "execution_epoch")):
            for value in (True, 1.0, "1"):
                self.mutate(path, value)
        self.mutate(("protocol",), "compaction-successor.v1")
        self.mutate(("type",), "StoppedCompactionResult")
        content = encode(self.prepared)
        for value in (b"", bytearray(content), content.decode(), b"x" * (MAX_DOCUMENT_BYTES + 1),
                      b'{"schema_version":1,' + content[1:], b'{"x":NaN}', b'{"x":Infinity}',
                      b"[" * 70 + b"0" + b"]" * 70, b'{"x":"\\ud800"}'):
            self.reject(value)
        with self.assertRaises(CompactionFallbackDocumentError):
            decode(content, expected_type=CompactionFallback)

    def test_encoder_rejects_arbitrary_objects_subclasses_and_cycles(self):
        class Derived(CompactionFallback):
            pass
        fallback = self.prepared.fallback
        cyclic = replace(self.prepared)
        object.__setattr__(cyclic, "fallback", cyclic)
        for value in (None, self.raw, object(), cyclic, Derived(fallback.result, fallback.original_input_ref,
                fallback.decision_ref), replace(fallback, decision_ref="x" * (MAX_DOCUMENT_BYTES + 1))):
            with self.assertRaises(CompactionFallbackDocumentError):
                encode(value)


if __name__ == "__main__":
    unittest.main()
