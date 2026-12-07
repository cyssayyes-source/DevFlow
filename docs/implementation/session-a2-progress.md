# A2 Progress: Tool Runtime And Validation

Date: 2026-12-07 (Asia/Shanghai).
Authority: [A parallel ownership](session-a-parallel-plan.md).

## A2-0 Complete / A2-1 Verified For Integration

A2 implements the tool business boundary. A1 retains normal configuration,
CLI/bootstrap, generation, graph/owner lifecycle, shared contracts, SQLite and
dependency publication. T retains actual tool/Registry/Executor/index engines.

The first increment binds T's existing `list_directory` to the original
ReadOnlyToolGateway prepare/plan/reserve/claim/result path. It uses actual native
Run confirmation, original BackendOwner and directory lease, business/checkpoint
SQLite, and Windows workspace handles. No scheduler, authorization ledger or
tool engine was duplicated. No model, network or paid request was used.

Code remains isolated in
`C:/Users/24586/.codex/worktrees/a2-observation/DevFlow`, branch
`codex/a2-observation-gateway`, based on `6e02cb0` / A62 `ed1c0e5`.
No candidate production file was copied into the shared checkout.
Stable implementation commit: `cd4a0ea` (15 explicitly selected A2 paths).

### Owned Paths

- Added `runtime/observation_bindings.py`, `observation_catalog.py`,
  `observation_gateway.py` under `backend/src/devflow/`.
- Added `tests/runtime/test_observation_catalog.py`,
  `tests/integration/test_observation_gateway.py`,
  `tests/integration/test_observation_migration.py` and the actual released-source
  fixture `tests/runtime/fixtures/native-catalog-a62.json`.
- Updated A2-owned `runtime/tools.py`, all three native catalog version constants,
  and their version/upgrade tests. No `test_observation_bindings.py` was needed;
  binding validation is covered by the observation catalog suite.
- A1 allocated `backend/migrations/0035_tool_observation.sql` for isolated A2
  implementation in [the allocation record](session-a1-a2-migration-allocation.md).
  A1 retains final migration review/publication.
- Shared delivery records are this file and `session-a2-handoff.md` only.

### Verified Behavior

The immutable binding pins exact ToolRef, definition/schema, profile and trusted
handler. Catalog installation is initially disabled and exactly repeatable.
The original Gateway owns every durable transaction, execution reservation,
worker and result. Per-Run cursor handlers are bounded, preserve the original
cursor key, and obtain fresh workspace/control guards on every call.

Capacity is reserved before plan under the original owner lock, after validating
the original graph identity. Stop cannot create a late slot; only verified
strict retirement frees it. Unknown results keep the original slot and claim,
and repeated execute never sends the original work again. Real source/config
corruption faults shared health; missing Run and foreign source are ordinary
refusals. Revoked definitions, native authorization and before-hook veto dispatch
nothing.

`0035` extends only the `tool_calls.operation` CHECK with `observe`. It atomically
rebuilds the 13 dependent ledger tables, retains rowids, indices, all 46 affected
triggers and foreign keys, and restores validation supersession references.
No PRAGMA/constraint bypass, user-data migration or shared-tree publication was
performed. Actual old reads/unknown claim, consumed patch approval/images,
process disposal and validation capture/supersession survived upgrade. Injected
failure after reconstruction rolled back schema, rows and migration history.

### Verification

- Final observation Gateway: all 13 distinct cases passed. First run was 12 pass
  plus one test-helper name collision in 47.377s; the corrected pagination and
  stop case passed together with the three migration cases in 39.295s.
- Migration cases compare all tables including rowids, exact complete schema
  except the operation CHECK, original history, FK/integrity checks, immutable
  triggers and exact result reuse. The second already-completed validation
  record's self-reference chain is not a separate runtime scenario in this
  increment; the actual new-request-to-old-record supersession path is covered.
- Observation catalog (3), released-source catalog upgrade (3) and current read
  version case passed in the final 26.998s command. That command also named one
  nonexistent patch test class; its corrected single case passed in 2.799s.
- Original three-read Gateway plus key patch/process controls passed earlier:
  11 tests in 140.792s. Final migration fixtures again exercised actual original
  reads, approved writes and approved process/validation execution.
- Four production modules passed strict normal-import, nonincremental mypy.
- Independent final static review found no remaining concrete defect. Earlier
  capacity, source classification and false graph identity findings were fixed
  and covered. No B85 independent review is claimed.

The catalog upgrade fixture now embeds gzip/base64 original A62 source bytes
with SHA-256 and full commit provenance, so tests do not require historical Git
objects in a shallow CI checkout. Its final three cases passed in 24.847s.
New production files were formatted to the existing Windows CRLF checkout
convention; the observation catalog's final three cases then passed in 8.477s.
Implementation digests use actual package bytes, so the handoff records the
tested Windows package digest rather than treating artifact references as
portable across stores or differing package bytes.

### Next Boundary

See [A2 handoff](session-a2-handoff.md) for constructors, versions, lifecycle and
A1 consumption gates. A2-1 verifies the internal real Gateway; normal desktop
bootstrap, combined catalog/profile selection and generic Agent progress
consumption remain A1 integration work. Existing A63 read@5 profiles stay on
their original sources until an explicit upgrade.

A2's remaining queue is unchanged: write/edit through the existing journal;
managed process/Git/grep owners; machine-validation applicability; explicit
index jobs and managed resources. This increment does not complete G3/G4.
