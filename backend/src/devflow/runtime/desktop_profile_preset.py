"""Pure construction of explicitly selected native desktop Run policies."""

from __future__ import annotations

from devflow.application.runs.desktop_presets import (
    AGENT_POLICY_ID as AGENT_POLICY_ID, COMPACTION_POLICY_ID as COMPACTION_POLICY_ID,
    LEGACY_POLICY_ID as LEGACY_POLICY_ID, LOGICAL_POLICY_ID as LOGICAL_POLICY_ID,
    POLICY_ID as POLICY_ID, agent_preset, freeze_desktop_profile, read_preset, require_model_choice,
)
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION as ATTEMPT_ADAPTER_VERSION
from devflow.runtime.native_catalog import InstalledNativeCatalog
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog
from devflow.tools.contracts import NativeReadBinding, ReadOperation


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
    preset = read_preset(policy_id)
    require_model_choice(binding, model_id, thinking, streaming)
    if any(type(item) is not NativeReadBinding or type(item.tool) is not bytes for item in catalog.bindings):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")
    if {item.operation for item in catalog.bindings} != set(_OPERATIONS):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")
    tools = catalog.tools
    if any(tools[operation]["tool_id"] != "native." + operation for operation in _OPERATIONS):
        raise AdmissionDenied("DESKTOP_PROFILE_CATALOG_INVALID")

    return freeze_desktop_profile(binding, model_id=model_id, thinking=thinking, streaming=streaming,
        catalog=catalog.snapshot, actor_tools=tuple((operation, tools[operation]) for operation in _OPERATIONS),
        preset=preset, adapter_version=ATTEMPT_ADAPTER_VERSION if preset.logical else ADAPTER_VERSION)


def build_desktop_agent_profile(
    binding: ProviderBinding, *, model_id: str, thinking: bool,
    streaming: bool, catalog: InstalledAgentCatalog, compaction: bool = False,
) -> FrozenRunProfile:
    """Freeze the combined logical policy without enabling tools or execution."""
    if (type(binding) is not ProviderBinding or type(catalog) is not InstalledAgentCatalog
            or type(compaction) is not bool):
        raise AdmissionDenied("DESKTOP_PROFILE_INVALID")
    require_model_choice(binding, model_id, thinking, streaming)
    tools = catalog.tools
    return freeze_desktop_profile(binding, model_id=model_id, thinking=thinking, streaming=streaming,
        catalog=catalog.snapshot, actor_tools=tuple((name, tools[name]) for name in sorted(tools)),
        preset=agent_preset(compaction), adapter_version=ATTEMPT_ADAPTER_VERSION)
