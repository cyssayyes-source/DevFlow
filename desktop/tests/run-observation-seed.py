"""Prepare or advance actual installed stores for the desktop consumer check."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, sys.argv[1])

from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.application.conversations.service import ConversationService
from devflow.infrastructure.sqlite.repositories.conversations import SqliteConversationStore
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.common.credentials import ProviderBinding
from devflow.application.runs.queued_cancellation import cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import _event
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.models import WorkspaceRoot
from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.infrastructure.sqlite.repositories.workspace_registration import SqliteWorkspaceRegistrationStore

root = Path(sys.argv[2])
root.mkdir(parents=True, exist_ok=True)
database = SqliteDatabase(root / "business.sqlite3")
now = "2026-12-06T00:00:00Z"


def observe(path):
    workspace = WindowsWorkspace(path)
    return WorkspaceRoot(str(workspace.root), workspace.root_identity)


workspaces = WorkspaceRegistrationService(SqliteWorkspaceRegistrationStore(database), observe_root=observe)
conversations = ConversationService(SqliteConversationStore(database))

if len(sys.argv) == 6 and sys.argv[3] == "inputs":
    # Persist consumer fixtures only; this is not a public input submission path.
    run_id, count = sys.argv[4], int(sys.argv[5])
    assert 1 <= count <= 100
    with database.transaction() as tx:
        run = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        assert run is not None and run["status"] == "queued"
        for index in range(count):
            seq = run["received_input_seq"] + index + 1
            text = f"Persisted guidance {seq}: \U0001f600\u4e2d <img src=x>"
            payload = canonical_bytes({"text": text})
            text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            input_id, message_id = "input_observation_" + uuid4().hex, "message_input_" + uuid4().hex
            tx.execute("INSERT INTO run_input_entries (id,run_id,input_seq,kind,message_id,received_at,payload,"
                       "payload_hash,payload_bytes,message_text,message_hash,based_input_seq,context_revision) "
                       "VALUES (?,?,?,'guidance',?,?,?,?,?,?,?,?,?)",
                       (input_id, run_id, seq, message_id, now, payload.decode("utf-8"),
                        hashlib.sha256(payload).hexdigest(), len(payload), text, text_hash,
                        run["applied_input_seq"], run["context_revision"]))
            MessageRepository(database).create(tx, {
                "id": message_id, "session_id": run["session_id"], "run_id": run_id,
                "role": "user", "status": "final", "version": 1, "content": text,
                "content_offset": len(text), "content_hash": text_hash, "created_at": now,
                "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": input_id,
                "based_input_seq": run["applied_input_seq"], "context_revision": run["context_revision"],
                "usage_class": "process", "superseded_reason": None,
            })
            tx.execute("UPDATE runs SET received_input_seq=?,version=version+1 WHERE id=?", (seq, run_id))
            _event(tx, run_id, "input.received", {"input_id": input_id, "input_seq": seq,
                   "kind": "guidance", "status": "received"}, now)
        sequence = tx.execute("SELECT last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()[0]
        tx.commit()
    print(json.dumps({"count": count, "last_text": text, "sequence": sequence}, ensure_ascii=True))
elif len(sys.argv) == 4 and sys.argv[3] == "memory":
    from devflow.infrastructure.sqlite.instance import DataDirectoryLease
    from devflow.runtime.desktop_agent import prepare_desktop_agent
    from devflow.runtime.desktop_profiles import DesktopProfileProposal
    from devflow.runtime.health import HealthGate
    from devflow.runtime.local_index_runtime import LocalIndexRuntime
    from devflow.runtime.local_index_service import LocalIndexService
    from devflow.runtime.native_agent_catalog import NativeAgentCatalog

    with DataDirectoryLease(root) as lease:
        database.initialize()
        project = root.parent / "workspace"
        project.mkdir()
        workspace = workspaces.create(name="Memory fixture", root=str(project))
        session = conversations.create_session(workspace_id=workspace["id"], title="Terminal fixture")
        blobs = root / "artifacts"
        blobs.mkdir()
        store = LocalArtifactStore(blobs, SqliteArtifactRegistry(database),
                                   catalog_registry=SqliteCatalogArtifactRegistry(database))
        health = HealthGate()
        assert health.finish_reconcile(0)
        index = LocalIndexRuntime(LocalIndexService(database, store))
        options, profiles = prepare_desktop_agent(database, health, lease, store, index=index)
        assert options.agent_catalog is not None
        tools = options.agent_catalog.tools
        profile = DesktopProfileProposal("memory_profile", None, "openai", "https://example.invalid/v1",
                                         "unused-test-reference", "offline", False, False)
        profiles.register(profile, idempotency_key="memory_profile")
        service = RunService(database, NativeAgentCatalog(database, store).metadata, observe_root=observe,
                             patch_tools=tuple(tools[name] for name in ("apply_patch", "write_file", "edit_file")),
                             process_tools=(tools["execute_process"],), health=health)
        request = {"contract_version": "logical-run.v1", "text": "Check the test selector",
                   "execution_mode": "controlled_local",
                   "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                             "configuration_ref": "memory_profile"},
                   "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}
        run = service.create_profiled(session["id"], request, idempotency_key="memory_run", profiles=profiles.snapshot())
        with database.transaction() as tx:
            row = tx.execute("SELECT * FROM runs WHERE id=?", (run["id"],)).fetchone()
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            ledger = SqliteQueuedCancellationLedger(tx, MessageRepository(database))
            terminal = cancel_queued(ledger, row, stamp)
            tx.commit()
    print(json.dumps({"runId": run["id"], "sessionId": session["id"], "workspaceId": workspace["id"],
                      "resultMessageId": terminal["result_message_id"]}))
elif len(sys.argv) == 5 and sys.argv[3] == "projection":
    run_id = sys.argv[4]
    registry = SqliteArtifactRegistry(database)
    store = LocalArtifactStore(root / "artifacts", registry)
    text = "a" * 16383 + "\U0001f600" + '<img src=x onerror="window.injected=true">\n\u4e2d'
    raw = store.publish_raw(run_id, b"private-message-fixture-not-for-renderer")
    with database.transaction() as tx:
        registry.register(tx, raw, kind="message_source", created_at=now)
        tx.commit()
    projection = store.publish_projection(run_id, text.encode("utf-8"),
                                         source_artifact_id=raw.reference.artifact_id, projection_rule_version=1)
    message_id = "message_projection_" + uuid4().hex
    with database.transaction() as tx:
        run = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        assert run is not None and run["status"] == "queued"
        registry.register(tx, projection, kind="message_display", created_at=now)
        MessageRepository(database).create(tx, {
            "id": message_id, "session_id": run["session_id"], "run_id": run_id,
            "role": "assistant", "status": "final", "version": 1,
            "content_ref": projection.reference.artifact_id, "content_hash": projection.reference.sha256,
            "content_offset": len(text), "created_at": now,
            "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
            "based_input_seq": run["applied_input_seq"], "context_revision": run["context_revision"],
            "usage_class": "process", "superseded_reason": None,
        })
        tx.commit()
    print(json.dumps({"messageId": message_id, "text": text, "rawId": raw.reference.artifact_id,
                      "rawHash": raw.reference.sha256, "projectionId": projection.reference.artifact_id,
                      "projectionHash": projection.reference.sha256, "projectionSize": projection.reference.size_bytes,
                      "rule": projection.projection_rule_version}, ensure_ascii=True))
elif len(sys.argv) == 6 and sys.argv[3] == "artifacts":
    run_id, count = sys.argv[4], int(sys.argv[5])
    assert 1 <= count <= 100
    registry = SqliteArtifactRegistry(database)
    store = LocalArtifactStore(root / "artifacts", registry)
    raw = store.publish_raw(run_id, b"private-artifact-fixture-not-for-renderer")
    with database.transaction() as tx:
        registry.register(tx, raw, kind="consumer_source", created_at=now)
        tx.commit()
    publications = [store.publish_projection(
        run_id, f"Installed artifact {index:03d}".encode("utf-8"),
        source_artifact_id=raw.reference.artifact_id, projection_rule_version=2,
    ) for index in range(count)]
    with database.transaction() as tx:
        for index, publication in enumerate(publications):
            registry.register(tx, publication, kind=f"consumer_projection_{index:03d}", created_at=now)
        tx.commit()
    unregistered = store.publish_projection(run_id, b"Unregistered projection must not be displayed",
                                            source_artifact_id=raw.reference.artifact_id, projection_rule_version=2)
    print(json.dumps({
        "items": [{"id": publication.reference.artifact_id, "run_id": run_id,
                   "kind": f"consumer_projection_{index:03d}", "created_at": now,
                   "content_hash": publication.reference.sha256, "size": publication.reference.size_bytes,
                   "classification": "redacted_projection", "source_artifact_id": raw.reference.artifact_id,
                   "projection_rule_version": publication.projection_rule_version}
                  for index, publication in enumerate(publications)],
        "rawId": raw.reference.artifact_id, "rawHash": raw.reference.sha256,
        "unregisteredId": unregistered.reference.artifact_id, "unregisteredHash": unregistered.reference.sha256,
    }))
elif len(sys.argv) == 5 and sys.argv[3] in ("related", "next"):
    store = LocalArtifactStore(root / "artifacts", SqliteArtifactRegistry(database),
                               catalog_registry=SqliteCatalogArtifactRegistry(database))
    manager = CatalogArtifactManagement(database, store, owner_id="catalog")
    service = RunService(database, manager.metadata, observe_root=observe)
    original = service.get(sys.argv[4])
    configuration = service.configuration(original["id"])
    related = sys.argv[3] == "related"
    session_id = conversations.create_session(workspace_id=original["workspace_id"], title="Related fixture")["id"] \
        if related else original["session_id"]
    if not related:
        assert original["status"] == "cancelled"
    request = {"text": "Related installed task" if related else "Next installed task",
               "execution_mode": configuration["execution_mode"], "model": configuration["model"],
               "budget": configuration["budget"]}
    prepared = service.prepare(session_id, request, binding=ProviderBinding(**configuration["provider_binding"]),
                               catalog=configuration["catalog"], graph_version=configuration["graph_version"],
                               state_schema_version=configuration["state_schema_version"], capabilities=frozenset())
    run = service.create(session_id, request, idempotency_key="fixture_" + sys.argv[3], prepared=prepared)
    empty = conversations.create_session(workspace_id=original["workspace_id"], title="No Run fixture") if related else None
    print(json.dumps({"runId": run["id"], "sessionId": run["session_id"], "workspaceId": run["workspace_id"],
                      "text": request["text"], "emptySessionId": empty["id"] if empty else None}))
elif len(sys.argv) in (5, 6) and sys.argv[3] == "append":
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

    workspace = workspaces.create(name="Consumer fixture", root=str(workspace_path))
    session = conversations.create_session(workspace_id=workspace["id"], title="Observed fixture")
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
