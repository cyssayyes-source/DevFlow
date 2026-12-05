"""Test-only preparation of real installed storage; never imported by product code."""

from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry

root = Path(sys.argv[2])
root.mkdir(parents=True, exist_ok=True)
database = SqliteDatabase(root / "business.sqlite3")
database.initialize()
registry = SqliteArtifactRegistry(database)
blobs = root / "artifacts"
blobs.mkdir()
store = LocalArtifactStore(blobs, registry)
now = "2026-12-06T00:00:00Z"
with database.transaction() as tx:
    tx.execute("INSERT INTO workspaces VALUES ('workspace', 'one', 'C:/test-only', 'volume:one', ?)", (now,))
    tx.execute("INSERT INTO sessions VALUES ('session_one', 'workspace', 'one', NULL, ?)", (now,))
    for run in ("run_one", "run_two"):
        tx.execute("""INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at, finished_at)
                      VALUES (?, 'session_one', 'workspace', 'cancelled', ?, ?, ?)""", (run, f"devflow:run:{run}", now, now))
    tx.commit()

def register(record):
    with database.transaction() as tx:
        registry.register(tx, record, kind="display", created_at=now)
        tx.commit()

raw = store.publish_raw("run_one", b"private-raw-evidence-not-for-renderer")
register(raw)
text = "a" * 16383 + "\U0001f600" + '<img src=x onerror="window.injected=true">\n' + "\u4e2d"
projection = store.publish_projection("run_one", text.encode("utf-8"), source_artifact_id=raw.reference.artifact_id,
                                      projection_rule_version=1)
register(projection)
print(json.dumps({"reference": asdict(projection.reference), "raw": asdict(raw.reference), "text": text}, ensure_ascii=True))
