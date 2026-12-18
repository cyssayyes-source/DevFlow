from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry

from contracts.validation import SCHEMA_ROOT, read_json
from devflow.agent.graph_documents import (
    GRAPH_DOCUMENT_SCHEMA, GRAPH_SCHEMA_URI, GraphDocumentError,
    decode_graph_document, encode_graph_document,
)
from devflow.application.runs.graph import (
    AppliedInputs, DrainEvidence, GraphIdentity, GraphPosition, InputBatch,
    ResumeIntent, TaskPosition, WaitBinding, WaitEvidence, WaitPosition,
)


FIXTURES = Path(__file__).with_name("fixtures") / "graph-v1"


class GraphDocumentTests(unittest.TestCase):
    def setUp(self):
        self.identity = GraphIdentity("run", "thread", 1, "agent.v1", 1)
        self.binding = WaitBinding("approval", "approval", 1)
        self.target = WaitPosition(self.binding, "interrupt", "child-checkpoint", "human:task", "task")
        self.task = TaskPosition("task", "await_human", "human:task", "child-checkpoint")
        self.waiting = GraphPosition(self.identity, "root-checkpoint", ("human",), (self.task,), (self.target,), "human_wait")
        self.boundary = GraphPosition(self.identity, "next-checkpoint", ("input_sync",), (), (), "boundary")
        self.batch = InputBatch("batch", 1, 0, 1, 1, 0, 1, ("input",), hashlib.sha256(b'["input"]').hexdigest(), "inputs-artifact")

    def test_authoritative_file_validates_every_bidirectional_fixture(self):
        schema = read_json(SCHEMA_ROOT / "graph-v1" / "graph.schema.json")
        self.assertEqual(schema, GRAPH_DOCUMENT_SCHEMA)
        self.assertEqual(schema["$id"], GRAPH_SCHEMA_URI)
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, registry=Registry())
        documents = read_json(FIXTURES / "documents.json")
        self.assertEqual({document["type"] for document in documents}, set(schema["$defs"]))
        for document in documents:
            with self.subTest(kind=document["type"], value=document["value"]):
                validator.validate(document)
                typed = decode_graph_document(json.dumps(document).encode("utf-8"))
                self.assertEqual(type(typed).__name__, document["type"])
                self.assertEqual(json.loads(encode_graph_document(typed)), document)
                self.assertEqual(decode_graph_document(encode_graph_document(typed)), typed)

    def test_schema_and_semantic_rejection_fixtures(self):
        schema = read_json(SCHEMA_ROOT / "graph-v1" / "graph.schema.json")
        validator = Draft202012Validator(schema, registry=Registry())
        for case in read_json(FIXTURES / "rejections.json"):
            with self.subTest(case=case["name"]):
                document = case["document"]
                self.assertEqual(validator.is_valid(document), case["schema_accepts"])
                with self.assertRaises(GraphDocumentError):
                    decode_graph_document(json.dumps(document).encode("utf-8"))

    def test_every_port_value_round_trips_to_same_concrete_type(self):
        values = (
            self.identity, self.binding, self.target, self.task, self.waiting,
            ResumeIntent("intent", self.target, "decision", "decision-artifact"),
            self.batch, AppliedInputs(self.batch, self.boundary),
            DrainEvidence(self.identity, True, True, 0, 1, "checkpoint"),
            WaitEvidence(self.binding, "entered", self.waiting, self.target),
            WaitEvidence(self.binding, "consumed", self.boundary, intent_id="intent"),
            WaitEvidence(self.binding, "not_entered", self.boundary),
            WaitEvidence(self.binding, "unverified", None),
        )
        for value in values:
            with self.subTest(value=type(value).__name__):
                encoded = encode_graph_document(value)
                self.assertEqual(decode_graph_document(encoded, expected_type=type(value)), value)
                self.assertEqual(encode_graph_document(decode_graph_document(encoded)), encoded)

    def reject(self, value):
        with self.assertRaises(GraphDocumentError):
            encode_graph_document(value)

    def test_evidence_cannot_claim_wrong_wait_or_stopped_writers(self):
        self.reject(replace(self.waiting, kind="boundary"))
        self.reject(replace(self.waiting, tasks=()))
        self.reject(replace(self.waiting, tasks=(self.task, self.task)))
        self.reject(replace(self.boundary, kind="completion_candidate"))
        self.reject(WaitEvidence(self.binding, "entered", self.boundary, self.target))
        self.reject(WaitEvidence(self.binding, "consumed", self.waiting, intent_id="intent"))
        self.reject(WaitEvidence(self.binding, "unverified", self.waiting))
        self.reject(WaitEvidence(self.binding, "not_entered", None))
        self.reject(DrainEvidence(self.identity, False, True, 0, 0, None))
        self.reject(DrainEvidence(self.identity, True, True, 1, 0, None))

    def test_serial_task_namespaces_and_root_cursor_are_consistent(self):
        self.reject(replace(self.waiting, tasks=(self.task, replace(self.task, task_id="other"))))
        root_task = TaskPosition("root-task", "human", "", "root-checkpoint")
        self.assertEqual(decode_graph_document(encode_graph_document(replace(self.waiting, tasks=(root_task, self.task)))), replace(self.waiting, tasks=(root_task, self.task)))
        self.reject(replace(self.waiting, tasks=(replace(root_task, node="other"), self.task)))
        self.reject(replace(self.waiting, tasks=(replace(root_task, checkpoint_id="other"), self.task)))

    def test_exact_execution_scope_is_required_when_requested(self):
        documents = (
            self.identity, self.waiting, AppliedInputs(self.batch, self.boundary),
            DrainEvidence(self.identity, True, True, 0, 0, None),
            WaitEvidence(self.binding, "entered", self.waiting, self.target),
        )
        for value in documents:
            encoded = encode_graph_document(value)
            self.assertEqual(decode_graph_document(encoded, expected_identity=self.identity), value)
            for changed in (
                replace(self.identity, run_id="other"), replace(self.identity, graph_thread_id="other"),
                replace(self.identity, execution_epoch=2), replace(self.identity, graph_version="other"),
                replace(self.identity, state_schema_version=2),
            ):
                with self.assertRaises(GraphDocumentError):
                    decode_graph_document(encoded, expected_identity=changed)
        for value in (self.binding, self.batch, WaitEvidence(self.binding, "unverified", None)):
            with self.assertRaises(GraphDocumentError):
                decode_graph_document(encode_graph_document(value), expected_identity=self.identity)

    def test_integral_floats_do_not_become_python_counter_values(self):
        documents = (
            (self.batch, "context_revision", 1.0),
            (DrainEvidence(self.identity, True, True, 0, 0, None), "pending_writes", 0.0),
        )
        for value, field, replacement in documents:
            changed = json.loads(encode_graph_document(value))
            changed["value"][field] = replacement
            with self.assertRaises(GraphDocumentError):
                decode_graph_document(json.dumps(changed).encode())
        changed = json.loads(encode_graph_document(self.identity))
        changed["schema_version"] = 1.0
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(json.dumps(changed).encode())

    def test_input_receipts_preserve_epoch_cursor_and_fixed_digest(self):
        for value in (
            replace(self.batch, input_ids_hash="0" * 64),
            replace(self.batch, from_seq=2), replace(self.batch, to_seq=2),
            replace(self.batch, context_revision=2),
            replace(self.batch, execution_epoch=True),
            AppliedInputs(replace(self.batch, execution_epoch=2), self.boundary),
            AppliedInputs(self.batch, self.waiting),
        ):
            self.reject(value)

    def test_version_type_extra_fields_and_duplicate_keys_rejected(self):
        original = json.loads(encode_graph_document(self.identity))
        for changed in (
            {**original, "schema_version": 2}, {**original, "extra": "secret-value"},
            {**original, "type": "Unknown"},
            {**original, "value": {**original["value"], "secret": "secret-value"}},
        ):
            with self.assertRaises(GraphDocumentError) as raised:
                decode_graph_document(json.dumps(changed).encode())
            self.assertNotIn("secret-value", str(raised.exception))
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(b'{"schema_version":1,"schema_version":2}')
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(encode_graph_document(self.identity), expected_type=InputBatch)
        numeric = json.loads(encode_graph_document(self.batch))
        numeric["value"]["execution_epoch"] = 1.0
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(json.dumps(numeric).encode())

    def test_bounds_and_cross_kind_resume_are_checked(self):
        original = json.loads(encode_graph_document(ResumeIntent("intent", self.target, "decision", "artifact")))
        original["value"]["kind"] = "answer"
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(json.dumps(original).encode())
        self.reject(replace(self.target, checkpoint_namespace="x" * 4097))
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(b" " * 262_145)


if __name__ == "__main__":
    unittest.main()
