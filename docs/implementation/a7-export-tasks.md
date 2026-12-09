# A7 Export Tasks (2026-12-06)

Current stable capture is e7e8864. Current native catalogs are 34c801f. B checkpoint
backup is f77ce0a, binding 1aba49c. Preserve all other changes and staging.

## /root/continuation_sources

Implement a bounded synchronous business database backup primitive in new
infrastructure/backups/business.py and tests/storage/test_business_backup.py.
Read database.py, write_barrier.py, backups/manifest.py and B checkpoint backup
for conventions, but do not edit B files. Root will call this from a retained
worker while RuntimeCapture owns the live business WriteFreeze. API:
backup_business(database: SqliteDatabase, freeze: WriteFreeze, target: Path,
*, timeout_seconds: float = 30.0) -> None. Require exact barrier/path/live freeze,
actual source connection main file and readonly source, current migration/DDL,
ordinary source identity; refuse existing destination and sidecars. Use actual
sqlite Connection.backup with bounded pages/deadline/size checks, DELETE target,
quick_check/FK/fsync, preserve staging on error. Target IO/limit errors must not
be misclassified as source storage failure: use a distinct BackupExportError
in this module (root will reuse). Known source read/identity/SQL faults raise
StorageError. The primitive is not an exporter or lease proof. No public API,
secrets, migration, restore, write to source or schema changes. New tests use real
WAL data, refusal/rollback/limits and freeze identity; strict mypy own module.
Do not commit. Report code, exact tests, unresolved issues.

Business review fix from B: `_source_call` catches a source sqlite/OSError but
calls budget.check first; when source SQLITE_IOERR coincides with deadline,
it masks the known source failure as healthy-target timeout. Preserve definitive
source IO/identity failures as StorageError. Only SQLITE_INTERRUPT attributable
to budget.progress's recorded failure is a cancellation/timeout result. Examine
source.backup exception branch too. Add permanent actual source connection error
with clock crossing deadline, and keep normal interrupted deadline positive.
Please fix only your same two files and rerun narrow tests/strict. No commit.
Second B P1: ExitStack target-close error can mask an already confirmed source
StorageError. Real source backup failure plus independently failing source
quick_check, then actual destination.close followed by injected OSError, leaves
final BackupExportError only. Preserve confirmed source fault priority through
all cleanup while still attempting every original close. Add the regression.

## /root/a7_audit

Root integrated first five exporter cases: all normal publish paths currently
raise BACKUP_STAGE_RENAME_FAILED_5; complete DB/artifact/manifest verification has
already succeeded. Likely retained artifacts child handle blocks directory rename
despite share-delete. Please inspect native access/close-descendant requirement
using tests/integration/test_backup_export.py (read-only root test); do not modify
that file. Preserve original stage/parent handles while releasing only validated
child handle before rename if required; reopen/verify child after success. Your
native tests own exact failure/collision/cleanup semantics.

Review follow-up: implement the reviewed retained native staging capability now,
only new infrastructure/backups/staging.py and tests/storage/test_backup_staging.py.
API `private_backup_stage(parent: Path, *, stage_name: str)` synchronous context
manager yielding `PrivateBackupStage.path`, `.require_held()`,
`.publish(final_name: str) -> Path`. Both names single strict ASCII backup IDs;
parent absolute trusted app-owned directory. Create absent protected stage and
artifacts child with current-user/System DACL; retain all original parent/stage/
child handles. Stage creation handle must include DELETE; publish native
source-handle + destination-parent handle no-replace rename. Recheck original
ACL/identity/ordinary mapping around writes/publication. `.publish` at most once,
stale proof invalid after context, failed stages retained (never recursive delete).
Expose `.published_path: Path | None` set immediately after native rename success,
before any postcheck. Root must preserve a known successful publication even if
postcheck/close fails; do not erase/rollback this fact. Root passes pending_<uuid>
and backup_<uuid> names (strict single components, same original parent).
Choose explicit native access/sharing that permits rename yet keeps original
ancestors held; tests need actual success/existing refusal/parent+leaf replacement/
preexisting reparse/ACL/type/closed capability and native failures/cleanup.
Do not claim arbitrary hostile same-user immunity: B and SQLite still use paths,
private ACL is same-user boundary. Write that exact limit, fail detected identity/
reparse changes, and never present the older momentary directory proof as a lease.
Reuse private_directory helpers via imports or subclassing; do not edit its stable
functions unless unavoidable and then tell root first. Do not commit; strict own
module and report exact results.

Read-only architecture audit of retained private staging and final no-replace
publication, using infrastructure/private_directory.py, original handle-relative
creation, verifier and B path-only backup_to. Propose the minimal internal API
and concrete protection limits. In particular directory attribute reparse writes
can bypass share-write denial; do not promise arbitrary same-user tamper immunity.
Determine whether held parent/leaf handles + protected DACL + exact checks suffice
under the existing threat boundary, and how to do native handle-bound rename
without replacing a destination. Need all IO/verification done before publish,
failed stage retained, no recursive cleanup. Write only
docs/implementation/a7-stage-review.md. Do not implement native code yet.

## Root

Own immutable manifest/artifact extraction, RuntimeCapture callback composition,
export status and integration tests. Reuse existing manifest/version/verify_backup;
do not decode arbitrary checkpoint payloads or resolve credentials. Publication
will be implemented after the native boundary review, not assumed from pathname.

Final root review follow-up for a7_audit: confirmed live registry exception
classification P1 is fixed in materialize.py around read_internal/read_catalog
only, preserving stage-only classification outside. Permanent actual SQLite
authorizer refusal in test_backup_export and two-owner source SELECT failure in
test_backup_materialization pass 2 cases/2.464s; normal-import strict 2 passed.
Please recheck the fix and finish the remaining read-only root review; do not edit
production or tests. Report concrete remaining findings, or state none and bounds.
