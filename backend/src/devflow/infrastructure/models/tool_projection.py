"""Profile-bound lossless tool schema projection over preloaded schema artifacts."""

from __future__ import annotations

from copy import deepcopy
import hashlib
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from contracts.tools_v2 import validate_tool_fact
from contracts.validation import ContractError, validate
from devflow.runtime.ports.tools import SchemaRef, ToolDefinition
from devflow.tools.validation import canonical_bytes

from .documents import MODEL_SCHEMA_URI


class LoadedSchemaCatalog(Protocol):
    def compile(self, reference: SchemaRef) -> Draft202012Validator:
        """Verify immutable schema bytes loaded by the authorized caller."""
        ...


class FixedToolProjection:
    """Use C's bounded SchemaCatalog backed only by preloaded authorized bytes.

    C verifies catalog membership and projection artifact integrity separately.
    This verifier never discovers tools or enables generic Provider dispatch.
    """

    def __init__(self, profile: dict[str, Any], schemas: LoadedSchemaCatalog) -> None:
        validate(MODEL_SCHEMA_URI, profile, "ModelProfile")
        encoded = canonical_bytes(profile, 65536)
        self._profile_digest = hashlib.sha256(encoded).hexdigest()
        self._api_profile = profile["api_profile"]
        self._schemas = schemas

    @property
    def profile_digest(self) -> str:
        return self._profile_digest

    def project(self, provider_name: str, definition: ToolDefinition) -> dict[str, Any]:
        validate_tool_fact("ToolDefinition", definition)
        parameters = deepcopy(self._schemas.compile(definition["input_schema"]).schema)
        if type(parameters) is not dict or parameters.get("type") != "object":
            raise ContractError("Function arguments must be an object", "TOOL_SCHEMA_UNSUPPORTED")
        # These root annotations do not constrain instances; all constraints stay.
        parameters.pop("$id", None)
        parameters.pop("$schema", None)
        if self._api_profile == "openai.responses.v1":
            result = {"type": "function", "name": provider_name, "parameters": parameters, "strict": False}
            kind = "OpenAIFunctionProjection"
        else:
            result = {"type": "function", "function": {"name": provider_name, "parameters": parameters}}
            kind = "DeepSeekFunctionProjection"
        validate(MODEL_SCHEMA_URI, result, kind)
        canonical_bytes(result, 65536)
        return result

    def verify_projection(
        self, profile_digest: str, provider_name: str, definition: ToolDefinition,
        schema: dict[str, Any],
    ) -> bool:
        if profile_digest != self.profile_digest:
            return False
        expected = self.project(provider_name, definition)
        # Canonical bytes distinguish false from 0 and true from 1.
        return bool(canonical_bytes(schema, 65536) == canonical_bytes(expected, 65536))
