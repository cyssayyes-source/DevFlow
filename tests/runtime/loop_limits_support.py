"""Explicit new SQL records for storage/accounting tests, not a Run producer."""

from hashlib import sha256
import json


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def insert_loop_run(database, template_run_id, *, run_id="loop", max_loops=3,
                    graph_version=None, state_schema_version=None, session_id="third"):
    with database.transaction() as tx:
        template = dict(tx.execute("SELECT * FROM run_configurations WHERE run_id=?", (template_run_id,)).fetchone())
        value = json.loads(template["config_snapshot"])
        value.pop("budget")
        value.update(schema_version=2, run_id=run_id, deadline_at=None,
                     execution_limits={"mode": "loop_only.v1", "max_loops": max_loops})
        if graph_version is not None:
            value.update(graph_version=graph_version, state_schema_version=state_schema_version)
            template.update(graph_version=graph_version, state_schema_version=state_schema_version)
        value["execution_policy"]["run_id"] = run_id
        value["execution_policy"].pop("budget")
        value["execution_policy"]["execution_limits"] = value["execution_limits"]
        policy_hash = sha256(encoded(value["execution_policy"]).encode()).hexdigest()
        value["execution_policy_digest"] = policy_hash
        content = encoded(value)
        template.update(run_id=run_id, config_snapshot=content, config_hash=sha256(content.encode()).hexdigest(),
                        execution_policy_digest=policy_hash, budget_limits=None, deadline_at=None)
        tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at) "
                   "VALUES(?,?,'two','queued',?,'2026-12-07T00:00:00Z')", (run_id, session_id, "devflow:run:" + run_id))
        columns = ",".join(template)
        tx.execute("INSERT INTO run_configurations(" + columns + ") VALUES(" + ",".join("?" for _ in template) + ")",
                   tuple(template.values()))
        tx.commit()
    return run_id
