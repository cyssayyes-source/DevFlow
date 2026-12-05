"""Prepare or advance actual installed stores for the desktop consumer check."""

import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, sys.argv[1])

from devflow.conversations.messages import MessageRepository
from devflow.conversations.service import ConversationService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.credentials import ProviderBinding
from devflow.runtime.runs import RunService
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.service import WorkspaceRoot, WorkspaceService

root = Path(sys.argv[2])
root.mkdir(parents=True, exist_ok=True)
database = SqliteDatabase(root / "business.sqlite3")
now = "2026-12-06T00:00:00Z"
if len(sys.argv) in (5, 6) and sys.argv[3] == "append":
    run_id = sys.argv[4]
    text = "Observed committed note: \U0001f600\u4e2d"
    count = int(sys.argv[5]) if len(sys.argv) == 6 else 1
    assert 1 <= count <= 100
    with database.transaction() as tx:
        run = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        for index in range(count):
            content = text if count == 1 else f"{text} {index}"
            MessageRepository(database).create(tx, {
                "id": "message_observation_" + uuid4().hex, "session_id": run["session_id"], "run_id": run_id,
                "role": "assistant", "status": "final", "version": 1, "content": content,
                "content_offset": len(content), "content_hash": hashlib.sha256(content.encode()).hexdigest(), "created_at": now,
                "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                "based_input_seq": run["applied_input_seq"], "context_revision": run["context_revision"],
                "usage_class": "process", "superseded_reason": None,
            })
        sequence = tx.execute("SELECT last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()[0]
        tx.commit()
    print(json.dumps({"text": text, "last_text": content, "sequence": sequence}, ensure_ascii=True))
else:
    database.initialize()
    workspace_path = root.parent / "workspace"
    workspace_path.mkdir()

    def observe(path):
        workspace = WindowsWorkspace(path)
        return WorkspaceRoot(str(workspace.root), workspace.root_identity)

    workspace = WorkspaceService(database, observe_root=observe).create(name="Consumer fixture", root=str(workspace_path))
    session = ConversationService(database).create_session(workspace_id=workspace["id"], title="Observed fixture")
    blobs = root / "artifacts"
    blobs.mkdir()
    store = LocalArtifactStore(blobs, SqliteArtifactRegistry(database), catalog_registry=SqliteCatalogArtifactRegistry(database))
    manager = CatalogArtifactManagement(database, store, owner_id="catalog")
    document = {"catalog_id": "empty", "version": 1, "tools": []}
    publication = manager.prepare(canonical_bytes(document))
    with database.transaction() as tx:
        reference = manager.register(tx, publication, created_at=now)
        tx.commit()
    catalog = {"catalog_id": "empty", "version": 1, "catalog_digest": digest(document), "manifest_ref": reference}
    binding = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "unused-test-reference")
    SqliteProviderConfigurations(database).register(binding, expected_version=None)
    service = RunService(database, manager.metadata, observe_root=observe)
    request = {"text": "Observe persisted fixture", "execution_mode": "controlled_local",
               "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
               "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                          "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                          "deadline_seconds": 600, "max_graph_steps": 30}}
    prepared = service.prepare(session["id"], request, binding=binding, catalog=catalog,
                               graph_version="observation-fixture-v1", state_schema_version=1, capabilities=frozenset())
    run = service.create(session["id"], request, idempotency_key="fixture_create", prepared=prepared)
    print(json.dumps({"runId": run["id"], "sessionId": session["id"], "workspaceId": workspace["id"]}))
