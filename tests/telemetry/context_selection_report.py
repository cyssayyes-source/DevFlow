"""Offline, read-only comparison of frozen selections and latest provider usage."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Any


# Use the measured attempt, not its token reservation. Count tool calls in the
# actual selected replay units, including old manifests without a catalog.
_REPORT = """
WITH samples AS (
    SELECT a.id, a.run_id, a.attempt_no, s.role,
        json_extract(g.manifest, '$.policy_version') AS policy,
        json_extract(a.request, '$.step.model_profile.provider_id') AS provider,
        json_extract(a.request, '$.step.model_profile.api_profile') AS adapter,
        json_extract(a.request, '$.step.model_profile.model_id') AS model,
        json_extract(g.manifest, '$.measurement.counter_version') AS counter,
        CASE WHEN m.content IS NULL THEN 'unknown'
             WHEN m.content GLOB '*[一-鿿]*' THEN 'han' ELSE 'other' END AS trigger_language,
        (SELECT count(*) FROM json_each(g.manifest, '$.units') u
         JOIN model_steps prev ON prev.response_ref=json_extract(u.value, '$.source_ids[0]')
                               AND prev.run_id=a.run_id
         JOIN role_tool_mappings t ON t.model_step_id=prev.id AND t.run_id=a.run_id
         WHERE json_extract(u.value, '$.selected')=1) AS replay_calls,
        (SELECT count(*) FROM json_each(g.manifest, '$.selection') d
         WHERE json_extract(d.value, '$.reason')='duplicate_read') AS duplicate_reads,
        json_extract(g.manifest, '$.measurement.input_tokens') AS estimated,
        CASE WHEN json_extract(e.usage, '$.measurement_quality')='measured'
             THEN json_extract(e.usage, '$.input_tokens') END AS actual,
        CASE WHEN json_extract(e.usage, '$.measurement_quality')='measured'
             THEN json_extract(e.usage, '$.output_tokens') END AS output,
        CASE WHEN a.attempt_no=1 THEN
            (julianday(g.created_at)-julianday(q.created_at))*86400000 END AS preparation_ms,
        (julianday(a.local_finished_at)-julianday(a.started_at))*86400000 AS response_ms
    FROM model_attempts a
    JOIN runs r ON r.id=a.run_id
    JOIN run_inputs i ON i.run_id=r.id
    JOIN messages m ON m.id=i.trigger_message_id
    JOIN model_steps s ON s.id=a.model_step_id AND s.run_id=a.run_id
    JOIN generic_context_assemblies g ON g.run_id=a.run_id AND g.input_ref=s.input_artifact_id
    JOIN agent_role_requests q ON q.id=g.assembly_id AND q.run_id=a.run_id
    LEFT JOIN model_usage_evidence e ON e.attempt_id=a.id AND e.revision=(
        SELECT max(revision) FROM model_usage_evidence WHERE attempt_id=a.id)
), grouped AS (
    SELECT *, CASE WHEN replay_calls=0 THEN '0' WHEN replay_calls<4 THEN '1-3' ELSE '4+' END AS tools
    FROM samples
)
SELECT policy,provider,adapter,model,counter,trigger_language,tools,role,
       count(*) AS attempts,count(actual) AS measured_attempts,
       sum(CASE WHEN actual IS NOT NULL THEN estimated END) AS estimated_input,
       sum(actual) AS measured_input,sum(output) AS measured_output,
       round(1.0*sum(CASE WHEN actual IS NOT NULL THEN estimated END)/nullif(sum(actual),0),3) AS estimate_ratio,
       sum(CASE WHEN actual>estimated THEN 1 ELSE 0 END) AS underestimates,
       sum(CASE WHEN attempt_no=1 THEN duplicate_reads ELSE 0 END) AS duplicate_read_decisions,
       round(avg(preparation_ms),1) AS mean_preparation_ms,round(avg(response_ms),1) AS mean_response_ms
FROM grouped GROUP BY policy,provider,adapter,model,counter,trigger_language,tools,role
ORDER BY policy,provider,adapter,model,counter,trigger_language,tools,role
"""

_RUNS = """
WITH reads AS (
    SELECT t.run_id,json_extract(t.document, '$.invocation.arguments') AS arguments,
        json_extract(c.value, '$.value.result.data_ref.sha256') AS digest,count(*) AS copies
    FROM role_tool_mappings t JOIN tool_group_results g ON g.run_id=t.run_id AND g.group_ref=t.group_ref
    JOIN json_each(g.document, '$.calls') c ON c.key=t.ordinal
    WHERE json_extract(t.document, '$.invocation.tool.tool_id')='native.read_file'
        AND json_extract(c.value, '$.value.adopted')=1
        AND json_extract(c.value, '$.value.result.truncated')=0
        AND json_extract(c.value, '$.value.result.data_ref.sha256') IS NOT NULL
    GROUP BY t.run_id,arguments,digest
), per_run AS (
    SELECT r.id,r.status,coalesce((SELECT sum(copies-1) FROM reads WHERE reads.run_id=r.id),0) AS rereads,
        coalesce(json_extract(c.config_snapshot,'$.context_selection'),
        'deterministic-context.v1') AS policy,
        (julianday(r.finished_at)-julianday(r.started_at))*86400 AS elapsed_s,
        (julianday(min(a.local_finished_at))-julianday(r.started_at))*86400000 AS first_response_ms
    FROM runs r JOIN run_configurations c ON c.run_id=r.id
    LEFT JOIN model_attempts a ON a.run_id=r.id AND a.status='completed'
    WHERE r.finished_at IS NOT NULL AND EXISTS (
        SELECT 1 FROM agent_role_requests q WHERE q.run_id=r.id)
    GROUP BY r.id
)
SELECT policy,count(*) AS finished,sum(status='succeeded') AS succeeded,sum(rereads) AS repeated_reads,
       round(avg(elapsed_s),2) AS mean_run_seconds,round(avg(first_response_ms),1) AS mean_first_response_ms
FROM per_run GROUP BY policy ORDER BY policy
"""


def report(reader: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    def query(sql: str) -> list[dict[str, Any]]:
        cursor = reader.execute(sql)
        keys = [column[0] for column in cursor.description]
        return [dict(zip(keys, row)) for row in cursor]

    return {"runs": query(_RUNS), "attempts": query(_REPORT)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    uri = parser.parse_args().database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("BEGIN")
        print(json.dumps(report(connection), ensure_ascii=False, indent=2))
