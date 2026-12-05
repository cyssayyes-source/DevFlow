from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import unittest

from contracts.validation import loads, read_json
from devflow.context import documents as frozen
from devflow.context import documents_v2 as generic
from devflow.context.builder import canonical_bytes
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.runtime.ports.context_v2 import HistoricalRunResult
from tests.context.test_builder_v2 import build_arguments, historical_result
from tests.context.test_meter_v2 import meter
from tests.models.generic_fixtures import make_generic_provider


FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


class GenericContextDocumentTests(unittest.IsolatedAsyncioTestCase):
    def fixtures(self):
        return {fixture["kind"]: fixture["value"] for fixture in read_json(FIXTURES / "context-v2" / "valid.json")}

    def test_positive_documents_round_trip_with_explicit_generic_boundary(self):
        for kind, value in self.fixtures().items():
            with self.subTest(kind=kind):
                content = generic.encode_context_document(kind, value)
                self.assertEqual(generic.decode_context_document(kind, content), value)
                self.assertEqual(generic.encode_context_document(kind, generic.decode_context_document(kind, content)), content)
        result = generic.decode_historical_result(generic.encode_context_document("HistoricalRunResult", self.fixtures()["HistoricalRunResult"]))
        self.assertIsInstance(result, HistoricalRunResult)
        self.assertEqual(result.source_run_status, "failed")
        self.assertEqual(generic.decode_historical_result(generic.encode_context_document("HistoricalRunResult", result)), result)

    def test_negative_fixture_mutations_reject_before_use(self):
        originals = self.fixtures()
        for case in read_json(FIXTURES / "context-v2" / "invalid.json"):
            value = deepcopy(originals[case["kind"]])
            path = case.get("path", case.get("remove"))
            target = value
            for key in path[:-1]:
                target = target[key]
            if "remove" in case:
                del target[path[-1]]
            else:
                target[path[-1]] = case["value"]
            with self.subTest(case=case["case"]), self.assertRaises(frozen.ContextDocumentError):
                generic.decode_context_document(case["kind"], canonical_bytes(value))

    async def test_fixtures_are_actual_builder_and_meter_output(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai", role="reporter")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        builder = GenericContextBuilder(meter(adapter, request, artifacts), tool_exposure_ref=request["step"]["tool_exposure_ref"])
        prepared = builder.build(**build_arguments(request, bundle, fixture))
        fixtures = self.fixtures()
        self.assertEqual(loads(prepared.manifest_bytes), fixtures["ContextManifest"])
        self.assertEqual(loads(prepared.assembly_bytes), fixtures["ContextAssembly"])
        generic.validate_prepared_context(prepared)
        await adapter.aclose()

    def test_frozen_and_generic_envelopes_reject_each_other(self):
        frozen_values = {fixture["kind"]: fixture["value"] for fixture in read_json(FIXTURES / "context-v1" / "valid.json")}
        for kind in ("ContextAssembly", "ContextManifest"):
            with self.subTest(kind=kind), self.assertRaises(frozen.ContextDocumentError):
                generic.encode_context_document(kind, frozen_values[kind])
            with self.subTest(kind=kind), self.assertRaises(frozen.ContextDocumentError):
                frozen.encode_context_document(kind, self.fixtures()[kind])

    def test_strict_json_bounds_and_unknown_document_types_reject(self):
        for content in (b"", b"{}" * 524289, b'{"schema_version":2,"schema_version":2}', b'{"n":NaN}'):
            with self.assertRaises(frozen.ContextDocumentError):
                generic.decode_context_document("ContextManifest", content)
        with self.assertRaises(frozen.ContextDocumentError):
            generic.decode_context_document("Unknown", b"{}")
        invalid = historical_result()
        with self.assertRaises(frozen.ContextDocumentError):
            generic.encode_context_document("HistoricalRunResult", replace(invalid, message_sha256="0" * 64))

    async def test_manifest_binding_does_not_follow_alias_of_same_exposure_bytes(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        prepared = GenericContextBuilder(meter(adapter, request, artifacts), tool_exposure_ref=request["step"]["tool_exposure_ref"]).build(
            **build_arguments(request, bundle, fixture))
        manifest = loads(prepared.manifest_bytes)
        manifest["tool_exposure_ref"]["artifact_id"] = "another_artifact"
        content = generic.encode_context_document("ContextManifest", manifest)
        digest = sha256(content).hexdigest()
        forged = replace(prepared, manifest_bytes=content, manifest_sha256=digest,
                         source_guard=replace(prepared.source_guard, manifest_sha256=digest))
        with self.assertRaises(frozen.ContextDocumentError):
            generic.validate_prepared_context(forged)
        await adapter.aclose()

    async def test_selected_unit_content_hash_is_checked_after_all_outer_hashes(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        prepared = GenericContextBuilder(meter(adapter, request, artifacts), tool_exposure_ref=request["step"]["tool_exposure_ref"]).build(
            **build_arguments(request, bundle, fixture))
        manifest = loads(prepared.manifest_bytes)
        manifest["units"][0]["unit_sha256"] = "0" * 64
        content = generic.encode_context_document("ContextManifest", manifest)
        digest = sha256(content).hexdigest()
        forged = replace(prepared, manifest_bytes=content, manifest_sha256=digest,
                         source_guard=replace(prepared.source_guard, manifest_sha256=digest))
        with self.assertRaises(frozen.ContextDocumentError):
            generic.validate_prepared_context(forged)
        await adapter.aclose()


if __name__ == "__main__":
    unittest.main()
