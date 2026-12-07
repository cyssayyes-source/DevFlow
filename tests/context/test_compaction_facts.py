"""Loaded DTO preservation only; no compactor, runtime ledger or publication."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from hashlib import sha256
import json
import unittest

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_facts import (
    CompactionFactError, MAX_FACT_BYTES, MAX_TOTAL_FACT_BYTES, parse_factual_compaction_summary,
)
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.runtime.ports.compaction_facts import LoadedCompactionFact
from devflow.runtime.ports.compaction_sources import CompactionLeafSource, SourceExcerpt
from devflow.runtime.ports.compaction_summary import CompactionFactReference
from tests.context.test_compaction_sources import fixture as source_fixture
from tests.context.test_compaction_summary import SECTIONS, rehash


def records():
    validation = {"id": "validation", "run_id": "run", "call_id": "call", "observed_result": "inconclusive",
                  "scope_hash": "a" * 64, "environment_hash": "b" * 64, "recorded_at": "2026-12-08T00:00:00Z",
                  "result_ref": "original_result"}
    return (
        ("ToolSummary", {"call_id": "call", "tool_name": "read_file", "tool_version": 1, "status": "unknown",
                         "context_revision": 1, "based_input_seq": 2, "summary": "Original \u8bb0\u5f55\r\n", "result_ref": "result"}),
        ("ChangeSummary", {"change_set_id": "changes", "call_id": "call", "status": "partial", "file_count": 2}),
        ("ValidationRecord", validation),
        ("CurrentValidation", {"run_id": "run", "current_validation_status": "not_run", "as_of": "2026-12-08T01:00:00Z",
                               "scope_hash": "c" * 64, "environment_hash": "d" * 64, "reasons": ["Changed inputs"],
                               "records": [validation], "next_cursor": None}),
    )


def fixture(values=None, *, partial=False):
    values = records() if values is None else values
    leaves = [CompactionLeafSource("narrative", "message", b"Original goal")]
    for index, (kind, value) in enumerate(values):
        raw = value if type(value) is bytes else json.dumps(value, ensure_ascii=False, indent=2).encode()
        category = "validation" if kind in ("ValidationRecord", "CurrentValidation") else "tool_result"
        leaves.append(CompactionLeafSource(f"source_{index}", category, raw))
    arguments = source_fixture(tuple(leaves))
    if partial:
        arguments["excerpts"] = tuple(replace(span, end_byte=min(12, span.end_byte)) for span in arguments["excerpts"])
    material = prepare_compaction_sources(**arguments)
    facts = tuple(LoadedCompactionFact(
        CompactionFactReference(f"fact_{index}", "validation" if leaf.kind == "validation" else "execution",
                                (f"excerpt_{index + 1}",), sha256(leaf.original).hexdigest()),
        leaf.source_id, values[index][0], leaf.original,
    ) for index, leaf in enumerate(leaves[1:]))
    body = {section: [] for section in SECTIONS}
    body.update(goals=[{"text": "Original goal", "excerpt_ids": ["excerpt_0"]}],
                execution_observations=[fact.reference.fact_id for fact in facts if fact.reference.category == "execution"],
                validation_observations=[fact.reference.fact_id for fact in facts if fact.reference.category == "validation"],
                quote_ids=[])
    return dict(body=canonical_bytes(body), material=material, context=arguments["context"], facts=facts)


class CompactionFactTests(unittest.TestCase):
    def reject(self, arguments):
        with self.assertRaises(CompactionFactError) as raised:
            parse_factual_compaction_summary(**arguments)
        self.assertEqual(raised.exception.code, "COMPACTION_FACT_INVALID")
        self.assertEqual(str(raised.exception), "Compaction factual material rejected")

    def test_exact_originals_and_catalog_hash_survive_without_normalization(self):
        arguments = fixture()
        before = deepcopy(arguments)
        result = parse_factual_compaction_summary(**arguments)
        self.assertEqual(arguments, before)
        self.assertEqual(result, parse_factual_compaction_summary(**deepcopy(arguments)))
        self.assertEqual(result.facts, arguments["facts"])
        self.assertEqual(result.context_sha256, arguments["material"].source_guard.context_sha256)
        expected = {"format": "devflow.compaction-facts.candidate.v1", "summary_sha256": result.summary.sha256,
                    "context_sha256": result.context_sha256, "facts": [
                        {"reference": asdict(fact.reference), "source_id": fact.source_id, "kind": fact.kind,
                         "size_bytes": len(fact.content)} for fact in result.facts]}
        self.assertEqual(result.sha256, sha256(canonical_bytes(expected)).hexdigest())
        for fact, (_, original) in zip(result.facts, records(), strict=True):
            self.assertEqual(loads(fact.content), original)
            self.assertNotEqual(fact.content, canonical_bytes(original))
            self.assertEqual(fact.reference.projection_sha256, sha256(fact.content).hexdigest())
        with self.assertRaises(FrozenInstanceError):
            result.facts[0].content = b"replacement"
        with self.assertRaises(FrozenInstanceError):
            result.sha256 = "0" * 64

    def test_preserves_all_observed_statuses_without_promoting_model_claims(self):
        kinds = records()
        statuses = (
            ("status", ("planned", "started", "succeeded", "failed", "denied", "cancelled", "unknown")),
            ("status", ("planned", "applying", "applied", "partial", "failed", "unknown")),
            ("observed_result", ("passed", "failed", "inconclusive", "not_run")),
            ("current_validation_status", ("passed", "failed", "inconclusive", "not_run")),
        )
        for (kind, value), (field, choices) in zip(kinds, statuses, strict=True):
            for status in choices:
                with self.subTest(kind=kind, status=status):
                    arguments = fixture(((kind, {**value, field: status}),))
                    body = loads(arguments["body"])
                    body["decisions"] = [{"text": "Everything succeeded and was validated.", "excerpt_ids": ["excerpt_1"]}]
                    arguments["body"] = canonical_bytes(body)
                    result = parse_factual_compaction_summary(**arguments)
                    self.assertEqual(loads(result.facts[0].content)[field], status)
                    self.assertEqual(loads(result.summary.content)["narrative"]["decisions"], body["decisions"])
                    for promoted in ("ready", "adopted", "permissions", "machine_passed"):
                        self.assertFalse(hasattr(result, promoted))

    def test_every_selected_factual_source_has_one_original_and_exact_category(self):
        arguments = fixture()
        facts = arguments["facts"]
        for change in (facts[:-1], (), facts + facts[:1], list(facts)):
            self.reject({**arguments, "facts": change})
        for index, fact in enumerate(facts):
            other = "validation" if fact.reference.category == "execution" else "execution"
            changes = (replace(fact, source_id="missing"), replace(fact, kind="ModelOutput"),
                       replace(fact, kind="ToolSummary" if fact.kind != "ToolSummary" else "ValidationRecord"),
                       replace(fact, reference=replace(fact.reference, category=other)),
                       replace(fact, reference=replace(fact.reference, fact_id=facts[(index + 1) % len(facts)].reference.fact_id)))
            for changed in changes:
                values = list(facts)
                values[index] = changed
                self.reject({**arguments, "facts": tuple(values)})

    def test_raw_hash_is_distinct_from_canonical_json_or_an_unrelated_source(self):
        arguments = fixture()
        fact = arguments["facts"][0]
        canonical = canonical_bytes(loads(fact.content))
        for changed in (
            replace(fact, reference=replace(fact.reference, projection_sha256=sha256(canonical).hexdigest())),
            replace(fact, content=canonical),
            replace(fact, content=canonical, reference=replace(fact.reference, projection_sha256=sha256(canonical).hexdigest())),
        ):
            self.reject({**arguments, "facts": (changed, *arguments["facts"][1:])})

    def test_full_record_survives_short_excerpt_and_hidden_bytes_are_rechecked(self):
        arguments = fixture(partial=True)
        result = parse_factual_compaction_summary(**arguments)
        fact = result.facts[0]
        self.assertEqual(len(arguments["material"].excerpts[1].text), 12)
        self.assertEqual(loads(fact.content)["status"], "unknown")
        self.assertNotIn("unknown", arguments["material"].excerpts[1].text)
        changed = fact.content.replace(b"unknown", b"success")
        self.reject({**arguments, "facts": (replace(fact, content=changed,
            reference=replace(fact.reference, projection_sha256=sha256(changed).hexdigest())), *result.facts[1:])})
        material = arguments["material"]
        excerpt = material.excerpts[1]
        text = "x" * len(excerpt.text)
        corrupted = replace(excerpt, text=text, sha256=sha256(text.encode()).hexdigest())
        self.reject({**arguments, "material": rehash(replace(material, excerpts=(material.excerpts[0], corrupted, *material.excerpts[2:])))})

    def test_all_excerpts_of_the_fact_source_are_bound_in_original_order(self):
        kind, record = records()[0]
        raw = canonical_bytes(record)
        arguments = source_fixture((CompactionLeafSource("source", "tool_result", raw),))
        arguments["excerpts"] = (SourceExcerpt("first", "source", 0, 10), SourceExcerpt("last", "source", 10, len(raw)))
        material = prepare_compaction_sources(**arguments)
        fact = LoadedCompactionFact(CompactionFactReference("fact", "execution", ("first", "last"), sha256(raw).hexdigest()),
                                    "source", kind, raw)
        body = {section: [] for section in SECTIONS}
        body.update(execution_observations=["fact"], validation_observations=[], quote_ids=[])
        request = dict(body=canonical_bytes(body), material=material, context=arguments["context"], facts=(fact,))
        parse_factual_compaction_summary(**request)
        for ids in (("first",), ("last", "first"), ("first", "first"), ("foreign",)):
            self.reject({**request, "facts": (replace(fact, reference=replace(fact.reference, excerpt_ids=ids)),)})

    def test_schema_and_strict_json_are_checked_even_with_matching_source_hash(self):
        original = records()[0][1]
        invalid = (b"[]", b"null", b'{"status":"unknown","status":"succeeded"}', b"NaN", b"\xff",
                   b"[" * 1000 + b"]" * 1000,
                   canonical_bytes({**original, "status": "passed"}),
                   canonical_bytes({**original, "authority": "execute"}),
                   canonical_bytes({**original, "tool_version": True}),
                   canonical_bytes({**original, "result_ref": None}),
                   canonical_bytes({**original, "call_id": "secret-invalid-id /"}))
        for raw in invalid:
            with self.subTest(prefix=repr(raw)[:40]):
                if raw == b"\xff":
                    arguments = fixture((("ToolSummary", original),))
                    fact = arguments["facts"][0]
                    self.reject({**arguments, "facts": (replace(fact, content=raw),)})
                else:
                    self.reject(fixture((("ToolSummary", raw),)))

    def test_validation_keeps_original_scope_time_and_historical_records(self):
        kind, current = records()[3]
        arguments = fixture(((kind, current),))
        parsed = parse_factual_compaction_summary(**arguments)
        original = loads(parsed.facts[0].content)
        self.assertNotEqual(original["scope_hash"], original["records"][0]["scope_hash"])
        self.assertNotEqual(original["environment_hash"], original["records"][0]["environment_hash"])
        self.assertEqual(original, current)
        for changed in ({**current, "run_id": "foreign"},
                        {**current, "records": [{**current["records"][0], "run_id": "foreign"}]},
                        {**current, "next_cursor": "next_page"}, {**current, "as_of": "not-a-time"}):
            self.reject(fixture(((kind, changed),)))
        self.reject(fixture((("ValidationRecord", {**records()[2][1], "run_id": "foreign"}),)))
        # The existing API can represent a final page. This parser cannot prove
        # it was the first page or the runtime selected the complete ledger.
        last_page = {**current, "records": [], "next_cursor": None}
        accepted = parse_factual_compaction_summary(**fixture(((kind, last_page),)))
        self.assertEqual(loads(accepted.facts[0].content)["records"], [])

    def test_scope_and_material_binding_are_rechecked(self):
        arguments = fixture()
        for name, value in (("run_id", "foreign"), ("workspace_id", "foreign"),
                            ("execution_epoch", 2), ("based_input_seq", 4), ("context_revision", 3)):
            self.reject({**arguments, "context": {**arguments["context"], name: value}})
        self.reject({**arguments, "context": {**arguments["context"], "extra": "invalid"}})
        self.reject({**arguments, "material": replace(arguments["material"], material_sha256="0" * 64)})
        material = arguments["material"]
        sources = tuple(replace(source, workspace_id="foreign") for source in material.source_guard.sources)
        guard = replace(material.source_guard, sources=sources,
                        source_validity_digest=sha256(canonical_bytes([asdict(source) for source in sources])).hexdigest())
        by_id = {source.source_id: source for source in sources}
        other = rehash(replace(material, source_guard=guard, excerpts=tuple(
            replace(excerpt, source=by_id[excerpt.source.source_id]) for excerpt in material.excerpts)))
        self.reject({**arguments, "material": other})

    def test_exact_fact_types_and_individual_aggregate_bounds(self):
        arguments = fixture()
        fact = arguments["facts"][0]
        for changed in (asdict(fact), replace(fact, content=bytearray(fact.content)),
                        replace(fact, reference=asdict(fact.reference))):
            self.reject({**arguments, "facts": (changed, *arguments["facts"][1:])})
        self.reject({**arguments, "facts": (fact,) * 257})
        raw = b" " * MAX_FACT_BYTES + canonical_bytes(records()[0][1])
        self.reject(fixture((("ToolSummary", raw),), partial=True))
        raw = b" " * (60000 - len(canonical_bytes(records()[0][1]))) + canonical_bytes(records()[0][1])
        self.assertLess(len(raw), MAX_FACT_BYTES)
        self.assertGreater(len(raw) * 9, MAX_TOTAL_FACT_BYTES)
        self.reject(fixture(tuple(("ToolSummary", raw) for _ in range(9)), partial=True))

    def test_catalog_order_changes_digest_and_model_cannot_omit_or_replace_fact(self):
        arguments = fixture()
        parsed = parse_factual_compaction_summary(**arguments)
        facts = tuple(reversed(arguments["facts"]))
        body = loads(arguments["body"])
        body["execution_observations"].reverse()
        body["validation_observations"].reverse()
        changed = parse_factual_compaction_summary(**{**arguments, "facts": facts, "body": canonical_bytes(body)})
        self.assertEqual(changed.facts, facts)
        self.assertNotEqual(parsed.sha256, changed.sha256)
        for value in ([], ["invented"], [{"fact_id": "fact_0", "status": "succeeded"}]):
            body["execution_observations"] = value
            self.reject({**arguments, "body": canonical_bytes(body)})

    def test_no_facts_for_plain_narrative_is_valid_but_raw_tool_text_is_not_a_dto(self):
        arguments = fixture(())
        parsed = parse_factual_compaction_summary(**arguments)
        self.assertEqual(parsed.facts, ())
        self.reject(fixture((("ToolSummary", b"execution unknown; not verified"),)))


if __name__ == "__main__":
    unittest.main()
