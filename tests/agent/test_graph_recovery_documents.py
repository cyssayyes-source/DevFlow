from copy import deepcopy
from dataclasses import replace
import json
import unittest

from jsonschema import Draft202012Validator
from contracts.validation import ROOT, SCHEMA_ROOT, read_json, registry
from devflow.agent.graph_documents import GraphDocumentError, decode_graph_document
from devflow.agent.graph_recovery_documents import (
    MAX_DOCUMENT_BYTES, RECOVERY_DOCUMENT_SCHEMA, RECOVERY_SCHEMA_URI,
    GraphRecoveryDocumentError, decode_graph_recovery_document,
    encode_graph_recovery_document,
)


FIXTURES = ROOT / "fixtures" / "graph-recovery-v1"


class GraphRecoveryDocumentTests(unittest.TestCase):
    def setUp(self):
        self.document = read_json(FIXTURES / "valid.json")
        self.encoded = json.dumps(self.document).encode("utf-8")
        self.proof = decode_graph_recovery_document(self.encoded)

    def test_authoritative_schema_and_bidirectional_fixture(self):
        schema = read_json(SCHEMA_ROOT / "graph-recovery-v1" / "recovery.schema.json")
        self.assertEqual(schema, RECOVERY_DOCUMENT_SCHEMA)
        self.assertEqual(schema["$id"], RECOVERY_SCHEMA_URI)
        validator = Draft202012Validator(schema, registry=registry())
        validator.validate(self.document)
        self.assertEqual(json.loads(encode_graph_recovery_document(self.proof)), self.document)
        self.assertEqual(decode_graph_recovery_document(encode_graph_recovery_document(self.proof)), self.proof)

    def test_rejection_fixtures(self):
        for case in read_json(FIXTURES / "invalid.json"):
            with self.subTest(case=case["name"]):
                document = deepcopy(self.document)
                target = document
                for field in case["path"][:-1]:
                    target = target[field]
                target[case["path"][-1]] = case["value"]
                with self.assertRaises(GraphRecoveryDocumentError) as raised:
                    decode_graph_recovery_document(json.dumps(document).encode("utf-8"))
                self.assertNotIn("secret-value", str(raised.exception))

    def test_expected_execution_identity_and_frozen_codec_separation(self):
        self.assertEqual(decode_graph_recovery_document(self.encoded, expected_identity=self.proof.origin.identity), self.proof)
        for identity in (
            replace(self.proof.origin.identity, run_id="other"),
            replace(self.proof.origin.identity, graph_thread_id="other"),
            replace(self.proof.origin.identity, execution_epoch=2),
            replace(self.proof.origin.identity, graph_version="other"),
        ):
            with self.assertRaises(GraphRecoveryDocumentError):
                decode_graph_recovery_document(self.encoded, expected_identity=identity)
        with self.assertRaises(GraphDocumentError):
            decode_graph_document(self.encoded)

    def test_bounds_duplicates_nonfinite_numbers_and_hostile_documents(self):
        for content in (
            b"", b" " * (MAX_DOCUMENT_BYTES + 1),
            b'{"schema_version":1,"schema_version":1}',
            b'{"schema_version":NaN}', b"null", b"[]", b"\xff",
            b"[" * 100 + b"0" + b"]" * 100,
        ):
            with self.subTest(content=content[:40]):
                with self.assertRaises(GraphRecoveryDocumentError):
                    decode_graph_recovery_document(content)
        with self.assertRaises(GraphRecoveryDocumentError):
            encode_graph_recovery_document(replace(self.proof, parent_checkpoint_id="x" * 257))


if __name__ == "__main__":
    unittest.main()
