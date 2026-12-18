from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest

from contracts.validation import ContractError, read_json, SCHEMA_ROOT
from devflow.infrastructure.models.documents import (
    decode_model_document, encode_model_document, validate_model_binding,
)
from devflow.application.models.ports import ModelBinding
from tests.models.provider_fixtures import PROVIDERS, make_provider


class ModelDocumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_wire_facts_round_trip_and_bind_actual_adapter_output(self):
        tested = set()
        for provider in PROVIDERS:
            adapter, request, artifacts, _, _ = await make_provider(provider)
            result = await adapter.request(request)
            output = json.loads(await artifacts.read(result["response_ref"]))
            bundle = json.loads(await artifacts.read(request["step"]["input_ref"]))
            facts = {
                "ModelBinding": adapter._binding, "ModelProfile": request["step"]["model_profile"],
                "ModelStepRequest": request["step"], "ModelAttemptRequest": request,
                "ModelAttemptResult": result, "ModelInputBundle": bundle,
                "ModelOutput": output, "ContinuationRef": result["continuation_ref"],
            }
            for kind, value in facts.items():
                with self.subTest(provider=provider, kind=kind):
                    tested.add(kind)
                    self.assertEqual(decode_model_document(kind, encode_model_document(kind, value, request=request), request=request), value)
            await adapter.aclose()
        for item in read_json(Path(__file__).with_name("fixtures") / "model-v1.json"):
            tested.add(item["kind"])
            value = item["value"]
            self.assertEqual(decode_model_document(item["kind"], encode_model_document(item["kind"], value)), value)
        self.assertEqual(tested, set(read_json(SCHEMA_ROOT / "model-v1" / "model.schema.json")["$defs"]))

    async def test_mixed_versions_old_attempt_and_generic_tool_rejected(self):
        adapter, request, artifacts, _, _ = await make_provider("deepseek")
        result = await adapter.request(request)
        bad = deepcopy(result)
        bad["attempt_id"] = "another-attempt"
        with self.assertRaises(ContractError):
            encode_model_document("ModelAttemptResult", bad, request=request)
        output = json.loads(await artifacts.read(result["response_ref"]))
        output["schema_version"] = 1
        with self.assertRaises(ContractError):
            encode_model_document("ModelOutput", output)
        altered = deepcopy(request)
        altered["step"]["tools"] = [{"tool_id": "native.read_file", "version": 1}]
        with self.assertRaises(ContractError):
            encode_model_document("ModelAttemptRequest", altered)
        await adapter.aclose()

    async def test_result_self_bindings_and_usage_checked_without_request(self):
        adapter, request, _, _, _ = await make_provider("openai")
        result = await adapter.request(request)
        for mutation in ("epoch", "usage", "continuation"):
            bad = deepcopy(result)
            if mutation == "epoch":
                bad["execution_epoch"] += 1
            elif mutation == "usage":
                bad["usage"].update(input_tokens=1, cached_input_tokens=2)
            else:
                bad["continuation_ref"]["source_attempt_id"] = "other"
            with self.subTest(mutation=mutation), self.assertRaises(ContractError):
                encode_model_document("ModelAttemptResult", bad)
        await adapter.aclose()

    async def test_binding_rejects_secrets_url_credentials_and_invalid_options(self):
        adapter, _, _, _, _ = await make_provider("openai")
        for endpoint in ("http://provider.test", "https://user:pass@provider.test", "https://provider.test?key=secret", "https://provider.test:0", "https://provider.test/#fragment", "https://provider.test/\n"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ContractError):
                validate_model_binding(replace(adapter._binding, endpoint=endpoint))
        for value in (replace(adapter._binding, thinking=True), replace(adapter._binding, thinking=1)):
            with self.assertRaises(ContractError):
                validate_model_binding(value)
        value = json.loads(encode_model_document("ModelBinding", adapter._binding))
        value["api_key"] = "not-a-secret-fixture"
        with self.assertRaises(ContractError):
            encode_model_document("ModelBinding", value)
        await adapter.aclose()

    def test_duplicate_members_nonfinite_and_oversized_documents_rejected(self):
        for content in (b'{"thinking":false,"thinking":true}', b'{"value":NaN}', b" " * 8_388_609):
            with self.assertRaises(ContractError):
                decode_model_document("ModelBinding", content)
