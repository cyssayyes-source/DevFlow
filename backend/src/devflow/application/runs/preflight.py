"""Recheck the reviewed workspace, provider, catalog and tools just before creation."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Protocol

from contracts.validation import loads
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import RunCreationError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.tool_admission import is_tool_admissible_for_run
from devflow.tools.types import ToolDefinition, ToolRef


class PreflightReader(Protocol):
    def workspace(self, session_id: str) -> RunRow | None: ...
    def provider(self, config_id: str, version: int) -> RunRow | None: ...
    def catalog(self, artifact_id: str, owner_id: str) -> RunRow | None: ...
    def tool(self, tool_id: str, version: int, owner_id: str) -> RunRow | None: ...


def recheck(
    reader: PreflightReader,
    session_id: str,
    config: dict[str, Any],
    binding: ProviderBinding,
    supports_tool: Callable[[ToolRef, ToolDefinition], bool],
) -> None:
    workspace = reader.workspace(session_id)
    if (
        workspace is None
        or workspace["archived_at"] is not None
        or any(workspace[key] != config[key] for key in ("canonical_root", "root_identity"))
        or workspace["id"] != config["workspace_id"]
    ):
        raise RunCreationError("WORKSPACE_IDENTITY_CHANGED")
    provider = reader.provider(binding.config_id, binding.config_version)
    if provider is None or any(provider[key] != value for key, value in asdict(binding).items()):
        raise RunCreationError("PROVIDER_BINDING_REVOKED")
    ref = config["catalog"]["manifest_ref"]
    catalog = reader.catalog(ref["artifact_id"], config["catalog_owner_id"])
    if catalog is None or (catalog["content_hash"], catalog["size"], catalog["classification"]) != (
        ref["sha256"],
        ref["size_bytes"],
        ref["classification"],
    ):
        raise RunCreationError("TOOL_CATALOG_MISMATCH")
    for entry in config["tools"]:
        tool = entry["tool"]
        row = reader.tool(tool["tool_id"], tool["version"], config["catalog_owner_id"])
        if (
            row is None
            or loads(row["tool_ref"]) != tool
            or row["revision"] != entry["availability_revision"]
            or not is_tool_admissible_for_run(
                tool,
                loads(row["definition"]),
                availability_status=row["status"],
                capabilities=frozenset(config["capabilities"]),
                supports_tool=supports_tool,
            )
        ):
            raise RunCreationError("TOOL_AVAILABILITY_CHANGED")
