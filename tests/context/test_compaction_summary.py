"""Structural candidate parsing only; no summary generation or publication."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from hashlib import sha256
import json
import unittest

from devflow.context.builder import canonical_bytes
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.context.compaction_summary import (
    CompactionSummaryError, MAX_BODY_BYTES, parse_compaction_summary,
)
from devflow.runtime.ports.compaction_sources import CompactionLeafSource, SourceExcerpt, SourceQuotation
from devflow.runtime.ports.compaction_summary import CompactionFactReference
from tests.context.test_compaction_sources import fixture as source_fixture


SECTIONS = ("goals", "constraints", "decisions", "unresolved_work", "risks", "omissions")


def fixture():
    arguments = source_fixture()
    original = arguments["originals"][0].original
    quote = "\u4fdd\u7559 e\u0301\r\n".encode()
    start = original.index(quote)
    arguments["quotations"] = (SourceQuotation("quote", "excerpt_0", start, start + len(quote)),)
    material = prepare_compaction_sources(**arguments)
    facts = (
        CompactionFactReference("unknown_call", "execution", ("excerpt_1",), "b" * 64),
        CompactionFactReference("not_verified", "validation", ("excerpt_1",), "c" * 64),
    )
    payload = {name: [] for name in SECTIONS}
    payload["goals"] = [{"text": "Historical context only.", "excerpt_ids": ["excerpt_0"]}]
    payload["execution_observations"] = ["unknown_call"]
    payload["validation_observations"] = ["not_verified"]
    payload["quote_ids"] = ["quote"]
    return material, facts, payload


def rehash(material):
    content = canonical_bytes({
        "format": "devflow.compaction-sources.candidate.v1", "source_guard": asdict(material.source_guard),
        "excerpts": [asdict(value) for value in material.excerpts],
        "quotations": [asdict(value) for value in material.quotations],
    })
    return replace(material, material_sha256=sha256(content).hexdigest())


class CompactionSummaryTests(unittest.TestCase):
    def reject(self, *, payload=None, body=None, material=None, facts=None):
        original_material, original_facts, original_payload = fixture()
        with self.assertRaises(CompactionSummaryError) as raised:
            parse_compaction_summary(
                body=canonical_bytes(original_payload if payload is None else payload) if body is None else body,
                material=original_material if material is None else material,
                facts=original_facts if facts is None else facts,
            )
        self.assertEqual(raised.exception.code, "COMPACTION_SUMMARY_INVALID")
        self.assertEqual(str(raised.exception), "Compaction summary body rejected")

    def test_preserves_exact_catalog_quotes_and_three_original_hash_bindings(self):
        material, facts, payload = fixture()
        before = deepcopy((material, facts, payload))
        body = canonical_bytes(payload)
        parsed = parse_compaction_summary(body=body, material=material, facts=facts)
        document = json.loads(parsed.content)
        self.assertEqual((material, facts, payload), before)
        self.assertEqual(parsed, parse_compaction_summary(body=body, material=material, facts=facts))
        self.assertEqual(parsed.sha256, sha256(parsed.content).hexdigest())
        self.assertEqual(parsed.body_sha256, sha256(body).hexdigest())
        self.assertEqual(parsed.material_sha256, material.material_sha256)
        self.assertEqual(parsed.fact_references_sha256, sha256(canonical_bytes([asdict(fact) for fact in facts])).hexdigest())
        for name in ("body_sha256", "material_sha256", "fact_references_sha256"):
            self.assertEqual(document[name], getattr(parsed, name))
        self.assertEqual(document["narrative"], {name: payload[name] for name in SECTIONS})
        self.assertEqual(canonical_bytes(document["fact_references"]), canonical_bytes([asdict(fact) for fact in facts]))
        self.assertEqual(document["quotations"][0]["text"].encode(), "\u4fdd\u7559 e\u0301\r\n".encode())
        with self.assertRaises(FrozenInstanceError):
            parsed.content = b"replacement"
        changed = parse_compaction_summary(body=b" " + body, material=material, facts=facts)
        self.assertNotEqual(parsed.body_sha256, changed.body_sha256)
        self.assertEqual(parsed.material_sha256, changed.material_sha256)
        self.assertEqual(parsed.fact_references_sha256, changed.fact_references_sha256)

    def test_requires_explicit_sections_and_rejects_authority_or_status_fields(self):
        _, _, original = fixture()
        for field in original:
            payload = deepcopy(original)
            del payload[field]
            with self.subTest(missing=field):
                self.reject(payload=payload)
        for field in ("role", "tools", "question", "status", "memory_id", "validity", "source_guard", "artifact_ref"):
            self.reject(payload={**original, field: "model-provided"})
        for field in ("status", "outcome", "source_ids", "quote_text"):
            payload = deepcopy(original)
            payload["goals"][0][field] = "succeeded"
            self.reject(payload=payload)
        payload = deepcopy(original)
        payload["execution_observations"] = [{"fact_id": "unknown_call", "status": "succeeded"}]
        self.reject(payload=payload)

    def test_json_parser_refuses_duplicates_non_json_encodings_and_unbounded_bodies(self):
        _, _, payload = fixture()
        body = canonical_bytes(payload)
        for value in (b"", bytearray(body), b"```json\n" + body + b"\n```", b"[]", b"null", b"NaN",
                      b'{"goals":[],"goals":[]}', body.replace(b'"Historical context only."', b'"\\ud800"'),
                      json.dumps(payload).encode("utf-16"), b"\xff", b"[" * 1000 + b"]" * 1000,
                      b" " * MAX_BODY_BYTES + body):
            with self.subTest(prefix=repr(value)[:50]):
                self.reject(body=value)

    def test_each_narrative_item_has_unique_original_excerpt_citations(self):
        _, _, original = fixture()
        for citations in ([], ["unknown"], ["source_a"], ["excerpt_0", "excerpt_0"], [1], "excerpt_0", [" "]):
            payload = deepcopy(original)
            payload["goals"][0]["excerpt_ids"] = citations
            self.reject(payload=payload)
        for text in ("", " \n\t", "x" * 4097, 1, None):
            payload = deepcopy(original)
            payload["goals"][0]["text"] = text
            self.reject(payload=payload)
        payload = deepcopy(original)
        payload["goals"] *= 2
        self.reject(payload=payload)

    def test_every_selected_fact_is_required_in_original_category_and_order(self):
        material, _, payload = fixture()
        labels = ("failed", "cancelled", "unknown", "not_executed", "partial", "unresolved")
        facts = tuple(CompactionFactReference(label, "execution", ("excerpt_1",), sha256(label.encode()).hexdigest())
                      for label in labels)
        payload["execution_observations"] = list(labels)
        payload["validation_observations"] = []
        parsed = parse_compaction_summary(body=canonical_bytes(payload), material=material, facts=facts)
        self.assertEqual([value["fact_id"] for value in json.loads(parsed.content)["fact_references"]], list(labels))
        for citations in (list(labels)[:-1], list(reversed(labels)), [*labels, labels[0]], [*labels, "invented"]):
            self.reject(payload={**payload, "execution_observations": citations}, material=material, facts=facts)
        self.reject(payload={**payload, "execution_observations": [], "validation_observations": list(labels)},
                    material=material, facts=facts)

    def test_required_quotes_cannot_be_omitted_replaced_or_supplied_as_model_text(self):
        _, _, payload = fixture()
        for quotes in ([], ["invented"], ["quote", "quote"], [{"quote_id": "quote", "text": "replacement"}]):
            self.reject(payload={**payload, "quote_ids": quotes})

    def test_unreferenced_excerpt_requires_an_explicit_cited_omission(self):
        material, _, payload = fixture()
        payload["execution_observations"] = []
        payload["validation_observations"] = []
        self.reject(payload=payload, material=material, facts=())
        payload["omissions"] = [{"text": "Details remain in the original source.", "excerpt_ids": ["excerpt_1"]}]
        parsed = parse_compaction_summary(body=canonical_bytes(payload), material=material, facts=())
        self.assertEqual(json.loads(parsed.content)["narrative"]["omissions"], payload["omissions"])

    def test_material_digest_and_excerpt_structure_are_rechecked_even_after_rehash(self):
        material, facts, payload = fixture()
        self.reject(material=replace(material, material_sha256="0" * 64))
        excerpt = material.excerpts[0]
        for replacement in (
            replace(excerpt, text="changed"), replace(excerpt, sha256="0" * 64),
            replace(excerpt, end_byte=True), replace(excerpt, start_byte=1),
            replace(excerpt, source_size_bytes=0), replace(excerpt, kind="continuation"),
            replace(excerpt, source=replace(excerpt.source, version=2)),
        ):
            changed = rehash(replace(material, excerpts=(replacement, material.excerpts[1])))
            self.reject(payload=payload, material=changed, facts=facts)
        raw = b"x" * len(excerpt.text.encode())
        replaced = replace(excerpt, text=raw.decode(), sha256=sha256(raw).hexdigest())
        self.reject(material=rehash(replace(material, excerpts=(replaced, material.excerpts[1]))))
        self.reject(material=replace(material, excerpts=list(material.excerpts)))
        self.reject(material=rehash(replace(material, excerpts=material.excerpts * 2)))
        split = source_fixture((CompactionLeafSource("source", "message", b"abcd"),))
        split["excerpts"] = (SourceExcerpt("first", "source", 0, 2), SourceExcerpt("second", "source", 2, 4))
        split_material = prepare_compaction_sources(**split)
        changed = rehash(replace(split_material, excerpts=(split_material.excerpts[0],
            replace(split_material.excerpts[1], kind="file"))))
        split_payload = {name: [] for name in SECTIONS}
        split_payload.update(execution_observations=[], validation_observations=[], quote_ids=[])
        split_payload["goals"] = [{"text": "Both parts", "excerpt_ids": ["first", "second"]}]
        self.reject(payload=split_payload, material=changed, facts=())

    def test_rehashed_quote_must_still_equal_the_exact_original_excerpt_slice(self):
        material, _, _ = fixture()
        quote = material.quotations[0]
        raw = b"x" * len(quote.text.encode())
        changed = replace(quote, text=raw.decode(), sha256=sha256(raw).hexdigest())
        for replacement in (changed, replace(quote, start_byte=quote.start_byte + 1),
                            replace(quote, excerpt_id="missing"), replace(quote, end_byte=True)):
            self.reject(material=rehash(replace(material, quotations=(replacement,))))
        self.reject(material=rehash(replace(material, quotations=(quote, replace(quote, quote_id="other")))))

    def test_fact_catalog_is_exact_bounded_and_hash_bound_without_invented_projection_checks(self):
        material, facts, payload = fixture()
        fact = facts[0]
        for replacement in (replace(fact, category="passed"), replace(fact, excerpt_ids=("foreign",)),
                            replace(fact, excerpt_ids=("excerpt_1", "excerpt_1")),
                            replace(fact, excerpt_ids=["excerpt_1"]), replace(fact, projection_sha256="B" * 64),
                            replace(fact, projection_sha256="missing"), replace(fact, fact_id="\ud800")):
            self.reject(facts=(replacement, facts[1]))
        self.reject(facts=facts * 2)
        self.reject(facts=list(facts))
        self.reject(facts=(asdict(fact), facts[1]))
        self.reject(facts=(fact,) * 257)
        original = parse_compaction_summary(body=canonical_bytes(payload), material=material, facts=facts)
        changed = parse_compaction_summary(body=canonical_bytes(payload), material=material,
                                          facts=(replace(fact, projection_sha256="d" * 64), facts[1]))
        # An authorized caller must verify actual projection bytes. This layer binds the reference only.
        self.assertNotEqual(original.fact_references_sha256, changed.fact_references_sha256)
        self.assertNotEqual(original.sha256, changed.sha256)
        self.assertEqual(original.body_sha256, changed.body_sha256)

    def test_global_item_and_reference_counts_are_bounded_across_sections_and_facts(self):
        _, _, payload = fixture()
        payload["goals"] = [{"text": str(index), "excerpt_ids": ["excerpt_0"]} for index in range(128)]
        payload["risks"] = [{"text": str(index), "excerpt_ids": ["excerpt_1"]} for index in range(129)]
        self.reject(payload=payload)
        originals = tuple(CompactionLeafSource("source_" + str(index), "file", b"content") for index in range(32))
        material = prepare_compaction_sources(**source_fixture(originals))
        excerpt_ids = tuple(excerpt.excerpt_id for excerpt in material.excerpts)
        facts = tuple(CompactionFactReference("fact_" + str(index), "execution", excerpt_ids, "a" * 64)
                      for index in range(127))
        payload = {name: [] for name in SECTIONS}
        payload.update(execution_observations=[fact.fact_id for fact in facts], validation_observations=[], quote_ids=[])
        self.assertLess(len(canonical_bytes(payload)), MAX_BODY_BYTES)
        self.reject(payload=payload, material=material, facts=facts)

    def test_valid_citations_do_not_claim_natural_language_truth_or_publication(self):
        material, facts, payload = fixture()
        payload["decisions"] = [{"text": "Everything succeeded.", "excerpt_ids": ["excerpt_1"]}]
        parsed = parse_compaction_summary(body=canonical_bytes(payload), material=material, facts=facts)
        document = json.loads(parsed.content)
        self.assertEqual(document["narrative"]["decisions"], payload["decisions"])
        self.assertEqual(document["fact_references"][0]["fact_id"], "unknown_call")
        for field in ("adopted", "ready", "status", "result_ref", "permissions"):
            self.assertNotIn(field, document)


if __name__ == "__main__":
    unittest.main()
