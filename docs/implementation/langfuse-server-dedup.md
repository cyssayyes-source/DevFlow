# Langfuse Server Usage Revision Deduplication

2026-12-08. A2 remote repair scope authorized by the user through root. This
increment owns remote operations and this evidence file; it does not edit the
local SDK/worker, delete original evidence, resend captured observations, or
make paid model calls.

## Read-Only Root Cause

Target web and worker are both Langfuse 4.94.0, image revision
`bbe595ec7c819710bf4e6430ee839fdfa8eaf3b9`. ClickHouse is 26.3.62.3. The
original trace is `1265ab3d576b784eab9b1cf5e9a52df2`; the corrected original
span is `abaf73675b53e970`. The capture SHA-256 remains
`ce2fb457d1e8f1fa3d12640c74eb13bcb4f9e5c3ac87a98fbc4df83931ee59ef`.

Both `events_core` and `events_full` use
`ReplacingMergeTree(event_ts, is_deleted)`, partitioned by
`toYYYYMM(start_time)` and ordered by project, minute, trace hash, span id and
exact start time. Both correction versions have exactly the same sorting key:
`start_time=2026-12-07 07:04:23.486000`. The original revision has20 tokens,
event timestamp `2026-12-07 07:18:56.047000`; revision2 has26 tokens, timestamp
`2026-12-07 07:19:07.722000`. They remain in two separate active parts.

The unmerged physical data has14 rows /13 identities /126 tokens. The exact
same trace queried with `FINAL`, or with `SETTINGS final=1`, has13 rows /13
identities /106 tokens in both core and full tables. An independent
`argMax(usage_details, event_ts)` diagnostic also selects26 for the original
corrected span. The update identity and absolute usage are correct.

The deployed v2 API's actual query log shows14 result rows and no FINAL,
argMax, or LIMIT1BY. The compiled Events query builder uses
`FROM events_core e` without read-time replacement. This API relies on
background part merging for correctness; ReplacingMergeTree does not promise
that merge timing. A read-only public API inspect at06:32 UTC reproduced14
rows, with three reads and zero writes. An initial invocation used the normal
venv without the optional Langfuse package and failed before network access;
the retained audit environment then ran the actual inspection.

## Bounded Deployment Choice

Use ClickHouse's user-profile `final=1` setting for the existing dedicated
Langfuse instance. This applies read-time replacement to the actual API and
aggregation queries without modifying container binaries, event identity,
remote rows, or merge scheduling. The instance has only the `langfuse` user,
which inherits the default profile; no unrelated database user is affected.
It currently holds184 physical rows /100384 bytes in25 application tables.
The existing two-thread /256MiB memory caps remain in force. The equivalent
explicit setting already returns the exact expected rows in3-4ms on this
retained trace.

The existing bind-mounted users override is
`/opt/langfuse/clickhouse-users.xml` (container
`/etc/clickhouse-server/users.d/low-memory.xml`). Its original SHA-256 is
`a0fc5468fc2053a5e4b18f60ca9b34089f3d19a6575b1ffa30a92fbff05cdc26`.
The only planned change is one `<final>1</final>` child of the existing
`profiles/default`. A protected byte-for-byte backup is retained outside the
configuration directory. The existing mounted inode must be written in place
and fsynced; replacing that host file would leave the container's single-file
bind mount pointing at the old inode. `SYSTEM RELOAD CONFIG` and new
connections verify activation without restarting web or worker.

Rollback restores those exact backup bytes in place, reloads configuration,
and verifies the original hash and `final=0` on a fresh connection. No schema
migration or original-data mutation is needed. The profile setting remains a
documented server compatibility workaround until an upstream version supplies
equivalent read semantics; it can increase work for large unmerged datasets,
so the existing query memory/time limits must remain and deployment upgrades
must retain this override until independently validated.

## Deployment And Acceptance

The profile change is deployed. Published SHA-256:
`1b0c22c04965c408dc729fc02460a93d93a79364a443d474a9f67121719189a8`.
The host override and the file inside the running container have this exact
hash. The protected original is
`/opt/langfuse/backups/a2-dedup-20261208/clickhouse-users.xml.before`, hash
`a0fc5468fc2053a5e4b18f60ca9b34089f3d19a6575b1ffa30a92fbff05cdc26`.
`SYSTEM RELOAD CONFIG` succeeded; a new connection reports `final=1` and
ordinary original-trace reads return13 identities /106 tokens. An explicit
`final=0` diagnostic still sees the untouched14 physical rows /126 tokens.
No OPTIMIZE, event insert/update/delete, table migration, or service restart
was used on application data.

The retained read-only public API report is
`D:/Desktop/python_learn/DevFlow/.local/langfuse-target/a2-server-after-final-20261208.json`.
At06:40:19 UTC it completed with three reads, zero writes and
`matched=true`,13 observations,106 tokens, empty input/output. The existing
comparison verifies every expected identity, parent, phase, revision, metadata,
usage, time anchor and cost-quality field from the unchanged capture. The
deployed API query log independently shows13 result rows,37ms, no explicit
FINAL and inherited `Settings['final']='1'`. The before report in the same
directory, `a2-server-before-final-20261208.json`, preserves the14-row failure.

An isolated temporary database tested the same ReplacingMergeTree version and
deletion shape with merges explicitly stopped. Version1 had20 tokens; version2
had26. Ordinary reads returned one row /26 tokens while physical reads still
showed two rows /46. Inserting the identical version2 again left three active
parts /three physical rows /72, but ordinary reads still returned one row /26.
This proves the deployed setting handles unmerged updates and identical
revision replay without depending on background consolidation. The temporary
table and database were dropped; a fresh system query confirmed no leftover
validation database. No original captured event was replayed or supplemented.

ClickHouse, MinIO and web remain healthy; worker remains running. The container
images and original version are unchanged. The remote A-BUG-014 read defect is
accepted as fixed on this deployed target with the server compatibility
configuration. This scoped acceptance does not claim an additional OTLP replay
of the retained trace, future upstream versions, large-volume performance, or
unrelated telemetry delivery guarantees.

Focused read compatibility checks also passed: plain MergeTree billable-event
count, SAMPLE on events_core, both existing analytics views, and original-trace
core/full inner join (13rows). Empty SAMPLE/legacy view results are only query
compatibility evidence; they are not additional product-data assertions.

## Rollback Procedure

Under the original remote administrator, verify the current published hash and
the backup hash above. Restore backup bytes to the existing host file with an
in-place binary write, truncate, flush and fsync; preserve inode and permissions.
Run `docker exec langfuse-clickhouse-1 clickhouse-client --query
'SYSTEM RELOAD CONFIG'`, then verify the original hash in both host and container
and `final=0` on a fresh connection. This restores the previous read behavior,
including the known duplicate until merges occur. Do not remove original
events or invoke OPTIMIZE as a substitute. Keep the profile override across
compose recreation and upgrades until their public read semantics are verified.
