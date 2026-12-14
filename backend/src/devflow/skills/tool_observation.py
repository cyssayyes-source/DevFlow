"""Read-only Skill catalog handlers for the existing Observation/Tool Gateway."""

from __future__ import annotations

from typing import Any, cast

from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.native_types import NativeObservation
from devflow.tools.readonly import ReadOnlyLimits
from devflow.tools.validation import canonical_bytes
from devflow.skills.loader import SkillLoadError
from devflow.skills.loader import LocalSkillLoader


class SkillToolObservation:
    """Operate only on the catalog frozen for the owning Run."""

    def __init__(self, sources: AgentSourceService, identity: GraphIdentity, operation: str) -> None:
        if not isinstance(sources, AgentSourceService) or type(identity) is not GraphIdentity:
            raise TypeError("The original Agent source service and Run identity are required")
        if operation not in {"search_skills", "read_skill"}:
            raise ValueError("Unsupported Skill observation")
        self.sources, self.identity, self.operation = sources, identity, operation

    def observe(self, _workspace: Any, arguments: dict[str, Any], *, access_guard: Any,
                control: ExecutionControl, limits: ReadOnlyLimits) -> NativeObservation:
        if access_guard is None or not isinstance(arguments, dict):
            raise AdmissionDenied("SKILL_TOOL_REQUEST_INVALID")
        control.check()
        catalog = self.sources.load_run_skill_catalog(self.identity)
        if self.operation == "search_skills":
            projection = catalog.search(arguments["query"], limit=arguments.get("limit", 20))
            data = projection.document()
            truncated = projection.truncated
            evidence = {"operation": self.operation, "run_id": self.identity.run_id,
                "matches": len(projection.entries), "available_count": projection.available_count,
                "omitted_count": projection.omitted_count, "source_truncated": projection.source_truncated}
        else:
            skill_id = arguments["skill_id"]
            expected_hash = arguments["expected_definition_hash"]
            descriptor = next((item for snapshot in catalog.snapshots for item in snapshot.descriptors
                if item.skill_id == skill_id and item.status == "available"), None)
            if descriptor is None:
                raise WorkspaceError("SKILL_NOT_FOUND", "Skill is not in this Run's frozen catalog.")
            workspace_id = self._workspace_id()
            def current_source(source_id: str) -> LocalSkillLoader | None:
                return self.sources.skill_sources.loader_for(source_id, workspace_id=workspace_id)
            try:
                if "resource_path" not in arguments:
                    loaded = catalog.read(skill_id, expected_hash, current_source=current_source)
                    data = {"skill_id": descriptor.skill_id, "source_id": descriptor.source_id,
                        "name": descriptor.name, "definition_hash": descriptor.definition_hash,
                        "content_hash": loaded.content_hash, "content": loaded.content,
                        "size_bytes": loaded.size_bytes}
                    evidence = {"operation": self.operation, "run_id": self.identity.run_id,
                        "skill_id": descriptor.skill_id, "definition_hash": descriptor.definition_hash,
                        "content_hash": loaded.content_hash, "size_bytes": loaded.size_bytes}
                    truncated = False
                else:
                    loader = current_source(descriptor.source_id)
                    if loader is None:
                        raise SkillLoadError("SKILL_DISABLED")
                    if expected_hash != descriptor.definition_hash:
                        raise SkillLoadError("SKILL_CHANGED")
                    resource = loader.load_resource(descriptor, arguments["resource_path"],
                        start_line=arguments.get("start_line", 1), line_count=arguments.get("line_count", 200))
                    data = {"skill_id": descriptor.skill_id, "source_id": descriptor.source_id,
                        "name": descriptor.name, "definition_hash": descriptor.definition_hash,
                        "resource_path": resource.path, "content_hash": resource.content_hash,
                        "content": resource.content, "size_bytes": resource.size_bytes,
                        "start_line": resource.start_line, "end_line": resource.end_line,
                        "truncated": resource.truncated}
                    evidence = {"operation": self.operation, "run_id": self.identity.run_id,
                        "skill_id": descriptor.skill_id, "definition_hash": descriptor.definition_hash,
                        "resource_path": resource.path, "content_hash": resource.content_hash,
                        "size_bytes": resource.size_bytes, "start_line": resource.start_line,
                        "end_line": resource.end_line, "truncated": resource.truncated}
                    truncated = resource.truncated
            except SkillLoadError as error:
                code = str(error) if str(error).startswith("SKILL_") else "SKILL_READ_FAILED"
                raise WorkspaceError(code, "The frozen Skill content could not be read.") from error
        control.check()
        if len(canonical_bytes(data)) > min(limits.max_result_bytes, 220000):
            raise WorkspaceError("TOOL_RESULT_LIMIT", "Skill result exceeds the observation limit.")
        return NativeObservation(data, evidence, truncated)

    def _workspace_id(self) -> str:
        with self.sources.database.transaction() as tx:
            run = self.sources._run(tx, self.identity.run_id)
            self.sources._identity(run, self.identity)
            return cast(str, run["workspace_id"])
