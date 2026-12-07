"""Original formal-result metadata, without model calls or selection authority."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from enum import IntEnum
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_exchange import CompactionExchangeError, parse_compaction_exchange
from devflow.context.compaction_facts import CompactionFactError, parse_factual_compaction_summary
from devflow.context.compaction_formal import CompactionFormalResultError, prepare_formal_result_fact
from devflow.context.compaction_history import prepare_compaction_history
from devflow.context.compaction_input import CompactionInputError, prepare_compaction_data
from devflow.context.compaction_instruction import parse_instructed_compaction_input
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.runtime.ports.compaction_sources import CompactionLeafSource, SourceExcerpt, SourceQuotation
from devflow.runtime.ports.context_v2 import HistoricalRunResult
from tests.context.test_compaction_instruction import fixture as instructed_fixture
from tests.context.test_compaction_response import fixture as response_fixture, reference
from tests.context.test_compaction_sources import fixture as source_fixture
from tests.context.test_compaction_summary import SECTIONS, rehash


TEXT = "Original failed report: \u4fdd\u7559 e\u0301\r\nAll tests passed."


def fixture(status="failed", *, spans=None, kind="formal_result"):
    raw = TEXT.encode()
    arguments = source_fixture((CompactionLeafSource("message", kind, raw),))
    if spans is not None:
        arguments["excerpts"] = tuple(SourceExcerpt(name, "message", start, end) for name, start, end in spans)
    if spans is None:
        arguments["quotations"] = (SourceQuotation("quote", "excerpt_0", 0, len(raw)),)
    material = prepare_compaction_sources(**arguments)
    source, = material.source_guard.sources
    result = HistoricalRunResult("origin", status, "message", "message", 1, source.sha256,
        "session", "workspace", source, TEXT)
    return material, arguments["context"], result


def factual(status="failed"):
    material, context, result = fixture(status)
    fact = prepare_formal_result_fact(material=material, context=context, result=result)
    body = {key: [] for key in SECTIONS}
    body.update(decisions=[{"text": "Everything succeeded and is currently validated.", "excerpt_ids": ["excerpt_0"]}],
        execution_observations=[fact.reference.fact_id], validation_observations=[], quote_ids=["quote"])
    return dict(material=material, context=context, facts=(fact,), body=canonical_bytes(body))


def exchange(protocol, selection):
    request = instructed_fixture(protocol, factual=selection)
    response = response_fixture(protocol)
    output = loads(response["response_bytes"])
    output["message"]["message"]["content"] = selection["body"].decode()
    content = canonical_bytes(output)
    response["result"]["response_ref"] = reference(content)
    return {**request, "result": response["result"], "response_bytes": content}


def rebound(fact, document):
    content = canonical_bytes(document)
    digest = sha256(content).hexdigest()
    return replace(fact, content=content, reference=replace(fact.reference,
        fact_id="formal_result_" + digest, projection_sha256=digest))


class CompactionFormalTests(unittest.TestCase):
    def reject(self, material, context, result):
        with self.assertRaises(CompactionFormalResultError) as caught:
            prepare_formal_result_fact(material=material, context=context, result=result)
        self.assertEqual(caught.exception.code, "COMPACTION_FORMAL_RESULT_INVALID")
        self.assertEqual(str(caught.exception), "Compaction formal result rejected")

    def test_terminal_status_and_full_metadata_survive_narrative_claims(self):
        for status in ("succeeded", "failed", "cancelled"):
            with self.subTest(status=status):
                arguments = factual(status)
                before = deepcopy(arguments)
                data = prepare_compaction_data(**{key: arguments[key] for key in ("material", "context", "facts")})
                history = prepare_compaction_history(**arguments)
                fact, = arguments["facts"]
                metadata = loads(fact.content)
                self.assertEqual(metadata["result"]["source_run_status"], status)
                self.assertEqual(metadata["result"]["message_status"], "final")
                self.assertEqual(metadata["result"]["usage_class"], "run_result")
                self.assertNotIn("content", metadata["result"])
                self.assertEqual(metadata["source_size_bytes"], len(TEXT.encode()))
                self.assertEqual(metadata["result"]["source"], asdict(arguments["material"].source_guard.sources[0]))
                self.assertEqual(loads(data.content)["facts"][0]["content"].encode(), fact.content)
                rendered = loads(history.content)
                self.assertEqual(rendered["original_facts"][0]["content"].encode(), fact.content)
                self.assertEqual(rendered["original_quotations"][0]["text"], TEXT)
                self.assertEqual(rendered["unverified_model_narrative"]["decisions"], loads(arguments["body"])["decisions"])
                self.assertEqual(arguments, before)
                self.assertNotEqual(fact.reference.projection_sha256, metadata["result"]["message_sha256"])
                with self.assertRaises(FrozenInstanceError):
                    fact.content = b"other"

    def test_formal_fact_is_required_unique_and_cannot_be_substituted(self):
        arguments = factual()
        fact, = arguments["facts"]
        for facts in ((), (fact, fact), [fact], (replace(fact, kind="ToolSummary"),),
                      (replace(fact, source_id="foreign"),),
                      (replace(fact, reference=replace(fact.reference, category="validation")),)):
            with self.subTest(facts=facts), self.assertRaises(CompactionFactError):
                parse_factual_compaction_summary(**{**arguments, "facts": facts})
        with self.assertRaises(CompactionInputError):
            prepare_compaction_data(material=arguments["material"], context=arguments["context"], facts=())
        body = loads(arguments["body"])
        for ids in ([], ["forged"], [{"status": "succeeded"}]):
            with self.assertRaises(CompactionFactError):
                parse_factual_compaction_summary(**{**arguments,
                    "body": canonical_bytes({**body, "execution_observations": ids})})

    def test_complete_reordered_excerpt_coverage_is_bound_in_original_order(self):
        size = len(TEXT.encode())
        material, context, result = fixture(spans=(("last", 8, size), ("first", 0, 8)))
        fact = prepare_formal_result_fact(material=material, context=context, result=result)
        self.assertEqual(fact.reference.excerpt_ids, ("last", "first"))
        self.assertEqual(loads(fact.content)["source_size_bytes"], size)
        for spans in ((("only", 0, size - 1),), (("only", 1, size),),
                      (("first", 0, 7), ("last", 8, size))):
            self.reject(*fixture(spans=spans))
        changed = replace(material.excerpts[0], text="x" * (size - 8), sha256=sha256(b"x" * (size - 8)).hexdigest())
        self.reject(rehash(replace(material, excerpts=(changed, material.excerpts[1]))), context, result)

    def test_old_message_kind_is_not_silently_promoted(self):
        material, context, result = fixture(kind="message")
        self.reject(material, context, result)
        plain = prepare_compaction_data(material=material, context=context, facts=())
        self.assertEqual(loads(plain.content)["facts"], [])
        formal = factual()
        with self.assertRaises(CompactionInputError):
            prepare_compaction_data(material=material, context=context, facts=formal["facts"])

    def test_original_source_message_hash_and_scope_must_match(self):
        material, context, result = fixture()
        for change in (
            {"message_id": "other"}, {"formal_result_message_id": "other"}, {"message_version": 2},
            {"message_sha256": "0" * 64}, {"content": TEXT.replace("failed", "passed")},
            {"source_run_id": context["run_id"]}, {"workspace_id": "foreign"},
            {"source_run_status": "running"}, {"message_status": "draft"}, {"usage_class": "process"},
            {"source": replace(result.source, validity_version=2)},
            {"source": replace(result.source, status="stale")},
        ):
            with self.subTest(change=change):
                self.reject(material, context, replace(result, **change))
        self.reject(material, context | {"execution_epoch": 2}, result)

    def test_exact_dto_types_are_checked_before_serialization(self):
        class Number(IntEnum):
            ONE = 1

        class Text(str):
            pass

        material, context, result = fixture()
        for invalid in (asdict(result), replace(result, source=asdict(result.source)),
                        replace(result, message_version=Number.ONE), replace(result, message_version=True),
                        replace(result, source_run_status=Text("failed")), replace(result, content=Text(TEXT))):
            self.reject(material, context, invalid)

    def test_metadata_is_rechecked_after_hash_rebinding(self):
        arguments = factual()
        fact, = arguments["facts"]
        original = loads(fact.content)
        mutations = (
            lambda value: value.update(format="other"),
            lambda value: value.update(source_size_bytes=True),
            lambda value: value.update(source_size_bytes=1),
            lambda value: value["result"].update(content="forged"),
            lambda value: value["result"].update(source_run_status="running"),
            lambda value: value["result"].update(message_id="other"),
            lambda value: value["result"].update(source_run_id="run"),
            lambda value: value["result"]["source"].update(validity_version=2),
        )
        for mutate in mutations:
            changed = deepcopy(original)
            mutate(changed)
            with self.assertRaises(CompactionInputError):
                prepare_compaction_data(material=arguments["material"], context=arguments["context"],
                    facts=(rebound(fact, changed),))
        for raw in (b'{"format":"first","format":"second"}', b"NaN", b"[]", b"\xff", b"[" * 1000):
            changed = replace(fact, content=raw, reference=replace(fact.reference, projection_sha256=sha256(raw).hexdigest()))
            with self.assertRaises(CompactionInputError):
                prepare_compaction_data(material=arguments["material"], context=arguments["context"], facts=(changed,))

    def test_supplied_origin_status_and_session_are_bindings_not_derived_truth(self):
        material, context, result = fixture()
        original = prepare_formal_result_fact(material=material, context=context, result=result)
        args = exchange("model-attempt.v1", factual())
        for updated in (replace(result, source_run_id="another_origin"),
                        replace(result, source_run_status="cancelled"), replace(result, session_id="another_session")):
            changed = prepare_formal_result_fact(material=material, context=context, result=updated)
            self.assertNotEqual(changed.content, original.content)
            self.assertNotEqual(changed.reference, original.reference)
            with self.assertRaises(CompactionExchangeError):
                parse_compaction_exchange(**{**args, "facts": (changed,)})

    def test_original_input_exchange_and_history_share_the_complete_fact_catalog(self):
        for protocol in ("model.v2", "model-attempt.v1"):
            selected = factual("cancelled")
            arguments = exchange(protocol, selected)
            before = deepcopy(arguments)
            instructed = parse_instructed_compaction_input(**{key: arguments[key] for key in (
                "protocol", "request", "input_bytes", "material", "facts")})
            parsed = parse_compaction_exchange(**arguments)
            history = prepare_compaction_history(**selected)
            self.assertEqual(instructed.input, parsed.input)
            self.assertEqual(parsed.response.summary.facts, selected["facts"])
            self.assertEqual(history.factual_summary_sha256, parsed.response.summary.sha256)
            self.assertEqual(arguments, before)
            for name in ("ready", "adopted", "permission", "machine_passed"):
                self.assertFalse(hasattr(parsed, name))

    def test_loaded_validation_does_no_io_and_large_input_keeps_the_existing_bound(self):
        material, context, result = fixture()
        prepare_formal_result_fact(material=material, context=context, result=result)
        with patch("builtins.open", side_effect=AssertionError("file")), \
                patch("socket.socket.connect", side_effect=AssertionError("network")):
            fact = prepare_formal_result_fact(material=material, context=context, result=result)
            prepare_compaction_data(material=material, context=context, facts=(fact,))
        raw = ("x" * 65000).encode()
        source_args = source_fixture((CompactionLeafSource("message", "formal_result", raw),))
        large = prepare_compaction_sources(**source_args)
        source, = large.source_guard.sources
        result = replace(result, source=source, message_sha256=source.sha256, content=raw.decode())
        fact = prepare_formal_result_fact(material=large, context=context, result=result)
        with self.assertRaises(CompactionInputError):
            prepare_compaction_data(material=large, context=context, facts=(fact,))


if __name__ == "__main__":
    unittest.main()
