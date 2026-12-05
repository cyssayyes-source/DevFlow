from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from contracts.validation import SCHEMA_ROOT, read_json, validate
from devflow.context.builder import ContextError, canonical_bytes, freeze_tool_exposure
from devflow.context.documents import (
    ContextDocumentError, MAX_DOCUMENT_BYTES, SCHEMA_URI, decode_context_document,
    encode_context_document, validate_context_document, validate_prepared_context,
)
from devflow.runtime.ports.context import SourceGuard
from tests.context import test_builder as builder_fixtures
from tests.context.test_builder import catalog, digest, entry, unit, wrapper


FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "context-v1"


class ContextDocumentTests(unittest.TestCase):
    def build(self, **kwargs):
        return builder_fixtures.ContextBuilderTests().build(**kwargs)

    def manifest(self):
        return json.loads(self.build().manifest_bytes)

    def test_published_schema_is_the_only_structural_source(self):
        schema = read_json(SCHEMA_ROOT / "context-v1" / "context.schema.json")
        self.assertEqual(schema["$id"], SCHEMA_URI)
        validate(SCHEMA_URI, self.manifest(), "ContextManifest")

    def test_positive_fixtures_round_trip_to_typed_or_raw_values(self):
        for fixture in read_json(FIXTURES / "valid.json"):
            with self.subTest(kind=fixture["kind"]):
                encoded = encode_context_document(fixture["kind"], fixture["value"])
                decoded = decode_context_document(fixture["kind"], encoded)
                self.assertEqual(encode_context_document(fixture["kind"], decoded), encoded)
                self.assertEqual(json.loads(encoded), fixture["value"])

    def test_negative_fixtures_are_rejected_without_echoing_values(self):
        for fixture in read_json(FIXTURES / "invalid.json"):
            with self.subTest(kind=fixture["kind"]), self.assertRaises(ContextDocumentError) as raised:
                decode_context_document(fixture["kind"], canonical_bytes(fixture["value"]))
            self.assertEqual(str(raised.exception), "Context document rejected")

    def test_fixtures_match_current_manifest_and_assembly(self):
        prepared = self.build()
        fixtures = {item["kind"]: item["value"] for item in read_json(FIXTURES / "valid.json")}
        self.assertEqual(fixtures["ContextManifest"], json.loads(prepared.manifest_bytes))
        self.assertEqual(fixtures["ContextAssembly"], json.loads(prepared.assembly_bytes))

    def test_extra_fields_mixed_versions_and_numeric_coercions_are_rejected(self):
        for path, value in ((["schema_version"], 2), (["schema_version"], 1.0), (["unexpected"], True),
                            (["capacity", "max_messages"], True), (["measurement", "input_tokens"], 14.0),
                            (["context", "execution_epoch"], 1.0), (["model_compaction_enabled"], True)):
            document = self.manifest()
            target = document
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(ContextDocumentError):
                validate_context_document("ContextManifest", document)
        assembly = json.loads(self.build().assembly_bytes)
        assembly["bundle"]["schema_version"] = 1
        with self.assertRaises(ContextDocumentError):
            validate_context_document("ContextAssembly", assembly)

    def test_bounded_strict_json_parser_and_encoder(self):
        for content in (b"", b"{}" * (MAX_DOCUMENT_BYTES // 2 + 1),
                        b'{"version":1,"version":2}', b'{"n":NaN}', b'{"text":"\\ud800"}'):
            with self.subTest(length=len(content)), self.assertRaises(ContextDocumentError):
                decode_context_document("SourceVersion", content)
        cyclic = {}
        cyclic["self"] = cyclic
        for document in (cyclic, {"huge": "x" * (MAX_DOCUMENT_BYTES + 1)}):
            with self.assertRaises(ContextDocumentError):
                encode_context_document("SourceVersion", document)
        with self.assertRaises(ContextDocumentError):
            decode_context_document("Unknown", b"{}")

    def test_guard_has_unique_sorted_active_sources_and_valid_digest(self):
        prepared = self.build()
        original = prepared.source_guard
        decoded = decode_context_document("SourceGuard", encode_context_document("SourceGuard", original))
        self.assertIsInstance(decoded, SourceGuard)
        self.assertEqual(decoded, original)
        for sources in ((original.sources[0], original.sources[0]),
                        (replace(original.sources[0], status="stale"),),
                        (replace(original.sources[0], validity_version=2),)):
            with self.assertRaises(ContextDocumentError):
                encode_context_document("SourceGuard", replace(original, sources=sources))

    def test_manifest_source_scope_selection_and_budget_are_bound(self):
        mutations = (
            lambda value: value["candidate_sources"][0].update(workspace_id="workspace_other"),
            lambda value: value["units"][0].update(source_ids=["source_missing"]),
            lambda value: value.update(sources=[]),
            lambda value: value["units"].append(deepcopy(value["units"][0])),
            lambda value: value.update(input_budget_tokens=801),
            lambda value: value["measurement"].update(input_tokens=801),
            lambda value: value["measurement"].update(profile_sha256="0" * 64),
            lambda value: value["measurement"].update(request_bytes=1_048_577),
        )
        for mutation in mutations:
            document = self.manifest()
            mutation(document)
            with self.subTest(mutation=mutation), self.assertRaises(ContextDocumentError):
                validate_context_document("ContextManifest", document)

    def test_duplicate_unit_reason_requires_retained_identical_evidence(self):
        prepared = self.build(units=(unit("optional", 0, mandatory=False), unit("mandatory", 1)))
        validate_prepared_context(prepared)
        manifest = json.loads(prepared.manifest_bytes)
        manifest["units"][0]["unit_sha256"] = "0" * 64
        with self.assertRaises(ContextDocumentError):
            validate_context_document("ContextManifest", manifest)

    def test_exposure_reuses_catalog_identity_and_keeps_raw_hash_distinct(self):
        fixed = catalog()
        fixed["manifest_ref"]["sha256"] = "d" * 64
        exposed = entry()
        exposed["tool"]["definition_ref"]["sha256"] = "e" * 64
        prepared = self.build()
        snapshot = freeze_tool_exposure(role="actor", catalog=fixed,
                                        profile_sha256=prepared.measurement.profile_sha256, entries=(exposed,))
        document = decode_context_document("ModelToolExposure", snapshot.document_bytes)
        self.assertNotEqual(document["catalog"]["catalog_digest"], document["catalog"]["manifest_ref"]["sha256"])
        with self.assertRaises(ContextError):
            freeze_tool_exposure(role="actor", catalog=fixed,
                                 profile_sha256=prepared.measurement.profile_sha256,
                                 entries=(entry("first", 1), entry("second", 2)))

    def test_prepared_documents_bind_every_loaded_reference(self):
        prepared = self.build()
        validate_prepared_context(prepared)
        for changed in (
            replace(prepared, input_bytes=prepared.input_bytes + b" "),
            replace(prepared, manifest_sha256="0" * 64),
            replace(prepared, source_guard=replace(prepared.source_guard, assembly_id="other")),
            replace(prepared, measurement=replace(prepared.measurement, input_tokens=15)),
            replace(prepared, exposure=replace(prepared.exposure, sha256="0" * 64)),
        ):
            with self.assertRaises(ContextDocumentError):
                validate_prepared_context(changed)

    def test_selected_unit_hash_is_verified_against_actual_messages(self):
        prepared = self.build()
        manifest = json.loads(prepared.manifest_bytes)
        manifest["units"][0]["unit_sha256"] = "0" * 64
        manifest_bytes = canonical_bytes(manifest)
        manifest_hash = sha256(manifest_bytes).hexdigest()
        tampered = replace(prepared, manifest_bytes=manifest_bytes, manifest_sha256=manifest_hash,
                           source_guard=replace(prepared.source_guard, manifest_sha256=manifest_hash))
        with self.assertRaises(ContextDocumentError):
            validate_prepared_context(tampered)

    def test_replay_units_cannot_be_split_by_a_forged_manifest(self):
        call = {"provider_call_id": "provider_call_demo", "invocation": {"name": "list_files", "version": 1, "arguments": {"path": ".", "recursive": False, "max_entries": 20}}}
        messages = [wrapper("assistant", calls=[call]), wrapper("tool", call_id="provider_call_demo", outcome="not_executed")]
        prepared = self.build(units=(unit("goal", 0), unit("tool_group", 1, messages=messages)))
        manifest = json.loads(prepared.manifest_bytes)
        first = manifest["units"][1]
        first["unit_sha256"] = digest([messages[0]])
        manifest["units"].append({**first, "unit_id": "split_result", "ordinal": 2, "unit_sha256": digest([messages[1]])})
        manifest_bytes = canonical_bytes(manifest)
        manifest_hash = sha256(manifest_bytes).hexdigest()
        tampered = replace(prepared, manifest_bytes=manifest_bytes, manifest_sha256=manifest_hash,
                           source_guard=replace(prepared.source_guard, manifest_sha256=manifest_hash))
        with self.assertRaises(ContextDocumentError):
            validate_prepared_context(tampered)


if __name__ == "__main__":
    unittest.main()
