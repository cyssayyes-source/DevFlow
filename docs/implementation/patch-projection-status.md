# Patch query projection status

Completed implementation, 2026-12-06. No commit. Owned queries.py and
tests/runtime/test_queries.py only, plus this handoff.

Frozen v2 RunSnapshot reuses v1 ChangeSummary: change_set_id, call_id, status,
file_count, optional summary. There is no nested FileChange, diff_ref, or change
detail endpoint in this schema. The query publishes exact set status/count with bounded
changes pagination; no files are silently truncated because this is explicitly a
set summary. Raw manifest/image/evidence refs will not be exposed. File details
need a trusted redacted projection producer plus a separately reviewed discoverable
reference/contract; arbitrary private manifest IDs cannot be substituted. This
does not block current faithful ChangeSummary projection.

No bootstrap activation or public schema changes; validation records remain empty.

Implementation: changes_cursor is HMAC-bound to Run/version/event sequence,
collection kind, and change-set rowid. Each response contains at most limit sets,
and file_count counts every persisted file in the set regardless of outer page
size. One query-only SQLite snapshot covers Run/tools/changes/messages/inputs.
Old tools cursor format is unchanged and cannot be used as a changes cursor.

Validation: 10 query tests passed, including 3 new tests using actual patch
preflight/registered plans, real nested human graph consumption and two Windows
writes, input-driven not-dispatched settlement, and private image refs absent
from snapshots. Strict mypy for queries.py and diff whitespace checks passed.
Cross-Run cursor rejection was additionally added and verified in the focused
cursor test. No tests were skipped on this Windows host.
