import json
import traceback
import unittest

from contracts import desktop_generation_v1 as legacy
from contracts import desktop_generation_v2 as logical
from contracts import desktop_generation_v3 as automatic
from contracts.validation import ContractError
from contracts.tests import test_desktop_generation_v1 as support


def documents():
    values = support.documents()
    for kind in ("PrepareRequest", "PreparedGeneration"):
        value = values[kind]
        value["contract_version"] = logical.CONTRACT_VERSION
        value["request"].pop("budget")
        value["request"].update(contract_version="logical-run.v1",
            execution_limits={"mode": "loop_only.v1", "max_loops": 4})
    values["PreparedGeneration"]["model_profile"]["adapter_version"] = "langchain_attempt_v1"
    return values


class LogicalGenerationContractTests(unittest.TestCase):
    def test_roundtrip_and_common_documents_keep_exact_original_shape(self):
        for kind, value in documents().items():
            with self.subTest(kind=kind):
                content = logical.generation_to_json(kind, value)
                self.assertEqual(logical.generation_from_json(kind, content), value)
                if kind not in {"PrepareRequest", "PreparedGeneration"}:
                    self.assertEqual(content, legacy.generation_to_json(kind, value))

    def test_versions_requests_and_profiles_never_mix(self):
        for kind in ("PrepareRequest", "PreparedGeneration"):
            with self.subTest(kind=kind):
                with self.assertRaises(ContractError):
                    logical.validate_generation(kind, support.documents()[kind])
                with self.assertRaises(ContractError):
                    legacy.validate_generation(kind, documents()[kind])
                changed = documents()[kind]
                changed["request"] = support.request()
                with self.assertRaises(ContractError):
                    logical.validate_generation(kind, changed)
        changed = documents()["PreparedGeneration"]
        changed["model_profile"]["adapter_version"] = "langchain_models_v1"
        with self.assertRaises(ContractError):
            logical.validate_generation("PreparedGeneration", changed)

    def test_automatic_history_has_distinct_versioned_prepare_documents(self):
        for kind in ("PrepareRequest", "PreparedGeneration"):
            explicit = documents()[kind]
            old_request = explicit["request"]
            request = {key: value for key, value in old_request.items() if key != "source_message_ids"}
            request.update(contract_version=automatic.LOGICAL_RUN_VERSION, history_selection="automatic.v1")
            document = explicit | {"contract_version": automatic.CONTRACT_VERSION, "request": request}
            data = automatic.generation_to_json(kind, document)
            self.assertEqual(automatic.generation_from_json(kind, data), document)
            for invalid in (request | {"source_message_ids": []}, request | {"contract_version": "logical-run.v1"},
                            {key: value for key, value in request.items() if key != "history_selection"}):
                with self.subTest(kind=kind, request=invalid), self.assertRaises(ContractError):
                    automatic.generation_to_json(kind, document | {"request": invalid})
            with self.assertRaises(ContractError):
                logical.generation_to_json(kind, explicit | {"request": old_request | {"history_selection": "automatic.v1"}})
            with self.assertRaises(ContractError):
                automatic.generation_to_json(kind, explicit)
        changed = document | {"model_profile": document["model_profile"] | {"model_id": "other"}}
        with self.assertRaises(ContractError):
            automatic.generation_to_json("PreparedGeneration", changed)


    def test_exact_logical_count_and_no_budget_defaults(self):
        for limit in (1, 9007199254740991):
            value = documents()["PrepareRequest"]
            value["request"]["execution_limits"]["max_loops"] = limit
            logical.validate_generation("PrepareRequest", value)
        for limit in (0, -1, True, False, 1.0, None, 9007199254740992):
            value = documents()["PrepareRequest"]
            value["request"]["execution_limits"]["max_loops"] = limit
            with self.subTest(limit=limit), self.assertRaises(ContractError):
                logical.validate_generation("PrepareRequest", value)
        for field in ("budget", "deadline_at", "loop_policy"):
            value = documents()["PrepareRequest"]
            value["request"][field] = support.request()["budget"]
            with self.subTest(field=field), self.assertRaises(ContractError):
                logical.validate_generation("PrepareRequest", value)

    def test_original_summary_binding_checks_remain(self):
        for container, field, value in (("provider_binding", "config_version", 2),
                ("model_profile", "model_id", "other"), ("provider_binding", "config_id", "other"),
                ("status", "instance_id", "other")):
            changed = documents()["PreparedGeneration"]
            changed[container][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                logical.validate_generation("PreparedGeneration", changed)
        changed = documents()["PreparedGeneration"]
        changed["sources"] = []
        with self.assertRaises(ContractError):
            logical.validate_generation("PreparedGeneration", changed)

    def test_closed_shape_and_original_run_status_invariants(self):
        for kind, value in documents().items():
            with self.subTest(kind=kind), self.assertRaises(ContractError):
                logical.validate_generation(kind, value | {"extra": True})
        value = documents()["GenerationStatus"] | {"state": "consumed", "run": support.run()}
        logical.validate_generation("GenerationStatus", value)
        value["run"]["applied_input_seq"] = 2
        with self.assertRaises(ContractError):
            logical.validate_generation("GenerationStatus", value)

    def test_original_transport_bounds_and_strict_json(self):
        value = documents()["PrepareRequest"]
        content = logical.generation_to_json("PrepareRequest", value)
        bounded = content + b" " * (logical.MAX_REQUEST_BYTES - len(content))
        self.assertEqual(logical.generation_from_json("PrepareRequest", bounded), value)
        for content in (bounded + b" ", b'{"secret":"one","secret":"two"}', b"\xff"):
            with self.assertRaises(ContractError):
                logical.generation_from_json("PrepareRequest", content)
        value["request"]["text"] = "\u4e2d" * 6000
        with self.assertRaises(ContractError):
            logical.generation_to_json("PrepareRequest", value)
        value = documents()["PreparedGeneration"]
        content = logical.generation_to_json("PreparedGeneration", value)
        bounded = content + b" " * (logical.MAX_RESPONSE_BYTES - len(content))
        self.assertEqual(logical.generation_from_json("PreparedGeneration", bounded), value)
        with self.assertRaises(ContractError):
            logical.generation_from_json("PreparedGeneration", bounded + b" ")

    def test_secret_errors_never_include_the_value_or_parser_chain(self):
        marker = "FAKE_logical_secret"
        for secret in (marker + "\n", marker * 4096):
            value = documents()["ConfirmRequest"] | {"secret": secret}
            try:
                logical.generation_from_json("ConfirmRequest", json.dumps(value).encode())
            except ContractError as error:
                self.assertNotIn(marker, "".join(traceback.format_exception(error)))
                self.assertIsNone(error.__context__)
            else:
                self.fail("Invalid secret accepted")


if __name__ == "__main__":
    unittest.main()
