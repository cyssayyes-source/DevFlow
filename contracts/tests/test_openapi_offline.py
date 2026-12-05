import unittest
from unittest.mock import patch

from referencing.exceptions import Unresolvable

from contracts.check import check_openapi_document
from contracts.validation import ContractError, ROOT, read_json


class OfflineOpenAPITests(unittest.TestCase):
    def test_all_published_openapi_versions_resolve_without_network(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError("Network forbidden")):
            for path in ROOT.glob("openapi*.json"):
                with self.subTest(version=path.name):
                    check_openapi_document(read_json(path), base_uri=path.as_uri())

    def test_unknown_external_reference_is_rejected_without_network(self):
        document = {
            "openapi": "3.1.0",
            "info": {"title": "Invalid reference", "version": "1.0.0"},
            "paths": {"/example": {"get": {"responses": {"200": {
                "description": "Example",
                "content": {"application/json": {"schema": {
                    "$ref": "https://unregistered.invalid/schema.json"
                }}},
            }}}}},
        }
        with patch("urllib.request.urlopen", side_effect=AssertionError("Network forbidden")):
            with self.assertRaises((ContractError, Unresolvable)):
                check_openapi_document(document, base_uri=(ROOT / "openapi.json").as_uri())
