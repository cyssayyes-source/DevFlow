"""Pure construction of explicitly selected native desktop Run policies."""

from __future__ import annotations

from hashlib import sha256

from contracts.validation import validate
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION as ATTEMPT_ADAPTER_VERSION
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.runtime.execution_owner import GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.runtime.native_catalog import InstalledNativeCatalog
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.tools.types import ToolCatalogSnapshot, ToolRef
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.contracts import NativeReadBinding, ReadOperation
from devflow.tools.validation import canonical_bytes


LEGACY_POLICY_ID = "desktop-readonly-v1"
POLICY_ID = "desktop-readonly-v2"
LOGICAL_POLICY_ID = "desktop-readonly-logical-v1"
AGENT_POLICY_ID = "desktop-agent-logical-v1"
COMPACTION_POLICY_ID = "desktop-agent-compaction-v1"
_OPERATIONS: tuple[ReadOperation, ...] = ("list_files", "read_file", "search_text")


def build_desktop_read_profile(
    binding: ProviderBinding, *, model_id: str, thinking: bool,
    streaming: bool, catalog: InstalledNativeCatalog, policy_id: str = POLICY_ID,
) -> FrozenRunProfile:
    """Freeze one config version's choice; the registry enforces its uniqueness.

    Catalog references are supplied by trusted composition. This function neither
    installs/enables tools nor obtains credentials or grants Run execution.
    """
    if (type(binding) is not ProviderBinding or type(catalog) is not InstalledNativeCatalog or type(catalog.bindings) is not tuple
            or len(catalog.bindings) != len(_OPERATIONS) or type(catalog._snapshot) is not bytes):
        raise AdmissionDenied("DESKTOP_PROFILE_INVALID")
    if type(policy_id) is not str or policy_id not in {LEGACY_POLICY_ID, POLICY_ID, LOGICAL_POLICY_ID}:
        raise AdmissionDenied("DESKTOP_PROFILE_PRESET_CHANGED")
    graph_version, state_version = ((GRAPH_VERSION, STATE_SCHEMA_VERSION) if policy_id == LEGACY_POLICY_ID else
        (CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION))
    logical = policy_id == LOGICAL_POLICY_ID
    if logical:
        graph_version, state_version = LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
    _model_choice(binding, model_id, thinking, streaming)
    if any(type(item) is not NativeReadBinding or type(item.tool) is not bytes for item in catalog.bindings):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")
    if {item.operation for item in catalog.bindings} != set(_OPERATIONS):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")
    tools = catalog.tools
    if any(tools[operation]["tool_id"] != "native." + operation for operation in _OPERATIONS):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")

    return _build_profile(binding, model_id=model_id, thinking=thinking, streaming=streaming,
        catalog=catalog.snapshot, actor_tools=tuple((operation, tools[operation]) for operation in _OPERATIONS),
        capabilities=frozenset({"workspace_read"}), policy_id=policy_id, logical=logical,
        graph_version=graph_version, state_version=state_version, profile_prefix="desktop_")


def build_desktop_agent_profile(
    binding: ProviderBinding, *, model_id: str, thinking: bool,
    streaming: bool, catalog: InstalledAgentCatalog, compaction: bool = False,
) -> FrozenRunProfile:
    """Freeze the combined logical policy without enabling tools or execution."""
    if (type(binding) is not ProviderBinding or type(catalog) is not InstalledAgentCatalog
            or type(compaction) is not bool):
        raise AdmissionDenied("DESKTOP_PROFILE_INVALID")
    _model_choice(binding, model_id, thinking, streaming)
    tools = catalog.tools
    return _build_profile(binding, model_id=model_id, thinking=thinking, streaming=streaming,
        catalog=catalog.snapshot, actor_tools=tuple((name, tools[name]) for name in sorted(tools)),
        capabilities=frozenset({"workspace_read", "workspace_write", "process_execute"}),
        policy_id=COMPACTION_POLICY_ID if compaction else AGENT_POLICY_ID, logical=True,
        graph_version=FALLBACK_GRAPH_VERSION if compaction else LOGICAL_RUN_GRAPH_VERSION,
        state_version=FALLBACK_STATE_VERSION if compaction else LOGICAL_RUN_STATE_VERSION,
        profile_prefix="desktop_agent_", compaction_policy=CompactionPolicy() if compaction else None)


def _model_choice(binding: ProviderBinding, model_id: str, thinking: bool, streaming: bool) -> None:
    if type(model_id) is not str or type(thinking) is not bool or type(streaming) is not bool:
        raise AdmissionDenied("DESKTOP_MODEL_CHOICE_INVALID")
    validate("common.schema.json", model_id, "ModelId", version=2)
    if thinking and binding.provider_id != "deepseek":
        raise AdmissionDenied("DESKTOP_MODEL_THINKING_UNSUPPORTED")


def _build_profile(binding: ProviderBinding, *, model_id: str, thinking: bool, streaming: bool,
        catalog: ToolCatalogSnapshot, actor_tools: tuple[tuple[str, ToolRef], ...],
        capabilities: frozenset[str], policy_id: str, logical: bool, graph_version: str,
        state_version: int, profile_prefix: str,
        compaction_policy: CompactionPolicy | None = None) -> FrozenRunProfile:

    model_profile = {
        "provider_id": binding.provider_id, "model_id": model_id,
        "api_profile": binding.api_profile, "config_version": binding.config_version,
        "adapter_version": ATTEMPT_ADAPTER_VERSION if logical else ADAPTER_VERSION, "capability_version": policy_id,
    }
    return FrozenRunProfile.create(
        profile_id=profile_prefix + sha256(binding.config_id.encode("utf-8")).hexdigest(),
        profile_version=binding.config_version, provider_binding=binding,
        model_binding=ModelBinding(binding.endpoint, binding.credential_ref, model_profile,
                                   thinking=thinking),
        catalog=catalog, actor_tools=actor_tools,
        capabilities=capabilities, graph_version=graph_version,
        state_schema_version=state_version, max_tool_calls=4, max_output_tokens=4096,
        timeout_seconds=60, streaming=streaming,
        capacity=CapacityPolicy(context_tokens=32768, input_limit_tokens=24576,
            max_output_tokens=4096, margin_tokens=1024),
        estimate_policy=ByteEstimatePolicy(profile_sha256=sha256(canonical_bytes(model_profile)).hexdigest(),
            version="desktop-byte-estimate-v1", tokens_per_byte=1, request_overhead_tokens=1024,
            message_overhead_tokens=32, tool_overhead_tokens=64),
        requirements=PlanRequirements(goal_ids=frozenset({"original_request"}),
            acceptance=(AcceptanceCriterion("request_addressed", "semantic", "original_request"),),
            constraints=frozenset(), available_capabilities=capabilities, max_steps=8),
        loop_policy=None if logical else LoopPolicy(policy_id=policy_id, version=1, max_events=128,
            max_step_rounds=8, max_no_progress=3, max_replans=4, max_repeated_questions=3,
            max_approval_refreshes=3, max_report_revisions=3),
        compaction_policy=compaction_policy,
    )
