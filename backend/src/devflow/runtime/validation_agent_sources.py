"""Original Agent sources with immutable workspace acceptance selections."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from devflow.context.working_memory import FORMAT
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.application.skills.ports import SkillCatalogSource
from devflow.application.tool_execution.validation import selector_arguments
from devflow.runtime.agent_sources import AgentSourceService
from devflow.agent.state.ports import GraphIdentity
from devflow.context.ports import Role
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies


class ValidationAgentSources(AgentSourceService):
    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 catalog: SqliteToolMetadata, validation_policies: WorkspaceValidationPolicies,
                 skill_sources: SkillCatalogSource,
                 experiences: WorkspaceExperienceSource | None = None) -> None:
        if validation_policies.scheduler is not scheduler or validation_policies.store is not store:
            raise ValueError("Validation requires the original context store")
        super().__init__(scheduler, store, catalog=catalog, skill_sources=skill_sources, experiences=experiences)
        self.validation_policies = validation_policies

    def _state(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request_id: str,
               role: Role, step_id: str | None, now: datetime, *,
               preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
               state_format: str = FORMAT, excluding_assembly: str | None = None) -> dict[str, Any]:
        state = super()._state(tx, identity, request_id, role, step_id, now, preparation_check=preparation_check,
                               state_format=state_format, excluding_assembly=excluding_assembly)
        frozen = self.validation_policies.frozen_for(tx, identity.run_id)
        if frozen is not None and frozen.scopes:
            state["required_validation"] = {"policy_sha256": frozen.policy_sha256,
                "tool": "execute_process", "command_kind": "frozen_unittest_selector",
                "execution": "original_report_runner_after_process_approval",
                "scopes": [{"scope_id": scope.selection.scope_id,
                    "arguments": selector_arguments(scope)} for scope in frozen.scopes]}
        return state
