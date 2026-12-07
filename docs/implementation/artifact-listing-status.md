# Registered Artifact Listing

Date: 2026-12-07. A52 producer and scoped validation complete.

## Production Entry

The actual bootstrap publishes `artifacts.read` and explicitly enables frozen
`GET /api/v2/runs/{id}/artifacts` through `ObservationApi`. A caller needs the
existing authenticated desktop transport. `run.observe` alone does not enable
this operation; the default API construction leaves it disabled. No public
contract, dependency, migration or desktop distribution is changed.

`RunQueries.artifacts(run_id, *, cursor=None, limit=50)` returns only committed
`redacted_projection` registrations belonging to that Run, with their exact
hash, size, source identity and projection rule. The source must be registered
`restricted_raw` metadata of the same Run. Catalog collisions, broken source
bindings and malformed metadata fail closed. It does not read artifact bytes,
infer a display path/name or reinterpret a tool result as a projection.

The signed, instance-local cursor binds Run version/event sequence, ordering
and the complete projection/source metadata collection. Collection changes
without a new Run event also reject the old cursor with `SNAPSHOT_CHANGED`.
Each page uses one read snapshot; refreshing or restarting requires a new
first-page request. Page size is 1..100 with the existing 1 MiB item budget.
Collection verification scans metadata with constant page memory. Its bounded
deadline fails with `ARTIFACT_QUERY_TIMEOUT` and no partial page. Actual source
SQL/storage failures close shared health; query timeout and invalid cursors do
not become storage faults.

The existing `projection.read` K6 endpoint independently checks the original
Run, registration, content hash/size and UTF-8 bytes. Listing a source artifact
ID does not authorize reading raw bytes. `validation.read`, `run.control`,
generation authorization and detailed change/call-to-Diff semantics remain
unpublished.

## Evidence

The real registry/HTTP fixture is
`tests.api.test_artifact_listing.ArtifactListingTests`; the query fixture is
`tests.runtime.test_artifact_queries.ArtifactQueryTests`.

- Independent review reran both new modules: 20 tests, 62.260s, no skips and no
  blocking findings. This includes registration without Run events, same-rowid
  replacement, malformed source metadata, cross-Run/catalog isolation, actual
  SQL progress interruption and deadline/source-error precedence.
- Five new HTTP tests plus ten existing observation/K6 tests passed in
  29.109s, no skips. Real UTF-8 pages reconstruct the registered projection;
  raw, foreign and wrong-hash content remain denied. Actual SQL authorization
  failure closes shared health once; timeout retains the healthy state.
- The actual bootstrap child advertises `artifacts.read`, serves its route,
  rejects authentication failures, keeps single-instance ownership and exits
  safely. The final run passed in 19.709s without skips; it does not advertise
  validation/control capabilities.
- Nonincremental strict mypy passed all three changed production modules;
  the final health/deadline revision passed the same configured strict check.
  Diff checks passed. No contract or dependency changed.

The query fixture initially attempted a projection before committing its raw
registration; that test setup was corrected to follow the real store contract.
The first HTTP module run also discovered the imported base test class and ran
six existing tests a second time; the import now uses a module alias. Neither
issue required a production bypass.

C's positive installed desktop consumption is a separate round after this
producer commit. This round does not replace the shared distribution or claim
the complete detailed Diff, validation or execution workflow.
