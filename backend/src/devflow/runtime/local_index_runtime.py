"""Bind index observers to the original claimed invocation and workspace artifact."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from contracts.validation import loads
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.local_index_bindings import LocalIndexContext
from devflow.runtime.local_index_management import LocalIndexReceiptReader
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.tools import ReservedInvocation, ToolRef
from devflow.tools.index_queries import IndexWorkspace
from devflow.tools.validation import canonical_bytes


class LocalIndexRuntime:
    """No independent admission or dispatcher; only Gateway enters this scope."""

    def __init__(self, service: LocalIndexService) -> None:
        self.service = service
        self._receipts: LocalIndexReceiptReader | None = None
        self._current: ContextVar[LocalIndexContext | None] = ContextVar("local_index_invocation", default=None)

    def select_build_tool(self, tool: ToolRef) -> None:
        if self._receipts is not None:
            raise ValueError("The original build ToolRef is already selected")
        self._receipts = LocalIndexReceiptReader(self.service.database, self.service, tool)

    def context(self, identity: GraphIdentity) -> LocalIndexContext:
        current = self._current.get()
        if current is None or current.identity != identity:
            raise AdmissionDenied("INDEX_GATEWAY_CONTEXT_REQUIRED")
        return current

    @contextmanager
    def invocation(self, identity: GraphIdentity, invocation: ReservedInvocation,
                   workspace: WindowsWorkspace, authorize: Callable[[], None]) -> Iterator[None]:
        authorize()
        if (self._receipts is None or invocation["run_id"] != identity.run_id
                or invocation["execution_epoch"] != identity.execution_epoch):
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
        reference = ArtifactRef(**invocation["execution_workspace_ref"])
        record = SqliteArtifactRegistry(self.service.database).get_artifact(reference.artifact_id)
        raw = self.service.store.read_internal(reference, run_id=identity.run_id)
        expected = {"workspace_id": invocation["workspace_id"],
            "root_identity": f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}",
            "execution_policy_digest": invocation["execution_policy_digest"]}
        if (record is None or record.run_id != identity.run_id or record.reference != reference
                or raw != canonical_bytes(expected) or loads(raw) != expected):
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
        selected = IndexWorkspace(invocation["workspace_id"], reference.sha256, workspace.root_identity)
        receipts = self._receipts
        context = LocalIndexContext(identity, selected, self.service, authorize,
            record_reader=lambda: receipts.latest(identity, selected, authorize=authorize))
        token = self._current.set(context)
        try:
            yield
        finally:
            self._current.reset(token)
