"""Pure synthetic facts, not original ledger or live checkpoint evidence."""

from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
import unittest

from devflow.agent.compaction_link_documents import (
    CompactionLinkDocumentError, MAX_DOCUMENT_BYTES,
    decode_compaction_link_document as decode, encode_compaction_link_document as encode,
)
from devflow.runtime.ports.agent import ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_link import (
    PreparedCompactionLink, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.context import InputMeasurement, SourceGuard, SourceVersion
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def reference(name):
    return ArtifactRef(name, sha256(name.encode()).hexdigest(), 100, "restricted_raw")


def link_fixture():
    identity = GraphIdentity("run-1", "thread-1", 1, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION)
    compaction = CompactionRequest(identity, ModelRoleRequest("original", "actor", "plan-step"),
        ModelRoleRequest("summary", "compactor", "selection"), reference("summary-input"), "a" * 64, "summary-receipt")
    request = ModelRoleRequest("successor", "actor", "plan-step")
    snapshot = reference("snapshot")
    sources = (SourceVersion(snapshot.artifact_id, "workspace", 2, 3, snapshot.sha256),)
    guard = SourceGuard(request.request_id, "b" * 64, sha256(canonical([asdict(s) for s in sources])).hexdigest(),
        reference("manifest").sha256, sources)
    successor = CompactionSuccessor(compaction, request, "ready-receipt", reference("candidate"),
        reference("history"), reference("evaluation"), reference("input"), reference("manifest"),
        reference("assembly"), reference("exposure"), snapshot, guard,
        InputMeasurement(20, "estimated", "counter:v1", "c" * 64, 800), "d" * 64, "e" * 64,
        "compaction_successor_" + "e" * 64)
    prepared = PreparedLogicalModel(identity, request,
        PreparedModelStep(request.request_id, "step-2", request.role, successor.input_ref.artifact_id,
                          successor.input_ref.sha256), "logical-receipt", "f" * 64, 2, 5)
    return PreparedCompactionLink(successor, prepared)


class CompactionLinkDocumentsTests(unittest.TestCase):
    def setUp(self):
        self.link = link_fixture()
        self.raw = json.loads(encode(self.link))

    def reject(self, content):
        with self.assertRaises(CompactionLinkDocumentError) as raised:
            decode(content)
        self.assertEqual(str(raised.exception), "Compaction link document rejected")
        self.assertEqual(raised.exception.code, "COMPACTION_LINK_DOCUMENT_INVALID")
        self.assertIsNone(raised.exception.__cause__)

    def mutate(self, path, value):
        document = deepcopy(self.raw)
        target = document
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        self.reject(canonical(document))

    def test_complete_roundtrip_is_deterministic_and_preserves_all_facts(self):
        for value in (self.link.successor, self.link):
            with self.subTest(kind=type(value).__name__):
                content = encode(value)
                self.assertEqual(decode(content, expected_type=type(value)), value)
                self.assertEqual(encode(decode(content)), content)
                self.assertEqual(json.loads(content)["protocol"], SUCCESSOR_PROTOCOL)
        # Context hash describes the original context, not the entire input file.
        self.assertNotEqual(self.link.successor.source_guard.context_sha256, self.link.successor.input_ref.sha256)
        self.assertNotEqual(self.link.successor.measurement.request_bytes, self.link.successor.input_ref.size_bytes)
        self.assertIsInstance(decode(encode(self.link)).successor.source_guard.sources, tuple)

    def test_opaque_registration_facts_are_preserved_not_claimed_authenticated(self):
        changed = replace(self.link.successor, ready_ref="other-ready", dispatch_sha256="1" * 64,
            candidate_ref=replace(self.link.successor.candidate_ref, size_bytes=333), binding_sha256="2" * 64,
            receipt_ref="compaction_successor_" + "2" * 64)
        self.assertEqual(decode(encode(changed)), changed)
        self.assertNotEqual(decode(encode(changed)), self.link.successor)
        # Matching immutable record/artifact bytes is a later runtime obligation.

    def test_state9_pending_data_is_not_a_state10_prepared_link(self):
        old_identity = replace(self.link.preparation.identity, graph_version=COMPACTION_GRAPH_VERSION,
                               state_schema_version=COMPACTION_STATE_VERSION)
        old = replace(self.link.successor, compaction=replace(self.link.successor.compaction, identity=old_identity))
        self.assertEqual(decode(encode(old)), old)
        old_link = replace(self.link, successor=old, preparation=replace(self.link.preparation, identity=old_identity))
        with self.assertRaises(CompactionLinkDocumentError):
            encode(old_link)
        for field, value in (("state_schema_version", 9), ("graph_version", COMPACTION_GRAPH_VERSION),
                             ("graph_version", "unpublished-graph")):
            self.mutate(("value", "successor", "compaction", "identity", field), value)

    def test_exact_shape_at_every_object_rejects_missing_and_unknown_members(self):
        def objects(value, path=()):
            if isinstance(value, dict):
                yield path, value
                for key, child in value.items():
                    yield from objects(child, (*path, key))
            elif isinstance(value, list):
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

    def test_new_request_preserves_original_role_purpose_and_distinct_identity(self):
        for field, value in (("request_id", "original"), ("request_id", "summary"),
                             ("role", "compactor"), ("role", "planner"), ("purpose_ref", "selection")):
            self.mutate(("value", "successor", "request", field), value)

    def test_link_requires_exact_preparation_scope_request_and_input(self):
        paths = (
            (("identity", "execution_epoch"), 2), (("identity", "run_id"), "foreign"),
            (("identity", "graph_thread_id"), "foreign"), (("request", "purpose_ref"), "foreign"),
            (("step", "request_id"), "foreign"), (("step", "role"), "reporter"),
            (("step", "input_ref"), "summary-input"), (("step", "input_sha256"), "a" * 64),
            (("ordinal",), 6), (("limits_ref",), "F" * 64), (("decision_ref",), " "),
        )
        for path, value in paths:
            with self.subTest(path=path):
                self.mutate(("value", "preparation", *path), value)

    def test_limit_is_not_a_prepared_link(self):
        prepared = self.link.preparation
        limit = ModelLoopLimit(prepared.identity, prepared.request, "limit-receipt", prepared.limits_ref, 5, 5)
        self.mutate(("value", "preparation"), asdict(limit))
        with self.assertRaises(CompactionLinkDocumentError):
            encode(PreparedCompactionLink(self.link.successor, limit))

    def test_source_guard_and_original_snapshot_remain_bound(self):
        prefix = ("value", "successor", "source_guard")
        for field, value in (("assembly_id", "original"), ("manifest_sha256", "0" * 64),
                             ("source_validity_digest", "0" * 64), ("context_sha256", "invalid")):
            self.mutate((*prefix, field), value)
        self.mutate((*prefix, "sources", 0, "status"), "stale")
        for field, value in (("source_id", "different-snapshot"), ("sha256", "0" * 64)):
            document = deepcopy(self.raw)
            guard = document["value"]["successor"]["source_guard"]
            guard["sources"][0][field] = value
            guard["source_validity_digest"] = sha256(canonical(guard["sources"])).hexdigest()
            self.reject(canonical(document))

    def test_all_references_are_complete_restricted_immutable_metadata(self):
        for name in ("candidate_ref", "history_ref", "evaluation_ref", "input_ref", "manifest_ref", "assembly_ref",
                     "exposure_ref", "original_snapshot_ref"):
            for field, value in (("classification", "redacted_projection"), ("size_bytes", 0),
                                 ("size_bytes", True), ("sha256", "F" * 64), ("artifact_id", "../file")):
                with self.subTest(name=name, field=field):
                    self.mutate(("value", "successor", name, field), value)
        self.mutate(("value", "successor", "candidate_ref", "artifact_id"), "input")
        self.mutate(("value", "successor", "compaction", "context_ref", "size_bytes"), 0)
        self.mutate(("value", "successor", "receipt_ref"), "different-registration")

    def test_counts_and_versions_require_exact_integers(self):
        for path in (("schema_version",), ("value", "preparation", "ordinal"),
                     ("value", "preparation", "max_loops"),
                     ("value", "successor", "measurement", "input_tokens"),
                     ("value", "successor", "measurement", "request_bytes"),
                     ("value", "successor", "source_guard", "sources", 0, "version"),
                     ("value", "successor", "compaction", "identity", "execution_epoch")):
            for value in (True, 1.0, "1"):
                with self.subTest(path=path, value=value):
                    self.mutate(path, value)

    def test_wrong_envelope_duplicate_nonfinite_and_unbounded_json_are_rejected(self):
        self.mutate(("protocol",), "compaction-request.v1")
        self.mutate(("type",), "StoppedCompactionLink")
        self.mutate(("schema_version",), 2)
        content = encode(self.link)
        for bad in (b"", content.decode(), bytearray(content), b"x" * (MAX_DOCUMENT_BYTES + 1),
                    b'{"schema_version":1,' + content[1:], b'{"x":NaN}', b'{"x":Infinity}',
                    b"[" * 70 + b"0" + b"]" * 70, b'{"x":"\\ud800"}'):
            with self.subTest(content_type=type(bad).__name__):
                self.reject(bad)
        with self.assertRaises(CompactionLinkDocumentError):
            decode(content, expected_type=CompactionSuccessor)

    def test_typed_encoder_is_bounded_and_rejects_unknown_values(self):
        for value in (self.raw, object(), replace(self.link.successor, ready_ref="x" * (MAX_DOCUMENT_BYTES + 1))):
            with self.assertRaises(CompactionLinkDocumentError):
                encode(value)
        cyclic = replace(self.link)
        object.__setattr__(cyclic, "successor", cyclic)
        with self.assertRaises(CompactionLinkDocumentError):
            encode(cyclic)
        class DerivedLink(PreparedCompactionLink):
            pass
        with self.assertRaises(CompactionLinkDocumentError):
            encode(DerivedLink(self.link.successor, self.link.preparation))


if __name__ == "__main__":
    unittest.main()
