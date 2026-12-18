"""Pure construction of explicitly selected native desktop Run policies."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from contracts.validation import validate
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.execution_profiles import GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.ports import CapacityPolicy
from devflow.tools.types import ToolCatalogSnapshot, ToolRef
from devflow.tools.validation import canonical_bytes

LEGACY_POLICY_ID = "desktop-readonly-v1"
POLICY_ID = "desktop-readonly-v2"
LOGICAL_POLICY_ID = "desktop-readonly-logical-v1"
AGENT_POLICY_ID = "desktop-agent-logical-v1"
COMPACTION_POLICY_ID = "desktop-agent-compaction-v1"


def require_model_choice(binding: ProviderBinding, model_id: str, thinking: bool, streaming: bool) -> None:
    if type(model_id) is not str or type(thinking) is not bool or type(streaming) is not bool:
        raise AdmissionDenied("DESKTOP_MODEL_CHOICE_INVALID")
    validate("common.schema.json", model_id, "ModelId", version=2)
    if thinking and binding.provider_id != "deepseek":
        raise AdmissionDenied("DESKTOP_MODEL_THINKING_UNSUPPORTED")


@dataclass(frozen=True, slots=True)
class DesktopPreset:
    policy_id: str
    graph_version: str
    state_version: int
    logical: bool
    agent: bool


def read_preset(policy_id: str) -> DesktopPreset:
    if type(policy_id) is str:
        if policy_id == LEGACY_POLICY_ID:
            return DesktopPreset(policy_id, GRAPH_VERSION, STATE_SCHEMA_VERSION, False, False)
        if policy_id == POLICY_ID:
            return DesktopPreset(policy_id, CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION, False, False)
        if policy_id == LOGICAL_POLICY_ID:
            return DesktopPreset(policy_id, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, True, False)
    raise AdmissionDenied("DESKTOP_PROFILE_PRESET_CHANGED")


def agent_preset(compaction: bool) -> DesktopPreset:
    if compaction:
        return DesktopPreset(COMPACTION_POLICY_ID, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, True, True)
    return DesktopPreset(AGENT_POLICY_ID, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, True, True)


def freeze_desktop_profile(
    binding: ProviderBinding,
    *,
    model_id: str,
    thinking: bool,
    streaming: bool,
    catalog: ToolCatalogSnapshot,
    actor_tools: tuple[tuple[str, ToolRef], ...],
    preset: DesktopPreset,
    adapter_version: str,
) -> FrozenRunProfile:
    """Freeze trusted catalog references with the selected graph and limits."""
    policy_id = preset.policy_id
    capabilities = (
        frozenset({"workspace_read", "workspace_write", "process_execute"})
        if preset.agent
        else frozenset({"workspace_read"})
    )
    profile_prefix = "desktop_agent_" if preset.agent else "desktop_"
    model_profile = {
        "provider_id": binding.provider_id,
        "model_id": model_id,
        "api_profile": binding.api_profile,
        "config_version": binding.config_version,
        "adapter_version": adapter_version,
        "capability_version": policy_id,
    }
    return FrozenRunProfile.create(
        profile_id=profile_prefix + sha256(binding.config_id.encode("utf-8")).hexdigest(),
        profile_version=binding.config_version,
        provider_binding=binding,
        model_binding=ModelBinding(binding.endpoint, binding.credential_ref, model_profile, thinking=thinking),
        catalog=catalog,
        actor_tools=actor_tools,
        capabilities=capabilities,
        graph_version=preset.graph_version,
        state_schema_version=preset.state_version,
        max_tool_calls=4,
        max_output_tokens=4096,
        timeout_seconds=60,
        streaming=streaming,
        capacity=CapacityPolicy(
            context_tokens=32768, input_limit_tokens=24576, max_output_tokens=4096, margin_tokens=1024
        ),
        estimate_policy=ByteEstimatePolicy(
            profile_sha256=sha256(canonical_bytes(model_profile)).hexdigest(),
            version="desktop-byte-estimate-v1",
            tokens_per_byte=1,
            request_overhead_tokens=1024,
            message_overhead_tokens=32,
            tool_overhead_tokens=64,
        ),
        requirements=PlanRequirements(
            goal_ids=frozenset({"original_request"}),
            acceptance=(AcceptanceCriterion("request_addressed", "semantic", "original_request"),),
            constraints=frozenset(),
            available_capabilities=capabilities,
            max_steps=8,
        ),
        loop_policy=None
        if preset.logical
        else LoopPolicy(
            policy_id=policy_id,
            version=1,
            max_events=128,
            max_step_rounds=8,
            max_no_progress=3,
            max_replans=4,
            max_repeated_questions=3,
            max_approval_refreshes=3,
            max_report_revisions=3,
        ),
        compaction_policy=CompactionPolicy() if policy_id == COMPACTION_POLICY_ID else None,
    )
