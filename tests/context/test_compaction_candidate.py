"""Whole original-exchange candidates, without runtime acceptance or adoption."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_candidate import CompactionCandidateError, prepare_compaction_candidate
from devflow.context.compaction_exchange import parse_compaction_exchange
from devflow.context.compaction_history import MAX_HISTORY_BYTES, prepare_compaction_history
from tests.context import test_compaction_formal as formal
from tests.context.test_compaction_exchange import fixture
from tests.context.test_compaction_input import with_input
from tests.context.test_compaction_response import reference, replace_output
from tests.context.test_compaction_summary import rehash


class CompactionCandidateTests(unittest.TestCase):
    def reject(self, arguments):
        with self.assertRaises(CompactionCandidateError) as raised:
            prepare_compaction_candidate(**arguments)
        self.assertEqual(raised.exception.code, "COMPACTION_CANDIDATE_INVALID")
        self.assertEqual(str(raised.exception), "Compaction candidate rejected")

    def test_complete_original_envelopes_bind_immutable_candidate_and_rendered_bytes(self):
        for protocol in ("model.v2", "model-attempt.v1"):
            with self.subTest(protocol=protocol):
                arguments = fixture(protocol)
                before = deepcopy(arguments)
                candidate = prepare_compaction_candidate(**arguments)
                self.assertEqual(candidate.exchange, parse_compaction_exchange(**arguments))
                original = loads(arguments["response_bytes"])
                body = original["message"]["message"]["content"].encode()
                history = prepare_compaction_history(body=body, material=arguments["material"],
                    context=arguments["request"]["step"]["context"], facts=arguments["facts"])
                self.assertEqual(candidate.history, history)
                document = loads(candidate.content)
                self.assertEqual(document["format"], "devflow.compaction-candidate.v1")
                self.assertEqual((document["protocol"], document["input_ref"], document["response_ref"]),
                    (protocol, arguments["request"]["step"]["input_ref"], arguments["result"]["response_ref"]))
                self.assertEqual(document["history_sha256"], sha256(history.content).hexdigest())
                self.assertEqual(document["history_size_bytes"], len(history.content))
                self.assertEqual(candidate.sha256, sha256(candidate.content).hexdigest())
                self.assertEqual(candidate.content, canonical_bytes(document))
                self.assertEqual(arguments, before)
                self.assertEqual(candidate, prepare_compaction_candidate(**deepcopy(arguments)))
                with self.assertRaises(FrozenInstanceError):
                    candidate.history = None
                for authority in ("ready", "adopted", "accepted", "retired", "permission", "beneficial"):
                    self.assertFalse(hasattr(candidate, authority))

    def test_identical_history_keeps_distinct_request_and_raw_artifact_bindings(self):
        arguments = fixture()
        original = prepare_compaction_candidate(**arguments)
        for field in ("request_id", "budget_reservation_id", "credential_ref"):
            changed = deepcopy(arguments)
            changed["request"][field] = "other_" + field
            candidate = prepare_compaction_candidate(**changed)
            self.assertEqual(candidate.history, original.history)
            self.assertNotEqual(candidate.exchange.input.request_sha256, original.exchange.input.request_sha256)
            self.assertNotEqual(candidate.sha256, original.sha256)
        changed = with_input(arguments, arguments["input_bytes"] + b" ")
        changed["response_bytes"] += b"\r\n"
        changed["result"]["response_ref"] = reference(changed["response_bytes"])
        candidate = prepare_compaction_candidate(**changed)
        self.assertEqual(candidate.history, original.history)
        self.assertNotEqual(candidate.sha256, original.sha256)
        self.assertNotEqual(candidate.exchange.input.input_ref, original.exchange.input.input_ref)
        self.assertNotEqual(candidate.exchange.response.response_ref, original.exchange.response.response_ref)
        self.reject({**arguments, "input_bytes": changed["input_bytes"]})
        self.reject({**arguments, "response_bytes": changed["response_bytes"]})

    def test_original_formal_status_quotes_and_fact_bytes_survive_success_claim(self):
        for status in ("failed", "cancelled"):
            selected = formal.factual(status)
            arguments = formal.exchange("model-attempt.v1", selected)
            candidate = prepare_compaction_candidate(**arguments)
            rendered = loads(candidate.history.content)
            fact, = rendered["original_facts"]
            self.assertEqual(fact["content"].encode(), selected["facts"][0].content)
            metadata = loads(fact["content"])
            self.assertEqual(metadata["result"]["source_run_status"], status)
            self.assertEqual(rendered["original_quotations"][0]["text"], formal.TEXT)
            self.assertIn("succeeded", rendered["unverified_model_narrative"]["decisions"][0]["text"])
            self.assertEqual(candidate.history.factual_summary_sha256, candidate.exchange.response.summary.sha256)
            self.assertEqual(candidate.exchange.response.summary.facts, selected["facts"])

    def test_body_can_only_come_from_original_output_including_exact_whitespace(self):
        arguments = formal.exchange("model-attempt.v1", formal.factual())
        original = prepare_compaction_candidate(**arguments)
        changed = replace_output(arguments, lambda value: value["message"]["message"].update(
            content=" \n" + value["message"]["message"]["content"]))
        candidate = prepare_compaction_candidate(**changed)
        body = loads(changed["response_bytes"])["message"]["message"]["content"].encode()
        rendered = loads(candidate.history.content)
        self.assertEqual(rendered["original_body_sha256"], sha256(body).hexdigest())
        self.assertEqual(rendered["unverified_model_narrative"],
                         loads(original.history.content)["unverified_model_narrative"])
        self.assertNotEqual(candidate.history.sha256, original.history.sha256)
        self.assertNotEqual(candidate.sha256, original.sha256)
        with self.assertRaises(TypeError):
            prepare_compaction_candidate(**arguments, body=b"alternate summary")

    def test_unrelated_material_or_fact_cannot_reuse_valid_input_and_output(self):
        arguments = fixture()
        material = arguments["material"]
        changed = rehash(replace(material, source_guard=replace(material.source_guard, manifest_sha256="e" * 64)))
        for update in ({"material": changed}, {"facts": arguments["facts"][:-1]},
                       {"facts": tuple(reversed(arguments["facts"]))}):
            self.reject({**arguments, **update})
        selected = formal.factual("failed")
        arguments = formal.exchange("model-attempt.v1", selected)
        other = formal.factual("cancelled")
        self.reject({**arguments, "facts": other["facts"]})

    def test_incomplete_or_foreign_exchange_is_rejected_before_rendering(self):
        original = fixture()
        variants = []
        for mutate in (
            lambda value: value["result"].update(status="failed", response_complete=False,
                finish_reason="error", error_code="MODEL_STREAM_INCOMPLETE"),
            lambda value: value["result"].update(attempt_no=102),
            lambda value: value.update(protocol="model.v2"),
            lambda value: value["request"]["step"].update(role="actor"),
        ):
            changed = deepcopy(original)
            mutate(changed)
            variants.append(changed)
        variants.append(replace_output(original, lambda value: value["message"]["message"].update(
            content='{"goals":[],"goals":[]}')))
        with patch("devflow.context.compaction_candidate.prepare_compaction_history",
                   side_effect=AssertionError("Rendering an unverified exchange")) as renderer:
            for changed in variants:
                self.reject(changed)
            renderer.assert_not_called()

    def test_valid_exchange_with_oversized_history_is_refused_without_truncation(self):
        arguments = fixture()
        output = loads(arguments["response_bytes"])
        body = loads(output["message"]["message"]["content"])
        body["goals"] = [{"text": str(index) + "x" * 4000, "excerpt_ids": ["excerpt_0"]}
                         for index in range(15)]
        output["message"]["message"]["content"] = canonical_bytes(body).decode()
        content = canonical_bytes(output)
        arguments.update(response_bytes=content, result={**arguments["result"], "response_ref": reference(content)})
        before = deepcopy(arguments)
        parsed = parse_compaction_exchange(**arguments)
        self.assertLess(len(canonical_bytes(body)), MAX_HISTORY_BYTES)
        self.assertTrue(parsed.response.summary.facts)
        self.reject(arguments)
        self.assertEqual(arguments, before)

    def test_no_io_or_content_disclosure_and_no_native_continuation_in_history(self):
        arguments = fixture()
        with patch("builtins.open", side_effect=AssertionError("file access")), \
                patch("socket.socket.connect", side_effect=AssertionError("network access")):
            candidate = prepare_compaction_candidate(**arguments)
            for key, invalid in (("request", {"secret": "DO_NOT_ECHO"}), ("result", None),
                                 ("input_bytes", b"DO_NOT_ECHO"), ("response_bytes", bytearray(b"DO_NOT_ECHO")),
                                 ("material", None), ("facts", []), ("protocol", "guess")):
                self.reject({**arguments, key: invalid})
        history = loads(candidate.history.content)
        manifest = loads(candidate.content)
        self.assertNotIn("continuation_ref", history)
        self.assertNotIn("continuation_ref", manifest)
        self.assertNotIn("messages", history)
        self.assertNotIn("messages", manifest)
        self.assertEqual(manifest["response_ref"], asdict(candidate.exchange.response.response_ref))


if __name__ == "__main__":
    unittest.main()
