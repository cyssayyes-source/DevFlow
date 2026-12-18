"""Immutable Run presets supplied only by the trusted composition root."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
import re
from typing import Any, cast

from contracts.logical_run_v1 import CONTRACT_VERSION as LOGICAL_RUN_CONTRACT, SCHEMA_URI as LOGICAL_RUN_SCHEMA
from contracts.validation import loads, validate
from devflow.agent.documents.agent import decode_agent_document, encode_agent_document
from devflow.agent.decisions import LoopPolicy, PlanRequirements
from devflow.agent.role_instructions import role_instruction
from devflow.context.documents import encode_context_document
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.compaction_instruction import compaction_instruction
from devflow.application.models.documents import MODEL_SCHEMA_URI, validate_model_binding
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.agent.state.versions import COMPACTION_GRAPHS
from devflow.application.common.errors import AdmissionDenied, RunCreationError
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.context.ports import CapacityPolicy, Role
from devflow.application.common.credentials import ProviderBinding
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.agent.state.role_preparation import ROLE_PREPARATION_GRAPH_VERSION
from devflow.tools.types import ToolCatalogSnapshot, ToolRef
from devflow.tools.validation import canonical_bytes, validate_harness


MAX_PROFILE_BYTES = 1_048_576
_ROLES: tuple[Role, ...] = ("planner", "actor", "evaluator", "reporter")
_FIELDS = frozenset({
    "version", "profile_id", "profile_version", "provider_binding", "model_binding",
    "tool_catalog", "actor_tools", "capabilities", "graph_version", "state_schema_version",
    "max_tool_calls", "max_output_tokens", "timeout_seconds", "streaming", "capacity",
    "estimate_policy", "requirements", "loop_policy", "role_instructions",
})
_LOGICAL_GRAPHS = frozenset({LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION,
                            *(graph for graph, _ in COMPACTION_GRAPHS)})


def _require(condition: bool) -> None:
    if not condition:
        raise AdmissionDenied("RUN_PROFILE_INVALID")


def _integer(value: Any, minimum: int, maximum: int) -> None:
    _require(type(value) is int and minimum <= value <= maximum)


def _exact_numbers(value: Any) -> None:
    if type(value) is float:
        raise AdmissionDenied("RUN_PROFILE_INVALID")
    if type(value) is dict:
        for item in value.values():
            _exact_numbers(item)
    elif type(value) is list:
        for item in value:
            _exact_numbers(item)


def _instructions() -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for role in _ROLES:
        instruction = role_instruction(role)
        result[role] = {"version": instruction.version, "sha256": instruction.sha256,
                        "expected_schema": instruction.expected_schema}
    return result


def _compaction_instruction() -> dict[str, str]:
    instruction = compaction_instruction()
    return {"version": instruction.version, "sha256": instruction.sha256}


def _model_selection(value: Any) -> dict[str, Any]:
    try:
        _require(isinstance(value, Mapping))
        document = loads(canonical_bytes(dict(value), MAX_PROFILE_BYTES))
        validate("api.schema.json", document, "ModelConfig", version=2)
        if "configuration_ref" not in document:
            raise AdmissionDenied("RUN_PROFILE_CONFIGURATION_REQUIRED")
        return cast(dict[str, Any], document)
    except AdmissionDenied:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise AdmissionDenied("RUN_PROFILE_SELECTION_INVALID") from exc


def _selection(document: dict[str, Any]) -> dict[str, Any]:
    model = document["model_binding"]["profile"]
    return {key: model[key] for key in ("provider_id", "model_id", "api_profile")} | {
        "configuration_ref": document["provider_binding"]["config_id"],
    }


@dataclass(frozen=True, slots=True)
class FrozenRunProfile:
    """Canonical references and policy, not a credential or execution grant."""

    content: bytes

    def __post_init__(self) -> None:
        self.document()

    @classmethod
    def create(
        cls, *, profile_id: str, profile_version: int, provider_binding: ProviderBinding,
        model_binding: ModelBinding, catalog: ToolCatalogSnapshot,
        actor_tools: tuple[tuple[str, ToolRef], ...], capabilities: frozenset[str],
        graph_version: str, state_schema_version: int, max_tool_calls: int,
        max_output_tokens: int, timeout_seconds: int, streaming: bool,
        capacity: CapacityPolicy, estimate_policy: ByteEstimatePolicy,
        requirements: PlanRequirements, loop_policy: LoopPolicy | None,
        compaction_policy: CompactionPolicy | None = None,
    ) -> FrozenRunProfile:
        """Explicit compaction selects v3; the original v1/v2 choices remain fixed."""
        try:
            _require(type(provider_binding) is ProviderBinding and type(model_binding) is ModelBinding)
            _require(type(capacity) is CapacityPolicy and type(estimate_policy) is ByteEstimatePolicy)
            _require(type(requirements) is PlanRequirements)
            _require(loop_policy is None or type(loop_policy) is LoopPolicy)
            _require(compaction_policy is None or type(compaction_policy) is CompactionPolicy)
            _require(compaction_policy is None or loop_policy is None)
            _require(type(capabilities) is frozenset and len(capabilities) <= 1024)
            _require(all(type(item) is str for item in capabilities))
            _require(type(actor_tools) is tuple and len(actor_tools) <= 128)
            _require(all(type(item) is tuple and len(item) == 2 for item in actor_tools))
            return cls(canonical_bytes({
                "version": 3 if compaction_policy is not None else 2 if loop_policy is None else 1,
                "profile_id": profile_id, "profile_version": profile_version,
                "provider_binding": asdict(provider_binding), "model_binding": asdict(model_binding),
                "tool_catalog": catalog,
                "actor_tools": [{"provider_name": name, "tool": tool} for name, tool in actor_tools],
                "capabilities": sorted(capabilities), "graph_version": graph_version,
                "state_schema_version": state_schema_version, "max_tool_calls": max_tool_calls,
                "max_output_tokens": max_output_tokens, "timeout_seconds": timeout_seconds,
                "streaming": streaming, "capacity": asdict(capacity),
                "estimate_policy": asdict(estimate_policy),
                "requirements": loads(encode_agent_document(requirements)),
                **({"loop_policy": loads(encode_agent_document(loop_policy))} if loop_policy is not None else {}),
                **({"compaction_policy": asdict(compaction_policy)} if compaction_policy is not None else {}),
                **({"compaction_instruction": _compaction_instruction()} if compaction_policy is not None else {}),
                "role_instructions": _instructions(),
            }, MAX_PROFILE_BYTES))
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise AdmissionDenied("RUN_PROFILE_INVALID") from exc

    def document(self) -> dict[str, Any]:
        """Return a fresh historical value; current instruction checks are explicit."""
        try:
            _require(type(self.content) is bytes and 0 < len(self.content) <= MAX_PROFILE_BYTES)
            value = loads(self.content)
            _require(type(value) is dict)
            _integer(value.get("version"), 1, 3)
            fields = _FIELDS if value["version"] == 1 else _FIELDS - {"loop_policy"}
            if value["version"] == 3:
                fields = fields | {"compaction_policy", "compaction_instruction"}
            _require(set(value) == fields)
            _require(canonical_bytes(value, MAX_PROFILE_BYTES) == self.content)
            _exact_numbers(value)
            for name in ("profile_id", "graph_version"):
                validate("common.schema.json", value[name], "Id", version=2)
            for name in ("profile_version", "state_schema_version"):
                _integer(value[name], 1, 9_007_199_254_740_991)
            _integer(value["max_tool_calls"], 1, 128)
            _integer(value["max_output_tokens"], 1, 1_048_576)
            _integer(value["timeout_seconds"], 1, 3600)
            _require(type(value["streaming"]) is bool)
            trusted = ProviderBinding(**value["provider_binding"])
            model = ModelBinding(**value["model_binding"])
            validate_model_binding(model)
            if value["version"] in {2, 3}:
                expected = ((FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION) if value["version"] == 3 else
                            (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION))
                _require((value["graph_version"], value["state_schema_version"]) == expected
                         and model.profile["adapter_version"] == "langchain_attempt_v1")
            else:
                _require(value["graph_version"] not in _LOGICAL_GRAPHS)
            if value["version"] == 3:
                _require(CompactionPolicy.from_document(value["compaction_policy"]).document() == value["compaction_policy"])
                instruction = value["compaction_instruction"]
                _require(type(instruction) is dict and set(instruction) == {"version", "sha256"})
                _require(type(instruction["version"]) is str and 0 < len(instruction["version"]) <= 128
                         and bool(instruction["version"].strip()))
                _require(type(instruction["sha256"]) is str
                         and re.fullmatch(r"[0-9a-f]{64}", instruction["sha256"]) is not None)
            _require(asdict(trusted) == value["provider_binding"] and asdict(model) == value["model_binding"])
            _require(trusted.purpose == "generation" and trusted.trusted_local_development is False)
            _require(model.endpoint == trusted.endpoint and model.credential_ref == trusted.credential_ref)
            _require(all(model.profile[key] == getattr(trusted, key)
                         for key in ("provider_id", "api_profile", "config_version")))
            validate("api.schema.json", _selection(value), "ModelConfig", version=2)
            capacity = CapacityPolicy(**value["capacity"])
            encode_context_document("CapacityPolicy", capacity)
            _require(asdict(capacity) == value["capacity"])
            policy = ByteEstimatePolicy(**value["estimate_policy"])
            _require(asdict(policy) == value["estimate_policy"])
            _require(policy.profile_sha256 == sha256(canonical_bytes(model.profile)).hexdigest())
            _require(value["max_output_tokens"] <= capacity.max_output_tokens)
            validate_harness("ToolCatalogSnapshot", value["tool_catalog"])
            capabilities = value["capabilities"]
            _require(type(capabilities) is list and len(capabilities) <= 1024)
            _require(all(type(item) is str for item in capabilities))
            _require(capabilities == sorted(set(capabilities)))
            for capability in capabilities:
                validate("common.schema.json", capability, "Id", version=2)
            requirements = decode_agent_document(canonical_bytes(value["requirements"]), expected_type=PlanRequirements)
            _require(loads(encode_agent_document(requirements)) == value["requirements"])
            if value["version"] == 1:
                loop = decode_agent_document(canonical_bytes(value["loop_policy"]), expected_type=LoopPolicy)
                _require(loads(encode_agent_document(loop)) == value["loop_policy"])
            _require(requirements.available_capabilities <= frozenset(capabilities))
            self._tools(value["actor_tools"], model.profile["api_profile"])
            instructions = value["role_instructions"]
            _require(type(instructions) is dict and set(instructions) == set(_ROLES))
            for instruction in instructions.values():
                _require(type(instruction) is dict and set(instruction) == {"version", "sha256", "expected_schema"})
                for name, maximum in (("version", 128), ("expected_schema", 512)):
                    text = instruction[name]
                    _require(type(text) is str and bool(text.strip()) and len(text) <= maximum)
                _require(type(instruction["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", instruction["sha256"]) is not None)
            return cast(dict[str, Any], value)
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise AdmissionDenied("RUN_PROFILE_INVALID") from exc

    @classmethod
    def from_run_configuration(cls, configuration: Mapping[str, Any]) -> FrozenRunProfile:
        """Rebuild the persisted immutable profile and verify all Run bindings."""
        if "runtime_profile" not in configuration:
            raise RunCreationError("RUN_PROFILE_REQUIRED")
        profile = cls(canonical_bytes(configuration["runtime_profile"]))
        value = profile.document()
        if (profile.sha256 != configuration.get("runtime_profile_hash")
                or value["provider_binding"] != configuration["provider_binding"]
                or value["tool_catalog"] != configuration["catalog"]
                or any(value[key] != configuration[key]
                       for key in ("graph_version", "state_schema_version", "capabilities"))
                or any(entry["tool"] not in [item["tool"] for item in configuration["tools"]]
                       for entry in value["actor_tools"])):
            raise RunCreationError("RUN_PROFILE_MISMATCH")
        profile.check_request({
            "model": configuration["model"],
            "execution_mode": configuration["execution_mode"],
            **({"contract_version": LOGICAL_RUN_CONTRACT, "execution_limits": configuration["execution_limits"]}
               if configuration["schema_version"] == 2
               else {"budget": configuration["budget"]}),
        })
        return profile

    @staticmethod
    def _tools(entries: Any, api_profile: str) -> None:
        _require(type(entries) is list and len(entries) <= 128)
        names: set[str] = set()
        tools: set[str] = set()
        for entry in entries:
            _require(type(entry) is dict and set(entry) == {"provider_name", "tool"})
            name, tool = entry["provider_name"], entry["tool"]
            # Use the same projection schema as FixedToolProjection, including its name rules.
            if api_profile == "openai.responses.v1":
                validate(MODEL_SCHEMA_URI, {"type": "function", "name": name,
                    "parameters": {}, "strict": False}, "OpenAIFunctionProjection")
            else:
                validate(MODEL_SCHEMA_URI, {"type": "function", "function": {
                    "name": name, "parameters": {}}}, "DeepSeekFunctionProjection")
            validate_harness("ToolRef", tool)
            _require(name not in names and tool["tool_id"] not in tools)
            names.add(name)
            tools.add(tool["tool_id"])

    @property
    def sha256(self) -> str:
        return sha256(self.content).hexdigest()

    def require_current_instructions(self) -> None:
        value = self.document()
        if (value["role_instructions"] != _instructions() or value["version"] == 3
                and value["compaction_instruction"] != _compaction_instruction()):
            raise AdmissionDenied("RUN_PROFILE_INSTRUCTIONS_CHANGED")

    def check_request(self, request: Mapping[str, Any]) -> None:
        """Check the creation selection, including persisted configurations without text."""
        value = self.document()
        try:
            selection = _model_selection(request["model"])
            if value["version"] in {2, 3}:
                _require(request.get("contract_version") == LOGICAL_RUN_CONTRACT and "budget" not in request)
                limits = request["execution_limits"]
                validate(LOGICAL_RUN_SCHEMA, limits, "LogicalRunLimits")
                _integer(limits["max_loops"], 1, 9_007_199_254_740_991)
            else:
                _require("contract_version" not in request and "execution_limits" not in request)
                budget = loads(canonical_bytes(request["budget"]))
                validate("api.schema.json", budget, "BudgetLimits", version=2)
                _exact_numbers(budget)
                if budget["max_output_tokens_per_attempt"] < value["max_output_tokens"]:
                    raise AdmissionDenied("RUN_PROFILE_OUTPUT_BUDGET_EXCEEDED")
            if request["execution_mode"] != "controlled_local" or selection != _selection(value):
                raise AdmissionDenied("RUN_PROFILE_SELECTION_MISMATCH")
        except AdmissionDenied:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise AdmissionDenied("RUN_PROFILE_REQUEST_INVALID") from exc

    def check_creation(
        self, request: Mapping[str, Any], *, binding: ProviderBinding,
        catalog: ToolCatalogSnapshot, graph_version: str, state_schema_version: int,
        capabilities: frozenset[str],
    ) -> None:
        self.check_request(request)
        value = self.document()
        if (type(binding) is not ProviderBinding or type(capabilities) is not frozenset
                or type(state_schema_version) is not int or asdict(binding) != value["provider_binding"]
                or canonical_bytes(catalog) != canonical_bytes(value["tool_catalog"])
                or graph_version != value["graph_version"] or state_schema_version != value["state_schema_version"]
                or capabilities != frozenset(value["capabilities"])):
            raise AdmissionDenied("RUN_PROFILE_CREATION_MISMATCH")


@dataclass(frozen=True, slots=True)
class TrustedRunProfiles:
    """Explicit local choices; neither missing selection nor list order selects a default."""

    profiles: tuple[FrozenRunProfile, ...]

    def __post_init__(self) -> None:
        _require(type(self.profiles) is tuple and len(self.profiles) <= 1024)
        for profile in self.profiles:
            _require(type(profile) is FrozenRunProfile)
            profile.document()

    def select(self, model_selection: Mapping[str, Any]) -> FrozenRunProfile:
        selected = _model_selection(model_selection)
        matches = tuple(profile for profile in self.profiles if _selection(profile.document()) == selected)
        if not matches:
            raise AdmissionDenied("RUN_PROFILE_UNAVAILABLE")
        if len(matches) != 1:
            raise AdmissionDenied("RUN_PROFILE_AMBIGUOUS")
        matches[0].require_current_instructions()
        return matches[0]
