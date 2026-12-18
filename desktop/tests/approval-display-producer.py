"""Emit actual trusted producer/K6 pages for the desktop consumer boundary test."""

from dataclasses import asdict
import json
from pathlib import Path
import tempfile

from devflow.api.content import ProjectionContentService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.tools.validation import canonical_bytes


class Authorization:
    def authenticate(self, header):
        if header != "test-only":
            raise ArtifactAccessDenied("Unauthorized")

    def require_run_access(self, run_id):
        if run_id != "run":
            raise ArtifactAccessDenied("Wrong Run")


with tempfile.TemporaryDirectory(prefix="devflow-c-display-") as directory:
    root = Path(directory)
    db = SqliteDatabase(root / "business.sqlite3")
    db.initialize()
    registry = SqliteArtifactRegistry(db)
    (root / "blobs").mkdir()
    store = LocalArtifactStore(root / "blobs", registry)
    now = "2026-12-06T00:00:00Z"
    with db.transaction() as tx:
        tx.execute("INSERT INTO workspaces VALUES ('workspace','name','C:/fixture','volume:fixture',?)", (now,))
        tx.execute("INSERT INTO sessions VALUES ('session','workspace','title',NULL,?)", (now,))
        tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at) "
                   "VALUES ('run','session','workspace','queued','devflow:run:run',?)", (now,))
        tx.commit()
    arguments = {"operations": [{"patch": "+\u4e2d\U0001f600\n" * 10000}], "empty": [], "api_key": "private-fixture-value"}
    raw = store.publish_raw("run", canonical_bytes(arguments))
    with db.transaction() as tx:
        registry.register(tx, raw, kind="tool_arguments", created_at=now)
        tx.commit()
    service = ApprovalDisplayService(db, store, store, policy=ApprovalRedactionPolicy("approval-policy-v1", 1))
    prepared = service.prepare("run", raw.reference)
    with db.transaction() as tx:
        display = service.register(tx, prepared, created_at=now)
        tx.commit()
    reference = display["content_ref"]
    api = ProjectionContentService(Authorization(), registry, store)
    request = {"run_id": "run", "artifact_id": reference["artifact_id"], "sha256": reference["sha256"], "offset": 0, "limit": 16384}
    pages = []
    while True:
        page = api.read("test-only", request)
        pages.append(page)
        if page["next_offset"] is None:
            break
        request["offset"] = page["next_offset"]
    print(json.dumps({"reference": reference, "arguments": asdict(raw.reference),
                      "policy": prepared.redaction_policy_version, "pages": pages}, ensure_ascii=True))
