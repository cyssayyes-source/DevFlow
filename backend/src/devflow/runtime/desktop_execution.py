"""Opt-in desktop execution from already reviewed, persisted local profiles."""

from __future__ import annotations

from dataclasses import dataclass

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.execution_profiles import require_execution_profile
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.application.skills.ports import SkillCatalogSource
from devflow.application.workspace_protection.service import WorkspaceProtectionService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_profiles import DesktopProfileRegistry
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.health import HealthGate
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog, NativeAgentCatalog
from devflow.runtime.native_catalog import InstalledNativeCatalog, NativeReadCatalog
from devflow.runtime.observation_bindings import ObservationBinding
from devflow.runtime.patches import NativePatchBinding
from devflow.runtime.processes import NativeProcessBinding
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.tools.contracts import NativeReadBinding
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes

from contracts.validation import loads


@dataclass(frozen=True, slots=True)
class DesktopExecutionOptions:
    """Trusted Python configuration, never parsed from renderer or handshake data.

    Profiles and tool definitions must already be registered in this data domain.
    This object neither registers configuration nor conveys a per-Run grant.
    """

    profiles: TrustedRunProfiles
    bindings: tuple[NativeReadBinding, ...]
    projection_policy: ApprovalRedactionPolicy
    model_protocol: ModelProtocol = ModelProtocol.GENERIC_V2
    agent_catalog: InstalledAgentCatalog | None = None

    def __post_init__(self) -> None:
        if (type(self.profiles) is not TrustedRunProfiles or not 0 <= len(self.profiles.profiles) <= 64
                or type(self.bindings) is not tuple or len(self.bindings) > 128
                or any(type(binding) is not NativeReadBinding for binding in self.bindings)
                or type(self.projection_policy) is not ApprovalRedactionPolicy
                or type(self.model_protocol) is not ModelProtocol
                or self.model_protocol not in (ModelProtocol.GENERIC_V2, ModelProtocol.ATTEMPT_V1)):
            raise ValueError("Explicit bounded desktop execution configuration is required")
        if self.agent_catalog is not None and (type(self.agent_catalog) is not InstalledAgentCatalog
                or self.model_protocol != ModelProtocol.ATTEMPT_V1
                or self.bindings != self.agent_catalog.bindings):
            raise ValueError("The original logical agent catalog and read bindings are required")


@dataclass(frozen=True, slots=True)
class DesktopExecution:
    owner: AgentExecutionOwner
    intents: RunCreationIntentService
    shutdown: ExecutionShutdown
    protection: WorkspaceProtectionService


def require_execution_metadata(
    options: DesktopExecutionOptions, *, database: SqliteDatabase, health: HealthGate,
    lease: DataDirectoryLease, store: LocalArtifactStore, protection: WorkspaceProtectionService,
    configurations: SqliteProviderConfigurations, skill_sources: SkillCatalogSource,
    profile_registry: DesktopProfileRegistry | None,
) -> SqliteToolMetadata:
    """Verify all registered profiles and bindings before registering a backend owner."""
    if type(options) is not DesktopExecutionOptions:
        raise TypeError("Trusted desktop execution options are required")
    if not configurations.uses_database(database):
        raise ValueError("Provider configurations require the original desktop database")
    if not skill_sources.uses_database(database):
        raise ValueError("Skill sources require the original desktop database")
    if protection is None:
        raise TypeError("Workspace protection service is required")
    logical = options.model_protocol == ModelProtocol.ATTEMPT_V1
    agent_catalog = options.agent_catalog
    if profile_registry is not None:
        if (type(profile_registry) is not DesktopProfileRegistry
                or profile_registry.database is not database or profile_registry.health is not health
                or profile_registry.lease is not lease or profile_registry.catalog.bindings != options.bindings
                or (type(profile_registry.catalog) is not InstalledNativeCatalog if agent_catalog is None
                    else profile_registry.catalog != agent_catalog)
                or profile_registry.logical != logical
                or profile_registry.snapshot() != options.profiles):
            raise ValueError("The original registry and initial profile snapshot are required")
    elif not options.profiles.profiles:
        raise ValueError("Empty profiles require an original dynamic registry")
    metadata = (NativeReadCatalog(database, store).metadata if agent_catalog is None
                else NativeAgentCatalog(database, store).metadata)
    registry = ToolRegistry(metadata.read_artifact, metadata.availability)
    bindings: dict[bytes, NativeReadBinding | NativePatchBinding | NativeProcessBinding | ObservationBinding] = {
        canonical_bytes(loads(binding.tool)): binding for binding in options.bindings}
    if len(bindings) != len(options.bindings):
        raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
    capabilities = {"workspace_read"}
    if agent_catalog is not None:
        additional: tuple[NativePatchBinding | NativeProcessBinding | ObservationBinding, ...] = (
            agent_catalog.patch_binding, agent_catalog.process_binding,
            *agent_catalog.text_bindings, *agent_catalog.observation_bindings, *agent_catalog.index_bindings,
            *agent_catalog.skill_bindings)
        for extra_binding in additional:
            bindings[canonical_bytes(loads(extra_binding.tool))] = extra_binding
        capabilities.update(("workspace_write", "process_execute"))
    for profile in options.profiles.profiles:
        value = require_execution_profile(
            profile, logical=logical, capabilities=capabilities,
            require_current=configurations.require_current,
            expected_catalog=None if agent_catalog is None else agent_catalog.snapshot,
        )
        model = value["model_binding"]["profile"]
        selection = {key: model[key] for key in ("provider_id", "model_id", "api_profile")}
        selection["configuration_ref"] = value["provider_binding"]["config_id"]
        if options.profiles.select(selection) != profile:
            raise AdmissionDenied("RUN_PROFILE_AMBIGUOUS")
        for entry in value["actor_tools"]:
            tool = entry["tool"]
            binding = bindings.get(canonical_bytes(tool))
            if binding is None:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_UNAVAILABLE")
            registry.register(tool)
            definition = registry.resolve(value["tool_catalog"], tool)
            if definition["origin"] != {"kind": "native", "handler_key": binding.handler_key,
                    "implementation_digest": binding.implementation_digest}:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
    return metadata
