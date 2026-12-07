"""Official SDK discovery and reserved dispatch over a separately trusted transport.

No transport is opened or server started here. Bootstrap must supply streams
whose endpoint, byte limits, target identity and lifecycle have been verified.
This component is not an enabled stdio/HTTP transport profile.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from typing import Any, AsyncIterator, Callable, cast

from mcp import ClientSession, types
from mcp.shared._stream_protocols import ReadStream, WriteStream
from mcp.shared.message import SessionMessage

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import AdapterResult, McpOrigin, ReservedInvocation, ToolRef
from devflow.tools.executor import ExecutionControl
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import ArtifactReader, SchemaCatalog, canonical_bytes, digest, read_artifact, validate_harness


SDK_VERSION = "2.3.0"


@dataclass(frozen=True, slots=True)
class McpProfile:
    server_id: str
    profile_digest: str
    protocol_version: str
    timeout_seconds: int = 10
    max_tools: int = 128
    max_pages: int = 16
    max_listing_bytes: int = 1048576

    def __post_init__(self) -> None:
        validate_harness("McpOrigin", {"kind": "mcp", "server_id": self.server_id,
            "server_profile_digest": self.profile_digest, "remote_tool_name": "probe"})
        if (self.protocol_version != "2025-11-25"
                or any(type(value) is not int or not 1 <= value <= maximum for value, maximum in (
                    (self.timeout_seconds, 60), (self.max_tools, 1024), (self.max_pages, 64),
                    (self.max_listing_bytes, 1048576)))):
            raise ValueError("Invalid bounded MCP discovery profile")


@dataclass(frozen=True, slots=True)
class McpCandidate:
    server_id: str
    profile_digest: str
    _document: bytes

    @property
    def document(self) -> dict[str, Any]:
        return cast(dict[str, Any], loads(self._document))

    @property
    def origin(self) -> McpOrigin:
        return {"kind": "mcp", "server_id": self.server_id,
                "server_profile_digest": self.profile_digest, "remote_tool_name": self.document["name"]}

    @property
    def candidate_digest(self) -> str:
        return digest({"origin": self.origin, "document": self.document})

    @property
    def local_tool_id(self) -> str:
        # Remote labels never become a trusted namespace or executable name.
        return "mcp." + digest(self.server_id) + "." + digest(self.document["name"])


ResultPublisher = Callable[[ReservedInvocation, dict[str, Any], dict[str, Any], str | None], AdapterResult]


class McpSessionAdapter:
    def __init__(self, session: ClientSession, profile: McpProfile) -> None:
        self._session, self.profile = session, profile
        self._lock = asyncio.Lock()
        self._closed = False

    def _check(self) -> None:
        if self._closed:
            raise ContractError("MCP session is closed", "MCP_CONNECTION_CLOSED")

    async def discover(self) -> tuple[McpCandidate, ...]:
        """All pages validate before candidates are returned; no local activation."""
        self._check()
        async with self._lock:
            return await self._discover()

    async def _discover(self) -> tuple[McpCandidate, ...]:
        self._check()
        candidates: list[McpCandidate] = []
        names: set[str] = set()
        cursors: set[str] = set()
        cursor: str | None = None
        total_bytes = 0
        schemas = SchemaCatalog(lambda reference, maximum: b"")
        async with asyncio.timeout(self.profile.timeout_seconds):
            for _ in range(self.profile.max_pages):
                result = await self._session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
                total_bytes += len(canonical_bytes(result.model_dump(mode="json", by_alias=True, exclude_none=True),
                                                   self.profile.max_listing_bytes))
                if total_bytes > self.profile.max_listing_bytes or len(candidates) + len(result.tools) > self.profile.max_tools:
                    raise ContractError("MCP discovery limit exceeded", "MCP_DISCOVERY_LIMIT")
                for tool in result.tools:
                    document = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                    raw = canonical_bytes(document, 65536)
                    name = document["name"]
                    if not name or len(name) > 128 or name in names:
                        raise ContractError("Invalid or duplicate MCP tool name", "MCP_DISCOVERY_COLLISION")
                    if document.get("execution"):
                        raise ContractError("MCP task execution is not supported", "MCP_SCHEMA_UNSUPPORTED")
                    for key in ("inputSchema", "outputSchema"):
                        if key in document:
                            schemas.check_document(document[key])
                    names.add(name)
                    candidates.append(McpCandidate(self.profile.server_id, self.profile.profile_digest, raw))
                cursor = result.next_cursor
                if cursor is None:
                    return tuple(candidates)
                if not cursor or len(cursor) > 1024 or cursor in cursors:
                    raise ContractError("Invalid MCP discovery cursor", "MCP_DISCOVERY_CURSOR")
                cursors.add(cursor)
        raise ContractError("MCP discovery page limit exceeded", "MCP_DISCOVERY_LIMIT")

    def handler(self, candidate: McpCandidate, tool: ToolRef, registry: ToolRegistry,
                publisher: ResultPublisher, *, reader: ArtifactReader) -> McpToolHandler:
        self._check()
        if candidate.server_id != self.profile.server_id or candidate.profile_digest != self.profile.profile_digest:
            raise ContractError("MCP server binding mismatch", "MCP_PROFILE_CHANGED")
        validate_harness("ToolRef", tool)
        if tool["tool_id"] != candidate.local_tool_id or not callable(publisher):
            raise ContractError("MCP tool binding mismatch", "MCP_PROFILE_CHANGED")
        definition = registry.definition(tool)
        if definition["origin"] != candidate.origin or definition["recovery_class"] != "non_replayable":
            raise ContractError("MCP definition policy mismatch", "MCP_PROFILE_CHANGED")
        provenance = loads(read_artifact(reader, definition["description_ref"], 65536))
        if type(provenance) is not dict or provenance.get("mcp_candidate_digest") != candidate.candidate_digest:
            raise ContractError("MCP candidate differs from the immutable definition", "MCP_DEFINITION_CHANGED")
        registered_input = dict(cast(dict[str, Any], registry.schemas.compile(definition["input_schema"]).schema))
        remote_input = candidate.document["inputSchema"]
        if "$id" not in remote_input:
            registered_input.pop("$id", None)
        if registered_input != remote_input:
            raise ContractError("MCP input schema changed", "MCP_PROFILE_CHANGED")
        return McpToolHandler(self, candidate, canonical_bytes(tool), publisher)


@dataclass(frozen=True, slots=True)
class McpToolHandler:
    _adapter: McpSessionAdapter
    _candidate: McpCandidate
    _tool: bytes
    _publisher: ResultPublisher

    async def __call__(self, invocation: ReservedInvocation, arguments: Any, control: ExecutionControl) -> AdapterResult:
        validate_harness("ReservedInvocation", invocation)
        if canonical_bytes(invocation["tool"]) != self._tool or digest(arguments) != invocation["arguments_hash"]:
            raise ContractError("MCP invocation binding mismatch", "TOOL_ARGUMENTS_MISMATCH")
        control.check()
        adapter = self._adapter
        adapter._check()
        async with adapter._lock:
            current = await adapter._discover()
            if self._candidate not in current:
                raise ContractError("MCP tool definition changed", "MCP_DEFINITION_CHANGED")
            control.check()
            # Errors after dispatch propagate to Executor's original unknown
            # recorder. Cancellation never implies remote side effects stopped.
            result = await adapter._session.call_tool(self._candidate.document["name"], arguments=arguments,
                read_timeout_seconds=adapter.profile.timeout_seconds, allow_input_required=False, allow_claimed=False)
            if not isinstance(result, types.CallToolResult):
                raise ContractError("Unsupported MCP result", "MCP_RESULT_UNSUPPORTED")
            document = result.model_dump(mode="json", by_alias=True, exclude_none=True)
            canonical_bytes(document, min(invocation["limits"]["max_artifact_bytes"], 1048576))
            if any(item.type != "text" for item in result.content):
                raise ContractError("MCP mixed media is not supported", "MCP_RESULT_UNSUPPORTED")
            data = {"content": [item.text for item in result.content if isinstance(item, types.TextContent)],
                    "structured_content": result.structured_content}
            evidence = {"origin": self._candidate.origin, "candidate_digest": self._candidate.candidate_digest,
                        "sdk_version": SDK_VERSION, "response": document,
                        "remote_stop_verified": False, "transport_request_id_is_execution_id": False}
            return self._publisher(invocation, data, evidence, "MCP_TOOL_ERROR" if result.is_error else None)


@asynccontextmanager
async def open_mcp_session(read_stream: ReadStream[SessionMessage | Exception],
                           write_stream: WriteStream[SessionMessage], profile: McpProfile) -> AsyncIterator[McpSessionAdapter]:
    if version("mcp") != SDK_VERSION:
        raise ContractError("MCP SDK version is not verified", "EXECUTION_CAPABILITY_UNAVAILABLE")
    # Default SDK callbacks advertise no sampling, elicitation or roots access.
    async with ClientSession(read_stream, write_stream, read_timeout_seconds=profile.timeout_seconds) as session:
        async with asyncio.timeout(profile.timeout_seconds):
            initialized = await session.initialize()
        if initialized.protocol_version != profile.protocol_version or initialized.capabilities.tools is None:
            raise ContractError("MCP negotiated profile mismatch", "MCP_PROFILE_CHANGED")
        adapter = McpSessionAdapter(session, profile)
        try:
            yield adapter
        finally:
            adapter._closed = True
