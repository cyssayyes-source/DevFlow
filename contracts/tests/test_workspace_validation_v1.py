"""Frozen settings codec bounds and immutable policy response checks."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from contracts.validation import ContractError
from contracts.workspace_validation_v1 import (
    MAX_REQUEST_BYTES, workspace_validation_from_json, workspace_validation_to_json,
)


class WorkspaceValidationContractTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"executable": "C:/Python/python.exe", "selection": {"scope_id": "unit", "roots": ["."],
            "required_files": [], "excluded_roots": ["reports"], "version": "validation-selection.v1"},
            "environment": {"distributions": [], "environment_names": [], "configuration": [], "version": "validation-selection.v1"},
            "report_directory": "reports", "start_directory": "tests", "top_level_directory": ".", "pattern": "test_example.py",
            "timeout_seconds": 30, "max_output_bytes": 65536,
            "limits": {"max_entries": 2000, "max_depth": 32, "max_file_bytes": 8388608, "max_total_bytes": 67108864,
                "max_document_bytes": 4194304, "max_cases": 2000, "max_distributions": 128}}
        self.request = {"instance_id": "instance", "workspace_id": "workspace", "expected_version": None,
                        "idempotency_key": "save_scope", "scopes": [self.scope]}

    def test_complete_request_and_unconfigured_response_roundtrip(self):
        raw = workspace_validation_to_json("ConfigureRequest", self.request)
        self.assertEqual(workspace_validation_from_json("ConfigureRequest", raw), self.request)
        value = {"contract_version": "workspace-validation.v1", "instance_id": "instance", "workspace_id": "workspace", "record": None}
        self.assertEqual(workspace_validation_from_json("SettingsResult", workspace_validation_to_json("SettingsResult", value)), value)

    def test_unknown_fields_duplicate_scopes_inexact_counters_and_missing_selections_refuse(self):
        for change in ({"expected_version": 1.0}, {"expected_version": False}, {"execute": True}, {"scopes": [self.scope, self.scope]}):
            with self.subTest(change=change), self.assertRaises(ContractError):
                workspace_validation_to_json("ConfigureRequest", self.request | change)
        for field in self.scope:
            scope = deepcopy(self.scope)
            del scope[field]
            with self.subTest(field=field), self.assertRaises(ContractError):
                workspace_validation_to_json("ConfigureRequest", self.request | {"scopes": [scope]})

    def test_bytes_and_duplicate_json_are_bounded_before_parse(self):
        for raw in (b" " * (MAX_REQUEST_BYTES + 1), b'{"instance_id":"one","instance_id":"two"}', b"NaN"):
            with self.subTest(size=len(raw)), self.assertRaises(ContractError):
                workspace_validation_from_json("GetRequest", raw)

    def test_saved_record_digest_and_workspace_are_verified(self):
        policy = {"profile": "devflow.workspace-validation-policy.v1", "scopes": [self.scope]}
        digest = sha256(json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        record = {"workspace_id": "workspace", "version": 1, "sha256": digest, "scopes": [self.scope], "created_at": "2026-12-07T00:00:00Z"}
        result = {"contract_version": "workspace-validation.v1", "instance_id": "instance", "workspace_id": "workspace", "record": record}
        workspace_validation_to_json("SettingsResult", result)
        for changes in ({"sha256": "0" * 64}, {"workspace_id": "foreign"}, {"version": 1.0}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                workspace_validation_to_json("SettingsResult", result | {"record": record | changes})
