# A2 Logical Observation V2 Reader

Candidate worktree only. No staging or commit by this subtask.

## Published Interface

- `contracts/logical_observation_v2.py`: `CONTRACT_VERSION`, bounded
  snapshot encoder/decoder, unchanged mixed event codec and
  `validate_control_response(operation, status, value)`.
- `contracts/schemas/logical-observation-v2/observation.schema.json` reuses
  the independent `approval-v2` schema. Existing v1/v2 schemas are unchanged.
- Exact generic name/version must agree for the same call. Only explicit native
  aliases are admitted: `native.apply_patch` / `native.execute_process` retain
  their historical short review name and input version 1; named text tools
  retain their short review name and actual ToolRef version. Context facts for
  the same call must agree. Duplicate tool call summaries are refused.
- `RunQueries.logical_snapshot(..., version=1|2)` defaults to the old reader.
  A v1 request encountering a new approval returns the existing protocol
  mismatch refusal. It does not fault healthy storage.
- `LogicalObservationApi` serves `/logical-observation/v2/runs/{id}` and
  `/events` only with explicit `logical-observation.v2` capability. Original
  `/logical-observation/v1` and frozen API behavior remain available.
- The original decision request/route/receipt is retained. API and service
  controls validate generic approval responses with the new codec, retaining
  original Run/context facts and replay validation.

## Desktop Consumer

The logical generator bundles both observation schemas, generic approval and
ToolId dependencies. `LogicalObservationCodec(protocol)` defaults to v1;
verified lifecycle negotiation prefers v2 when advertised. HTTP paths, store,
cursor, paging, controls and generation revoke readers follow that choice.
The control transport uses the v2 codec only when capability v2 is advertised.
Renderer exposure is still read/control DTOs, with no new execution authority.

## Root Integration Point

Root owns startup/bootstrap and should advertise `logical-observation.v2`
alongside the retained v1 capability when composing `LogicalObservationApi`.
No server constructor change is needed. Actual product tests should observe a
pending named text approval, decide through the original control route, then
observe its original journal and terminal result. Named text ToolRef version 3
is already supported; old patch/process review version 1 stays compatible.

## Validation

- Python: 14 contract tests (`test_logical_observation_v1`, v2 and API v2)
  and 18 HTTP/control tests (`tests.api.test_controls`, logical observation)
  passed, including actual read Run snapshots and v2 capability-gated SSE.
- Desktop: 126 unique focused tests passed across logical observation v1/v2,
  store, controls/IPC, paging, mixed history and logical generation broker.
  New v2 tests include Python parity, actual loopback HTTP/SSE and original
  decision route, plus substituted tool/version/binding refusal. Latest final
  v2/control rerun: 52 passed.
- Electron TypeScript compilation and all desktop contract generators'
  `--check` passed. Focused strict mypy: five changed backend/codec files clean.
- `git diff --check` passed. Existing frozen schema files have no diff.

No true product model/tool Run is claimed by these reader checks; that final
normal-bootstrap workflow belongs to root's integration test. Python used the
main workspace's existing virtual environment with candidate `PYTHONPATH`;
desktop dependencies use an ignored local node_modules junction to the main
workspace. No installation, staging, commit or main-workspace source edit was
performed by this subtask.
